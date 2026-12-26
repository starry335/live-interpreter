"""On-demand runtime for the local recogniser.

Why this exists
---------------
The local engine needs PyTorch (~125 MB) plus numpy/sentencepiece/safetensors/
soundfile, and the inference code that ships with the weights.  Bundling that
into the installer would add hundreds of MB to every download for users who
never pick the local engine, and PyInstaller already excludes torch on both
platforms (``excludes=['torch']`` in both specs).

So the runtime is installed on demand, next to the model, after the user agrees
to it -- the same shape as the model download.  Nothing here needs pip: a wheel
is a zip, so the packages are unpacked into a private directory that the worker
adds to ``sys.path``.  That works identically from source and from the frozen
bundle, and needs no compiler on the user's machine.

Layout::

    <app data>/local-runtime/<platform>-py<major><minor>/
        torch/ numpy/ sentencepiece/ safetensors/ soundfile/ *.dist-info/
        haas.py packing.py fetch_data.py speaker.py
        MANIFEST.json
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

#: The whole import closure, not just the top-level packages.
#:
#: A wheel is not self-contained: torch imports filelock/typing-extensions/
#: sympy/networkx/jinja2/fsspec (and setuptools) at load time, soundfile needs
#: cffi.  Unpacking only torch+numpy produces a runtime that fails at import —
#: the post-install check catches it, but the set must be right up front.
WHEEL_PACKAGES: Tuple[str, ...] = (
    "torch", "numpy", "sentencepiece", "safetensors", "soundfile",
    # torch runtime deps
    "filelock", "typing_extensions", "setuptools", "sympy", "mpmath",
    "networkx", "jinja2", "markupsafe", "fsspec",
    # soundfile runtime deps
    "cffi", "pycparser",
)

#: Inference code from the weight repository; ``packing`` imports ``fetch_data``.
#: Pinned to an immutable commit hash with SHA-256 verification so an upstream
#: change cannot run unverified Python inside the app.
HF_REPO = "StudioYebisu-ship-it/Haas-ja-v1.5-Ternary-4bit"
HF_REVISION = "fcf26b08e09086a101995644c6d29cfc28cf9563"
HF_FILE_SHA256: Dict[str, str] = {
    "haas.py": "dbb4a06104f0c1789639f15254cb89ee5fb2dd3f3021500aef6e5d13754ad3c2",
    "packing.py": "858b44c081057354615eeabc9e32fe0e5f3bd1425d0da3924c1bca89ab233f44",
    "fetch_data.py": "6ccde49beac1e68d8d700d3b60716979ff26a88ee1f5fc11f8fea7d8e65c260e",
    "speaker.py": "834f1297fb855234c6aedbc445b7d263e443bb77848adb702ec58cfb56e6f02a",
}
HF_FILES: Tuple[str, ...] = tuple(HF_FILE_SHA256)
HF_URL = "https://huggingface.co/{repo}/resolve/{rev}/{path}"
PYPI_URL = "https://pypi.org/pypi/{package}/json"

#: A version override, e.g. LIVE_INTERPRETER_LOCAL_RUNTIME_PINS="torch=2.16.0".
PIN_ENV = "LIVE_INTERPRETER_LOCAL_RUNTIME_PINS"

Progress = Callable[[str, int, int], None]  # (label, done, total)

RUNTIME_IMPORTS = ("numpy", "safetensors", "sentencepiece", "torch", "soundfile", "haas")

#: Transient SSL/proxy failures are common on a cross-border link; retry before
#: giving up so a single hiccup does not fail a 300 MB install.
DOWNLOAD_ATTEMPTS = 3
RETRY_DELAY = 2.0

#: Set once urllib fails and curl succeeds: the interpreter's TLS stack cannot
#: get through on this machine, so stop paying a full timeout per request.
_PREFER_CURL = False


def _opener():
    """Proxy-aware opener, shared with the model downloader.

    A Finder-launched app inherits no shell environment, so HTTPS_PROXY is often
    absent even with Clash running; ``local_asr_download`` already knows how to
    read the macOS system proxy.
    """
    import local_asr_download
    return local_asr_download._opener()


def _curl_proxy_args() -> List[str]:
    try:
        import local_asr_download
        proxy = local_asr_download.macos_system_proxy()
    except Exception:
        proxy = ""
    return ["--proxy", proxy] if proxy else []


def _curl_get(url: str, timeout: float) -> Optional[bytes]:
    curl = _curl_binary()
    if not curl:
        return None
    done = subprocess.run([curl, "-L", "--fail", "--silent", "--show-error",
                           *_curl_proxy_args(),
                           "--connect-timeout", "20", "--max-time", str(int(timeout)),
                           url], capture_output=True)
    if done.returncode == 0 and done.stdout:
        return done.stdout
    return None


def _read_with_retry(url: str, timeout: float = 45.0) -> bytes:
    global _PREFER_CURL
    last: Optional[BaseException] = None
    for attempt in range(DOWNLOAD_ATTEMPTS):
        if _PREFER_CURL:
            body = _curl_get(url, timeout)
            if body is not None:
                return body
        try:
            with _opener().open(url, timeout=timeout) as response:
                return response.read()
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            last = exc
            body = _curl_get(url, timeout)
            if body is not None:
                _PREFER_CURL = True
                return body
        if attempt + 1 < DOWNLOAD_ATTEMPTS:
            time.sleep(RETRY_DELAY * (attempt + 1))
    raise RuntimeError_(f"下载失败（重试 {DOWNLOAD_ATTEMPTS} 次）：{last}")


class RuntimeError_(RuntimeError):
    """Installation failed; the message is user-facing."""


def runtime_root() -> Path:
    """Root that holds every platform's runtime.

    Imported lazily from ``launcher_settings`` so this module stays importable
    without Tk and without a display.
    """
    import launcher_settings
    return launcher_settings.app_data_dir() / "local-runtime"


def runtime_dir() -> Path:
    """The runtime directory for this interpreter/platform combination."""
    tag = f"{sys.platform}-{platform.machine().lower()}-py{sys.version_info.major}{sys.version_info.minor}"
    return runtime_root() / tag


def _pins() -> Dict[str, str]:
    raw = os.environ.get(PIN_ENV, "").strip()
    pins: Dict[str, str] = {}
    for piece in raw.split(","):
        if "=" in piece:
            name, _, version = piece.partition("=")
            if name.strip() and version.strip():
                pins[name.strip()] = version.strip()
    return pins


def _tag_rank(filename: str) -> Optional[int]:
    """Higher is better; None means the wheel cannot be used by this interpreter.

    Handles the three shapes PyPI actually publishes:
    ``cp312-cp312`` (exact, rejecting free-threaded ``cp313t``),
    ``cp310-abi3`` (stable ABI, forward compatible) and
    ``py3-none`` (pure Python, e.g. soundfile).
    """
    if not filename.endswith(".whl"):
        return None
    parts = filename[:-4].split("-")
    if len(parts) < 5:
        return None
    py_tags = parts[-3].split(".")
    abi_tag = parts[-2]
    plat_tag = parts[-1]
    version = f"cp{sys.version_info.major}{sys.version_info.minor}"
    if version in py_tags and abi_tag in (version, "none"):
        return 3
    if abi_tag == "abi3":
        for tag in py_tags:
            if tag.startswith("cp") and tag[2:].isdigit():
                digits = tag[2:]
                major = int(digits[0])
                minor = int(digits[1:]) if len(digits) > 1 else 0
                current = (sys.version_info.major, sys.version_info.minor)
                return 2 if (major, minor) <= current else None
        return None
    if abi_tag == "none" and plat_tag != "any" and ("py3" in py_tags or "py2" in py_tags):
        # Platform-specific pure wheel (soundfile bundles libsndfile here).
        return 2
    if abi_tag == "none" and plat_tag == "any":
        # Generic fallback: ranks last so platform wheels win when both exist.
        return 1
    return None


def _platform_ok(filename: str) -> bool:
    # Pure-Python wheels work everywhere and carry no platform tag.
    if "-none-any.whl" in filename:
        return True
    machine = platform.machine().lower()
    if sys.platform == "darwin":
        if "macosx" not in filename:
            return False
        if machine in ("arm64", "aarch64"):
            return "arm64" in filename
        return "x86_64" in filename or "universal2" in filename
    if os.name == "nt":
        if sys.maxsize > 2**32:
            return "win_amd64" in filename
        return "win32" in filename and "win_amd64" not in filename
    if sys.platform.startswith("linux"):
        return "manylinux" in filename or "linux" in filename
    return False


def select_wheel(release_files: Sequence[dict], package: str) -> dict:
    """Pick the best usable wheel from one PyPI release's file list."""
    candidates = []
    for item in release_files:
        name = item.get("filename") or ""
        if not name.endswith(".whl"):
            continue
        rank = _tag_rank(name)
        if rank is None or not _platform_ok(name):
            continue
        if item.get("yanked"):
            continue
        candidates.append((rank, item))
    if not candidates:
        raise RuntimeError_(f"{package}: 没有适用于本机 Python "
                            f"{sys.version_info.major}.{sys.version_info.minor} 的预编译包")
    candidates.sort(key=lambda pair: pair[0], reverse=True)
    return candidates[0][1]


def resolve_downloads(progress: Optional[Progress] = None) -> List[dict]:
    """Resolve every package to a concrete wheel URL."""
    pins = _pins()
    resolved: List[dict] = []
    total_packages = len(WHEEL_PACKAGES)
    for index, package in enumerate(WHEEL_PACKAGES, 1):
        if progress is not None:
            # Resolution is a few network calls per package; without this the
            # UI sits on "preparing" for half a minute with no sign of life.
            progress(f"查询依赖 {index}/{total_packages}", 0, 0)
        try:
            # Metadata is small: a short timeout keeps a broken TLS stack from
            # costing 30 s per package before the curl fallback takes over.
            document = json.loads(_read_with_retry(PYPI_URL.format(package=package), 12))
        except (RuntimeError_, ValueError) as exc:
            raise RuntimeError_(f"无法查询 {package}（PyPI）：{exc}") from exc
        wanted = pins.get(package)
        if wanted:
            release = (document.get("releases") or {}).get(wanted)
            if not release:
                raise RuntimeError_(f"{package}=={wanted} 不存在")
            files = release
            version = wanted
        else:
            files = document.get("urls") or []
            version = document["info"]["version"]
        chosen = select_wheel(files, package)
        resolved.append({
            "package": package,
            "version": version,
            "filename": chosen["filename"],
            "url": chosen["url"],
            "size": chosen.get("size", 0),
        })
    return resolved


def _curl_binary() -> str:
    """The system curl, or "" when absent (Windows 10+ and macOS both ship one)."""
    for name in ("curl", "curl.exe"):
        found = shutil.which(name)
        if found:
            return found
    return ""


def _download_with_curl(url: str, target: Path, progress: Optional[Progress],
                        label: str, total_hint: int) -> bool:
    """Fallback when the interpreter's TLS stack cannot get through the proxy.

    Observed on macOS: Python 3.12 (uv, OpenSSL 3) returns
    ``SSL: UNEXPECTED_EOF_WHILE_READING`` from files.pythonhosted.org through a
    local proxy while the system curl succeeds on the same URL.  curl carries
    its own TLS stack, so it sidesteps the incompatibility instead of failing a
    300 MB install on a networking detail.
    """
    curl = _curl_binary()
    if not curl:
        return False
    tmp = target.with_suffix(target.suffix + ".curl")
    proc = subprocess.Popen(
        [curl, "-L", "--fail", "--silent", "--show-error",
         *_curl_proxy_args(),
         "--connect-timeout", "30",
         "--max-time", "1800", "-o", str(tmp), url],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    stop = threading.Event()

    def poll() -> None:
        while not stop.wait(0.5):
            try:
                size = tmp.stat().st_size
            except OSError:
                continue
            if progress is not None:
                progress(label, size, total_hint or size)
    watcher = threading.Thread(target=poll, daemon=True)
    watcher.start()
    code = proc.wait()
    stop.set()
    watcher.join(timeout=1)
    if code != 0 or not tmp.exists():
        detail = (proc.stderr.read() if proc.stderr else b"").decode("utf-8", "replace")[-200:]
        try:
            tmp.unlink()
        except OSError:
            pass
        raise RuntimeError_(f"下载 {label} 失败（curl 退出码 {code}）：{detail}")
    os.replace(tmp, target)
    if progress is not None:
        progress(label, target.stat().st_size, total_hint or target.stat().st_size)
    return True


def _download(url: str, target: Path, progress: Optional[Progress], label: str,
              total_hint: int = 0) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": "LiveInterpreter/local-runtime"})
    last: Optional[BaseException] = None
    for attempt in range(DOWNLOAD_ATTEMPTS):
        done = 0
        try:
            with _opener().open(request, timeout=60) as response:
                total = int(response.headers.get("Content-Length") or 0)
                with target.open("wb") as sink:
                    while True:
                        block = response.read(1 << 18)
                        if not block:
                            break
                        sink.write(block)
                        done += len(block)
                        if progress is not None:
                            progress(label, done, total)
            return
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            last = exc
            if attempt + 1 < DOWNLOAD_ATTEMPTS:
                time.sleep(RETRY_DELAY * (attempt + 1))
    if _download_with_curl(url, target, progress, label, total_hint):
        return
    raise RuntimeError_(f"下载 {label} 失败（重试 {DOWNLOAD_ATTEMPTS} 次）：{last}")


def _extract_wheel(path: Path, destination: Path) -> None:
    try:
        with zipfile.ZipFile(path) as archive:
            archive.extractall(destination)
    except (zipfile.BadZipFile, OSError) as exc:
        raise RuntimeError_(f"解包 {path.name} 失败：{exc}") from exc


def _remove_tree(path: Path) -> None:
    if not path.exists():
        return
    for item in sorted(path.rglob("*"), reverse=True):
        try:
            item.unlink() if item.is_file() or item.is_symlink() else item.rmdir()
        except OSError:
            pass
    try:
        path.rmdir()
    except OSError:
        pass


def ensure_path(directory: Optional[Path] = None) -> Optional[Path]:
    """Put the installed runtime first on ``sys.path``; return it, or None.

    This is the isolation boundary: the wheels live in the app's own data
    directory and are never installed into the interpreter's site-packages, so a
    torch that already exists on the machine is neither used nor modified.  The
    private directory goes to the front of ``sys.path`` so it also wins over a
    user-site copy, and the launcher additionally sets PYTHONNOUSERSITE=1.
    """
    if directory is None:
        directory = runtime_dir()
        if not (directory / "MANIFEST.json").is_file():
            return None
    text = str(directory)
    if text in sys.path:
        sys.path.remove(text)
    sys.path.insert(0, text)
    return directory


def installed() -> bool:
    return (runtime_dir() / "MANIFEST.json").is_file()


def import_errors(directory: Optional[Path] = None) -> Dict[str, str]:
    """Per-module import failures with the underlying message.

    ``missing_modules`` answers "is it broken"; this answers "why", which is
    what a user report and a bug like the frozen-bundle torch load need.
    """
    ensure_path(directory=directory)
    errors: Dict[str, str] = {}
    for module in RUNTIME_IMPORTS:
        try:
            __import__(module)
        except Exception as exc:  # broken native extension, missing dep, ...
            errors[module] = f"{type(exc).__name__}: {exc}"[:300]
    return errors


def missing_modules(directory: Optional[Path] = None) -> List[str]:
    """Which of the runtime's imports are unavailable *with the runtime applied*.

    The runtime directory is added to ``sys.path`` first, so this answers "could
    the worker start right now", not "is torch installed globally".
    """
    return list(import_errors(directory=directory))


def install(progress: Optional[Progress] = None,
            downloads: Optional[List[dict]] = None,
            offset: int = 0, total_bytes: int = 0) -> Dict[str, object]:
    """Download wheels and inference code into the runtime directory.

    Writes into a staging directory, swaps it into place, verifies imports, and
    only writes ``MANIFEST.json`` after the imports succeed so a failed install
    never looks installed and retries cleanly.
    """
    directory = runtime_dir()
    staging = directory.with_name(directory.name + ".staging")
    _remove_tree(staging)
    staging.mkdir(parents=True, exist_ok=True)

    if downloads is None:
        downloads = resolve_downloads()
    if not total_bytes:
        total_bytes = offset + sum(item["size"] for item in downloads)
    cache = runtime_root() / ".wheels"
    cache.mkdir(parents=True, exist_ok=True)
    done = offset
    for item in downloads:
        size = int(item["size"])
        cached = cache / item["filename"]
        if not (cached.is_file() and cached.stat().st_size == size):
            part = cache / (item["filename"] + ".part")

            def relay(label: str, part_done: int, _whole: int, _size: int = size) -> None:
                if progress is not None:
                    progress(label, done + min(part_done, _size), total_bytes)

            _download(item["url"], part, relay, item["package"], size)
            os.replace(part, cached)
        else:
            if progress is not None:
                progress(item["package"], done + size, total_bytes)
        _extract_wheel(cached, staging)
        done += size
        if progress is not None:
            progress(item["package"], done, total_bytes)

    code_dir = staging
    for name in HF_FILES:
        dest = code_dir / name

        def relay_code(label: str, part_done: int, whole: int) -> None:
            if progress is not None:
                progress(label, min(done + part_done, total_bytes), total_bytes)

        _download(HF_URL.format(repo=HF_REPO, rev=HF_REVISION, path=name), dest, relay_code, name)
        expected_sha = HF_FILE_SHA256[name]
        actual_sha = hashlib.sha256(dest.read_bytes()).hexdigest()
        if actual_sha != expected_sha:
            try:
                dest.unlink()
            except OSError:
                pass
            raise RuntimeError_(
                f"推理脚本 {name} 校验失败（SHA-256 不一致），已丢弃。"
            )

    total_bytes = total_bytes or sum(item["size"] for item in downloads)
    manifest = {
        "schema": 1,
        "python": f"{sys.version_info.major}.{sys.version_info.minor}",
        "platform": sys.platform,
        "machine": platform.machine(),
        "revision": HF_REVISION,
        "packages": {item["package"]: item["version"] for item in downloads},
        "code": list(HF_FILES),
        "code_sha256": dict(HF_FILE_SHA256),
        "total_bytes": sum(item["size"] for item in downloads),
    }

    # Swap into place without MANIFEST.json, prove imports work, and only then
    # write MANIFEST.json so a broken runtime is never treated as installed.
    if directory.exists():
        retired = directory.with_name(directory.name + ".old")
        _remove_tree(retired)
        directory.rename(retired)
        staging.rename(directory)
        _remove_tree(retired)
    else:
        staging.rename(directory)

    manifest_path = directory / "MANIFEST.json"
    detail = import_errors(directory=directory)
    if detail:
        try:
            manifest_path.unlink()
        except OSError:
            pass
        missing = list(detail)
        summary = "；".join(f"{name}: {detail.get(name, '')}" for name in missing)
        raise RuntimeError_("本地识别运行时安装后仍缺少：" + "、".join(missing)
                            + "（" + summary + "）")
    manifest_path.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return manifest

def setup(progress: Optional[Progress] = None,
          model_target: Optional[Path] = None) -> Dict[str, object]:
    """Install the runtime *and* the model weights as one download.

    The user is asked once, for one size, and watches one progress bar: the two
    pieces are useless apart (a runtime without weights or weights without a
    runtime both leave the engine unselectable), so treating them as one install
    matches how the feature is actually used.
    """
    import local_asr_download

    downloads = resolve_downloads(
        (lambda label, done, whole: progress(label, 0, 0)) if progress else None)
    runtime_bytes = sum(item["size"] for item in downloads)
    target = Path(model_target) if model_target else _default_model_target()
    model_bytes = 0 if local_asr_download.looks_complete(target) else local_asr_download.MODEL_BYTES
    total = runtime_bytes + model_bytes
    if progress is not None:
        progress("准备中", 0, total)

    manifest = install(progress, downloads=downloads, offset=0, total_bytes=total)         if not installed() else _existing_manifest(downloads)

    done = runtime_bytes
    if model_bytes:
        def relay(part: int, _total: int) -> None:
            if progress is not None:
                progress("模型权重", done + min(part, model_bytes), total)

        local_asr_download.download(target=target, progress=relay)
        if progress is not None:
            progress("模型权重", total, total)

    return {"runtime": manifest, "model": str(target), "total_bytes": total}


def _default_model_target() -> Path:
    import launcher_settings
    return launcher_settings.app_data_dir() / "models" / "haas-ja-ternary.safetensors"


def _existing_manifest(downloads: List[dict]) -> Dict[str, object]:
    """Keep the installed runtime; report what a fresh install would have used."""
    path = runtime_dir() / "MANIFEST.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"packages": {item["package"]: item["version"] for item in downloads}}
