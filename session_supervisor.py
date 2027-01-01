"""Long-lived supervisor: the one place that owns a live session.

Why this exists
---------------
Today the UI *is* the process manager: the Tk launcher and the SwiftUI app each
spawn ``live_interpreter.py`` with a hand-built command line, tail its stdout for
logs, and poll its ``/events`` port.  That is why both had to know the flag grid,
and why a unified cross-platform UI (Tauri v2) needs a single backend API.

The supervisor moves that responsibility behind a local HTTP API:

    UI  ──HTTP──▶  session_supervisor  ──child──▶  live_interpreter / workers

A UI then only renders state and posts commands.  It never spawns a process, so
it cannot disagree with another UI about how one is spawned.

Safety
------
* Binds the loopback interface only.
* Strict CORS allowlist limited to local Tauri/dev WebView origins.
* Mutating requests need the session token, which is written to a 0600 file next
  to the settings.  Read-only GETs are allowed so the local WebView can poll.
* The API key is write-only through ``POST /api/api-key`` (encrypted via Windows
  DPAPI or macOS Keychain) and is never returned in plaintext or logged.
* The child inherits a scrubbed environment: no API key unless starting a real
  session that needs one, and never in a log line.
"""
from __future__ import annotations

import datetime
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import app_icons
import hotword_tagger
import hotword_taxonomy
import hotwords
import launcher_settings
import overlay_style
import session_config
import subtitle_appearance
import transcript_export

APP_VERSION = "0.9.2"
LOOPBACK = "127.0.0.1"
DEFAULT_PORT = 8791
TOKEN_FILENAME = "supervisor.token"
HOTWORD_RELOAD_FILENAME = "hotword_reload.json"
MAX_LOG_LINES = 2000
STOP_TIMEOUT = 8.0

MODEL_PRICING_URL = "https://help.aliyun.com/zh/model-studio/model-pricing"

# Single source of truth for MT pricing comparison (CNY / 1M tokens, Beijing,
# checked 2026-12-26; 887 s reference sample: 9,390 input / 2,008 output).
MT_PRICES: Tuple[Dict[str, object], ...] = (
    {"id": "qwen-mt-lite", "model": "qwen-mt-lite", "label": "qwen-mt-lite",
     "input_price": 0.60, "output_price": 1.60, "input_tokens": 9390, "output_tokens": 2008},
    {"id": "qwen-mt-flash", "model": "qwen-mt-flash", "label": "qwen-mt-flash",
     "input_price": 0.70, "output_price": 1.95, "input_tokens": 9390, "output_tokens": 2008},
    {"id": "qwen-mt-plus", "model": "qwen-mt-plus", "label": "qwen-mt-plus",
     "input_price": 1.80, "output_price": 5.40, "input_tokens": 9390, "output_tokens": 2008},
    {"id": "qwen3.8-flash", "model": "qwen3.8-flash", "label": "qwen3.8-flash",
     "input_price": 0.80, "output_price": 2.70, "input_tokens": 9390, "output_tokens": 2008},
    {"id": "qwen3.8-max", "model": "qwen3.8-max", "label": "qwen3.8-max",
     "input_price": 12.00, "output_price": 36.00, "input_tokens": 9390, "output_tokens": 2008},
    {"id": "deepseek-busy", "model": "deepseek-v4.1-flash-1214",
     "label": "deepseek-v4.1-flash-1214（忙时）",
     "input_price": 2.00, "output_price": 8.00, "input_tokens": 9390, "output_tokens": 2008},
    {"id": "deepseek-idle", "model": "deepseek-v4.1-flash-1214",
     "label": "deepseek-v4.1-flash-1214（闲时）",
     "input_price": 1.00, "output_price": 4.00, "input_tokens": 9390, "output_tokens": 2008},
)

ASR_PRICES: Tuple[Dict[str, object], ...] = (
    {"id": "qwen3.1-audio", "engine": "qwen3.1-audio",
     "label": "Qwen3.1 ASR（流式）",
     "cny_per_hour": 0.273,
     "note": "6 / 4.5 元每百万 Token，实测 9,680 入 + 2,023 出 / 887 秒"},
    {"id": "local-asr", "engine": "local-asr",
     "label": "本地识别（Haas-ja v1.5）",
     "cny_per_hour": 0.0,
     "note": "离线免费（延迟会高一些，热词识别效果会差一些）"},
)

MT_MODELS: Tuple[str, ...] = (
    "qwen3.8-max",
    "qwen3.8-flash",
    "qwen-mt-plus",
    "qwen-mt-flash",
    "qwen-mt-lite",
    "deepseek-v4.1-flash-1214",
)

MEMBER_COLOR_PRESETS: Tuple[Dict[str, object], ...] = (
    {"id": "default", "label": "默认（白色）", "short_label": "默认", "hex": "#FFFFFF", "gradient": False, "role": "通用"},
    {"id": "arale", "label": "阿拉蕾", "short_label": "阿拉蕾", "hex": "#FFEE55", "gradient": False, "role": "仲町あられ"},
    {"id": "miyako", "label": "藤都子", "short_label": "藤都子", "hex": "#9977CC", "gradient": False, "role": "藤都子"},
    {"id": "nonoka", "label": "野乃花", "short_label": "野乃花", "hex": "#FFBBCC", "gradient": False, "role": "宮永ののか"},
    {"id": "yuno", "label": "由乃", "short_label": "由乃", "hex": "#EE5577", "gradient": False, "role": "千石ユノ"},
    {"id": "ritsu", "label": "律", "short_label": "律", "hex": "#4477CC", "gradient": False, "role": "峰月律"},
    {"id": "gradient", "label": overlay_style.GRADIENT_LABEL, "short_label": "梦限大",
     "hex": overlay_style.GRADIENT_START, "gradient": True, "role": "团色"},
)

HOTWORD_SECTION_ORDER: Tuple[str, ...] = (
    "hotwords", "aliases", "candidates", "asr", "asr-warm", "forbidden"
)

ALLOWED_CORS_ORIGINS = frozenset({
    "http://tauri.localhost",
    "https://tauri.localhost",
    "tauri://localhost",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:1420",
    "http://127.0.0.1:1420",
})


class SupervisorError(RuntimeError):
    """A request the supervisor refuses; the message is user-facing."""


# -- paths & settings ---------------------------------------------------------
def settings_path() -> Path:
    return launcher_settings.app_data_dir() / "settings.json"


def appearance_path() -> Path:
    return launcher_settings.app_data_dir() / subtitle_appearance.FILENAME


def custom_hotwords_path() -> Path:
    return launcher_settings.app_data_dir() / "hotwords_custom.txt"


def custom_taxonomy_path() -> Path:
    return launcher_settings.app_data_dir() / hotword_taxonomy.CUSTOM_FILENAME


def default_work_dir() -> Path:
    return launcher_settings.app_data_dir() / "runtime"


def locate_extension_dir() -> Optional[Path]:
    candidates: List[Path] = []
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.extend([
            exe_dir.parent / "edge_extension",
            exe_dir / "edge_extension",
            exe_dir.parent / "Resources" / "edge_extension",
        ])
    here = Path(__file__).resolve().parent
    candidates.extend([here / "edge_extension", here.parent / "edge_extension"])
    for cand in candidates:
        if cand.is_dir():
            return cand
    return None


def load_settings(platform: Optional[str] = None) -> Dict[str, object]:
    path = settings_path()
    document = launcher_settings.load(path)
    migrated_settings, _notes, migrated = session_config.migrate_settings(document, platform)
    normalized = session_config.normalize(migrated_settings, platform)
    if migrated and path.exists():
        try:
            save_settings(normalized.settings)
        except OSError:
            pass
    return normalized.settings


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
    document["settings_version"] = session_config.SETTINGS_VERSION
    launcher_settings.save(settings_path(), document)
    return session_config.coerce_settings(document)


def api_key_status(path: Optional[Path] = None) -> Dict[str, object]:
    """Report whether an API key is configured without ever returning plaintext."""
    try:
        document = launcher_settings.load(path or settings_path())
    except Exception:
        document = {}
    blob = str(document.get("api_key_dpapi") or "").strip()
    if blob.startswith("dpapi:") and os.name == "nt":
        return {"configured": True, "storage": "dpapi"}
    if blob.startswith("keychain:") and sys.platform == "darwin":
        return {"configured": True, "storage": "keychain"}
    if os.environ.get("DASHSCOPE_API_KEY", "").strip():
        return {"configured": True, "storage": "env"}
    return {"configured": False, "storage": "none"}


def store_api_key(api_key: str, path: Optional[Path] = None) -> Dict[str, object]:
    """Encrypt and store the API key using OS-native DPAPI/Keychain."""
    target = path or settings_path()
    try:
        document = launcher_settings.load(target)
    except Exception:
        document = {}
    cleaned = str(api_key or "").strip()
    protected = launcher_settings.protect_api_key(cleaned)
    document["api_key_dpapi"] = protected
    document["settings_version"] = session_config.SETTINGS_VERSION
    launcher_settings.save(target, document)
    return api_key_status(target)


def load_plaintext_api_key(path: Optional[Path] = None) -> str:
    """Decrypt the stored API key on demand when starting a live session."""
    try:
        document = launcher_settings.load(path or settings_path())
    except Exception:
        document = {}
    blob = str(document.get("api_key_dpapi") or "").strip()
    is_supported_blob = (
        (blob.startswith("dpapi:") and os.name == "nt")
        or (blob.startswith("keychain:") and sys.platform == "darwin")
    )
    if is_supported_blob:
        try:
            key = launcher_settings.unprotect_api_key(blob).strip()
            if key:
                return key
        except Exception as exc:
            raise SupervisorError(
                f"无法解密本机保存的 API Key（{exc}），请在「音频与引擎」重新填写一次。"
            ) from exc
    return os.environ.get("DASHSCOPE_API_KEY", "").strip()


# -- appearance ---------------------------------------------------------------
def _preset_by_id(preset_id: str) -> Optional[Dict[str, object]]:
    return next((p for p in MEMBER_COLOR_PRESETS if p["id"] == preset_id), None)


def _preset_by_label(label: str) -> Dict[str, object]:
    text = str(label or "").strip()
    exact = next((p for p in MEMBER_COLOR_PRESETS if p["label"] == text), None)
    if exact is not None:
        return exact
    if text:
        canonical = text if text == overlay_style.GRADIENT_LABEL else overlay_style.color_label(text)
        matched = next((p for p in MEMBER_COLOR_PRESETS if p["label"] == canonical), None)
        if matched is not None:
            return matched
    return MEMBER_COLOR_PRESETS[0]


def _has_custom_colors(data: Dict[str, object]) -> bool:
    colors = subtitle_appearance.colors_of(data)
    return any(colors[key] != subtitle_appearance.DEFAULTS[key] for key in subtitle_appearance.COLOR_FIELDS)


def _appearance_from_settings(settings: Dict[str, object],
                              base: Optional[Dict[str, object]] = None) -> Dict[str, object]:
    raw_base = dict(base) if isinstance(base, dict) else {}
    data = subtitle_appearance.normalize(raw_base or subtitle_appearance.DEFAULTS)
    profiles = dict(data.get("preset_colors") or {})

    color_label = str(settings.get("overlay_color") or "").strip()
    if color_label:
        preset = _preset_by_label(color_label)
    else:
        preset = _preset_by_id(str(data.get("active_preset") or "")) or MEMBER_COLOR_PRESETS[0]
    preset_id = str(preset["id"])

    # Upgrade path: migrate legacy top-level custom colours into the active preset bank once.
    if not profiles and raw_base and _has_custom_colors(raw_base):
        profiles[preset_id] = subtitle_appearance.colors_of(raw_base)

    prev_preset = str(data.get("active_preset") or "")
    if prev_preset and prev_preset != preset_id and _has_custom_colors(data):
        profiles.setdefault(prev_preset, subtitle_appearance.colors_of(data))

    if preset_id in profiles:
        data.update(subtitle_appearance.colors_of(profiles[preset_id]))
    elif prev_preset and prev_preset != preset_id:
        data.update(subtitle_appearance.colors_of(None))

    data["active_preset"] = preset_id
    data["preset_colors"] = profiles
    if bool(preset["gradient"]):
        data["overlay_color"] = "#FFFFFF"
        data["overlay_style"] = "gradient"
    else:
        data["overlay_color"] = str(preset["hex"])
        data["overlay_style"] = "solid"

    font_label = str(settings.get("overlay_font") or "")
    if font_label:
        data["overlay_font"] = overlay_style.resolve_font_for_platform(font_label)
    geom = str(settings.get("overlay_geometry") or "").strip()
    if geom:
        data["overlay_geometry"] = geom
    if settings.get("overlay_font_size"):
        data["overlay_font_size"] = settings["overlay_font_size"]
    if settings.get("overlay_hold_seconds"):
        data["overlay_hold_seconds"] = settings["overlay_hold_seconds"]
    if "overlay_show_source" in settings:
        data["overlay_show_source"] = bool(settings["overlay_show_source"])
    return subtitle_appearance.normalize(data)


def load_appearance(settings: Dict[str, object], path: Optional[Path] = None) -> Dict[str, object]:
    if path is not None and path.exists():
        loaded = subtitle_appearance.load(path)
        return _appearance_from_settings(settings, loaded)
    return _appearance_from_settings(settings, {**subtitle_appearance.DEFAULTS, "caption_opacity": 0})


def save_appearance(data: Dict[str, object], path: Optional[Path] = None) -> Dict[str, object]:
    normalized = subtitle_appearance.normalize(data)
    if path is not None:
        subtitle_appearance.save(path, normalized)
    return normalized


# -- hotwords 5-section parser/writer ----------------------------------------
def parse_hotword_sections(text: str) -> Dict[str, str]:
    buckets: Dict[str, List[str]] = {sec: [] for sec in HOTWORD_SECTION_ORDER}
    current = "hotwords"
    for raw_line in text.splitlines():
        trimmed = raw_line.strip()
        if trimmed.startswith("[") and trimmed.endswith("]"):
            sec = trimmed[1:-1].strip().lower()
            if sec == "terms":
                sec = "hotwords"
            if sec in buckets:
                current = sec
            continue
        if not trimmed or trimmed.startswith("#"):
            continue
        if trimmed.startswith("!"):
            buckets["forbidden"].append(trimmed[1:].strip())
        elif trimmed.startswith("~"):
            buckets["aliases"].append(trimmed[1:].strip())
        else:
            buckets[current].append(trimmed)
    return {sec: "\n".join(lines) for sec, lines in buckets.items()}


def _split_hotword_line(line: str, section: str) -> Tuple[str, str]:
    text = str(line or "").strip()
    if section in {"asr", "asr-warm"}:
        return text, ""
    if "=>" in text:
        left, right = text.split("=>", 1)
        return left.strip().lstrip("~!"), right.strip()
    return text.lstrip("~!"), ""


def build_hotword_entries(sections: Dict[str, str]) -> List[Dict[str, object]]:
    """Expand 6 text sections into visual rows enriched with Decision taxonomy tags."""
    entries: List[Dict[str, object]] = []
    for sec in HOTWORD_SECTION_ORDER:
        raw = str(sections.get(sec) or "")
        for idx, line in enumerate(raw.splitlines()):
            trimmed = line.strip()
            if not trimmed or trimmed.startswith("#"):
                continue
            source, target = _split_hotword_line(trimmed, sec)
            if not source:
                continue
            if sec in {"asr", "asr-warm"}:
                prof = hotword_taxonomy.profile_for_source(source) or hotword_taxonomy.TermProfile(
                    hotword_taxonomy.TIER_CORE, hotword_taxonomy.KIND_UNKNOWN,
                    hotword_taxonomy.DEFAULT_GROUP, "", source, custom=False,
                )
            else:
                prof = hotword_taxonomy.profile_for(target or source)
            entries.append({
                "id": f"{sec}:{idx}:{source}",
                "section": sec,
                "source": source,
                "target": target,
                "kind": prof.kind,
                "kind_label": prof.kind_label,
                "tier": prof.tier,
                "tier_label": prof.tier_label,
                "group": prof.group,
                "entity": prof.entity_id,
                "note": prof.note,
                "custom_taxonomy": bool(prof.custom),
            })
    return entries


def upsert_section_entries(sections: Dict[str, str],
                           items: List[Dict[str, object]]) -> Tuple[Dict[str, str], int, int]:
    """In-place update matching source lines or append new items into sections."""
    lines_by_sec: Dict[str, List[str]] = {
        sec: [ln.strip() for ln in str(sections.get(sec) or "").splitlines() if ln.strip()]
        for sec in HOTWORD_SECTION_ORDER
    }
    added = 0
    updated = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        sec = str(item.get("section") or "hotwords").strip().lower()
        if sec not in lines_by_sec:
            sec = "hotwords"
        source = str(item.get("source") or "").strip()
        target = str(item.get("target") or "").strip()
        if not source:
            continue
        formatted = source if sec in {"asr", "asr-warm"} else f"{source} => {target or source}"
        src_key = source.casefold()
        found_in_target = False
        for existing_sec, rows in lines_by_sec.items():
            new_rows: List[str] = []
            for row in rows:
                r_src, _ = _split_hotword_line(row, existing_sec)
                if r_src.casefold() == src_key:
                    if existing_sec == sec and not found_in_target:
                        new_rows.append(formatted)
                        found_in_target = True
                        updated += 1
                    # Drop stale duplicate if moved across sections.
                    continue
                new_rows.append(row)
            lines_by_sec[existing_sec] = new_rows
        if not found_in_target:
            lines_by_sec[sec].append(formatted)
            added += 1
    return ({sec: "\n".join(rows) for sec, rows in lines_by_sec.items()}, added, updated)


def format_hotword_sections(sections: Dict[str, object]) -> str:
    output = ["# Live Interpreter custom hotwords"]
    for sec in HOTWORD_SECTION_ORDER:
        raw = str(sections.get(sec) or "")
        lines = [
            line.strip()
            for line in raw.splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        if lines:
            output.append(f"[{sec}]")
            output.extend(lines)
    return "\n".join(output) + "\n"


def resolve_editor_hotwords_source(settings: Dict[str, object],
                                   custom_path: Optional[Path] = None) -> Optional[Path]:
    external = str(settings.get("hotwords") or "").strip()
    if external:
        path = Path(external).expanduser()
        if path.is_file():
            return path
    custom = custom_path or custom_hotwords_path()
    if custom.is_file():
        return custom
    builtin = hotwords.builtin_path()
    if builtin and builtin.is_file():
        return builtin
    return None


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
def _child_creation_flags() -> int:
    if os.name != "nt":
        return 0
    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    if getattr(sys, "frozen", False):
        flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return flags


def _attach_windows_job(pid: int) -> Optional[int]:
    """Bind a child process to a Job Object that kills its whole tree on close."""
    if os.name != "nt" or not pid:
        return None
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        class _IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_uint64),
                ("WriteOperationCount", ctypes.c_uint64),
                ("OtherOperationCount", ctypes.c_uint64),
                ("ReadTransferCount", ctypes.c_uint64),
                ("WriteTransferCount", ctypes.c_uint64),
                ("OtherTransferCount", ctypes.c_uint64),
            ]

        class _BASIC_LIMIT_INFO(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class _EXTENDED_LIMIT_INFO(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", _BASIC_LIMIT_INFO),
                ("IoInfo", _IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
        JobObjectExtendedLimitInformation = 9
        PROCESS_SET_QUOTA = 0x0100
        PROCESS_TERMINATE = 0x0001

        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.SetInformationJobObject.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
        ]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return None
        info = _EXTENDED_LIMIT_INFO()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel32.SetInformationJobObject(
            job, JobObjectExtendedLimitInformation, ctypes.byref(info), ctypes.sizeof(info)
        ):
            kernel32.CloseHandle(job)
            return None
        proc_handle = kernel32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, pid)
        if not proc_handle:
            kernel32.CloseHandle(job)
            return None
        assigned = kernel32.AssignProcessToJobObject(job, proc_handle)
        kernel32.CloseHandle(proc_handle)
        if not assigned:
            kernel32.CloseHandle(job)
            return None
        return int(job)
    except Exception:
        return None


def _close_windows_job(job_handle: Optional[int], terminate: bool = False) -> None:
    if os.name != "nt" or not job_handle:
        return
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        if terminate:
            kernel32.TerminateJobObject(wintypes.HANDLE(job_handle), 1)
        kernel32.CloseHandle(wintypes.HANDLE(job_handle))
    except Exception:
        pass


_LOOPBACK_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


@dataclass
class Session:
    """One child ``live_interpreter`` run."""

    process: subprocess.Popen
    argv: List[str]
    started_at: float = field(default_factory=time.monotonic)
    port: str = ""
    engine: str = ""
    backup_engine: str = ""
    mt_model: str = ""
    audio_device: str = ""
    error: str = ""
    _job_handle: Optional[int] = field(default=None, repr=False)
    _pgid: Optional[int] = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if os.name == "posix" and self._pgid is None:
            pid = getattr(self.process, "pid", 0)
            if pid:
                try:
                    self._pgid = os.getpgid(pid)
                except (ProcessLookupError, PermissionError, OSError):
                    self._pgid = None

    @property
    def running(self) -> bool:
        return self.process.poll() is None

    def cleanup(self) -> None:
        """Release OS handles once the child process has already exited."""
        job_handle = getattr(self, "_job_handle", None)
        self._job_handle = None
        if job_handle:
            _close_windows_job(job_handle, terminate=False)
        for stream in (getattr(self.process, "stdin", None), getattr(self.process, "stdout", None)):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass

    def _request_graceful_shutdown(self) -> None:
        if not self.port:
            return
        try:
            port_num = int(self.port)
        except ValueError:
            return
        if not 1 <= port_num <= 65535:
            return
        req = urllib.request.Request(
            f"http://{LOOPBACK}:{port_num}/shutdown",
            method="POST",
            data=b"",
            headers={"X-Live-Interpreter": "session-supervisor"},
        )
        try:
            with _LOOPBACK_OPENER.open(req, timeout=1.0):
                pass
            self.process.wait(timeout=4.0)
        except Exception:
            pass

    def stop(self, timeout: float = STOP_TIMEOUT) -> None:
        job_handle = getattr(self, "_job_handle", None)
        self._job_handle = None
        if self.process.poll() is None:
            self._request_graceful_shutdown()
        if self.process.poll() is None:
            try:
                if self.process.stdin:
                    self.process.stdin.close()
            except OSError:
                pass
            if os.name == "nt":
                # On Windows, kill the process tree while the root PID is still
                # alive; once the parent exits, ``taskkill /T`` loses the tree.
                self._reap_group()
                if job_handle:
                    _close_windows_job(job_handle, terminate=True)
                    job_handle = None
                if self.process.poll() is None:
                    self.process.terminate()
                try:
                    self.process.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    try:
                        self.process.wait(timeout=2.0)
                    except subprocess.TimeoutExpired:
                        pass
                self.cleanup()
                return
            self.process.terminate()
            try:
                self.process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                self.process.kill()
                try:
                    self.process.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    pass
        if job_handle:
            _close_windows_job(job_handle, terminate=True)
        self._reap_group()
        self.cleanup()

    def _reap_group(self) -> None:
        """Take the capture helpers down with the session."""
        pid = getattr(self.process, "pid", 0)
        if os.name == "nt":
            if pid:
                subprocess.run(
                    ["taskkill", "/T", "/F", "/PID", str(pid)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    check=False,
                )
            return
        if os.name != "posix" or not pid:
            return
        pgid = self._pgid
        if pgid is None:
            try:
                pgid = os.getpgid(pid)
            except (ProcessLookupError, PermissionError, OSError):
                pgid = pid
        try:
            if not pgid or pgid == os.getpgrp():
                return
        except OSError:
            return
        try:
            os.killpg(pgid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            return
        time.sleep(0.2)
        try:
            os.killpg(pgid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass


def _list_ffmpeg_audio_devices(platform: str) -> List[str]:
    """Enumerate platform audio devices (DirectShow / AVFoundation) via FFmpeg."""
    try:
        import live_interpreter
        ffmpeg = live_interpreter.FFMPEG
    except Exception:
        return []
    if not ffmpeg.exists():
        return []
    if platform == "darwin":
        try:
            return [name for _, name in live_interpreter._list_avfoundation_audio_devices()]
        except Exception:
            return []
    if platform == "win32":
        try:
            proc = subprocess.run(
                [str(ffmpeg), "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=4,
            )
            text = proc.stdout.decode("utf-8", errors="replace")
        except Exception:
            return []
        devices: List[str] = []
        in_audio = False
        for line in text.splitlines():
            if "(audio)" in line:
                match = re.search(r'"([^"]+)"\s+\(audio\)', line)
                if match and match.group(1) not in devices:
                    devices.append(match.group(1))
                continue
            if "DirectShow audio devices" in line:
                in_audio = True
                continue
            if "DirectShow video devices" in line:
                in_audio = False
                continue
            if in_audio and "Alternative name" not in line:
                match = re.search(r'"([^"]+)"', line)
                if match and match.group(1) not in devices:
                    devices.append(match.group(1))
        return devices
    return []


def _list_audio_apps(resolved_platform: str, *, include_icons: bool = True) -> Tuple[List[Dict[str, object]], Optional[str]]:
    if resolved_platform not in ("darwin", "win32"):
        return [], None
    try:
        import live_interpreter  # local import: the path is platform specific
        helper = live_interpreter._process_audio_helper()
    except Exception as exc:  # noqa: BLE001 - report, never crash the endpoint
        return [], f"{type(exc).__name__}: {exc}"[:200]
    if not helper.exists():
        return [], f"找不到 {helper.name}，无法枚举应用音频。"
    try:
        completed = subprocess.run(
            [str(helper), "--list"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return [], f"{type(exc).__name__}: {exc}"[:200]
    if completed.returncode != 0:
        return [], (completed.stderr or "").strip()[:200] or "应用列表命令失败"
    self_pid = str(os.getpid())
    apps: List[Dict[str, object]] = []
    for line in (completed.stdout or "").splitlines():
        parts = line.split("\t")
        if len(parts) < 4:
            continue
        pid, created, name, title = parts[0].strip(), parts[1].strip(), parts[2], "\t".join(parts[3:])
        if pid == self_pid:
            continue
        try:
            int(pid)
        except ValueError:
            continue
        apps.append({
            "label": f"应用音频 · {name} (PID {pid})",
            "value": f"应用音频 [{pid}:{created}] {name}",
            "pid": pid,
            "created": created,
            "name": name,
            "title": title[:120],
            "playing": ("🔊" in title) or ("正在播放" in title),
        })
    apps.sort(key=lambda item: (not bool(item["playing"]), str(item["name"]).lower()))
    if include_icons:
        try:
            app_icons.populate_app_icons(apps, helper_path=helper)
        except Exception:
            pass
    return apps, None


def audio_sources(platform: Optional[str]) -> Dict[str, object]:
    """Audio inputs a frontend may offer, in one platform-neutral shape."""
    resolved_platform = platform or sys.platform
    out: Dict[str, object] = {
        "loopback": {"label": session_config.loopback_label(resolved_platform),
                     "value": session_config.LOOPBACK_DEVICE},
        "devices": _list_ffmpeg_audio_devices(resolved_platform),
        "apps": [],
    }
    apps, err = _list_audio_apps(resolved_platform, include_icons=True)
    out["apps"] = apps
    if err:
        out["error"] = err
    return out


def resolve_audio_argument(device: str, platform: Optional[str] = None) -> Tuple[str, Optional[str]]:
    """Resolve UI device string into the backend ``--audio-device`` argument.

    Handles platform loopback/browser labels, raw single-app specs
    (``应用音频 [pid:created] name``), and display labels
    (``应用音频 · name (PID pid)``) by matching against live processes.
    """
    text = str(device or "").strip()
    if text.startswith("应用音频 ["):
        return text, None
    if text.startswith("应用音频") and "PID " in text:
        match = re.search(r"PID\s+(\d+)", text)
        pid = match.group(1) if match else ""
        apps, _ = _list_audio_apps(platform or sys.platform, include_icons=False)
        for app in apps:
            if app.get("label") == text or (pid and str(app.get("pid")) == pid):
                return str(app["value"]), None
        return (
            session_config.LOOPBACK_DEVICE,
            f"上次单独采集的应用（PID {pid or '?'}）已不在运行，已自动回退到系统音频。",
        )
    return session_config.audio_device_argument(text, platform), None


def _classify_log_level(line: str) -> str:
    # Structured telemetry & normal transcript output should never trigger error highlighting.
    if (
        " usage: {" in line
        or '"event": "usage_summary"' in line
        or '"event": "translation_usage"' in line
        or " final " in line
        or " partial " in line
        or " chunk " in line
        or " hotword hit " in line
        or " translating [" in line
    ):
        return "info"
    upper = line.upper()
    if (
        re.search(r"\b(?:ERROR|TRACEBACK|FATAL)\b", upper)
        or re.search(r"(?:HTTP|CODE|STATUS)\s*[:=]?\s*401\b", upper)
        or "失败" in line
    ):
        return "error"
    if re.search(r"\bWARN(?:ING)?\b", upper) or "重试" in line or "重连" in line or "回退" in line:
        return "warning"
    return "info"


class Supervisor:
    """Owns settings, appearance, hotwords, preview, live session and logs."""

    def __init__(self, command_builder: Optional[Callable[[session_config.Normalized], List[str]]] = None,
                 platform: Optional[str] = None,
                 settings_loader: Optional[Callable[[], Dict[str, object]]] = None,
                 settings_saver: Optional[Callable[[Dict[str, object]], Dict[str, object]]] = None,
                 capability: Optional[Callable[[], Tuple[bool, str]]] = None,
                 api_key_loader: Optional[Callable[[], str]] = None,
                 api_key_saver: Optional[Callable[[str], Dict[str, object]]] = None,
                 api_key_status_fn: Optional[Callable[[], Dict[str, object]]] = None,
                 require_api_key: Optional[bool] = None,
                 appearance_file: Optional[Path] = None,
                 custom_hotwords_file: Optional[Path] = None) -> None:
        self.platform = platform
        self._build_command = command_builder or build_child_command
        self._custom_command_builder = command_builder is not None
        self._capability = capability or session_config.local_engine_available
        self._load = settings_loader or (lambda: load_settings(self.platform))
        self._save = settings_saver or save_settings
        self._load_api_key = api_key_loader or load_plaintext_api_key
        self._save_api_key = api_key_saver or store_api_key
        self._api_key_status = api_key_status_fn or api_key_status
        # Only enforce API key when launching the real backend (not mock test children).
        self._require_api_key = (not self._custom_command_builder) if require_api_key is None else bool(require_api_key)
        self._appearance_file: Optional[Path] = (
            appearance_file if appearance_file is not None
            else (appearance_path() if settings_saver is None else None)
        )
        self._custom_hotwords_file = custom_hotwords_file or custom_hotwords_path()
        self._custom_taxonomy_file = (
            self._custom_hotwords_file.with_name(hotword_taxonomy.CUSTOM_FILENAME)
            if custom_hotwords_file is not None
            else custom_taxonomy_path()
        )
        hotword_taxonomy.set_custom_path(self._custom_taxonomy_file)
        self._hotword_reload_rev = 0
        self.settings: Dict[str, object] = self._load()
        self.appearance: Dict[str, object] = load_appearance(self.settings, self._appearance_file)
        self.session: Optional[Session] = None
        self.preview_session: Optional[Session] = None
        self._logs: List[str] = []
        self._log_entries: List[Dict[str, object]] = []
        self._log_seq = 0
        self._lock = threading.RLock()
        self._readers: List[threading.Thread] = []
        self.last_error = ""

    # -- internal logging ----------------------------------------------------
    def append_log(self, message: str, level: Optional[str] = None) -> None:
        text = str(message or "").rstrip()
        if not text:
            return
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        lvl = level or _classify_log_level(text)
        with self._lock:
            self._log_seq += 1
            self._logs.append(text)
            self._log_entries.append({
                "seq": self._log_seq,
                "timestamp": ts,
                "message": text,
                "level": lvl,
            })
            if len(self._logs) > MAX_LOG_LINES:
                excess = len(self._logs) - MAX_LOG_LINES
                del self._logs[:excess]
                del self._log_entries[:excess]

    def clear_logs(self) -> Dict[str, object]:
        with self._lock:
            self._logs.clear()
            self._log_entries.clear()
            return {"ok": True, "next": self._log_seq}

    def transcript_dates(self) -> Dict[str, object]:
        return transcript_export.available_dates(self.active_work_dir())

    def export_transcript_logs(
        self,
        *,
        fmt: str = "md",
        scope: str = "all",
        days: int = 0,
        dates: Optional[List[str]] = None,
    ) -> Dict[str, object]:
        result = transcript_export.export_transcripts(
            self.active_work_dir(),
            fmt=fmt,
            scope=scope,
            days=days,
            dates=dates,
        )
        self.append_log(
            f"已导出转写日志：{result['filename']}（{result['sessions']} 场会话 / "
            f"{result['utterances']} 条转写 / {result['decisions']} 条 Decision 判定，已自动脱敏路径与 Workspace ID）",
            level="info",
        )
        return result

    def open_exported_transcript(
        self,
        path_str: str,
        action: str = "editor",
    ) -> Dict[str, object]:
        raw = str(path_str or "").strip()
        if not raw:
            raise ValueError("缺少导出文件路径")
        target = Path(raw)
        if not transcript_export.is_allowed_export_file(target, self.active_work_dir()):
            raise ValueError("仅允许打开位于桌面或运行目录内已导出的 .md / .txt 转写日志文件")
        return transcript_export.open_exported_file(target, action=action)

    # -- metadata & state ----------------------------------------------------
    def active_work_dir(self) -> Path:
        raw = str(self.settings.get("work_dir") or "").strip()
        target = Path(raw).expanduser() if raw else default_work_dir()
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        return target

    def meta(self) -> Dict[str, object]:
        resolved_platform = self.platform or sys.platform
        available, reason = self.capability()
        font_options = [
            {"label": label, "family": family}
            for label, family in (
                overlay_style.MACOS_FONT_OPTIONS
                if resolved_platform == "darwin"
                else overlay_style.OVERLAY_FONT_OPTIONS
            )
        ]
        ext_dir = locate_extension_dir()
        import local_asr_download
        model_path = launcher_settings.app_data_dir() / "models" / local_asr_download.MODEL_FILENAME
        return {
            "app_version": APP_VERSION,
            "platform": resolved_platform,
            "app_data_dir": str(launcher_settings.app_data_dir()),
            "work_dir": str(self.active_work_dir()),
            "extension_dir": str(ext_dir) if ext_dir else "",
            "local_model_path": str(model_path),
            "local_engine_ready": available,
            "local_engine_reason": reason,
            "font_options": font_options,
            "color_presets": list(MEMBER_COLOR_PRESETS),
            "mt_models": list(MT_MODELS),
            "mt_prices": list(MT_PRICES),
            "asr_prices": list(ASR_PRICES),
            "pricing_url": MODEL_PRICING_URL,
            "overlay_modes": [
                {"label": label, "value": value}
                for label, value in session_config.OVERLAY_MODE_LABELS
            ],
        }

    def status(self) -> Dict[str, object]:
        with self._lock:
            session = self.session
            running = bool(session and session.running)
            if session is not None and not running:
                session.cleanup()
                self.session = None
                session = None
            preview = self.preview_session
            preview_running = bool(preview and preview.running)
            if preview is not None and not preview_running:
                preview.cleanup()
                self.preview_session = None
            return {
                "service": "live-interpreter-supervisor",
                "api_version": 1,
                "app_version": APP_VERSION,
                "state": "running" if running else "idle",
                "pid": session.process.pid if running and session else None,
                "port": session.port if running and session else "",
                "uptime_s": round(time.monotonic() - session.started_at, 1) if running and session else 0,
                "last_error": self.last_error,
                "engine": (session.engine if running and session and session.engine
                           else self.settings.get("asr_engine", "")),
                "backup_engine": (session.backup_engine if running and session
                                  else self.settings.get("asr_backup_engine", "")),
                "mt_model": (session.mt_model if running and session and session.mt_model
                             else self.settings.get("mt_model", "")),
                "audio_device": (session.audio_device if running and session and session.audio_device
                                 else self.settings.get("audio_device", "")),
                "preview_running": preview_running,
                "api_key_configured": bool(self._api_key_status().get("configured")),
            }

    def capability(self) -> Tuple[bool, str]:
        try:
            return self._capability()
        except Exception as exc:  # a probe failure must not break the API
            return False, f"无法检测本地识别运行环境：{type(exc).__name__}: {exc}"

    def notes_for(self, settings: Dict[str, object]) -> List[str]:
        return session_config.normalize(settings, self.platform).notes

    # -- API key -------------------------------------------------------------
    def get_api_key_status(self) -> Dict[str, object]:
        return self._api_key_status()

    def set_api_key(self, api_key: str) -> Dict[str, object]:
        cleaned = str(api_key or "").strip()
        try:
            status = self._save_api_key(cleaned)
        except OSError as exc:
            raise SupervisorError(str(exc)) from exc
        if cleaned:
            storage_name = "Windows DPAPI" if os.name == "nt" else "macOS 钥匙串"
            self.append_log(f"已加密保存阿里云百炼 API Key（{storage_name}）。", level="info")
        else:
            self.append_log("已清除已保存的阿里云百炼 API Key。", level="info")
        return status

    # -- settings & appearance -----------------------------------------------
    def update_settings(self, patch: Dict[str, object]) -> Dict[str, object]:
        merged = dict(self.settings)
        merged.update(patch)
        normalized = session_config.normalize(merged, self.platform)
        if not normalized.ok:
            raise SupervisorError("；".join(normalized.errors))
        with self._lock:
            self.settings = self._save(normalized.settings)
            if any(k in patch for k in (
                "overlay_color", "overlay_font", "overlay_font_size",
                "overlay_hold_seconds", "overlay_show_source", "overlay_geometry",
            )):
                self.appearance = save_appearance(
                    _appearance_from_settings(self.settings, self.appearance),
                    self._appearance_file,
                )
        return {"settings": self.settings, "notes": normalized.notes,
                "flags": session_config.flag_eligibility(self.settings),
                "appearance": self.appearance}

    def get_appearance(self) -> Dict[str, object]:
        with self._lock:
            self.appearance = load_appearance(self.settings, self._appearance_file)
            return dict(self.appearance)

    def update_appearance(self, patch: Dict[str, object]) -> Dict[str, object]:
        with self._lock:
            merged = dict(self.appearance)
            merged.update(patch)
            settings_patch: Dict[str, object] = {}

            if "active_preset" in patch:
                preset_id = str(patch.get("active_preset") or "").strip()
                preset = _preset_by_id(preset_id)
                if preset is None:
                    raise SupervisorError("未知的字幕配色预设")
                merged["active_preset"] = preset_id
                if bool(preset["gradient"]):
                    merged["overlay_color"] = "#FFFFFF"
                    merged["overlay_style"] = "gradient"
                else:
                    merged["overlay_color"] = str(preset["hex"])
                    merged["overlay_style"] = "solid"
                settings_patch["overlay_color"] = str(preset["label"])
                profiles = dict(merged.get("preset_colors") or {})
                if not any(k in patch for k in subtitle_appearance.COLOR_FIELDS):
                    merged.update(subtitle_appearance.colors_of(profiles.get(preset_id)))
            elif any(k in patch for k in subtitle_appearance.COLOR_FIELDS):
                preset_id = str(merged.get("active_preset") or "")
                if not preset_id:
                    preset_id = str(_preset_by_label(str(self.settings.get("overlay_color") or ""))["id"])
                    merged["active_preset"] = preset_id

            active_id = str(merged.get("active_preset") or "")
            if active_id in subtitle_appearance.PRESET_IDS:
                profiles = dict(merged.get("preset_colors") or {})
                profiles[active_id] = subtitle_appearance.colors_of(merged)
                merged["preset_colors"] = profiles

            self.appearance = save_appearance(merged, self._appearance_file)
            if "overlay_font_size" in patch:
                settings_patch["overlay_font_size"] = str(self.appearance["overlay_font_size"])
            if "overlay_hold_seconds" in patch:
                settings_patch["overlay_hold_seconds"] = str(self.appearance["overlay_hold_seconds"])
            if "overlay_show_source" in patch:
                settings_patch["overlay_show_source"] = bool(self.appearance["overlay_show_source"])
            if "overlay_geometry" in patch and str(self.appearance.get("overlay_geometry") or "").strip():
                settings_patch["overlay_geometry"] = str(self.appearance["overlay_geometry"])
            if settings_patch:
                merged_settings = dict(self.settings)
                merged_settings.update(settings_patch)
                normalized = session_config.normalize(merged_settings, self.platform)
                if normalized.ok:
                    self.settings = self._save(normalized.settings)
            return {"appearance": dict(self.appearance), "settings": dict(self.settings)}

    def reset_appearance(self) -> Dict[str, object]:
        resolved_platform = self.platform or sys.platform
        default_font = (
            overlay_style.MACOS_FONT_OPTIONS[0][0]
            if resolved_platform == "darwin"
            else overlay_style.OVERLAY_FONT_OPTIONS[0][0]
        )
        default_geom = str(session_config.SETTINGS["overlay_geometry"].default)
        default_app = dict(subtitle_appearance.DEFAULTS)
        default_app.update({
            "active_preset": "default",
            "preset_colors": {},
            "caption_opacity": 0,
            "history_ink": "",
            "history_transparency": 0,
            "overlay_font_size": 32,
            "overlay_hold_seconds": 8,
            "overlay_show_source": True,
            "overlay_color": "#FFFFFF",
            "overlay_style": "solid",
            "overlay_font": overlay_style.resolve_font_for_platform(default_font),
            "overlay_geometry": default_geom,
        })
        with self._lock:
            self.appearance = save_appearance(default_app, self._appearance_file)
            merged_settings = dict(self.settings)
            merged_settings.update({
                "overlay_color": overlay_style.DEFAULT_LABEL,
                "overlay_font": default_font,
                "overlay_font_size": "32",
                "overlay_hold_seconds": "8",
                "overlay_geometry": default_geom,
                "overlay_show_source": True,
            })
            normalized = session_config.normalize(merged_settings, self.platform)
            if normalized.ok:
                self.settings = self._save(normalized.settings)
        self.append_log("已恢复默认字幕外观。", level="info")
        return {"appearance": dict(self.appearance), "settings": dict(self.settings)}

    # -- hotwords editor -----------------------------------------------------
    def _taxonomy_meta(self) -> Dict[str, object]:
        return {
            "taxonomy_kinds": [
                {"id": k, "label": hotword_taxonomy.KIND_LABELS[k]}
                for k in hotword_taxonomy.KINDS
            ],
            "taxonomy_tiers": [
                {"id": t, "label": hotword_taxonomy.TIER_LABELS[t]}
                for t in hotword_taxonomy.TIERS
            ],
            "custom_taxonomy_path": str(self._custom_taxonomy_file),
        }

    def _publish_hotword_reload(self, hotword_file: str) -> bool:
        """Signal a running backend session to reload hotwords & taxonomy live."""
        with self._lock:
            running = bool(self.session and self.session.running)
            if not running:
                return False
            self._hotword_reload_rev += 1
            rev = self._hotword_reload_rev
            work_dir = self.active_work_dir()
        payload = {
            "revision": rev,
            "hotwords": str(hotword_file or ""),
            "taxonomy": str(self._custom_taxonomy_file),
            "timestamp": time.time(),
        }
        target = work_dir / HOTWORD_RELOAD_FILENAME
        tmp = target.with_name(f".{target.name}.{os.getpid()}.{time.time_ns()}.tmp")
        try:
            work_dir.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, target)
            self.append_log("已通知同传实时应用热词与词性更新。", level="info")
            return True
        except OSError as exc:
            self.append_log(f"热词已保存，但通知同传实时应用失败：{exc}", level="warning")
            return False
        finally:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass

    def get_hotwords(self) -> Dict[str, object]:
        hotword_taxonomy.set_custom_path(self._custom_taxonomy_file)
        source = resolve_editor_hotwords_source(self.settings, self._custom_hotwords_file)
        if source is None:
            empty_sections = {sec: "" for sec in HOTWORD_SECTION_ORDER}
            return {
                "source": "",
                "custom_path": str(self._custom_hotwords_file),
                "is_custom": False,
                "sections": empty_sections,
                "entries": [],
                **self._taxonomy_meta(),
            }
        try:
            text = source.read_text(encoding="utf-8-sig")
        except OSError as exc:
            raise SupervisorError(f"无法读取词表文件：{exc}") from exc
        sections = parse_hotword_sections(text)
        return {
            "source": str(source),
            "custom_path": str(self._custom_hotwords_file),
            "is_custom": source.resolve() == self._custom_hotwords_file.resolve(),
            "sections": sections,
            "entries": build_hotword_entries(sections),
            **self._taxonomy_meta(),
        }

    def save_hotwords(self, sections: Dict[str, object],
                      taxonomy_updates: Optional[List[Dict[str, object]]] = None) -> Dict[str, object]:
        content = format_hotword_sections(sections)
        try:
            self._custom_hotwords_file.parent.mkdir(parents=True, exist_ok=True)
            self._custom_hotwords_file.write_text(content, encoding="utf-8")
        except OSError as exc:
            raise SupervisorError(f"保存热词表失败：{exc}") from exc
        if taxonomy_updates:
            try:
                hotword_taxonomy.merge_custom_entries(self._custom_taxonomy_file, taxonomy_updates)
            except OSError as exc:
                raise SupervisorError(f"保存热词词性表失败：{exc}") from exc
        self.update_settings({"hotwords": str(self._custom_hotwords_file)})
        reloaded = self._publish_hotword_reload(str(self._custom_hotwords_file))
        self.append_log(f"个人热词表已保存到：{self._custom_hotwords_file}", level="info")
        payload = self.get_hotwords()
        payload["reloaded"] = reloaded
        return payload

    def analyze_hotwords(self, terms: object, context_hint: str = "") -> Dict[str, object]:
        if isinstance(terms, str):
            raw_terms: object = terms
        elif isinstance(terms, list):
            raw_terms = [str(item or "") for item in terms]
        else:
            raise SupervisorError("请提供待标注的热词列表。")
        api_key = self._load_api_key()
        if not api_key:
            raise SupervisorError("请先在「音频与引擎」中填写阿里云百炼 API Key，再使用联网词性标注。")
        ws = str(self.settings.get("aliyun_workspace_id") or "")
        region = str(self.settings.get("aliyun_region") or "beijing")
        self.append_log("正在调用 Qwen3.8-Max + 联网搜索标注热词词性…", level="info")
        try:
            result = hotword_tagger.analyze_terms(
                raw_terms,
                api_key=api_key,
                workspace_id=ws,
                region=region,
                context_hint=str(context_hint or "").strip() or hotword_tagger.DEFAULT_CONTEXT,
            )
        except Exception as exc:
            raise SupervisorError(str(exc)) from exc
        items = result.get("items") or []
        self.append_log(
            f"已完成 {len(items)} 条热词的联网词性标注（{result.get('elapsed_ms', 0)} ms），等待确认写入。",
            level="info",
        )
        return result

    def commit_hotwords(self, items: List[Dict[str, object]]) -> Dict[str, object]:
        if not isinstance(items, list) or not items:
            raise SupervisorError("没有可添加的热词条目。")
        current = self.get_hotwords()
        sections = dict(current.get("sections") or {})
        expanded_rows: List[Dict[str, object]] = []
        taxonomy_rows: List[Dict[str, object]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            source = str(item.get("source") or "").strip()
            target = str(item.get("target") or "").strip()
            if not source:
                continue
            sec = str(item.get("section") or "hotwords").strip().lower()
            expanded_rows.append({"section": sec, "source": source, "target": target})
            taxonomy_rows.append({
                "source": source,
                "target": target,
                "kind": item.get("kind") or hotword_taxonomy.KIND_UNKNOWN,
                "tier": item.get("tier", hotword_taxonomy.TIER_DISTANT),
                "group": item.get("group") or "",
                "entity": item.get("entity") or target or source,
                "note": item.get("note") or "",
            })
            # Optionally include confirmed extra surfaces (e.g. katakana reading).
            if bool(item.get("include_extra_surfaces", False)):
                for extra in item.get("extra_surfaces") or ():
                    ex = str(extra or "").strip()
                    if ex and ex.casefold() != source.casefold():
                        expanded_rows.append({"section": sec, "source": ex, "target": target})
        if not expanded_rows:
            raise SupervisorError("没有有效的热词条目。")
        merged_sections, added, updated = upsert_section_entries(sections, expanded_rows)
        saved = self.save_hotwords(merged_sections, taxonomy_updates=taxonomy_rows)
        saved["added"] = added
        saved["updated"] = updated
        self.append_log(
            f"已确认入库热词：新增 {added} 条、更新 {updated} 条（已写入词性与 Decision 规则）。",
            level="info",
        )
        return saved

    def clear_external_hotwords(self) -> Dict[str, object]:
        self.update_settings({"hotwords": ""})
        reloaded = False
        with self._lock:
            running = bool(self.session and self.session.running)
        if running:
            resolved_argv = resolve_hotwords_arguments(self.settings)
            builtin_selected = resolved_argv[1] if len(resolved_argv) >= 2 else ""
            reloaded = self._publish_hotword_reload(builtin_selected)
            self.append_log("正在实时切换回内置热词分组。", level="info")
        self.append_log("已清除外部词表路径，恢复使用内置热词分组。", level="info")
        payload = self.get_hotwords()
        payload["reloaded"] = reloaded
        return payload

    # -- preview overlay & audio test ---------------------------------------
    def preview_status(self) -> Dict[str, object]:
        with self._lock:
            running = bool(self.preview_session and self.preview_session.running)
            if not running and self.preview_session is not None:
                self.preview_session.cleanup()
                self.preview_session = None
            return {"running": running}

    def stop_preview(self) -> Dict[str, object]:
        with self._lock:
            preview = self.preview_session
            self.preview_session = None
        if preview is not None:
            preview.stop(timeout=3.0)
            self.append_log("已关闭字幕预览窗。", level="info")
        return {"running": False}

    def start_preview(self) -> Dict[str, object]:
        with self._lock:
            if self.session is not None and self.session.running:
                raise SupervisorError("同传已在运行，请直接捕获实际字幕窗口；如需预览，请先停止同传。")
        self.stop_preview()
        with self._lock:
            if self.session is not None and self.session.running:
                raise SupervisorError("同传已在运行，请直接捕获实际字幕窗口；如需预览，请先停止同传。")
            self.appearance = save_appearance(
                _appearance_from_settings(self.settings, self.appearance),
                self._appearance_file,
            )
            normalized = session_config.normalize(self.settings, self.platform)
            if not normalized.ok:
                raise SupervisorError("；".join(normalized.errors))
            if self._custom_command_builder:
                argv = [arg for arg in self._build_command(normalized) if arg != "--no-overlay"]
            else:
                argv = [
                    arg for arg in build_child_command(
                        normalized, include_hotwords=False, work_dir=self.active_work_dir()
                    )
                    if arg != "--no-overlay"
                ]
            if "--preview-overlay" not in argv:
                argv.append("--preview-overlay")
            env = child_environment(
                work_dir=self.active_work_dir(),
                appearance_file=self._appearance_file,
                include_secrets=False,
            )
            try:
                process = subprocess.Popen(
                    argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, bufsize=0, env=env,
                    creationflags=_child_creation_flags(),
                    start_new_session=(os.name != "nt"),
                )
            except OSError as exc:
                raise SupervisorError(f"无法打开字幕预览窗：{exc}") from exc
            job_handle = _attach_windows_job(process.pid) if os.name == "nt" else None
            self.preview_session = Session(process=process, argv=argv, _job_handle=job_handle)
            self._start_reader(process)
        self.append_log("已打开独立透明字幕预览窗（不采集音频、不调用模型，拖动可调整位置）。", level="info")
        return {"running": True}

    def toggle_preview(self, action: str = "toggle") -> Dict[str, object]:
        mode = str(action or "toggle").strip().lower()
        if mode == "stop":
            return self.stop_preview()
        if mode == "start":
            return self.start_preview()
        if self.preview_status()["running"]:
            return self.stop_preview()
        return self.start_preview()

    def test_audio(self, device_override: Optional[str] = None) -> Dict[str, object]:
        device = str(device_override if device_override is not None else self.settings.get("audio_device") or "").strip()
        if not device:
            raise SupervisorError("请先选择音频设备。")
        resolved_platform = self.platform or sys.platform
        if device in (session_config.edge_tab_label("darwin"), session_config.edge_tab_label("win32")):
            summary = "已移除标签页采集，请选择默认电脑声音或单个应用音频。"
            return {"ok": False, "active": None, "summary": summary, "output": summary}
        merged = dict(self.settings)
        merged["audio_device"] = device
        normalized = session_config.normalize(merged, self.platform)
        if not normalized.ok:
            raise SupervisorError("；".join(normalized.errors))
        if self._custom_command_builder:
            argv = list(self._build_command(normalized))
        else:
            audio_arg, note = resolve_audio_argument(device, resolved_platform)
            if note:
                self.append_log(note, level="warning")
            argv = build_child_command(
                normalized, audio_arg=audio_arg, include_hotwords=False, work_dir=self.active_work_dir()
            )
        if "--test-audio" not in argv:
            argv.append("--test-audio")
        env = child_environment(
            work_dir=self.active_work_dir(),
            appearance_file=self._appearance_file,
            include_secrets=False,
        )
        self.append_log(f"正在采样 3 秒探测音量：{device}", level="info")
        try:
            proc = subprocess.run(
                argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", env=env,
                creationflags=_child_creation_flags(),
                timeout=20,
            )
        except subprocess.TimeoutExpired as exc:
            summary = "音频探测超时（20s），请检查音频设备状态。"
            self.append_log(f"音量测试：{summary}", level="warning")
            return {"ok": False, "active": False, "summary": summary, "output": str(exc)}
        except OSError as exc:
            raise SupervisorError(f"无法执行音量测试：{exc}") from exc
        raw_output = (proc.stdout or "").strip()
        lines = [
            line.strip() for line in raw_output.splitlines()
            if line.strip() and "DeprecationWarning" not in line and "import audioop" not in line
        ]
        ok = proc.returncode == 0
        summary = lines[-1] if lines else ("音频输入活跃，可以用于同传。" if ok else "未检测到可用声音或权限受限。")
        self.append_log(f"音量测试：{summary}", level="info" if ok else "warning")
        return {"ok": ok, "active": ok, "summary": summary, "output": raw_output}

    # -- lifecycle -----------------------------------------------------------
    def start(self, patch: Optional[Dict[str, object]] = None) -> Dict[str, object]:
        if patch:
            self.update_settings(patch)
        self.stop_preview()
        with self._lock:
            if self.session is not None and self.session.running:
                raise SupervisorError("会话已在运行")
            normalized = session_config.normalize(self.settings, self.platform)
            if not normalized.ok:
                raise SupervisorError("；".join(normalized.errors))
            available, reason = self.capability()
            engine = str(normalized.settings["asr_engine"])
            backup = str(normalized.settings.get("asr_backup_engine") or "")
            if not available and engine == "local-asr":
                raise SupervisorError(reason)
            if not available and bool(normalized.settings.get("asr_backup")) and backup == "local-asr":
                raise SupervisorError("备用本地识别未就绪：" + reason)

            api_key = ""
            if self._require_api_key:
                try:
                    api_key = self._load_api_key()
                except SupervisorError:
                    if engine != "local-asr":
                        raise
                    api_key = ""
                if not api_key and engine != "local-asr":
                    raise SupervisorError("请先在「音频与引擎」中填写阿里云百炼 API Key。")

            self.appearance = save_appearance(
                _appearance_from_settings(normalized.settings, self.appearance),
                self._appearance_file,
            )
            if self._custom_command_builder:
                argv = self._build_command(normalized)
            else:
                audio_arg, fallback_note = resolve_audio_argument(
                    str(normalized.settings.get("audio_device") or ""),
                    self.platform or sys.platform,
                )
                if fallback_note:
                    self.append_log(fallback_note, level="warning")
                argv = build_child_command(
                    normalized, audio_arg=audio_arg, include_hotwords=True, work_dir=self.active_work_dir()
                )

            self.settings = normalized.settings
            workspace_id = str(normalized.settings.get("aliyun_workspace_id") or "").strip()
            env = child_environment(
                work_dir=self.active_work_dir(),
                appearance_file=self._appearance_file,
                taxonomy_file=self._custom_taxonomy_file,
                include_secrets=bool(api_key or workspace_id),
                api_key=api_key,
                workspace_id=workspace_id,
            )
            try:
                process = subprocess.Popen(
                    argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, bufsize=0, env=env,
                    creationflags=_child_creation_flags(),
                    start_new_session=(os.name != "nt"),
                )
            except OSError as exc:
                raise SupervisorError(f"无法启动后端：{exc}") from exc
            job_handle = _attach_windows_job(process.pid) if os.name == "nt" else None
            default_subtitle_port = str(session_config.SETTINGS["port"].default)
            session = Session(
                process=process, argv=argv,
                port=str(normalized.settings.get("port") or default_subtitle_port),
                engine=str(normalized.settings.get("asr_engine") or ""),
                backup_engine=(str(normalized.settings.get("asr_backup_engine") or "")
                               if bool(normalized.settings.get("asr_backup")) else ""),
                mt_model=str(normalized.settings.get("mt_model") or ""),
                audio_device=str(normalized.settings.get("audio_device") or ""),
                _job_handle=job_handle,
            )
            self.session = session
            self.last_error = ""
            self._start_reader(process)
        return self.status()

    def stop(self) -> Dict[str, object]:
        self.stop_preview()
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
            try:
                for raw in iter(process.stdout.readline, b""):
                    line = raw.decode("utf-8", errors="replace").rstrip()
                    if not line:
                        continue
                    self.append_log(line)
            finally:
                try:
                    process.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    pass
                with self._lock:
                    if self.session is not None and self.session.process is process:
                        code = process.poll()
                        if code not in (0, None):
                            self.last_error = f"后端退出（code {code}）"
        thread = threading.Thread(target=pump, name="supervisor-log", daemon=True)
        thread.start()
        with self._lock:
            self._readers = [t for t in self._readers if t.is_alive()]
            self._readers.append(thread)

    def events(self) -> Dict[str, object]:
        """Subtitle events from the running session, or an idle snapshot."""
        with self._lock:
            session = self.session
            running = bool(session and session.running)
            port = session.port if session else ""
        if not running or not port:
            return {"status": "idle", "events": []}
        try:
            with _LOOPBACK_OPENER.open(
                    f"http://{LOOPBACK}:{port}/events", timeout=2.0) as response:
                payload = json.loads(response.read() or b"{}")
        except (urllib.error.URLError, OSError, ValueError) as exc:
            return {"status": "connecting", "events": [], "error": str(exc)[:200]}
        payload.setdefault("status", "running")
        payload.setdefault("events", [])
        return payload

    def prepare_local_engine(self):
        """Run the one-shot installer and yield its JSONL progress lines."""
        command = [sys.executable, "--prepare-local-engine"]
        if not getattr(sys, "frozen", False):
            command = [
                sys.executable,
                str(Path(__file__).resolve().with_name("live_interpreter_backend.py")),
                "--prepare-local-engine",
            ]
        process = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env=child_environment(include_secrets=False), bufsize=1, text=True,
            encoding="utf-8", errors="replace",
            creationflags=_child_creation_flags(),
        )
        assert process.stdout is not None
        try:
            for line in process.stdout:
                line = line.strip()
                if line:
                    yield line
            process.wait()
        finally:
            if process.poll() is None:
                try:
                    process.terminate()
                    process.wait(timeout=3.0)
                except Exception:
                    try:
                        process.kill()
                    except Exception:
                        pass
            try:
                process.stdout.close()
            except OSError:
                pass

    def logs_since(self, since: int = 0) -> Tuple[List[str], int]:
        with self._lock:
            start = max(0, len(self._logs) - (self._log_seq - since)) if since else 0
            return list(self._logs[start:]), self._log_seq

    def log_entries_since(self, since: int = 0) -> Tuple[List[str], List[Dict[str, object]], int]:
        with self._lock:
            start = max(0, len(self._logs) - (self._log_seq - since)) if since else 0
            return list(self._logs[start:]), list(self._log_entries[start:]), self._log_seq


CONTENT_TYPES: Dict[str, str] = {}


def child_environment(*, work_dir: Optional[Path] = None,
                      appearance_file: Optional[Path] = None,
                      taxonomy_file: Optional[Path] = None,
                      include_secrets: bool = False,
                      api_key: str = "",
                      workspace_id: str = "") -> Dict[str, str]:
    """Environment for child processes: scrubbed, UTF-8, explicit secrets only."""
    env = os.environ.copy()
    for key in list(env):
        if key.startswith("_PYI") or key in (
            "PYTHONHOME", "PYTHONPATH", "TCL_LIBRARY", "TK_LIBRARY",
            "CONDA_PREFIX", "CONDA_DEFAULT_ENV",
        ):
            env.pop(key, None)
    no_proxy = ",".join(
        part for part in (env.get("NO_PROXY") or env.get("no_proxy") or "", "127.0.0.1", "localhost")
        if part
    )
    env["NO_PROXY"] = no_proxy
    env["no_proxy"] = no_proxy
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["PYTHONNOUSERSITE"] = "1"
    if work_dir is not None:
        env["LIVE_INTERPRETER_WORK_DIR"] = str(work_dir)
    if appearance_file is not None:
        env["LIVEINTERPRETER_SUBTITLE_APPEARANCE"] = str(appearance_file)
    if taxonomy_file is not None:
        env[hotword_taxonomy.ENV_PATH] = str(taxonomy_file)
    if include_secrets:
        if api_key:
            env["DASHSCOPE_API_KEY"] = api_key
        else:
            env.pop("DASHSCOPE_API_KEY", None)
        if workspace_id:
            env["DASHSCOPE_WORKSPACE_ID"] = workspace_id
        else:
            env.pop("DASHSCOPE_WORKSPACE_ID", None)
    else:
        env.pop("DASHSCOPE_API_KEY", None)
        env.pop("DASHSCOPE_WORKSPACE_ID", None)
    return env


def build_child_command(normalized: session_config.Normalized, *,
                        audio_arg: Optional[str] = None,
                        include_hotwords: bool = True,
                        work_dir: Optional[Path] = None) -> List[str]:
    """The backend command for a normalised session."""
    settings = dict(normalized.settings)
    if not str(settings.get("work_dir") or "").strip():
        settings["work_dir"] = str(work_dir or default_work_dir())
    effective = session_config.Normalized(
        settings=settings, notes=normalized.notes, errors=normalized.errors
    )
    resolved_audio = audio_arg if audio_arg is not None else session_config.audio_device_argument(
        str(settings["audio_device"]))
    argv = session_config.build_backend_argv(
        effective,
        audio_arg=resolved_audio,
        hotwords_argv=resolve_hotwords_arguments(settings) if include_hotwords else (),
    )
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
        def _send_cors_headers(self) -> None:
            origin = str(self.headers.get("Origin") or "").strip()
            if origin in ALLOWED_CORS_ORIGINS:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, OPTIONS")
                self.send_header("Access-Control-Allow-Headers",
                                 "Content-Type, X-Live-Interpreter-Token")
                self.send_header("Vary", "Origin")

        def _send(self, status: int, payload: Optional[Dict[str, object]] = None) -> None:
            body = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self._send_cors_headers()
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
            if length <= 0 or length > 2_000_000:
                return {}
            try:
                parsed = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, OSError):
                return {}
            return parsed if isinstance(parsed, dict) else {}

        # -- routes --
        def do_OPTIONS(self) -> None:  # noqa: N802
            self.send_response(204)
            self._send_cors_headers()
            self.send_header("Content-Length", "0")
            self.end_headers()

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
            if path == "/api/meta":
                self._send(200, supervisor.meta())
                return
            if path == "/api/schema":
                available, reason = supervisor.capability()
                payload = session_config.schema(supervisor.platform)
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
            if path == "/api/api-key/status":
                self._send(200, supervisor.get_api_key_status())
                return
            if path == "/api/appearance":
                self._send(200, supervisor.get_appearance())
                return
            if path == "/api/preview-overlay":
                self._send(200, supervisor.preview_status())
                return
            if path == "/api/hotwords":
                self._send(200, supervisor.get_hotwords())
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
            if path == "/api/logs/transcript-dates":
                self._send(200, supervisor.transcript_dates())
                return
            if path == "/api/logs":
                since = 0
                for part in query.split("&"):
                    if part.startswith("since="):
                        try:
                            since = int(part.split("=", 1)[1])
                        except ValueError:
                            since = 0
                lines, entries, cursor = supervisor.log_entries_since(since)
                self._send(200, {"lines": lines, "entries": entries, "next": cursor})
                return
            self._send(404, {"error": "unknown endpoint"})

        def do_PUT(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path == "/api/settings":
                self._mutate(lambda: supervisor.update_settings(self._body()))
                return
            if path == "/api/appearance":
                self._mutate(lambda: supervisor.update_appearance(self._body()))
                return
            if path == "/api/hotwords":
                body = self._body()
                sections = body.get("sections", body)
                if not isinstance(sections, dict):
                    self._send(400, {"error": "invalid hotwords payload"})
                    return
                tax_updates = body.get("taxonomy_updates")
                if tax_updates is not None and not isinstance(tax_updates, list):
                    tax_updates = None
                self._mutate(lambda: supervisor.save_hotwords(sections, taxonomy_updates=tax_updates))
                return
            self._send(404, {"error": "unknown endpoint"})

        def do_POST(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path == "/api/start":
                self._mutate(lambda: supervisor.start(self._body() or None))
                return
            if path == "/api/stop":
                self._mutate(supervisor.stop)
                return
            if path == "/api/api-key":
                body = self._body()
                self._mutate(lambda: supervisor.set_api_key(str(body.get("api_key") or "")))
                return
            if path == "/api/appearance/reset":
                self._mutate(supervisor.reset_appearance)
                return
            if path == "/api/preview-overlay":
                body = self._body()
                action = str(body.get("action") or "toggle")
                self._mutate(lambda: supervisor.toggle_preview(action))
                return
            if path == "/api/test-audio":
                body = self._body()
                device = body.get("audio_device")
                self._mutate(lambda: supervisor.test_audio(str(device) if device is not None else None))
                return
            if path == "/api/hotwords/clear":
                self._mutate(supervisor.clear_external_hotwords)
                return
            if path == "/api/hotwords/analyze":
                body = self._body()
                self._mutate(lambda: supervisor.analyze_hotwords(
                    body.get("terms"),
                    str(body.get("context_hint") or ""),
                ))
                return
            if path == "/api/hotwords/commit":
                body = self._body()
                items = body.get("items")
                if not isinstance(items, list):
                    self._send(400, {"error": "invalid items payload"})
                    return
                self._mutate(lambda: supervisor.commit_hotwords(items))
                return
            if path == "/api/logs/clear":
                self._mutate(supervisor.clear_logs)
                return
            if path == "/api/logs/export-transcript":
                body = self._body()
                raw_dates = body.get("dates")
                dates_list = [str(d) for d in raw_dates] if isinstance(raw_dates, list) else None
                try:
                    days_val = int(body.get("days") or 0)
                except (TypeError, ValueError):
                    days_val = 0
                self._mutate(lambda: supervisor.export_transcript_logs(
                    fmt=str(body.get("format") or "md"),
                    scope=str(body.get("scope") or "all"),
                    days=days_val,
                    dates=dates_list,
                ))
                return
            if path == "/api/logs/open-file":
                body = self._body()
                self._mutate(lambda: supervisor.open_exported_transcript(
                    str(body.get("path") or ""),
                    action=str(body.get("action") or "editor"),
                ))
                return
            if path == "/api/shutdown":
                if not self._authorised():
                    self._send(403, {"error": "missing or wrong session token"})
                    return
                supervisor.stop()
                self._send(200, {"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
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
            self._send_cors_headers()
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


class _SupervisorHTTPServer(ThreadingHTTPServer):
    # On Windows, SO_REUSEADDR allows two processes to bind the same loopback
    # port silently instead of raising WinError 10048.
    allow_reuse_address = os.name != "nt"


def serve(port: int = DEFAULT_PORT, supervisor: Optional[Supervisor] = None,
          token: Optional[str] = None) -> ThreadingHTTPServer:
    """Create (not start) the supervisor server."""
    supervisor = supervisor or Supervisor()
    token = token or ensure_token()
    server = _SupervisorHTTPServer((LOOPBACK, port), make_handler(supervisor, token))
    server.supervisor = supervisor  # type: ignore[attr-defined]
    server.token = token  # type: ignore[attr-defined]
    return server


def main(argv: Optional[List[str]] = None) -> int:
    """`LiveInterpreterBackend --supervisor [--port N]`."""
    import argparse

    parser = argparse.ArgumentParser(description="Live Interpreter session supervisor")
    parser.add_argument("--port", type=int,
                        default=int(os.environ.get("LIVE_INTERPRETER_SUPERVISOR_PORT", DEFAULT_PORT)))
    args = parser.parse_args(argv or [])
    try:
        server = serve(args.port)
    except OSError as exc:
        print(json.dumps({"event": "error", "code": "port_in_use",
                          "message": f"无法监听端口 {args.port}：{exc}"}), flush=True)
        return 1
    actual_port = server.server_address[1]
    platform_label = "macOS" if sys.platform == "darwin" else "Windows"
    server.supervisor.append_log(f"Live Interpreter {platform_label} v{APP_VERSION} 已就绪。", level="info")  # type: ignore[attr-defined]
    print(json.dumps({"event": "supervisor-ready", "port": actual_port,
                      "token_file": str(token_path())}), flush=True)
    if os.name == "posix":
        def _handle_sigterm(_signum, _frame):
            threading.Thread(target=server.shutdown, daemon=True).start()
        try:
            signal.signal(signal.SIGTERM, _handle_sigterm)
        except (ValueError, OSError):
            pass
    stop_watch = threading.Event()
    try:
        import runtime_safety
        threading.Thread(
            target=runtime_safety.watch_parent,
            args=(stop_watch, lambda: threading.Thread(target=server.shutdown, daemon=True).start()),
            kwargs={"interval": 2.0},
            name="supervisor-parent-watch",
            daemon=True,
        ).start()
    except Exception:
        pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop_watch.set()
        supervisor = getattr(server, "supervisor", None)
        if supervisor is not None:
            supervisor.stop()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
