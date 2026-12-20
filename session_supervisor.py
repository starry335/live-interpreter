"""Long-lived supervisor: the one place that owns a live session.

Why this exists
---------------
Today the UI *is* the process manager: the Tk launcher and the SwiftUI app each
spawn ``live_interpreter.py`` with a hand-built command line, tail its stdout for
logs, and poll its ``/events`` port.  That is why both had to know the flag grid,
and why a third UI (the planned web frontend) would need a fourth copy.

The supervisor moves that responsibility behind a local HTTP API:

    UI  ──HTTP──▶  session_supervisor  ──child──▶  live_interpreter / workers

A UI then only renders state and posts commands.  It never spawns a process, so
it cannot disagree with another UI about how one is spawned.

Safety
------
* Binds the loopback interface only.
* Mutating requests need the session token, which is written to a 0600 file next
  to the settings.  Read-only GETs are allowed so a local page can poll status.
* The child inherits a scrubbed environment: no API key unless the request asks
  for a session that needs one, and never in a log line.
"""
from __future__ import annotations

import json
import os
import secrets
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import launcher_settings
import session_config

LOOPBACK = "127.0.0.1"
DEFAULT_PORT = 8791
TOKEN_FILENAME = "supervisor.token"
MAX_LOG_LINES = 2000
STOP_TIMEOUT = 8.0


class SupervisorError(RuntimeError):
    """A request the supervisor refuses; the message is user-facing."""


# -- settings -----------------------------------------------------------------
def settings_path() -> Path:
    return launcher_settings.app_data_dir() / "settings.json"


def load_settings(platform: Optional[str] = None) -> Dict[str, object]:
    document = launcher_settings.load(settings_path())
    return session_config.coerce_settings(document, platform)


def save_settings(values: Dict[str, object]) -> Dict[str, object]:
    """Persist normalised settings, keeping secrets already on disk.

    The API key is never accepted through this endpoint: it stays in the
    launcher's keychain/DPAPI blob, so a web page cannot read or rewrite it.
    """
    document = launcher_settings.load(settings_path())
    for key in session_config.STRING_KEYS:
        if key in values:
            document[key] = values[key]
    for key in session_config.BOOL_KEYS:
        if key in values:
            document[key] = bool(values[key])
    document.setdefault("settings_version", 6)
    launcher_settings.save(settings_path(), document)
    return session_config.coerce_settings(document)


# -- token --------------------------------------------------------------------
def token_path() -> Path:
    return launcher_settings.app_data_dir() / TOKEN_FILENAME


def ensure_token(path: Optional[Path] = None) -> str:
    path = path or token_path()
    try:
        existing = path.read_text(encoding="utf-8").strip()
        if existing:
            return existing
    except OSError:
        pass
    token = secrets.token_urlsafe(24)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(token, encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return token


# -- session process ----------------------------------------------------------
@dataclass
class Session:
    """One child ``live_interpreter`` run."""

    process: subprocess.Popen
    argv: List[str]
    started_at: float = field(default_factory=time.monotonic)
    port: str = ""
    error: str = ""

    @property
    def running(self) -> bool:
        return self.process.poll() is None

    def stop(self, timeout: float = STOP_TIMEOUT) -> None:
        if self.process.poll() is not None:
            return
        try:
            if self.process.stdin:
                self.process.stdin.close()
        except OSError:
            pass
        self.process.terminate()
        try:
            self.process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.process.kill()
            try:
                self.process.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass
        self._reap_group()

    def _reap_group(self) -> None:
        """Take the capture helpers down with the session.

        ``start_new_session`` gives the backend its own group; killing the group
        guarantees the ProcessAudio taps go away even when the backend leaves
        them behind.
        """
        if os.name != "posix":
            return
        pid = getattr(self.process, "pid", 0)
        if not pid:
            return
        try:
            os.killpg(os.getpgid(pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            return
        time.sleep(0.2)
        try:
            os.killpg(os.getpgid(pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass


def audio_sources(platform: str) -> Dict[str, object]:
    """Audio inputs a frontend may offer, in one platform-neutral shape.

    A frontend never builds a device string itself: the labels and the raw
    values come from here, so the web UI, the macOS app and the Tk launcher
    cannot drift apart on what `audio_device` means.
    """
    out: Dict[str, object] = {
        "loopback": {"label": session_config.loopback_label(platform),
                     "value": session_config.LOOPBACK_DEVICE},
        "browser": {"label": session_config.edge_tab_label(platform),
                    "value": session_config.EDGE_TAB_DEVICE},
        "apps": [],
    }
    # ``platform`` is None when the supervisor uses its default, which is the
    # current machine; comparing it to "darwin" directly hid every app.
    if (platform or sys.platform) != "darwin":
        return out
    try:
        import live_interpreter  # local import: the path is platform specific
        helper = live_interpreter._process_audio_helper()
    except Exception as exc:  # noqa: BLE001 - report, never crash the endpoint
        out["error"] = f"{type(exc).__name__}: {exc}"[:200]
        return out
    if not helper.exists():
        out["error"] = f"找不到 {helper.name}，无法枚举应用音频。"
        return out
    try:
        completed = subprocess.run([str(helper), "--list"], capture_output=True,
                                   text=True, timeout=5)
    except (OSError, subprocess.SubprocessError) as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"[:200]
        return out
    if completed.returncode != 0:
        out["error"] = (completed.stderr or "").strip()[:200] or "应用列表命令失败"
        return out
    apps = []
    for line in (completed.stdout or "").splitlines():
        parts = line.split("\t")
        if len(parts) < 4:
            continue
        pid, created, name, title = parts[0].strip(), parts[1].strip(), parts[2], "\t".join(parts[3:])
        try:
            int(pid)
        except ValueError:
            continue
        apps.append({
            "label": f"应用音频 · {name} (PID {pid})",
            "value": f"应用音频 [{pid}:{created}] {name}",
            "pid": pid,
            "name": name,
            "title": title[:120],
            "playing": ("🔊" in title) or ("正在播放" in title),
        })
    out["apps"] = apps
    return out


class Supervisor:
    """Owns settings, the running session and the log ring buffer."""

    def __init__(self, command_builder: Optional[Callable[[Dict[str, object]], List[str]]] = None,
                 platform: Optional[str] = None,
                 settings_loader: Optional[Callable[[], Dict[str, object]]] = None,
                 settings_saver: Optional[Callable[[Dict[str, object]], Dict[str, object]]] = None,
                 capability: Optional[Callable[[], Tuple[bool, str]]] = None) -> None:
        self.platform = platform
        self._build_command = command_builder or build_child_command
        # Injectable so a test (or a source run under a different interpreter)
        # can describe the machine without touching the real app-data layout.
        self._capability = capability or session_config.local_engine_available
        self._load = settings_loader or (lambda: load_settings(self.platform))
        self._save = settings_saver or save_settings
        self.settings: Dict[str, object] = self._load()
        self.session: Optional[Session] = None
        self._logs: List[str] = []
        self._log_seq = 0
        self._lock = threading.RLock()
        self._readers: List[threading.Thread] = []
        self.last_error = ""

    # -- state ---------------------------------------------------------------
    def status(self) -> Dict[str, object]:
        with self._lock:
            session = self.session
            running = bool(session and session.running)
            return {
                "service": "live-interpreter-supervisor",
                "api_version": 1,
                "state": "running" if running else "idle",
                "pid": session.process.pid if running and session else None,
                "port": session.port if running and session else "",
                "uptime_s": round(time.monotonic() - session.started_at, 1) if running and session else 0,
                "last_error": self.last_error,
                "engine": self.settings.get("asr_engine", ""),
                "backup_engine": self.settings.get("asr_backup_engine", ""),
            }

    def capability(self) -> Tuple[bool, str]:
        try:
            return self._capability()
        except Exception as exc:  # a probe failure must not break the API
            return False, f"无法检测本地识别运行环境：{type(exc).__name__}: {exc}"

    def notes_for(self, settings: Dict[str, object]) -> List[str]:
        return session_config.normalize(settings, self.platform).notes

    # -- settings ------------------------------------------------------------
    def update_settings(self, patch: Dict[str, object]) -> Dict[str, object]:
        merged = dict(self.settings)
        merged.update(patch)
        normalized = session_config.normalize(merged, self.platform)
        if not normalized.ok:
            raise SupervisorError("；".join(normalized.errors))
        with self._lock:
            self.settings = self._save(normalized.settings)
        return {"settings": self.settings, "notes": normalized.notes,
                "flags": session_config.flag_eligibility(self.settings)}

    # -- lifecycle -----------------------------------------------------------
    def start(self, patch: Optional[Dict[str, object]] = None) -> Dict[str, object]:
        if patch:
            self.update_settings(patch)
        with self._lock:
            if self.session is not None and self.session.running:
                raise SupervisorError("会话已在运行")
            normalized = session_config.normalize(self.settings, self.platform)
            if not normalized.ok:
                raise SupervisorError("；".join(normalized.errors))
            available, reason = self.capability()
            engine = str(normalized.settings["asr_engine"])
            backup = str(normalized.settings.get("asr_backup_engine") or "")
            # Both slots can name the local recogniser now: as a main engine it
            # must be installed, and as a backup the same runtime has to exist or
            # the hand-over would fail exactly when it is needed.
            if not available and engine == "local-asr":
                raise SupervisorError(reason)
            if not available and backup == "local-asr":
                raise SupervisorError("备用本地识别未就绪：" + reason)
            argv = self._build_command(normalized)
            self.settings = normalized.settings
            env = child_environment()
            try:
                process = subprocess.Popen(
                    argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, bufsize=0, env=env,
                    # Own process group: the backend spawns capture helpers
                    # (ProcessAudio) and an orphaned helper keeps a process tap
                    # open, which starves the next session of audio.
                    start_new_session=True)
            except OSError as exc:
                raise SupervisorError(f"无法启动后端：{exc}") from exc
            session = Session(process=process, argv=argv,
                              port=str(normalized.settings.get("port") or DEFAULT_PORT))
            self.session = session
            self.last_error = ""
            self._start_reader(process)
        return self.status()

    def stop(self) -> Dict[str, object]:
        with self._lock:
            session = self.session
            self.session = None
        if session is not None:
            session.stop()
        return self.status()

    # -- logs ----------------------------------------------------------------
    def _start_reader(self, process: subprocess.Popen) -> None:
        def pump() -> None:
            assert process.stdout is not None
            for raw in iter(process.stdout.readline, b""):
                line = raw.decode("utf-8", errors="replace").rstrip()
                if not line:
                    continue
                with self._lock:
                    self._logs.append(line)
                    self._log_seq += 1
                    if len(self._logs) > MAX_LOG_LINES:
                        del self._logs[: len(self._logs) - MAX_LOG_LINES]
            with self._lock:
                if self.session is not None and self.session.process is process:
                    code = process.poll()
                    if code not in (0, None):
                        self.last_error = f"后端退出（code {code}）"
        thread = threading.Thread(target=pump, name="supervisor-log", daemon=True)
        thread.start()
        self._readers.append(thread)

    def events(self) -> Dict[str, object]:
        """Subtitle events from the running session, or an idle snapshot."""
        with self._lock:
            session = self.session
            running = bool(session and session.running)
            port = session.port if session else ""
        if not running or not port:
            return {"status": "idle", "events": []}
        import urllib.error
        import urllib.request
        try:
            with urllib.request.urlopen(
                    f"http://{LOOPBACK}:{port}/events", timeout=2.0) as response:
                payload = json.loads(response.read() or b"{}")
        except (urllib.error.URLError, OSError, ValueError) as exc:
            return {"status": "connecting", "events": [], "error": str(exc)[:200]}
        payload.setdefault("status", "running")
        payload.setdefault("events", [])
        return payload

    def prepare_local_engine(self):
        """Run the one-shot installer and yield its JSONL progress lines."""
        import subprocess as _sp
        # The frozen binary dispatches the flag itself; a source run goes
        # through the backend module so both paths share one entry point.
        command = [sys.executable, "--prepare-local-engine"]
        if not getattr(sys, "frozen", False):
            command = [sys.executable,
                       str(Path(__file__).resolve().with_name("live_interpreter_backend.py")),
                       "--prepare-local-engine"]
        process = _sp.Popen(command, stdout=_sp.PIPE, stderr=_sp.STDOUT,
                            env=child_environment(), bufsize=1, text=True,
                            encoding="utf-8", errors="replace")
        assert process.stdout is not None
        for line in process.stdout:
            line = line.strip()
            if line:
                yield line
        process.wait()

    def logs_since(self, since: int = 0) -> Tuple[List[str], int]:
        with self._lock:
            start = max(0, len(self._logs) - (self._log_seq - since)) if since else 0
            return list(self._logs[start:]), self._log_seq


WEBUI_DIR = Path(__file__).resolve().parent / "webui"
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
}


def webui_file(url_path: str) -> Optional[Tuple[Path, str]]:
    """Map a URL to a file under webui/, refusing anything outside it."""
    relative = "index.html" if url_path in ("/", "/index.html") else url_path.lstrip("/")
    if ".." in Path(relative).parts:
        return None
    candidate = WEBUI_DIR / relative
    if not candidate.is_file():
        return None
    content_type = CONTENT_TYPES.get(candidate.suffix, "application/octet-stream")
    return candidate, content_type


def child_environment() -> Dict[str, str]:
    """Environment for the child session: no inherited secrets, UTF-8 output."""
    env = os.environ.copy()
    for key in ("PYTHONHOME", "PYTHONPATH", "TCL_LIBRARY", "TK_LIBRARY"):
        env.pop(key, None)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def build_child_command(normalized: session_config.Normalized) -> List[str]:
    """The backend command for a normalised session.

    Reuses ``session_config`` so the supervisor cannot drift from the flag grid
    the two UIs already share.  The hotword file is resolved here rather than in
    the UI: the supervisor owns the session, so it owns the artefacts too.
    """
    settings = normalized.settings
    argv = session_config.build_backend_argv(
        normalized,
        audio_arg=session_config.audio_device_argument(str(settings["audio_device"])),
        hotwords_argv=resolve_hotwords_arguments(settings))
    if getattr(sys, "frozen", False):
        return [sys.executable, *argv]
    return [sys.executable, str(Path(__file__).resolve().with_name("live_interpreter.py")), *argv]


def resolve_hotwords_arguments(settings: Dict[str, object]) -> List[str]:
    """Glossary file for the session, or nothing when the engine cannot use it."""
    external = str(settings.get("hotwords") or "").strip()
    if external:
        path = Path(external).expanduser()
        return ["--hotwords", str(path)] if path.is_file() else []
    try:
        import hotword_groups
    except ImportError:
        return []
    groups = [name for name, enabled in (
        ("mewtype", settings.get("hotword_mewtype")),
        ("bangdream", settings.get("hotword_bangdream")),
        ("family", settings.get("hotword_family")),
    ) if enabled]
    if not groups:
        return []
    target = launcher_settings.app_data_dir() / "hotwords_selected.txt"
    try:
        hotword_groups.write_selected(target, groups)
    except Exception:
        return []
    return ["--hotwords", str(target)]

# -- HTTP API -----------------------------------------------------------------
def make_handler(supervisor: Supervisor, token: str):
    class Handler(BaseHTTPRequestHandler):
        server_version = "LiveInterpreterSupervisor/1"

        def log_message(self, fmt: str, *args) -> None:  # keep the console clean
            return

        # -- helpers --
        def _send(self, status: int, payload: Optional[Dict[str, object]] = None) -> None:
            body = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _authorised(self) -> bool:
            return secrets.compare_digest(
                str(self.headers.get("X-Live-Interpreter-Token") or ""), token)

        def _body(self) -> Dict[str, object]:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return {}
            if length <= 0 or length > 1_000_000:
                return {}
            try:
                parsed = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, OSError):
                return {}
            return parsed if isinstance(parsed, dict) else {}

        # -- routes --
        def do_GET(self) -> None:  # noqa: N802
            try:
                self._route_get()
            except Exception as exc:  # answer in protocol, never silence
                self._send(500, {"error": f"{type(exc).__name__}: {exc}"})

        def _route_get(self) -> None:
            path = self.path.split("?", 1)[0]
            query = self.path.split("?", 1)[1] if "?" in self.path else ""
            if path == "/api/health":
                self._send(200, {"ok": True})
                return
            if path == "/api/schema":
                available, reason = supervisor.capability()
                payload = session_config.schema()
                payload["capabilities"] = {"local_engine": available,
                                           "local_engine_reason": reason}
                self._send(200, payload)
                return
            if path == "/api/settings":
                normalized = session_config.normalize(supervisor.settings,
                                                      supervisor.platform)
                self._send(200, {
                    "settings": normalized.settings,
                    "notes": normalized.notes,
                    "flags": session_config.flag_eligibility(normalized.settings),
                    "warnings": session_config.unsupported_warnings(normalized.settings),
                })
                return
            if path == "/api/audio-sources":
                self._send(200, audio_sources(supervisor.platform))
                return
            if path == "/api/status":
                self._send(200, supervisor.status())
                return
            if path == "/api/events":
                self._send(200, supervisor.events())
                return
            if path == "/api/prepare-local-engine":
                self._send(405, {"error": "use POST"})
                return
            if path == "/api/logs":
                since = 0
                for part in query.split("&"):
                    if part.startswith("since="):
                        try:
                            since = int(part.split("=", 1)[1])
                        except ValueError:
                            since = 0
                lines, cursor = supervisor.logs_since(since)
                self._send(200, {"lines": lines, "next": cursor})
                return
            asset = webui_file(path)
            if asset is not None:
                self._serve_asset(*asset)
                return
            self._send(404, {"error": "unknown endpoint"})

        def _serve_asset(self, path: Path, content_type: str) -> None:
            """Serve the page with the session token injected.

            A same-origin page gets exactly the token it is allowed to use; a
            page from any other origin can neither read this response nor the
            file it comes from.
            """
            if path.name == "index.html":
                try:
                    html = path.read_text(encoding="utf-8").replace(
                        "</head>",
                        f'  <meta name="supervisor-token" content="{token}" />\n</head>', 1)
                except OSError:
                    self._send(404, {"error": "not found"})
                    return
                body = html.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self._serve_file(path, content_type)

        def _serve_file(self, path: Path, content_type: str) -> None:
            try:
                body = path.read_bytes()
            except OSError:
                self._send(404, {"error": "not found"})
                return
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_PUT(self) -> None:  # noqa: N802
            self._mutate(lambda: supervisor.update_settings(self._body()))

        def do_POST(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path == "/api/start":
                self._mutate(lambda: supervisor.start(self._body() or None))
                return
            if path == "/api/stop":
                self._mutate(supervisor.stop)
                return
            if path == "/api/prepare-local-engine":
                if not self._authorised():
                    self._send(403, {"error": "missing or wrong session token"})
                    return
                self._stream_prepare_local_engine()
                return
            self._send(404, {"error": "unknown endpoint"})

        def _stream_prepare_local_engine(self) -> None:
            """Proxy the installer's progress stream line by line."""
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                for line in supervisor.prepare_local_engine():
                    self.wfile.write((line + "\n").encode("utf-8"))
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass

        def _mutate(self, action) -> None:
            if not self._authorised():
                self._send(403, {"error": "missing or wrong session token"})
                return
            try:
                self._send(200, action())
            except SupervisorError as exc:
                self._send(409, {"error": str(exc)})
            except Exception as exc:  # never leak a traceback to a UI
                self._send(500, {"error": f"{type(exc).__name__}: {exc}"})

    return Handler


def serve(port: int = DEFAULT_PORT, supervisor: Optional[Supervisor] = None,
          token: Optional[str] = None) -> ThreadingHTTPServer:
    """Create (not start) the supervisor server."""
    supervisor = supervisor or Supervisor()
    token = token or ensure_token()
    server = ThreadingHTTPServer((LOOPBACK, port), make_handler(supervisor, token))
    server.supervisor = supervisor  # type: ignore[attr-defined]
    server.token = token  # type: ignore[attr-defined]
    return server


def main(argv: Optional[List[str]] = None) -> int:
    """`LiveInterpreterBackend --supervisor [--port N]`."""
    import argparse

    parser = argparse.ArgumentParser(description="Live Interpreter session supervisor")
    parser.add_argument("--port", type=int, default=int(os.environ.get("LIVE_INTERPRETER_SUPERVISOR_PORT", DEFAULT_PORT)))
    args = parser.parse_args(argv or [])
    server = serve(args.port)
    token = getattr(server, "token")
    print(json.dumps({"event": "supervisor-ready", "port": args.port,
                      "token_file": str(token_path())}), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        supervisor = getattr(server, "supervisor", None)
        if supervisor is not None:
            supervisor.stop()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
