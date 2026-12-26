from __future__ import annotations

import json
import os
import queue
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from tkinter import BOTH, END, LEFT, RIGHT, BooleanVar, Canvas, IntVar, StringVar, Text, Tk, Toplevel, filedialog, messagebox
from tkinter import ttk

from hotword_memory import load_memory, parse_hotwords, save_memory
import engine_pairing
import hotword_groups
import session_config
import local_asr_download
import hotwords
import launcher_settings
import overlay_style
import runtime_safety
import subtitle_appearance


APP_VERSION = "0.7.0"
APP_TITLE = f"Live Interpreter v{APP_VERSION}"

# The hotword editor groups entries by the same sections the file format uses.
# (section, tab title, one-line explanation)
HOTWORD_SECTIONS = (
    ("hotwords", "热词（识别+翻译）",
     "这些词会同时进入 ASR 词表和翻译术语表；适合人名、乐队名、固定译名。格式：原文 => 译文。"),
    ("aliases", "别名（只改译文）",
     "只在翻译阶段替换成目标写法，不送 ASR；适合 ASR 常见错写、异体写法。格式：原文 => 译文。"),
    ("asr", "仅识别（ASR-only）",
     "只进 ASR 词表，不强制翻译；适合敬称、口头称呼。格式：每行一个原文。"),
    ("asr-warm", "弱提示（低权重）",
     "低权重识别提示，只帮 ASR 听出来，不保证译名；适合容易漏的短词。格式：每行一个原文。"),
    ("forbidden", "禁转（输出改写）",
     "译文里出现左边写法就改成右边；适合纠正固定错译。格式：错写 => 正确写法。"),
)
STRING_SETTINGS = (
    "audio_device", "source_language", "target_language", "asr_engine", "mt_model",
    "aliyun_workspace_id", "aliyun_region", "gummy_max_end_silence", "chunk_seconds",
    "overlay_geometry", "overlay_font_size", "overlay_hold_seconds", "port", "overlay_mode",
    "overlay_font", "overlay_color", "work_dir", "hotwords", "asr_backup_engine",
)
BOOL_SETTINGS = ("overlay_enabled", "overlay_show_source", "record_screen", "translate_enabled",
                 "visual_enabled", "asr_backup", "core_name_decision", "chunk_commit",
                 "precision_hotwords",
                 "hotword_mewtype", "hotword_bangdream", "hotword_family")
ENV_ROOT = Path(os.environ.get("LIVE_INTERPRETER_ENV", r"E:\ANACONDA\envs\funasr_py38"))


def _resolve_env_python() -> Path:
    if sys.platform == "darwin":
        return Path(sys.executable)
    candidate = ENV_ROOT / "python.exe"
    if candidate.is_file():
        return candidate
    return Path(sys.executable)


def _resolve_ffmpeg() -> Path:
    if sys.platform != "darwin" and os.name == "nt":
        candidate = ENV_ROOT / "Library" / "bin" / "ffmpeg.exe"
        if candidate.is_file():
            return candidate
    found = shutil.which("ffmpeg")
    if found:
        return Path(found)
    for candidate in (
        Path.home() / ".local" / "bin" / "ffmpeg",
        Path(__file__).resolve().parent / "tools" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg"),
    ):
        if candidate.is_file():
            return candidate
    return Path("ffmpeg")


ENV_PYTHON = _resolve_env_python()
FFMPEG = _resolve_ffmpeg()
FUNASR_MODELS = Path(os.environ.get("FUNASR_ROOT", r"E:\FunAsr")) / "models"
ENV_TCL = ENV_ROOT / "tcl" / "tcl8.6"
ENV_TK = ENV_ROOT / "tcl" / "tk8.6"
LOOPBACK_LABEL = (
    "默认电脑声音 (macOS 系统音频)" if sys.platform == "darwin" else "默认电脑声音 (WASAPI Loopback)"
)
LOOPBACK_DEVICE = "__wasapi_loopback__"
EDGE_TAB_LABEL = (
    "Chrome/Edge 当前标签页 (浏览器扩展)" if sys.platform == "darwin" else "Edge 当前标签页 (浏览器扩展)"
)
EDGE_TAB_DEVICE = "__edge_tab_audio__"
PROCESS_AUDIO_NAME = "ProcessAudio" if sys.platform == "darwin" else "ProcessAudio.exe"
OVERLAY_MODES = {"桌面透明悬浮窗": "desktop", "直播透明窗口（免抠像）": "alpha"}
# Both lists come from engine_pairing: the same order and the same bundled
# subset the macOS app and the web page render, so the shells cannot drift.
CLOUD_ENGINES = set(engine_pairing.CLOUD_ENGINES)
MAIN_ENGINE_CHOICES = engine_pairing.main_choices()
LOCAL_ENGINES = {"sensevoice", "streaming"}
#: The offline recogniser runs in-process as a cloud-shaped worker (backend).
LOCAL_CLOUD_SHAPED_ENGINES = {engine_pairing.LOCAL_ENGINE}
MODEL_PRICING_URL = "https://help.aliyun.com/zh/model-studio/model-pricing"
# Beijing standard prices (CNY / million text tokens), checked 2026-12-26.
# (model, label, input_price, output_price, input_tokens, output_tokens)
# Token counts follow the 887 s reference sample with context turned off:
# 9,390 input / 2,008 output; reference prompt only.
MT_PRICES = (
    ("qwen-mt-lite", "qwen-mt-lite", 0.60, 1.60, 9390, 2008),
    ("qwen-mt-flash", "qwen-mt-flash", 0.70, 1.95, 9390, 2008),
    ("qwen-mt-plus", "qwen-mt-plus", 1.80, 5.40, 9390, 2008),
    ("qwen3.8-flash", "qwen3.8-flash", 0.80, 2.70, 9390, 2008),
    ("qwen3.8-max", "qwen3.8-max", 12.00, 36.00, 9390, 2008),
    ("deepseek-v4.1-flash-1214", "deepseek-v4.1-flash-1214（忙时）", 2.00, 8.00, 9390, 2008),
    ("deepseek-v4.1-flash-1214", "deepseek-v4.1-flash-1214（闲时）", 1.00, 4.00, 9390, 2008),
)

# (engine, label, cny_per_hour, note)
ASR_PRICES = (
    ("paraformer-realtime-v2", "Paraformer-Realtime-V2", 0.864, "0.00024 元/秒"),
    ("qwen-audio-3.0-asr-flash-streaming", "qwen-audio-3.0（流式）", 1.188, "0.00033 元/秒"),
    ("qwen-audio-3.1-asr-flash-streaming", "qwen-audio-3.1（流式）", 0.273, "6/4.5 元每百万 token，实测 9,680 入 + 2,023 出 /887 秒"),
)


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def install_root() -> Path:
    directory = app_dir()
    if getattr(sys, "frozen", False) and directory.name.lower() == "launcher":
        return directory.parent
    return directory


def hotword_memory_path() -> Path:
    return launcher_settings.app_data_dir() / "hotwords.json"


LOCAL_ASR_MODEL_FILENAME = "haas-ja-ternary.safetensors"


def local_asr_model_dir() -> Path:
    """Where an installed local recogniser archive is expected."""
    return launcher_settings.app_data_dir() / "models"


def local_asr_model_path(override: str = "") -> Path | None:
    """Return the local ASR archive, or None when it is not installed.

    ``LIVE_INTERPRETER_LOCAL_ASR_MODEL`` wins, which keeps tests and the
    benchmark harness able to point at a downloaded archive without copying it.
    """
    candidates = []
    if override:
        candidates.append(Path(override).expanduser())
    env = os.environ.get("LIVE_INTERPRETER_LOCAL_ASR_MODEL", "").strip()
    if env:
        candidates.append(Path(env).expanduser())
    candidates.append(local_asr_model_dir() / LOCAL_ASR_MODEL_FILENAME)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def backend_command_prefix() -> list[str]:
    """How to launch the backend: the frozen exe, or this interpreter + script."""
    if getattr(sys, "frozen", False):
        backend = backend_executable_path()
        if not backend.exists():
            searched = "\n".join(f"  - {path}" for path in backend_executable_candidates())
            raise RuntimeError(f"后台程序不存在，请重新安装。已查找：\n{searched}")
        return [str(backend)]
    script = runtime_script_path()
    if not ENV_PYTHON.exists():
        raise RuntimeError(f"Python environment not found: {ENV_PYTHON}")
    if not script.exists():
        raise RuntimeError(f"live_interpreter.py not found: {script}")
    return [str(ENV_PYTHON), str(script)]


def backend_dispatcher_prefix() -> list[str]:
    """Entry point that handles backend control flags (--prepare-local-engine, --session-api)."""
    if getattr(sys, "frozen", False):
        backend = backend_executable_path()
        if not backend.exists():
            searched = "\n".join(f"  - {path}" for path in backend_executable_candidates())
            raise RuntimeError(f"后台程序不存在，请重新安装。已查找：\n{searched}")
        return [str(backend)]
    script = app_dir() / "live_interpreter_backend.py"
    if not script.exists():
        script = Path(__file__).resolve().with_name("live_interpreter_backend.py")
    if not script.exists():
        raise RuntimeError(f"live_interpreter_backend.py not found: {script}")
    return [str(ENV_PYTHON), str(script)]


def launcher_settings_path() -> Path:
    return hotword_memory_path().with_name("settings.json")


def backend_executable_candidates() -> list[Path]:
    root = install_root()
    exe_name = "LiveInterpreterBackend" if sys.platform == "darwin" else "LiveInterpreterBackend.exe"
    candidates = [
        root / "backend" / exe_name,
        app_dir() / exe_name,
        # raw PyInstaller dist layout: dist/LiveInterpreter + dist/LiveInterpreterBackend
        app_dir().parent / "LiveInterpreterBackend" / exe_name,
        root.parent / "LiveInterpreterBackend" / exe_name,
    ]
    if sys.platform == "darwin":
        candidates.insert(0, app_dir().parent / "Resources" / "backend" / exe_name)
    return candidates


def backend_executable_path() -> Path:
    candidates = backend_executable_candidates()
    return next((path for path in candidates if path.exists()), candidates[0])


def child_creation_flags() -> int:
    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    if getattr(sys, "frozen", False):
        flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return flags


def resource_path(name: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", app_dir()))
    candidate = base / name
    if candidate.exists():
        return candidate
    return app_dir() / name


def copy_runtime_asset(name: str) -> Path:
    target = app_dir() / name
    source = resource_path(name)
    if source.resolve() != target.resolve():
        data = source.read_bytes()
        if not target.exists() or target.read_bytes() != data:
            target.write_bytes(data)
    return target


def extension_dir() -> Path:
    target = install_root() / "edge_extension"
    source = resource_path("edge_extension")
    if source.exists() and source.resolve() != target.resolve():
        shutil.copytree(source, target, dirs_exist_ok=True)
    return target


def runtime_script_path() -> Path:
    script = copy_runtime_asset("live_interpreter.py")
    copy_runtime_asset("gummy_realtime_worker.py")
    copy_runtime_asset("qwen_livetranslate_worker.py")
    copy_runtime_asset("paraformer_mt_worker.py")
    copy_runtime_asset("alpha_subtitle_window.py")
    copy_runtime_asset("hotword_memory.py")
    copy_runtime_asset("hotwords.py")
    return script


def child_environment() -> dict[str, str]:
    env = os.environ.copy()
    for key in list(env):
        if key.startswith("_PYI") or key in {
            "PYTHONHOME",
            "PYTHONPATH",
            "TCL_LIBRARY",
            "TK_LIBRARY",
            "CONDA_PREFIX",
            "CONDA_DEFAULT_ENV",
        }:
            env.pop(key, None)
    no_proxy = ",".join(
        part
        for part in (env.get("NO_PROXY") or env.get("no_proxy") or "", "127.0.0.1", "localhost")
        if part
    )
    env["NO_PROXY"] = no_proxy
    env["no_proxy"] = no_proxy
    if getattr(sys, "frozen", False) or sys.platform == "darwin":
        env.update(
            {
                "PYTHONIOENCODING": "utf-8",
                "PYTHONUTF8": "1",
                "PYTHONNOUSERSITE": "1",
                "PYINSTALLER_RESET_ENVIRONMENT": "1",
            }
        )
        return env

    system_root = env.get("SystemRoot", r"C:\Windows")
    inherited_path = [
        part
        for part in env.get("PATH", "").split(os.pathsep)
        if part
        and "_MEI" not in part
        and "E:\\ANACONDA" not in part.upper()
        and "E:\\TOOL-LIVE\\.PACKENV" not in part.upper()
    ]
    path_parts = [
        str(ENV_ROOT),
        str(ENV_ROOT / "DLLs"),
        str(ENV_ROOT / "Scripts"),
        str(ENV_ROOT / "Library" / "bin"),
        str(ENV_ROOT / "Library" / "usr" / "bin"),
        str(ENV_ROOT / "Library" / "mingw-w64" / "bin"),
        str(Path(system_root) / "System32"),
        str(Path(system_root)),
        str(Path(system_root) / "System32" / "WindowsPowerShell" / "v1.0"),
    ]
    path_parts.extend(inherited_path)
    if ENV_ROOT.is_dir():
        env["CONDA_PREFIX"] = str(ENV_ROOT)
        env["CONDA_DEFAULT_ENV"] = "funasr_py38"
    env.update(
        {
            "PATH": os.pathsep.join(path_parts),
            "MODELSCOPE_CACHE": str(FUNASR_MODELS),
            "HF_HOME": str(FUNASR_MODELS / "huggingface"),
            "TRANSFORMERS_CACHE": str(FUNASR_MODELS / "huggingface"),
            "PYTHONNOUSERSITE": "1",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUTF8": "1",
        }
    )
    if ENV_TCL.is_dir():
        env["TCL_LIBRARY"] = str(ENV_TCL)
    if ENV_TK.is_dir():
        env["TK_LIBRARY"] = str(ENV_TK)
    return env


def list_audio_devices() -> list[str]:
    if not FFMPEG.exists():
        return [EDGE_TAB_LABEL, LOOPBACK_LABEL]
    if sys.platform == "darwin":
        proc = subprocess.run(
            [str(FFMPEG), "-hide_banner", "-f", "avfoundation", "-list_devices", "true", "-i", ""],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        output = proc.stdout.decode("utf-8", errors="replace")
        devices: list[str] = []
        in_audio = False
        for line in output.splitlines():
            if "AVFoundation audio devices:" in line:
                in_audio = True
                continue
            if "AVFoundation video devices:" in line:
                in_audio = False
                continue
            if in_audio:
                match = re.search(r"\[(\d+)\]\s+(.+?)\s*$", line)
                if match:
                    devices.append(match.group(2).strip())
        return [LOOPBACK_LABEL, EDGE_TAB_LABEL, *devices]
    proc = subprocess.run(
        [str(FFMPEG), "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    output = proc.stdout.decode("utf-8", errors="replace")
    devices = []
    for line in output.splitlines():
        match = re.search(r'"(.+?)"\s+\(audio\)', line)
        if match:
            devices.append(match.group(1))
    return [EDGE_TAB_LABEL, LOOPBACK_LABEL, *devices]


class Launcher:
    def __init__(self) -> None:
        self.root = Tk()
        self.root.title(APP_TITLE)
        self.root.geometry("900x780")
        self.root.minsize(840, 700)

        self.process: subprocess.Popen | None = None
        self.preview_process: subprocess.Popen | None = None
        self.log_queue: queue.Queue[str] = queue.Queue()
        self.settings_path = launcher_settings_path()
        self._settings_timer = None
        self._settings_dirty = False
        self._settings_save_failed = False
        self._key_blob = ""
        self._key_at_load = ""
        self._key_edited = False
        self.hotwords_path = hotword_memory_path()
        self.hotwords = StringVar(value=os.environ.get("LIVE_INTERPRETER_HOTWORDS", ""))
        self.hotword_mewtype = BooleanVar(value=True)
        self.hotword_bangdream = BooleanVar(value=False)
        self.hotword_family = BooleanVar(value=False)

        self.audio_device = StringVar()
        self.source_language = StringVar(value="ja")
        self.target_language = StringVar(value="Chinese")
        self.asr_engine = StringVar(value=os.environ.get(
            "LIVE_INTERPRETER_ASR_ENGINE", session_config.DEFAULT_ENGINE))
        self.mt_model = StringVar(value=os.environ.get("LIVE_INTERPRETER_MT_MODEL", "qwen3.8-max"))
        self.aliyun_api_key = StringVar(value=os.environ.get("DASHSCOPE_API_KEY", ""))
        self.aliyun_workspace_id = StringVar(
            value=os.environ.get("DASHSCOPE_WORKSPACE_ID", "")
        )
        self.aliyun_region = StringVar(value="beijing")
        self.gummy_max_end_silence = StringVar(value="500")
        self.chunk_seconds = StringVar(value="1")
        # Geometry and font size are product defaults; read them from the shared
        # contract instead of keeping a second copy that silently drifts.
        _defaults = session_config.default_settings()
        self.overlay_geometry = StringVar(value=_defaults["overlay_geometry"])
        self.overlay_font_size = StringVar(value=_defaults["overlay_font_size"])
        self.overlay_font = StringVar(value=overlay_style.DEFAULT_FONT_LABEL)
        self.overlay_color = StringVar(value=overlay_style.DEFAULT_LABEL)
        self.overlay_hold_seconds = StringVar(value=_defaults["overlay_hold_seconds"])
        self.appearance_path = self.settings_path.with_name(subtitle_appearance.FILENAME)
        saved_appearance = subtitle_appearance.load(self.appearance_path)
        self.caption_background = StringVar(value=str(saved_appearance["caption_background"]))
        self.caption_opacity = StringVar(value=str(saved_appearance["caption_opacity"]))
        self.caption_align = StringVar(value=str(saved_appearance["caption_align"]))
        self.caption_presentation = StringVar(value=str(saved_appearance["caption_presentation"]))
        self.caption_corners = StringVar(value=str(saved_appearance["caption_corners"]))
        self.caption_spacing = StringVar(value=str(saved_appearance["caption_spacing"]))
        self.caption_width = StringVar(value=str(saved_appearance["caption_width"]))
        self.caption_ink = StringVar(value=str(saved_appearance["caption_ink"]))
        self.outline_color = StringVar(value=str(saved_appearance["outline_color"]))
        self.outline_percent = StringVar(value=str(saved_appearance["outline_percent"]))
        self.port = StringVar(value="8765")
        self.overlay_enabled = BooleanVar(value=True)
        self.overlay_mode = StringVar(value=next((label for label, mode in OVERLAY_MODES.items()
                                                if mode == os.environ.get("LIVE_INTERPRETER_OVERLAY_MODE")), "直播透明窗口（免抠像）"))
        self.overlay_show_source = BooleanVar(value=False)
        self.record_screen = BooleanVar(value=False)
        self.translate_enabled = BooleanVar(value=True)
        self.visual_enabled = BooleanVar(value=False)
        self.asr_backup = BooleanVar(value=True)
        # Backup ASR engine.  Empty means "no backup"; the launcher reconciles
        # it against the main engine on every change (see engine_pairing).
        # ``asr_backup_label`` is bound to the Combobox so Chinese display
        # labels never overwrite canonical engine IDs in ``asr_backup_engine``.
        self.asr_backup_engine = StringVar(value="paraformer-mt")
        self.asr_backup_label = StringVar(value=engine_pairing.label_of("paraformer-mt"))
        self.core_name_decision = BooleanVar(value=True)
        self.chunk_commit = BooleanVar(value=True)
        self.precision_hotwords = BooleanVar(value=True)
        self._backup_forced = False
        self._backup_saved = True
        # Remembered backup id so switching main -> local -> main round-trips.
        self._backup_engine_saved = "paraformer-mt"
        self._reconfigure_timer = None
        self._restart_events_path: Path | None = None
        self._starting = False

        self._build_ui()
        self.restore_settings()
        self.refresh_devices()
        for name in (*STRING_SETTINGS, *BOOL_SETTINGS):
            getattr(self, name).trace_add("write", self.schedule_settings_save)
        for variable in (self.caption_background, self.caption_opacity, self.caption_align,
                         self.caption_presentation, self.caption_corners,
                         self.caption_spacing, self.caption_width, self.caption_ink,
                         self.outline_color, self.outline_percent,
                         self.overlay_font_size, self.overlay_hold_seconds,
                         self.overlay_show_source):
            variable.trace_add("write", lambda *unused: self.publish_appearance())
        self.publish_appearance()
        for name in ("audio_device", "asr_engine", "mt_model", "source_language",
                     "target_language", "aliyun_workspace_id", "aliyun_region",
                     "gummy_max_end_silence", "chunk_seconds", "port", "overlay_mode",
                     "hotwords", "translate_enabled", "visual_enabled", "asr_backup",
                     "core_name_decision", "chunk_commit", "precision_hotwords",
                     "hotword_mewtype", "hotword_bangdream", "hotword_family"):
            getattr(self, name).trace_add("write", self.schedule_live_reconfigure)
        self.overlay_color.trace_add("write", lambda *unused: self.update_color_swatch())
        self.hotwords.trace_add("write", lambda *unused: self.update_hotword_group_state())
        self.aliyun_api_key.trace_add("write", self.api_key_changed)
        self.aliyun_workspace_id.trace_add("write", lambda *unused: self.update_backup_control())
        self.root.after(200, self.drain_logs)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    def restore_settings(self) -> None:
        try:
            saved = launcher_settings.load(self.settings_path)
        except (OSError, ValueError) as exc:
            self.add_log(f"无法读取上次配置，已使用默认值，原文件保留：{type(exc).__name__}")
            return
        for name in STRING_SETTINGS:
            if isinstance(saved.get(name), str):
                value = saved[name]
                if name == "asr_engine" and value == "qwen-audio-stream":
                    value = "qwen3.1-audio"
                if name == "mt_model" and value == "deepseek-v4.1-flash-1017":
                    value = "deepseek-v4.1-flash-1214"
                    self.add_log("翻译模型已从 deepseek-v4.1-flash-1017 自动升级为 deepseek-v4.1-flash-1214。")
                getattr(self, name).set(value)
        for name in BOOL_SETTINGS:
            if type(saved.get(name)) is bool:
                getattr(self, name).set(saved[name])
        if self.asr_engine.get() in {"qwen3.5-live", "qwen3.8-live"}:
            self.asr_engine.set(session_config.recommended_engine(
                self.aliyun_workspace_id.get(), MAIN_ENGINE_CHOICES))
            self.add_log("Qwen LiveTranslate 实验引擎已移除，已切回可用引擎。")
        if self.asr_engine.get() not in MAIN_ENGINE_CHOICES:
            fallback = session_config.fallback_engine(MAIN_ENGINE_CHOICES)
            self.add_log(f"上次的主 ASR 引擎 {self.asr_engine.get()} 不可用，已切回 "
                         f"{engine_pairing.label_of(fallback)}。")
            self.asr_engine.set(fallback)
        raw_backup = self.asr_backup_engine.get()
        if raw_backup == "无":
            raw_backup = ""
        elif raw_backup and raw_backup not in engine_pairing.ENGINE_LABELS:
            reverse_labels = {label: eid for eid, label in engine_pairing.ENGINE_LABELS.items()}
            if raw_backup in reverse_labels:
                raw_backup = reverse_labels[raw_backup]
                self.asr_backup_engine.set(raw_backup)
        stored_backup = (raw_backup
                         or session_config.resolve_backup_engine(
                             self.asr_engine.get(), ""))
        reconciled = engine_pairing.reconcile_backup(self.asr_engine.get(), stored_backup,
                                                     MAIN_ENGINE_CHOICES)
        if reconciled != stored_backup:
            self.add_log(engine_pairing.describe_pair(self.asr_engine.get(), reconciled)
                         + "（已按互斥规则调整）")
        self.asr_backup_engine.set(reconciled)
        if reconciled:
            self._backup_engine_saved = reconciled
        if not reconciled:
            self.asr_backup.set(False)
        # Version migrations only apply to a settings file that exists. A fresh
        # install has version 0 too, and treating it as "an old install" forced
        # the engine to Paraformer, overriding the product default (Qwen3.1).
        if saved and saved.get("settings_version", 0) < 4:
            # 0.4.3: 3.1 + 500 ms is the quality default when a workspace is
            # configured (dedicated endpoint + keepalive).  Without one, stay
            # on the stable Paraformer profile.
            raw_workspace = self.aliyun_workspace_id.get().strip()
            normalized = hotwords.normalize_workspace_id(raw_workspace)
            if raw_workspace and normalized != raw_workspace:
                self.aliyun_workspace_id.set(normalized)
                self.add_log(f"Workspace ID 已自动规范为 {normalized}（只保留 ws-...）。")
            self.asr_engine.set(session_config.recommended_engine(
                self.aliyun_workspace_id.get(), MAIN_ENGINE_CHOICES))
            self.gummy_max_end_silence.set("500")
            self.add_log("0.4.3：按 Workspace ID 选择默认引擎（有 ID 用 3.1，否则 Paraformer）"
                         " + 500ms。")
        if saved.get("settings_version", 0) < 6 and not os.environ.get("LIVE_INTERPRETER_OVERLAY_MODE"):
            # The alpha surface uses GDI+ grayscale antialiasing, which is
            # smoother than Tk text on a colour-key window.
            self.overlay_mode.set("直播透明窗口（免抠像）")
            self.add_log("默认字幕模式已切换为 alpha（GDI+ 平滑文字）：需要支持 Alpha 的 Windows Graphics Capture；"
                         "可在“字幕模式”改回桌面透明悬浮窗。")
        self._key_blob = saved.get("api_key_dpapi", "") if isinstance(saved.get("api_key_dpapi", ""), str) else ""
        if "api_key_dpapi" in saved:
            try:
                self.aliyun_api_key.set(launcher_settings.unprotect_api_key(self._key_blob))
            except (OSError, ValueError):
                self.aliyun_api_key.set("")
                self.add_log("上次保存的 API Key 无法解密，请重新填写；其他配置已恢复。")
        self._key_at_load = self.aliyun_api_key.get()
        if self.overlay_font.get() not in overlay_style.FONT_BY_LABEL:
            self.overlay_font.set(overlay_style.DEFAULT_FONT_LABEL)
        if (self.overlay_color.get() not in overlay_style.COLOR_BY_LABEL
                and self.overlay_color.get() != overlay_style.GRADIENT_LABEL):
            self.overlay_color.set(overlay_style.DEFAULT_LABEL)
        self.update_color_swatch()
        self.update_hotword_group_state()
        self.update_model_controls()

    def api_key_changed(self, *unused) -> None:
        self._key_edited = True
        self.schedule_settings_save()

    def selected_hotword_groups(self) -> list[str]:
        return [key for key, _, _ in hotword_groups.GROUPS
                if getattr(self, f"hotword_{key}").get()]

    def write_selected_hotwords(self):
        selected = self.selected_hotword_groups()
        path = self.hotwords_path.with_name("hotwords_selected.txt")
        config = hotword_groups.write_selected(path, selected)
        labels = " + ".join(hotword_groups.selected_labels(selected))
        return path, labels, config

    def update_color_swatch(self) -> None:
        swatch = getattr(self, "color_swatch", None)
        if swatch is None:
            return
        swatch.delete("all")
        if self.overlay_color.get() == overlay_style.GRADIENT_LABEL:
            for index in range(20):
                colour = overlay_style.gradient_color(index / 19)
                swatch.create_rectangle(1, index, 21, index + 1, fill=colour, outline="")
            swatch.create_rectangle(1, 1, 21, 20, outline="#111318")
        else:
            colour = overlay_style.normalize(self.overlay_color.get())
            swatch.create_rectangle(1, 1, 21, 21, fill=colour, outline="#111318")

    def hotword_injection_mode(self) -> str:
        """How the glossary reaches the pipeline for the current main engine.

        ``off``     the local engine is main: it has no ASR speech-biasing, so
                    the user is told rather than silently losing the glossary;
        ``asr_mt``  Paraformer / Qwen3.1 / Gummy: ASR vocabulary + MT glossary;
        ``mt_only`` everything else: the glossary only reaches the translator.
        """
        engine = self.asr_engine.get()
        if engine == engine_pairing.LOCAL_ENGINE:
            return "off"
        return "asr_mt" if engine_pairing.hotwords_supported(engine) else "mt_only"

    def update_hotword_group_state(self, *unused) -> None:
        external = bool(self.hotwords.get().strip())
        mode = self.hotword_injection_mode()
        # A local main engine has no ASR vocabulary to feed, but the glossary
        # still drives MT terms and the Decision layer, so keep the group
        # checkboxes usable unless an external glossary overrides them.
        for check in getattr(self, "hotword_group_checks", ()):
            check.configure(state="disabled" if external else "normal")
        check_button = getattr(self, "hotword_check_button", None)
        if check_button is not None:
            check_button.configure(state="normal" if external else "disabled")
        note = getattr(self, "hotword_group_note", None)
        if note is not None:
            if external:
                text, colour = "外部热词表优先，分组不可用", "#B45309"
            elif mode == "off":
                text, colour = "本地识别：热词表仅用于翻译术语与专名判定（不含 ASR 热词注入）", "#B45309"
            else:
                text, colour = "仅内置词表生效", "#6B7280"
            note.configure(text=text, foreground=colour)

    def schedule_settings_save(self, *unused) -> None:
        self._settings_dirty = True
        if self._settings_timer is not None:
            self.root.after_cancel(self._settings_timer)
        self._settings_timer = self.root.after(500, self.save_settings)

    def save_settings(self) -> bool:
        if self._settings_timer is not None:
            self.root.after_cancel(self._settings_timer)
            self._settings_timer = None
        if not self._settings_dirty:
            return True
        try:
            values = {name: getattr(self, name).get() for name in (*STRING_SETTINGS, *BOOL_SETTINGS)}
            values["settings_version"] = 6
            key = self.aliyun_api_key.get()
            # Reuse the existing blob if the key did not change, including a blob
            # that could not be decrypted after moving the settings to another user.
            blob = self._key_blob if not self._key_edited and key == self._key_at_load else launcher_settings.protect_api_key(key)
            if key and not blob:
                blob = launcher_settings.protect_api_key(key)
            values["api_key_dpapi"] = blob
            launcher_settings.save(self.settings_path, values)
        except (OSError, ValueError) as exc:
            if not self._settings_save_failed:
                self.add_log(f"自动保存配置失败：{type(exc).__name__}。请检查配置目录是否可写。")
            self._settings_save_failed = True
            return False
        self._key_blob, self._key_at_load = blob, key
        self._key_edited = False
        self._settings_dirty = False
        self._settings_save_failed = False
        return True

    def publish_appearance(self) -> None:
        if not hasattr(self, "caption_background"):
            return
        try:
            subtitle_appearance.save(self.appearance_path, {
                "caption_background": self.caption_background.get(),
                "caption_opacity": self.caption_opacity.get(),
                "caption_align": self.caption_align.get(),
                "caption_presentation": self.caption_presentation.get(),
                "caption_corners": self.caption_corners.get(),
                "caption_spacing": self.caption_spacing.get(),
                "caption_width": self.caption_width.get(),
                "caption_ink": self.caption_ink.get(),
                "outline_color": self.outline_color.get(),
                "outline_percent": self.outline_percent.get(),
                "overlay_font_size": self.overlay_font_size.get(),
                "overlay_hold_seconds": self.overlay_hold_seconds.get(),
                "overlay_show_source": self.overlay_show_source.get(),
                "overlay_color": self.overlay_color.get(),
                "overlay_style": "gradient" if self.overlay_color.get() == overlay_style.GRADIENT_LABEL else "solid",
                "overlay_font": overlay_style.normalize_font(self.overlay_font.get()),
            })
        except (OSError, ValueError) as exc:
            if not getattr(self, "_appearance_save_failed", False):
                self._appearance_save_failed = True
                self.add_log(f"实时字幕外观写入失败：{exc}")

    def schedule_live_reconfigure(self, *_unused) -> None:
        if self._starting or not self.is_running():
            return
        if self._reconfigure_timer is not None:
            try:
                self.root.after_cancel(self._reconfigure_timer)
            except Exception:
                pass
        self._reconfigure_timer = self.root.after(900, self.reconfigure)

    def reconfigure(self) -> None:
        self._reconfigure_timer = None
        if not self.is_running():
            return
        events = []
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{int(self.port.get() or '8765')}/events",
                    timeout=2) as response:
                payload = json.loads(response.read().decode("utf-8"))
            events = [item for item in payload.get("events", [])
                      if isinstance(item, dict) and item.get("final")]
        except (OSError, ValueError, urllib.error.URLError):
            events = []
        if events:
            path = Path(self.work_dir.get() or (install_root() / "runtime")) / "restart_events.json"
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(events[-100:], ensure_ascii=False),
                                encoding="utf-8")
                self._restart_events_path = path
            except OSError:
                self._restart_events_path = None
        self.add_log("正在应用实时设置，音频会短暂中断；已确认字幕会保留。")
        self.stop()
        self.root.after(250, self._restart_after_reconfigure)

    def _restart_after_reconfigure(self) -> None:
        if self.is_running():
            self.root.after(250, self._restart_after_reconfigure)
            return
        self.start()
        if not hasattr(self, "caption_background"):
            return
        try:
            subtitle_appearance.save(self.appearance_path, {
                "caption_background": self.caption_background.get(),
                "caption_opacity": self.caption_opacity.get(),
                "caption_align": self.caption_align.get(),
                "caption_presentation": self.caption_presentation.get(),
                "caption_corners": self.caption_corners.get(),
                "caption_spacing": self.caption_spacing.get(),
                "caption_width": self.caption_width.get(),
                "caption_ink": self.caption_ink.get(),
                "outline_color": self.outline_color.get(),
                "outline_percent": self.outline_percent.get(),
                "overlay_font_size": self.overlay_font_size.get(),
                "overlay_hold_seconds": self.overlay_hold_seconds.get(),
                "overlay_show_source": self.overlay_show_source.get(),
                "overlay_color": self.overlay_color.get(),
                "overlay_style": "gradient" if self.overlay_color.get() == overlay_style.GRADIENT_LABEL else "solid",
                "overlay_font": overlay_style.normalize_font(self.overlay_font.get()),
            })
        except (OSError, ValueError) as exc:
            if not getattr(self, "_appearance_save_failed", False):
                self._appearance_save_failed = True
                self.add_log(f"实时字幕外观写入失败：{exc}")

    def _pick_color(self, variable: StringVar, title: str) -> None:
        selected = self.root.tk.call("tk_chooseColor", "-initialcolor",
                                     variable.get() or "#1A1A1E", "-title", title,
                                     "-parent", str(self.root))
        if selected:
            variable.set(str(selected).upper())

    def show_layout_dialog(self) -> None:
        dialog = Toplevel(self.root)
        dialog.title("字幕背景与排版")
        dialog.transient(self.root)
        pane = ttk.Frame(dialog, padding=14)
        pane.pack(fill=BOTH, expand=True)
        align_labels = {"左侧": "left", "居中": "center", "右侧": "right"}
        presentation_labels = {"整块字幕卡片": "card", "逐行背景": "lines"}
        corner_labels = {"圆角": "round", "直角": "square"}
        align_display = StringVar(value=next(
            (label for label, value in align_labels.items() if value == self.caption_align.get()),
            "居中"))
        presentation_display = StringVar(value=next(
            (label for label, value in presentation_labels.items()
             if value == self.caption_presentation.get()), "整块字幕卡片"))
        corner_display = StringVar(value=next(
            (label for label, value in corner_labels.items() if value == self.caption_corners.get()),
            "圆角"))
        align_display.trace_add("write", lambda *unused: self.caption_align.set(
            align_labels.get(align_display.get(), "center")))
        presentation_display.trace_add("write", lambda *unused: self.caption_presentation.set(
            presentation_labels.get(presentation_display.get(), "card")))
        corner_display.trace_add("write", lambda *unused: self.caption_corners.set(
            corner_labels.get(corner_display.get(), "round")))
        rows = (
            ("背景颜色", lambda row: ttk.Button(
                pane, textvariable=self.caption_background,
                command=lambda: self._pick_color(self.caption_background, "选择字幕背景颜色")
            ).grid(row=row, column=1, sticky="ew"), None),
            ("背景不透明度（%，0 为隐藏）", lambda row: ttk.Spinbox(
                pane, from_=0, to=100, textvariable=self.caption_opacity, width=10
            ).grid(row=row, column=1, sticky="w"), None),
            ("字幕对齐", lambda row: ttk.Combobox(
                pane, textvariable=align_display, values=tuple(align_labels),
                state="readonly", width=12
            ).grid(row=row, column=1, sticky="w"), None),
            ("背景样式", lambda row: ttk.Combobox(
                pane, textvariable=presentation_display, values=tuple(presentation_labels),
                state="readonly", width=12
            ).grid(row=row, column=1, sticky="w"), None),
            ("边角", lambda row: ttk.Combobox(
                pane, textvariable=corner_display, values=tuple(corner_labels),
                state="readonly", width=12
            ).grid(row=row, column=1, sticky="w"), None),
            ("字距（像素）", lambda row: ttk.Spinbox(
                pane, from_=-4, to=20, textvariable=self.caption_spacing, width=10
            ).grid(row=row, column=1, sticky="w"), None),
            ("字宽（%）", lambda row: ttk.Spinbox(
                pane, from_=50, to=180, textvariable=self.caption_width, width=10
            ).grid(row=row, column=1, sticky="w"), None),
        )
        # Comboboxes display Chinese labels; convert to the stable English
        # values used by the backend/extension before they are published.
        def sync_display(*unused):
            if self.caption_align.get() in align_labels:
                self.caption_align.set(align_labels[self.caption_align.get()])
            if self.caption_presentation.get() in presentation_labels:
                self.caption_presentation.set(presentation_labels[self.caption_presentation.get()])
            if self.caption_corners.get() in corner_labels:
                self.caption_corners.set(corner_labels[self.caption_corners.get()])
        for row, (label, build, _) in enumerate(rows):
            ttk.Label(pane, text=label).grid(row=row, column=0, sticky="w", padx=(0, 16), pady=5)
            build(row)
        buttons = ttk.Frame(pane)
        buttons.grid(row=len(rows), column=0, columnspan=2, sticky="ew", pady=(12, 0))
        def reset():
            self.caption_background.set("#1A1A1E")
            self.caption_opacity.set("78")
            self.caption_align.set("center")
            self.caption_presentation.set("card")
            self.caption_corners.set("round")
            self.caption_spacing.set("0")
            self.caption_width.set("100")
            self.caption_ink.set("")
            align_display.set("居中")
            presentation_display.set("整块字幕卡片")
            corner_display.set("圆角")
        ttk.Button(buttons, text="恢复默认", command=reset).pack(side=LEFT)
        ttk.Button(buttons, text="完成", command=dialog.destroy).pack(side=RIGHT)
        dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)

    def show_outline_dialog(self) -> None:
        dialog = Toplevel(self.root)
        dialog.title("字幕描边")
        dialog.transient(self.root)
        pane = ttk.Frame(dialog, padding=12)
        pane.pack(fill=BOTH, expand=True)
        ttk.Label(pane, text="粗细（%，0 为关闭）").grid(row=0, column=0, sticky="w", pady=5)
        ttk.Spinbox(pane, from_=0, to=250, textvariable=self.outline_percent,
                    width=8).grid(row=0, column=1, sticky="w")
        ttk.Label(pane, text="描边颜色").grid(row=1, column=0, sticky="w", pady=5)
        ttk.Button(pane, textvariable=self.outline_color,
                   command=lambda: self._pick_color(self.outline_color, "选择描边颜色")
                   ).grid(row=1, column=1, sticky="w")
        ttk.Button(pane, text="恢复原版", command=lambda: (
            self.outline_color.set(""), self.outline_percent.set("100"))
                   ).grid(row=2, column=0, sticky="w", pady=(8, 0))
        ttk.Button(pane, text="完成", command=dialog.destroy).grid(
            row=2, column=1, sticky="e", pady=(8, 0))
        dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)

    def choose_application(self) -> None:
        if sys.platform == "win32" and sys.getwindowsversion().build < 20348:
            messagebox.showerror(APP_TITLE, "按应用采集需要 Windows build 20348 或更新版本。")
            return
        helper = install_root() / "backend" / PROCESS_AUDIO_NAME
        if not helper.exists():
            helper = app_dir() / "backend" / PROCESS_AUDIO_NAME
        if not helper.exists():
            helper = install_root() / "tools" / PROCESS_AUDIO_NAME
        if not helper.exists():
            helper = app_dir() / "tools" / PROCESS_AUDIO_NAME
        if not helper.exists():
            helper = app_dir().parent / "Resources" / "tools" / PROCESS_AUDIO_NAME
        if not helper.exists():
            helper = app_dir() / PROCESS_AUDIO_NAME
        if not helper.exists():
            helper = resource_path(f"tools/{PROCESS_AUDIO_NAME}")
        if not helper.exists():
            messagebox.showerror(APP_TITLE, f"找不到 {PROCESS_AUDIO_NAME}，请重新安装完整包。")
            return
        dialog = Toplevel(self.root)
        dialog.title("选择要采集音频的应用")
        dialog.geometry("680x400")
        dialog.transient(self.root)
        dialog.grab_set()
        pane = ttk.Frame(dialog, padding=12)
        pane.pack(fill=BOTH, expand=True)
        table = ttk.Treeview(pane, columns=("app", "pid", "title"),
                             show="headings", selectmode="browse")
        for column, title, width in (("app", "进程", 170), ("pid", "PID", 70), ("title", "窗口", 390)):
            table.heading(column, text=title)
            table.column(column, width=width, stretch=column == "title")
        scrollbar = ttk.Scrollbar(pane, orient="vertical", command=table.yview)
        table.configure(yscrollcommand=scrollbar.set)
        pane.columnconfigure(0, weight=1)
        pane.rowconfigure(0, weight=1)
        table.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        rows = {}
        def reload():
            for row in table.get_children():
                table.delete(row)
            rows.clear()
            try:
                result = subprocess.run([str(helper), "--list"], check=True, timeout=4,
                                        capture_output=True, text=True, encoding="utf-8",
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except (OSError, subprocess.SubprocessError) as exc:
                messagebox.showerror(APP_TITLE, f"无法读取应用列表：{exc}", parent=dialog)
                return
            for line in result.stdout.splitlines():
                fields = line.split("\t")
                if len(fields) != 4 or fields[0] in rows or fields[0] == str(os.getpid()):
                    continue
                pid, created, executable, title = fields
                row = table.insert("", END, values=(executable, pid, title))
                rows[pid] = (created, executable)
        def select(event=None):
            selected = table.selection()
            if not selected:
                return
            pid = str(table.item(selected[0], "values")[1])
            created, executable = rows[pid]
            display = f"应用音频 · {executable} (PID {pid})"
            raw = f"应用音频 [{pid}:{created}] {executable}"
            self._application_device = (display, raw)
            values = [v for v in self.device_combo["values"] if not str(v).startswith("应用音频")]
            values.append(display)
            self.device_combo.configure(values=tuple(values))
            self.audio_device.set(display)
            self.add_log(f"应用音频：{executable}（PID {pid}）")
            dialog.destroy()
        buttons = ttk.Frame(pane)
        buttons.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        ttk.Button(buttons, text="刷新", command=reload).pack(side=LEFT)
        ttk.Button(buttons, text="取消", command=dialog.destroy).pack(side=RIGHT)
        ttk.Button(buttons, text="选择", command=select).pack(side=RIGHT, padx=(0, 8))
        table.bind("<Double-1>", select)
        table.bind("<Return>", select)
        reload()

    def _build_ui(self) -> None:
        root = ttk.Frame(self.root, padding=14)
        root.pack(fill=BOTH, expand=True)

        header = ttk.Frame(root)
        header.pack(fill="x")
        ttk.Label(header, text="电脑直播同声传译", font=("Microsoft YaHei UI", 18, "bold")).pack(side=LEFT)
        ttk.Button(header, text="打开字幕页", command=self.open_subtitle_page).pack(side=RIGHT)
        ttk.Button(header, text="Edge插件目录", command=self.open_extension_folder).pack(
            side=RIGHT, padx=(0, 8)
        )

        recognize = ttk.LabelFrame(root, text="识别与翻译", padding=10)
        recognize.pack(fill="x", pady=(12, 8))
        recognize.columnconfigure(1, weight=1)

        ttk.Label(recognize, text="音频设备").grid(row=0, column=0, sticky="w", padx=(0, 12), pady=4)
        self.device_combo = ttk.Combobox(recognize, textvariable=self.audio_device, state="readonly")
        self.device_combo.grid(row=0, column=1, sticky="ew", pady=4)
        device_buttons = ttk.Frame(recognize)
        device_buttons.grid(row=0, column=2, padx=(8, 0), pady=4)
        ttk.Button(device_buttons, text="刷新", command=self.refresh_devices).pack(side=LEFT)
        ttk.Button(device_buttons, text="测试音量", command=self.test_audio_level).pack(side=LEFT, padx=(8, 0))
        ttk.Button(device_buttons, text="选择应用…", command=self.choose_application).pack(side=LEFT, padx=(8, 0))

        ttk.Label(recognize, text="目标语言").grid(row=1, column=0, sticky="w", padx=(0, 12), pady=4)
        language_box = ttk.Frame(recognize)
        language_box.grid(row=1, column=1, sticky="ew", pady=4)
        language_box.columnconfigure(3, weight=1)
        ttk.Label(language_box, text="source").grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.source_combo = ttk.Combobox(
            language_box,
            textvariable=self.source_language,
            values=("ja", "auto", "en", "zh", "ko", "yue"),
            state="readonly",
            width=8,
        )
        self.source_combo.grid(row=0, column=1, sticky="w", padx=(0, 14))
        ttk.Label(language_box, text="target").grid(row=0, column=2, sticky="w", padx=(0, 6))
        ttk.Entry(language_box, textvariable=self.target_language).grid(row=0, column=3, sticky="ew")
        asr_box = ttk.Frame(recognize)
        asr_box.grid(row=1, column=2, sticky="e", padx=(8, 0), pady=4)
        ttk.Label(asr_box, text="ASR").pack(side=LEFT, padx=(0, 6))
        self.asr_combo = asr_combo = ttk.Combobox(
            asr_box,
            textvariable=self.asr_engine,
            values=MAIN_ENGINE_CHOICES,
            state="readonly",
            width=15,
        )
        asr_combo.pack(side=LEFT)
        asr_combo.bind("<<ComboboxSelected>>", self.update_model_controls)
        # Backup engine: a paired dropdown, never the same engine as the main.
        ttk.Label(asr_box, text="备用").pack(side=LEFT, padx=(12, 6))
        self.backup_combo = backup_combo = ttk.Combobox(
            asr_box,
            textvariable=self.asr_backup_label,
            values=engine_pairing.backup_options(self.asr_engine.get(), MAIN_ENGINE_CHOICES),
            state="readonly",
            width=13,
        )
        backup_combo.pack(side=LEFT)
        backup_combo.bind("<<ComboboxSelected>>", self.update_backup_engine)

        api_row = ttk.Frame(recognize)
        api_row.grid(row=2, column=0, columnspan=3, sticky="ew", pady=4)
        ttk.Label(api_row, text="阿里云 API Key", width=14, anchor="w").pack(side=LEFT, padx=(0, 8))
        ttk.Entry(api_row, textvariable=self.aliyun_api_key, show="*").pack(
            side=LEFT, fill="x", expand=True
        )
        ttk.Label(api_row, text="断句静音(ms)").pack(side=LEFT, padx=(14, 6))
        self.silence_entry = ttk.Entry(api_row, textvariable=self.gummy_max_end_silence, width=8)
        self.silence_entry.pack(side=LEFT)

        workspace_box = ttk.Frame(recognize)
        workspace_box.grid(row=3, column=0, columnspan=3, sticky="ew", pady=4)
        ttk.Label(workspace_box, text="Workspace ID", width=14, anchor="w").pack(side=LEFT, padx=(0, 8))
        ttk.Entry(workspace_box, textvariable=self.aliyun_workspace_id).pack(
            side=LEFT, fill="x", expand=True
        )
        ttk.Label(workspace_box, text="地域").pack(side=LEFT, padx=(14, 6))
        ttk.Combobox(
            workspace_box,
            textvariable=self.aliyun_region,
            values=("beijing", "singapore"),
            state="readonly",
            width=11,
        ).pack(side=LEFT)

        ttk.Label(recognize, text="翻译模型").grid(row=4, column=0, sticky="w", padx=(0, 12), pady=4)
        model_box = ttk.Frame(recognize)
        model_box.grid(row=4, column=1, columnspan=2, sticky="ew", pady=4)
        self.mt_combo = ttk.Combobox(
            model_box, textvariable=self.mt_model,
            values=("qwen-mt-lite", "qwen-mt-flash", "qwen-mt-plus",
                    "qwen3.8-flash", "qwen3.8-max", "deepseek-v4.1-flash-1214"),
            state="readonly", width=32,
        )
        self.mt_combo.pack(side=LEFT, fill="x", expand=True)
        ttk.Button(model_box, text="收费对比", command=self.show_model_pricing).pack(side=LEFT, padx=(8, 0))

        hotword_frame = ttk.LabelFrame(root, text="热词", padding=10)
        hotword_frame.pack(fill="x", pady=(0, 8))
        hotword_frame.columnconfigure(1, weight=1)

        ttk.Label(hotword_frame, text="内置分组").grid(row=0, column=0, sticky="w", padx=(0, 12), pady=4)
        group_box = ttk.Frame(hotword_frame)
        group_box.grid(row=0, column=1, sticky="w", pady=4)
        self.hotword_group_checks = []
        for key, label, enabled in hotword_groups.GROUPS:
            check = ttk.Checkbutton(
                group_box, text=label,
                variable=getattr(self, f"hotword_{key}"),
            )
            check.pack(side=LEFT, padx=(0, 18))
            self.hotword_group_checks.append(check)
        self.hotword_group_note = ttk.Label(group_box, text="仅内置词表生效", foreground="#6B7280")
        self.hotword_group_note.pack(side=LEFT)

        ttk.Label(
            hotword_frame, text="勾选即用；别名、ASR 提示、禁转改写自动随组带入。",
            foreground="#6B7280",
        ).grid(row=1, column=1, sticky="w", pady=(0, 4))

        ttk.Separator(hotword_frame, orient="horizontal").grid(
            row=2, column=0, columnspan=2, sticky="ew", pady=6
        )

        ttk.Label(hotword_frame, text="外部词表").grid(row=3, column=0, sticky="w", padx=(0, 12), pady=4)
        external_box = ttk.Frame(hotword_frame)
        external_box.grid(row=3, column=1, sticky="ew", pady=4)
        ttk.Entry(external_box, textvariable=self.hotwords).pack(side=LEFT, fill="x", expand=True)
        ttk.Button(external_box, text="选择", command=self.choose_hotwords).pack(side=LEFT, padx=(8, 0))
        ttk.Button(external_box, text="清除", command=lambda: self.hotwords.set("")).pack(side=LEFT, padx=(6, 0))
        self.hotword_check_button = ttk.Button(external_box, text="检查", command=self.show_hotword_editor)
        self.hotword_check_button.pack(side=LEFT, padx=(6, 0))
        ttk.Label(external_box, text="留空=内置分组", foreground="#6B7280").pack(side=LEFT, padx=(8, 0))

        subtitle = ttk.LabelFrame(root, text="字幕显示", padding=(10, 8))
        subtitle.pack(fill="x", pady=(0, 8))
        subtitle_row = ttk.Frame(subtitle)
        subtitle_row.pack(fill="x")
        for title, variable, width in (
            ("分段", self.chunk_seconds, 4),
            ("字号", self.overlay_font_size, 4),
            ("停留", self.overlay_hold_seconds, 4),
            ("端口", self.port, 5),
        ):
            ttk.Label(subtitle_row, text=title).pack(side=LEFT)
            ttk.Entry(subtitle_row, textvariable=variable, width=width).pack(side=LEFT, padx=(4, 12))
        ttk.Label(subtitle_row, text="颜色").pack(side=LEFT)
        self.color_combo = ttk.Combobox(
            subtitle_row,
            textvariable=self.overlay_color,
            values=tuple(label for label, _ in overlay_style.OVERLAY_COLOR_OPTIONS)
                   + (overlay_style.GRADIENT_LABEL,),
            state="readonly",
            width=13,
        )
        self.color_combo.pack(side=LEFT, padx=(4, 6))
        self.color_swatch = Canvas(
            subtitle_row, width=22, height=22, bd=0, highlightthickness=1,
            highlightbackground="#4A4E57", background="#0F1115",
        )
        self.color_swatch.pack(side=LEFT, padx=(0, 12))
        ttk.Label(subtitle_row, text="字体").pack(side=LEFT)
        self.font_combo = ttk.Combobox(
            subtitle_row,
            textvariable=self.overlay_font,
            values=tuple(label for label, _ in overlay_style.OVERLAY_FONT_OPTIONS),
            state="readonly",
            width=14,
        )
        self.font_combo.pack(side=LEFT, padx=(4, 0))
        ttk.Button(subtitle_row, text="背景与排版…",
                   command=self.show_layout_dialog).pack(side=LEFT, padx=(8, 0))
        ttk.Button(subtitle_row, text="描边…",
                   command=self.show_outline_dialog).pack(side=LEFT, padx=(4, 0))

        subtitle_options = ttk.Frame(subtitle)
        subtitle_options.pack(fill="x", pady=(6, 0))
        ttk.Label(subtitle_options, text="位置").pack(side=LEFT)
        ttk.Entry(subtitle_options, textvariable=self.overlay_geometry, width=24).pack(
            side=LEFT, padx=(4, 12)
        )
        ttk.Label(subtitle_options, text="模式").pack(side=LEFT)
        ttk.Combobox(
            subtitle_options, textvariable=self.overlay_mode, values=tuple(OVERLAY_MODES),
            state="readonly", width=24,
        ).pack(side=LEFT, padx=(4, 10))
        ttk.Button(subtitle_options, text="预览字幕", command=self.preview_overlay).pack(side=LEFT)
        ttk.Button(subtitle_options, text="复制透明源地址", command=self.copy_transparent_source).pack(side=LEFT, padx=(8, 0))
        ttk.Label(subtitle_options, text="预览不计费").pack(side=LEFT, padx=(8, 0))

        subtitle_checks = ttk.Frame(subtitle)
        subtitle_checks.pack(fill="x", pady=(4, 0))
        ttk.Checkbutton(subtitle_checks, text="桌面字幕", variable=self.overlay_enabled).pack(side=LEFT, padx=(0, 18))
        ttk.Checkbutton(subtitle_checks, text="显示原文", variable=self.overlay_show_source).pack(side=LEFT, padx=(0, 18))
        ttk.Checkbutton(subtitle_checks, text="启用翻译", variable=self.translate_enabled).pack(side=LEFT, padx=(0, 18))
        self.record_screen_button = ttk.Checkbutton(
            subtitle_checks, text="录制屏幕", variable=self.record_screen
        )
        self.record_screen_button.pack(side=LEFT)
        if not FFMPEG.exists():
            self.record_screen.set(False)
            self.record_screen_button.configure(state="disabled")

        extras = ttk.LabelFrame(root, text="附加功能", padding=10)
        extras.pack(fill="x", pady=(0, 8))
        self.backup_button = ttk.Checkbutton(
            extras,
            text="主 ASR 掉线时用 Paraformer 备份（默认开）",
            variable=self.asr_backup,
        )
        self.backup_button.pack(side=LEFT, padx=(0, 24))
        self.core_decision_button = ttk.Checkbutton(
            extras,
            text="低虚警模式（核心名决策，实验）",
            variable=self.core_name_decision,
        )
        self.core_decision_button.pack(side=LEFT, padx=(0, 24))
        self.chunk_commit_button = ttk.Checkbutton(
            extras,
            text="分块连续字幕（实验）",
            variable=self.chunk_commit,
        )
        self.chunk_commit_button.pack(side=LEFT, padx=(0, 24))
        self.precision_hotwords_button = ttk.Checkbutton(
            extras,
            text="极致精确热词（实验）",
            variable=self.precision_hotwords,
        )
        self.precision_hotwords_button.pack(side=LEFT, padx=(0, 24))
        self.visual_button = ttk.Checkbutton(
            extras,
            text="画面辅助（每秒约 1 张 Edge 标签页截图）",
            variable=self.visual_enabled,
        )
        self.visual_button.pack(side=LEFT)

        actions = ttk.Frame(root)
        actions.pack(fill="x", pady=(0, 10))
        self.start_button = ttk.Button(actions, text="启动同传", command=self.start)
        self.start_button.pack(side=LEFT)
        self.stop_button = ttk.Button(actions, text="停止", command=self.stop, state="disabled")
        self.stop_button.pack(side=LEFT, padx=(10, 0))
        ttk.Button(actions, text="选择工作目录", command=self.choose_work_dir).pack(side=RIGHT)

        self.work_dir = StringVar(value=str(install_root() / "runtime"))
        ttk.Label(root, textvariable=self.work_dir).pack(fill="x", pady=(0, 8))

        log_frame = ttk.LabelFrame(root, text="运行日志", padding=8)
        log_frame.pack(fill=BOTH, expand=True)
        self.log_text = ttk.Treeview(log_frame, columns=("line",), show="headings", height=10)
        self.log_text.heading("line", text="日志")
        self.log_text.column("line", width=760, anchor="w")
        self.log_text.pack(fill=BOTH, expand=True)
        self.update_model_controls()

    def show_hotword_memory(self) -> None:
        existing = getattr(self, "hotword_window", None)
        if existing is not None and existing.winfo_exists():
            existing.lift()
            return
        try:
            memory = load_memory(self.hotwords_path) if self.hotwords_path.exists() else {"enabled": True, "terms": {}, "use_builtin": True}
        except (OSError, ValueError) as exc:
            messagebox.showerror(APP_TITLE, f"无法读取热词记忆，原文件已保留：\n{exc}")
            return
        dialog = self.hotword_window = Toplevel(self.root)
        dialog.title("热词记忆 · 固定译法")
        dialog.geometry("720x520")
        dialog.minsize(640, 480)
        dialog.transient(self.root)
        enabled = BooleanVar(master=dialog, value=memory["enabled"])
        ttk.Checkbutton(dialog, text="启用热词功能", variable=enabled).pack(anchor="w", padx=14, pady=(12, 6))
        use_builtin = BooleanVar(master=dialog, value=memory["use_builtin"])
        ttk.Checkbutton(dialog, text="使用内置 PR 词表（默认启用，可叠加下方自定义词）", variable=use_builtin).pack(anchor="w", padx=14, pady=(0, 6))
        ttk.Label(dialog, text="下方只编辑自行添加的词：原词 = 固定译法。例如 山田リョウ = 山田凉\n最多 200 条自定义词；同名原词以自定义译法为准。留空保存仅清空自定义词。",
                  wraplength=660).pack(anchor="w", padx=14, pady=(0, 8))
        editor = Text(dialog, wrap="word", height=14, undo=True)
        editor.pack(fill=BOTH, expand=True, padx=14)
        editor.insert("1.0", "\n".join(f"{source} = {target}" for source, target in memory["terms"].items()))
        ttk.Label(dialog, text="安装后默认使用 PR 原词表，含人名、识别误写别名和禁写纠正。\n外部热词表优先；点击主窗口“恢复默认”可恢复内置词表＋个人记忆。\n保存后下次启动同传生效；内置词表针对日语→中文，切换语言时请检查。",
                  wraplength=660).pack(anchor="w", padx=14, pady=8)
        ttk.Label(dialog, text=f"已保存 {len(memory['terms'])} 条 · {self.hotwords_path}",
                  wraplength=660).pack(anchor="w", padx=14)
        buttons = ttk.Frame(dialog)
        buttons.pack(fill="x", padx=14, pady=12)

        def save():
            if self.is_running():
                messagebox.showwarning(APP_TITLE, "请先停止同传，再保存热词记忆。", parent=dialog)
                return
            try:
                terms = parse_hotwords(editor.get("1.0", "end-1c"))
                save_memory(self.hotwords_path, {"enabled": bool(enabled.get()), "terms": terms, "use_builtin": bool(use_builtin.get())})
            except (OSError, ValueError) as exc:
                messagebox.showerror(APP_TITLE, str(exc), parent=dialog)
                return
            self.add_log(f"热词记忆已保存：{len(terms)} 条，{'启用' if enabled.get() else '停用'}；下次启动同传生效。")
            dialog.destroy()

        ttk.Button(buttons, text="保存", command=save).pack(side=LEFT)
        ttk.Button(buttons, text="取消", command=dialog.destroy).pack(side=RIGHT)

    def show_hotword_editor(self) -> None:
        """Open a category-based editor for the hotword file actually in use."""
        existing = getattr(self, "hotword_editor_window", None)
        if existing is not None and existing.winfo_exists():
            existing.lift()
            return
        raw_path = self.hotwords.get().strip()
        path = Path(raw_path).expanduser() if raw_path else hotwords.builtin_path()
        if not path.exists():
            messagebox.showerror(APP_TITLE, f"热词表不存在：\n{path}")
            return
        try:
            config = hotwords.load(str(path))
        except hotwords.HotwordError as exc:
            messagebox.showerror(APP_TITLE, str(exc))
            return

        dialog = self.hotword_editor_window = Toplevel(self.root)
        dialog.title(f"检查热词 · {path.name}")
        dialog.geometry("940x700")
        dialog.minsize(820, 600)
        dialog.transient(self.root)

        ttk.Label(
            dialog,
            text=f"当前加载的词表：{path}\n"
                 "下面就是这个文件实际生效的内容。保存为个人词表后，下次启动同传生效。",
            wraplength=890, justify=LEFT,
        ).pack(anchor="w", padx=14, pady=(12, 8))

        notebook = ttk.Notebook(dialog)
        notebook.pack(fill=BOTH, expand=True, padx=14)

        initial = {
            "hotwords": [f"{term.source} => {term.target}" for term in config.pairs],
            "aliases": [f"{term.source} => {term.target}" for term in config.aliases],
            "asr": list(config.asr_only),
            "asr-warm": list(config.asr_warm),
            "forbidden": [f"{term.source} => {term.target}" for term in config.forbidden],
        }
        editors = {}
        for section, title, description in HOTWORD_SECTIONS:
            tab = ttk.Frame(notebook)
            notebook.add(tab, text=title)
            ttk.Label(tab, text=description, wraplength=860, justify=LEFT).pack(
                anchor="w", padx=10, pady=(8, 4)
            )
            box = ttk.Frame(tab)
            box.pack(fill=BOTH, expand=True, padx=10, pady=(0, 8))
            editor = Text(box, wrap="word", height=10, undo=True)
            scroll = ttk.Scrollbar(box, orient="vertical", command=editor.yview)
            editor.configure(yscrollcommand=scroll.set)
            editor.pack(side=LEFT, fill=BOTH, expand=True)
            scroll.pack(side=RIGHT, fill="y")
            editor.insert("1.0", "\n".join(initial[section]))
            editors[section] = editor
        self._hotword_editor_texts = editors

        footer = ttk.Frame(dialog)
        footer.pack(fill="x", padx=14, pady=(4, 12))
        status = ttk.Label(footer, text="", wraplength=600)
        status.pack(side=LEFT)

        def compose() -> str:
            lines = ["# Live Interpreter hotwords (edited in launcher)", ""]
            for section, title, description in HOTWORD_SECTIONS:
                lines.append(f"[{section}]")
                lines.append(f"# {title}：{description}")
                for raw in editors[section].get("1.0", "end-1c").splitlines():
                    entry = raw.strip()
                    if entry and not entry.startswith("#"):
                        lines.append(entry)
                lines.append("")
            return "\n".join(lines) + "\n"

        def validate(text: str):
            import tempfile

            probe = Path(tempfile.gettempdir()) / "li_hotwords_editor_check.txt"
            probe.write_text(text, encoding="utf-8")
            return hotwords.load(str(probe))

        def check() -> None:
            try:
                probe = validate(compose())
            except (OSError, ValueError, hotwords.HotwordError) as exc:
                messagebox.showerror(APP_TITLE, f"词表检查失败：\n{exc}", parent=dialog)
                return
            counts = []
            for section, title, _description in HOTWORD_SECTIONS:
                entries = [
                    line for line in editors[section].get("1.0", "end-1c").splitlines()
                    if line.strip() and not line.strip().startswith("#")
                ]
                counts.append(f"{title}：{len(entries)} 条")
            warning_text = "\n".join(probe.warnings) if probe.warnings else "无"
            messagebox.showinfo(
                "热词检查",
                "当前文件：" + str(path) + "\n\n"
                + "\n".join(counts)
                + f"\n\n解析结果：ASR {len(probe.asr_terms())} 词 / MT {len(probe.mt_terms())} 词"
                + f"\n提示：{warning_text}",
                parent=dialog,
            )

        def save_to(target: Path) -> bool:
            if self.is_running():
                messagebox.showwarning(APP_TITLE, "请先停止同传，再保存词表。", parent=dialog)
                return False
            text = compose()
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding="utf-8")
                probe = hotwords.load(str(target))
            except (OSError, ValueError, hotwords.HotwordError) as exc:
                messagebox.showerror(APP_TITLE, f"保存失败：\n{exc}", parent=dialog)
                return False
            self.hotwords.set(str(target))
            self.schedule_settings_save()
            self.add_log(
                f"热词表已保存：{target}（ASR {len(probe.asr_terms())} / MT {len(probe.mt_terms())}）；"
                "下次启动同传生效。"
            )
            for warning in probe.warnings:
                self.add_log(f"热词提示：{warning}")
            dialog.destroy()
            return True

        def save_current() -> None:
            custom = launcher_settings.app_data_dir() / "hotwords_custom.txt"
            target = Path(raw_path).expanduser() if raw_path else custom
            if target.resolve() == hotwords.builtin_path().resolve():
                target = custom
            save_to(target)

        def save_as() -> None:
            custom = launcher_settings.app_data_dir() / "hotwords_custom.txt"
            chosen = filedialog.asksaveasfilename(
                parent=dialog,
                title="保存热词表",
                initialdir=str(custom.parent),
                initialfile=custom.name,
                defaultextension=".txt",
                filetypes=[("热词表", "*.txt"), ("所有文件", "*.*")],
            )
            if chosen:
                save_to(Path(chosen))

        ttk.Button(footer, text="检查", command=check).pack(side=RIGHT, padx=(6, 0))
        ttk.Button(footer, text="取消", command=dialog.destroy).pack(side=RIGHT, padx=(6, 0))
        ttk.Button(footer, text="另存为…", command=save_as).pack(side=RIGHT, padx=(6, 0))
        ttk.Button(footer, text="保存为个人词表", command=save_current).pack(side=RIGHT)

    def choose_hotwords(self) -> None:
        chosen = filedialog.askopenfilename(title="选择外部热词表（优先于已保存记忆）",
                                          initialdir=str(install_root() / "hotwords"),
                                          filetypes=[("热词表", "*.txt *.json"), ("所有文件", "*.*")])
        if chosen:
            try:
                config = hotwords.load(chosen)
            except hotwords.HotwordError as exc:
                messagebox.showerror(APP_TITLE, str(exc))
                return
            self.hotwords.set(chosen)
            self.add_log(f"已选择外部热词表：{chosen}；优先于热词记忆，下次启动生效。")
            for warning in config.warnings:
                self.add_log(f"热词提示：{warning}")

    def update_model_controls(self, event=None) -> None:
        previous_engine = getattr(self, "_last_engine", None)
        self._last_engine = self.asr_engine.get()
        is_paraformer_mt = self.asr_engine.get() == "paraformer-mt"
        is_qwen_asr = self.asr_engine.get() == "qwen3.1-audio"
        is_local = self.asr_engine.get() == engine_pairing.LOCAL_ENGINE
        if is_paraformer_mt:
            self.aliyun_region.set("beijing")
            self.visual_enabled.set(False)
        if is_qwen_asr:
            self.visual_enabled.set(False)
        if is_local:
            # The local recogniser never sees video, but keeps cloud MT and the
            # glossary/decision stages enabled.
            self.visual_enabled.set(False)
        self.visual_button.configure(
            state="disabled" if is_paraformer_mt or is_qwen_asr or is_local else "normal")
        is_text_mt = self.asr_engine.get() in {
            "paraformer-mt", "qwen3.1-audio", engine_pairing.LOCAL_ENGINE
        }
        self.mt_combo.configure(state="readonly" if is_text_mt else "disabled")
        self.source_combo.configure(state="readonly")
        self.silence_entry.configure(state="normal")
        self.update_backup_control()
        self.refresh_backup_options()
        self.update_hotword_group_state()
        # Picking the local engine is the moment to ask for its model: doing it
        # at start() instead would leave the user staring at a stopped session.
        if (self.asr_engine.get() == engine_pairing.LOCAL_ENGINE
                and previous_engine != engine_pairing.LOCAL_ENGINE
                and self.asr_combo.get() == engine_pairing.LOCAL_ENGINE):
            self.after_idle_download()

    def selected_backup_engine(self) -> str:
        """Legal backup pairing for the current main engine ("" = none)."""
        return engine_pairing.reconcile_backup(
            self.asr_engine.get(), self.asr_backup_engine.get(), MAIN_ENGINE_CHOICES)

    def refresh_backup_options(self) -> None:
        """Rebuild the backup dropdown so it only offers legal pairings.

        Main and backup are mutually exclusive: the backup list is recomputed
        from the main engine, and an illegal stored value falls back to the
        first legal option (Paraformer) or to "none".
        """
        combo = getattr(self, "backup_combo", None)
        if combo is None:
            return
        main = self.asr_engine.get()
        options = engine_pairing.backup_options(main, MAIN_ENGINE_CHOICES)
        labels = [engine_pairing.label_of(engine) for engine in options]
        combo.configure(values=[*labels, "无"])
        wanted = engine_pairing.reconcile_backup(main, self.asr_backup_engine.get(),
                                                 MAIN_ENGINE_CHOICES)
        if wanted != self.asr_backup_engine.get():
            self.asr_backup_engine.set(wanted)
        current = engine_pairing.label_of(wanted) if wanted else "无"
        # Store display labels in ``asr_backup_label`` so ``asr_backup_engine``
        # always keeps canonical engine IDs.
        self._backup_label_map = {engine_pairing.label_of(engine): engine for engine in options}
        self._backup_label_map["无"] = ""
        if hasattr(self, "asr_backup_label"):
            self.asr_backup_label.set(current)
        else:
            combo.set(current)
        combo.configure(state="readonly" if options else "disabled")
        if not wanted and self.asr_backup.get():
            self.asr_backup.set(False)

    def update_backup_engine(self, event=None) -> None:
        """User picked a backup engine: store the id, not the label."""
        combo = getattr(self, "backup_combo", None)
        if combo is None:
            return
        label = self.asr_backup_label.get() if hasattr(self, "asr_backup_label") else combo.get()
        engine = getattr(self, "_backup_label_map", {}).get(label, "")
        if engine and engine not in engine_pairing.backup_options(
                self.asr_engine.get(), MAIN_ENGINE_CHOICES):
            engine = ""
        self.asr_backup_engine.set(engine)
        self.asr_backup.set(bool(engine))
        if engine:
            self._backup_engine_saved = engine
        self.add_log(engine_pairing.describe_pair(self.asr_engine.get(), engine))

    def update_backup_control(self) -> None:
        """Disable the backup switch when the pairing has no backup at all.

        Two cases: a public Paraformer main engine (running the same endpoint
        twice shares the failure), and the local engine as main (there is no
        second local slot, and a cloud engine as backup of a local engine has no
        hand-over path, so the option is withheld rather than offered broken).
        """
        public_para = (
            self.asr_engine.get() == "paraformer-mt"
            and not hotwords.normalize_workspace_id(self.aliyun_workspace_id.get())
        )
        options = engine_pairing.backup_options(self.asr_engine.get(), MAIN_ENGINE_CHOICES)
        if public_para or not options:
            if not self._backup_forced:
                self._backup_forced = True
                self._backup_saved = bool(self.asr_backup.get())
                self._backup_engine_saved = self.asr_backup_engine.get() or self._backup_engine_saved
            if self.asr_backup.get():
                self.asr_backup.set(False)
            self.backup_button.configure(state="disabled")
            return
        if self._backup_forced:
            self._backup_forced = False
            self.asr_backup.set(bool(self._backup_saved))
            if self._backup_engine_saved in options:
                self.asr_backup_engine.set(self._backup_engine_saved)
        self.backup_button.configure(state="normal")

    def after_idle_download(self) -> None:
        """Offer the model download once the dropdown has settled."""
        if getattr(self, "_download_prompted", False):
            return
        if self.local_asr_installed():
            return
        self._download_prompted = True
        self.root.after(120, self._prompt_local_download)

    def _prompt_local_download(self) -> None:
        try:
            if not self.offer_local_asr_download():
                self.add_log("本地识别模型未就绪：可以稍后点“启动同传”时重新下载。")
        finally:
            self._download_prompted = False

    def local_asr_installed(self) -> bool:
        """True only when the runtime *and* the weights are in place.

        In frozen builds (or when the backend uses a different Python than the
        GUI), query ``LiveInterpreterBackend --session-api schema`` instead of
        importing torch inside the GUI process or checking the wrong pyXY tag.
        """
        use_subprocess = bool(getattr(sys, "frozen", False))
        if not use_subprocess:
            try:
                use_subprocess = ENV_PYTHON.resolve() != Path(sys.executable).resolve()
            except OSError:
                use_subprocess = False
        if use_subprocess:
            try:
                proc = subprocess.run(
                    [*backend_dispatcher_prefix(), "--session-api", "schema"],
                    capture_output=True, text=True, encoding="utf-8",
                    errors="replace", env=self._child_environment(),
                    creationflags=child_creation_flags(), timeout=15,
                )
                lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
                if lines:
                    payload = json.loads(lines[-1])
                    return bool((payload.get("capabilities") or {}).get("local_engine"))
            except Exception:
                return False
            return False
        try:
            available, _ = session_config.local_engine_available()
            return bool(available)
        except Exception:
            return False

    def offer_local_asr_download(self) -> bool:
        """One confirmation, one download: runtime + weights together."""
        if self.local_asr_installed():
            return True
        confirmed = messagebox.askyesno(
            "安装本地识别引擎",
            "本地识别需要一次性下载运行环境与模型权重，总计约 330 MB。\n\n"
            "需要能访问境外网络（Hugging Face 与 PyPI）。\n"
            "下载完成后自动校验，中断可断点续传。\n\n"
            f"安装位置：{launcher_settings.app_data_dir()}\n\n"
            "现在开始安装吗？",
            icon="warning",
            default="no",
            parent=self.root,
        )
        if not confirmed:
            self.log_queue.put("已取消安装本地识别引擎；本地识别暂不可用。")
            return False
        return self.prepare_local_engine()

    def _open_download_window(self, destination: Path) -> Toplevel:
        """Progress window for the one-click local engine install.

        ``prepare_local_engine`` polls ``window.bar``/``window.status``/
        ``window.close_button``/``winfo_exists``; this is the only place those
        attributes are created, so the two must stay together.
        """
        window = Toplevel(self.root)
        window.title("安装本地识别引擎")
        window.geometry("520x190")
        window.resizable(False, False)
        window.transient(self.root)
        ttk.Label(window, text="正在下载运行环境与模型权重（约 330 MB）",
                  font=("Microsoft YaHei UI", 13, "bold")).pack(anchor="w", padx=18, pady=(16, 4))
        ttk.Label(window, text=f"安装位置：{destination}", foreground="#6B7280",
                  wraplength=480, justify=LEFT).pack(anchor="w", padx=18)
        window.bar = ttk.Progressbar(window, mode="determinate", maximum=100)
        window.bar.pack(fill="x", padx=18, pady=12)
        window.status = ttk.Label(window, text="准备中…", wraplength=480, justify=LEFT)
        window.status.pack(anchor="w", padx=18)
        window.close_button = ttk.Button(window, text="安装中…", state="disabled",
                                         command=window.destroy)
        window.close_button.pack(side="right", padx=18, pady=12)
        window.protocol("WM_DELETE_WINDOW", lambda: None)
        return window

    def prepare_local_engine(self) -> bool:
        """Run the packaged installer in a child process and mirror its progress.

        Uses ``wait_variable`` instead of ``thread.join()`` so the Tk event loop
        keeps painting the progress dialog while downloading.
        """
        window = self._open_download_window(local_asr_model_dir().parent)
        state: Dict[str, object] = {
            "done": 0, "total": 1, "stage": "准备中", "finished": False, "ok": False,
        }
        lock = threading.Lock()
        done_var = IntVar(master=self.root, value=0)

        command = [*backend_dispatcher_prefix(), "--prepare-local-engine"]
        try:
            proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    bufsize=1, text=True, encoding="utf-8",
                                    errors="replace", env=self._child_environment(),
                                    creationflags=child_creation_flags())
        except OSError as exc:
            window.destroy()
            self.log_queue.put(f"无法启动本地引擎安装：{exc}")
            return False

        def pump() -> None:
            assert proc.stdout is not None
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    message = json.loads(line)
                except json.JSONDecodeError:
                    continue
                event = message.get("event")
                with lock:
                    if event == "progress":
                        state["done"] = int(message.get("done") or 0)
                        state["total"] = max(1, int(message.get("total") or 1))
                        stage = str(message.get("stage") or "").strip()
                        if stage:
                            state["stage"] = stage
                    elif event == "error":
                        state["error"] = str(message.get("message") or "")
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            with lock:
                state["returncode"] = proc.returncode
                state["finished"] = True

        reader = threading.Thread(target=pump, name="local-engine-install", daemon=True)
        reader.start()

        def poll() -> None:
            with lock:
                done, total = int(state["done"]), int(state["total"])
                stage = str(state.get("stage") or "准备中")
                finished, error = bool(state["finished"]), str(state.get("error") or "")
                returncode = state.get("returncode")
            if window.winfo_exists():
                percent = min(100.0, 100.0 * done / total) if total > 1 else 0.0
                window.bar["value"] = percent
                if finished and error:
                    status_text = error
                elif finished:
                    status_text = "安装完成，正在验证…"
                elif total <= 1:
                    status_text = f"{stage}…"
                else:
                    status_text = (f"{stage} · {local_asr_download.human_bytes(done)} / "
                                   f"{local_asr_download.human_bytes(total)}（{percent:.0f}%）")
                window.status.configure(text=status_text)
            if not finished:
                self.root.after(150, poll)
                return
            ok = (returncode == 0) and self.local_asr_installed()
            if window.winfo_exists():
                window.bar["value"] = 100.0 if ok else window.bar["value"]
                window.status.configure(
                    text="本地识别引擎已就绪。" if ok else (error or "安装未完成，可重试续传。")
                )
                window.close_button.configure(state="normal", text="完成" if ok else "关闭")
                window.protocol("WM_DELETE_WINDOW", window.destroy)
            self.log_queue.put("本地识别引擎已就绪。" if ok
                               else f"本地识别引擎安装失败：{error or '见运行日志'}")
            with lock:
                state["ok"] = ok
            done_var.set(1)

        self.root.after(150, poll)
        self.root.wait_variable(done_var)
        reader.join(timeout=1.0)
        with lock:
            return bool(state.get("ok"))

    def show_model_pricing(self) -> Toplevel:
        previous = getattr(self, "pricing_window", None)
        if previous is not None and previous.winfo_exists():
            previous.lift()
            return previous
        dialog = self.pricing_window = Toplevel(self.root)
        dialog.title("翻译模型收费对比 · 阿里云百炼北京")
        dialog.geometry("1120x520")
        dialog.minsize(1040, 520)
        dialog.transient(self.root)
        ttk.Label(
            dialog, text="北京地域标准价 · 更新于 2026-10-25 · 适用于 Paraformer + 文本翻译模式",
        ).pack(anchor="w", padx=14, pady=(14, 6))
        ttk.Label(
            dialog, text="输入/输出单价：元/百万 Token；小时费用：元/小时。选择一行，点击“使用选中模型”。",
        ).pack(anchor="w", padx=14, pady=(0, 8))
        table = ttk.Treeview(
            dialog, columns=("model", "input", "output", "translation", "total", "total31"),
            show="headings", selectmode="browse", height=len(MT_PRICES),
        )
        for column, title, width in (
            ("model", "翻译模型", 300), ("input", "输入单价", 100),
            ("output", "输出单价", 100), ("translation", "翻译费估算/小时", 140),
            ("total", "识别 Paraformer + 翻译/小时", 180),
            ("total31", "识别 3.1 + 翻译/小时", 170),
        ):
            table.heading(column, text=title)
            table.column(column, width=width, minwidth=width, anchor="w" if column == "model" else "center")
        for index, (model, label, input_price, output_price, input_tokens, output_tokens) in enumerate(MT_PRICES):
            translation_hour = (input_tokens * input_price + output_tokens * output_price) / 1_000_000 * 3600 / 887
            table.insert("", END, iid=str(index), values=(
                label, f"{input_price:.2f}", f"{output_price:.2f}",
                f"{translation_hour:.3f}", f"{translation_hour + 0.864:.3f}",
                f"{translation_hour + 0.273:.3f}",
            ))
        current = next((str(i) for i, row in enumerate(MT_PRICES) if row[0] == self.mt_model.get()), "2")
        table.selection_set(current)
        table.focus(current)
        table.pack(fill=BOTH, expand=True, padx=14)
        asr_frame = ttk.Frame(dialog)
        asr_frame.pack(fill="x", padx=14, pady=(10, 0))
        ttk.Label(asr_frame, text="识别引擎（含 qwen-audio-3.1）").pack(anchor="w")
        asr_table = ttk.Treeview(asr_frame, columns=("engine", "price", "note"), show="headings",
                                 selectmode="browse", height=len(ASR_PRICES))
        for column, title, width in (("engine", "识别引擎", 300), ("price", "估算/小时", 120), ("note", "计费", 380)):
            asr_table.heading(column, text=title)
            asr_table.column(column, width=width, anchor="w" if column != "price" else "center")
        for index, (engine, label, price, note) in enumerate(ASR_PRICES):
            asr_table.insert("", END, iid=f"asr{index}", values=(label, f"{price:.3f}", note))
        asr_table.pack(fill="x")
        for note in (
            "统一样本：887 秒音频、9,390 输入 Token、2,008 输出 Token（上下文关闭）。",
            "小时费用仅供同 Token 比较；通用模型含上下文，实际用量可能更高。未计免费额度、缓存优惠，以阿里云账单为准。",
            "DeepSeek 忙时 08:00–22:00，闲时 22:00–次日 08:00（北京时间）；两行是同一模型，价格自动按时段生效。",
        ):
            ttk.Label(dialog, text=note, wraplength=870).pack(anchor="w", padx=14, pady=(6, 0))
        status = ttk.Label(dialog, text="应用后将切换到 Paraformer-Realtime-V2 + 选中模型（北京地域）。")
        status.pack(anchor="w", padx=14, pady=(8, 0))

        def apply_selection() -> None:
            if self.is_running():
                status.configure(text="同传运行中，请先在主窗口停止同传，再应用选中的模型。")
                return
            selected = table.selection()
            if not selected:
                return
            model = MT_PRICES[int(selected[0])][0]
            self.mt_model.set(model)
            self.asr_engine.set("paraformer-mt")
            self.update_model_controls()
            self.add_log(f"已选择 Paraformer-Realtime-V2 + {model}；点击“启动同传”后生效。")
            dialog.destroy()

        buttons = ttk.Frame(dialog)
        buttons.pack(fill="x", padx=14, pady=12)
        ttk.Button(buttons, text="查看官方价格", command=lambda: webbrowser.open(MODEL_PRICING_URL)).pack(side=LEFT)
        ttk.Button(buttons, text="关闭", command=dialog.destroy).pack(side=RIGHT)
        ttk.Button(buttons, text="使用选中模型", command=apply_selection).pack(side=RIGHT, padx=(0, 8))
        return dialog

    def refresh_devices(self) -> None:
        try:
            devices = list_audio_devices()
        except Exception as exc:
            messagebox.showerror(APP_TITLE, str(exc))
            return
        self.device_combo["values"] = devices
        application = getattr(self, "_application_device", None)
        if application and application[0] not in devices:
            devices = [*devices, application[0]]
            self.device_combo["values"] = devices
        if devices and self.audio_device.get() not in devices:
            previous = self.audio_device.get()
            preferred = LOOPBACK_LABEL if OVERLAY_MODES.get(self.overlay_mode.get()) == "alpha" else EDGE_TAB_LABEL
            self.audio_device.set(preferred if preferred in devices else devices[0])
            if previous:
                self.add_log("上次的音频设备暂不可用，已切换到可用设备。")
        self.add_log(f"检测到 {len(devices)} 个音频设备")

    def choose_work_dir(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.work_dir.get())
        if chosen:
            self.work_dir.set(chosen)

    def open_extension_folder(self) -> None:
        path = extension_dir()
        if not path.exists():
            messagebox.showerror(APP_TITLE, "Edge 插件文件不存在，请重新构建应用。")
            return
        if sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
            self.add_log("请在 Chrome/Edge 的扩展管理页开启开发者模式，并加载此解压缩目录。")
        else:
            os.startfile(path)
            self.add_log("请在 edge://extensions 开启开发人员模式，然后加载此解压缩目录。")

    def _child_environment(self) -> dict:
        """Environment for backend helper calls (no API key needed)."""
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        env["PYTHONNOUSERSITE"] = "1"
        env.setdefault("LIVE_INTERPRETER_WORK_DIR", str(self.work_dir.get() or ""))
        return env

    def current_settings(self) -> dict:
        """Collect widget values into the shared settings dict.

        The keys and their meaning are defined once in ``session_config``; this
        method only moves Tk variables into that shape.
        """
        values = {name: getattr(self, name).get() for name in session_config.STRING_KEYS
                  if hasattr(self, name)}
        values.update({name: getattr(self, name).get() for name in session_config.BOOL_KEYS
                       if hasattr(self, name)})
        return values

    def normalized_session(self) -> session_config.Normalized:
        """Validate the widgets through the one shared normaliser."""
        return session_config.normalize(self.current_settings())

    def command(self) -> list[str]:
        command_prefix = backend_command_prefix()

        normalized = self.normalized_session()
        if not normalized.ok:
            raise RuntimeError("；".join(normalized.errors))
        for note in normalized.notes:
            self.add_log(note)
        settings = normalized.settings
        engine = str(settings["asr_engine"])
        # The normaliser already coerced the engine; mirror it into the widget so
        # the UI shows what will actually run.
        if self.asr_engine.get() != engine:
            self.asr_engine.set(engine)
        self.gummy_max_end_silence.set(str(settings["gummy_max_end_silence"]))
        self.overlay_hold_seconds.set(str(settings["overlay_hold_seconds"]))
        if self.asr_backup_engine.get() != str(settings["asr_backup_engine"]):
            self.asr_backup_engine.set(str(settings["asr_backup_engine"]))
        eligibility = session_config.flag_eligibility(settings)
        if not eligibility["live_chunk"]:
            if eligibility["decision"]:
                self.add_log("当前引擎支持专名判定层；分块即时上屏与精确热词模式仅 Qwen3.1 streaming 生效。")
            else:
                self.add_log("当前引擎使用 legacy 整句字幕；低虚警/分块/精确热词仅 Qwen3.1 streaming 生效。")

        audio_arg = session_config.audio_device_argument(
            str(settings["audio_device"]), application_device=getattr(self, "_application_device", None))
        cmd = [*command_prefix, *session_config.build_backend_argv(
            normalized, audio_arg=audio_arg, hotwords_argv=self.hotwords_arguments(engine))]
        return cmd

    def hotwords_arguments(self, engine: str) -> list[str]:
        """Resolve the glossary file for this engine.

        Which engine gets ASR biasing is decided by ``session_config``; this only
        decides *which file* to hand over, because that depends on files on disk
        and on the group checkboxes.
        """
        if engine == engine_pairing.LOCAL_ENGINE:
            self.add_log("本地识别引擎：已关闭 ASR 阶段热词注入，热词表仅用于翻译与专名判定。")
        external_hotwords = self.hotwords.get().strip()
        if external_hotwords:
            resolved = Path(external_hotwords).expanduser().resolve()
            custom = hotwords.load(resolved)
            self.add_log(f"热词表：外部 {resolved}（{len(custom.pairs)} 条译名 / "
                         f"{len(custom.asr_terms())} 条识别词）")
            return ["--hotwords", str(resolved)]
        if engine not in {"paraformer-mt", "qwen3.1-audio", "gummy", engine_pairing.LOCAL_ENGINE}:
            return []
        selected_groups = self.selected_hotword_groups()
        if selected_groups:
            path, labels, grouped = self.write_selected_hotwords()
            self.add_log(f"热词表：内置分组 {labels}（{len(grouped.pairs)} 条译名 / "
                         f"{len(grouped.asr_terms())} 条识别词）")
            return ["--hotwords", str(path)]
        if self.hotwords_path.exists():
            memory = load_memory(self.hotwords_path)
            if memory["enabled"] and (memory["terms"] or memory["use_builtin"]):
                merged = hotwords.load(self.hotwords_path)
                self.add_log(f"热词表：界面记忆 {self.hotwords_path}（{len(merged.pairs)} 条译名 / "
                             f"{len(merged.asr_terms())} 条识别词）")
                return ["--hotwords-file", str(self.hotwords_path)]
            path, _, _ = self.write_selected_hotwords()
            self.add_log("热词表：未勾选内置分组，且个人记忆为空。")
            return ["--hotwords", str(path)]
        path, _, _ = self.write_selected_hotwords()
        self.add_log("热词表：未勾选内置分组，本次不加载热词。")
        return ["--hotwords", str(path)]

    def audio_test_command(self) -> list[str]:
        cmd = self.command()
        cmd.append("--test-audio")
        return cmd

    def close_preview(self) -> None:
        if self.preview_process and self.preview_process.poll() is None:
            self.preview_process.terminate()
            try:
                self.preview_process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.preview_process.kill()
        self.preview_process = None

    def copy_transparent_source(self) -> None:
        try:
            port = int(self.port.get() or "8765")
            if not 1 <= port <= 65535:
                raise ValueError
        except ValueError:
            messagebox.showerror(APP_TITLE, "端口必须是 1–65535 的整数。")
            return
        url = f"http://127.0.0.1:{port}/overlay"
        self.root.clipboard_clear()
        self.root.clipboard_append(url)
        self.add_log(f"已复制透明源：{url}；先启动同传，再添加到直播软件的浏览器/网页来源，无需 Edge 扩展或抠像。")

    def preview_overlay(self) -> None:
        if self.is_running():
            messagebox.showinfo(APP_TITLE, "同传已在运行，请直接捕获实际字幕窗口；如需预览，请先停止同传。")
            return
        try:
            self.close_preview()
            env = child_environment()
            env["LIVEINTERPRETER_SUBTITLE_APPEARANCE"] = str(self.appearance_path)
            env.pop("DASHSCOPE_API_KEY", None)
            env.pop("DASHSCOPE_WORKSPACE_ID", None)
            self.preview_process = subprocess.Popen(
                [*self.command(), "--preview-overlay"], cwd=str(app_dir()), env=env,
                stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, creationflags=child_creation_flags(),
            )
            self.add_log("已打开本地字幕预览，不采集音频、不调用模型；直播字幕窗口标题为 Live Interpreter Subtitles。")
            if OVERLAY_MODES.get(self.overlay_mode.get()) == "alpha":
                self.add_log("透明窗口：请使用支持 Alpha 的 Windows Graphics Capture；关闭色度键，旧式捕获可能显示黑底。")
        except Exception as exc:
            messagebox.showerror(APP_TITLE, str(exc))

    def test_audio_level(self) -> None:
        if not self.audio_device.get():
            messagebox.showwarning(APP_TITLE, "请先选择音频设备。")
            return
        if self.audio_device.get() == EDGE_TAB_LABEL:
            messagebox.showinfo(APP_TITLE, "请启动同传，然后在 Edge 插件中点击“翻译当前标签页”。")
            return
        self.add_log("正在测试当前设备音量，请保持视频正在播放...")
        threading.Thread(target=self.run_audio_level_test, daemon=True).start()

    def run_audio_level_test(self) -> None:
        try:
            proc = subprocess.run(
                self.audio_test_command(),
                cwd=str(app_dir()),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=child_environment(),
                creationflags=child_creation_flags(),
                timeout=20,
            )
            output = proc.stdout.strip()
            for line in output.splitlines():
                self.log_queue.put(line)
            if proc.returncode == 0:
                self.log_queue.put("当前设备有声音，可以用于同传。")
            else:
                self.log_queue.put("当前设备没有收到可用声音。请把浏览器声音路由到 VoiceMeeter 后再测。")
        except Exception as exc:
            self.log_queue.put(f"音量测试失败：{exc}")

    def is_running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def start(self) -> bool:
        if self.process and self.process.poll() is None:
            return True
        if not self.audio_device.get():
            messagebox.showwarning(APP_TITLE, "请先选择音频设备。")
            return False
        selected_engine = self.asr_engine.get()
        raw_workspace = self.aliyun_workspace_id.get().strip()
        workspace_id = hotwords.normalize_workspace_id(raw_workspace)
        if raw_workspace and not workspace_id:
            messagebox.showerror(
                APP_TITLE,
                "Workspace ID 只填 ws-...（业务空间 ID），不要填完整 URL。\n"
                "例如：https://ws-xxxx.cn-beijing.maas.aliyuncs.com/api/v1 只填 ws-xxxx。",
            )
            return False
        if workspace_id != raw_workspace:
            self.aliyun_workspace_id.set(workspace_id)
            self.add_log(f"Workspace ID 已自动规范为 {workspace_id}（只保留 ws-...）。")
        if self.audio_device.get() == EDGE_TAB_LABEL and selected_engine not in CLOUD_ENGINES:
            messagebox.showwarning(
                APP_TITLE,
                "Edge 标签页音频需要云端实时引擎。\n请选择 Paraformer、Qwen3.1 或 Gummy，"
                "程序不会偷偷切换你的引擎。",
            )
            return False
        if selected_engine in {"gummy", "paraformer-mt",
                               "qwen3.1-audio"} and not self.aliyun_api_key.get().strip():
            messagebox.showwarning(APP_TITLE, "请先填写阿里云百炼 API Key。")
            return False
        if (selected_engine == engine_pairing.LOCAL_ENGINE
                or (self.asr_backup.get()
                    and self.asr_backup_engine.get() == engine_pairing.LOCAL_ENGINE)):
            if not self.offer_local_asr_download():
                return False
            if selected_engine != engine_pairing.LOCAL_ENGINE:
                self.add_log("备用本地识别模型已就绪。")
        if selected_engine == "paraformer-mt" and self.aliyun_region.get() != "beijing":
            messagebox.showwarning(APP_TITLE, "Paraformer-Realtime-V2 仅支持北京地域，请使用北京 API Key。")
            return False
        if selected_engine == "qwen3.1-audio" and not self.aliyun_workspace_id.get().strip():
            self.add_log(
                "提示：Qwen3.1 未填 Workspace ID，将走公共域名 dashscope.aliyuncs.com；"
                "官方建议用业务空间专属域名，长连接更稳。"
            )
        backup_engine = self.selected_backup_engine()
        if backup_engine:
            self.asr_backup_engine.set(backup_engine)
            self._backup_engine_saved = backup_engine
        else:
            self.asr_backup.set(False)
        try:
            port = int(self.port.get() or "8765")
        except ValueError:
            messagebox.showerror(APP_TITLE, "端口必须是数字。")
            return False
        if self.can_connect("127.0.0.1", port):
            request = urllib.request.Request(
                f"http://127.0.0.1:{port}/shutdown",
                data=b"",
                headers={"X-Live-Interpreter": "edge-extension"},
                method="POST",
            )
            try:
                urllib.request.urlopen(request, timeout=2).close()
            except (OSError, urllib.error.HTTPError):
                messagebox.showerror(
                    APP_TITLE,
                    "端口已被旧版 Live Interpreter 占用。请关闭旧程序后再启动。",
                )
                return False
            deadline = time.time() + 5
            while self.can_connect("127.0.0.1", port) and time.time() < deadline:
                time.sleep(0.1)
            if self.can_connect("127.0.0.1", port):
                messagebox.showerror(APP_TITLE, "旧同传进程未能停止，请重新启动电脑后再试。")
                return False
        try:
            self._starting = True
            cmd = self.command()
            env = child_environment()
            env["LIVEINTERPRETER_SUBTITLE_APPEARANCE"] = str(self.appearance_path)
            if self._restart_events_path is not None:
                env["LIVEINTERPRETER_RESTART_EVENTS"] = str(self._restart_events_path)
            api_key = self.aliyun_api_key.get().strip()
            if api_key:
                env["DASHSCOPE_API_KEY"] = api_key
            workspace_id = hotwords.normalize_workspace_id(self.aliyun_workspace_id.get())
            if workspace_id:
                env["DASHSCOPE_WORKSPACE_ID"] = workspace_id
            self.close_preview()
            self.process = subprocess.Popen(
                cmd,
                cwd=str(app_dir()),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                creationflags=child_creation_flags(),
            )
            self._restart_events_path = None
        except Exception as exc:
            messagebox.showerror(APP_TITLE, str(exc))
            return False
        finally:
            self._starting = False
        self.start_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self.add_log(
            f"实际配置：ASR={self.asr_engine.get()} / MT={self.mt_model.get()} / "
            f"断句={self.gummy_max_end_silence.get()}ms / "
            f"热词={self.hotwords.get().strip() or '内置或记忆词表'}"
        )
        if self.asr_engine.get() == "qwen3.1-audio":
            self.add_log("已启动同传，正在连接 Qwen3.1 streaming ASR（分块字幕）...")
        elif self.asr_engine.get() == "gummy":
            self.add_log("已启动同传，正在连接阿里云 Gummy 实时翻译...")
        elif self.asr_engine.get() == "paraformer-mt":
            self.add_log(f"已启动 Paraformer-Realtime-V2 + {self.mt_model.get()}；仅句末翻译，日志：paraformer_mt.jsonl")
        else:
            self.add_log("已启动同传，正在加载本地模型和字幕服务...")
        threading.Thread(target=self.read_process_output, daemon=True).start()
        threading.Thread(target=self.watch_process, daemon=True).start()
        return True

    def stop(self) -> None:
        proc = self.process
        if not proc or proc.poll() is not None:
            self.set_stopped()
            return
        self.add_log("正在停止...")
        try:
            request = urllib.request.Request(
                f"http://127.0.0.1:{int(self.port.get() or '8765')}/shutdown",
                data=b"", headers={"X-Live-Interpreter": "edge-extension"}, method="POST",
            )
            urllib.request.urlopen(request, timeout=2).close()
        except Exception:
            try:
                if os.name == "nt":
                    proc.send_signal(signal.CTRL_BREAK_EVENT)
                else:
                    proc.terminate()
            except Exception:
                proc.terminate()
        deadline = time.time() + 15
        while proc.poll() is None and time.time() < deadline:
            time.sleep(0.2)
        if proc.poll() is None:
            proc.kill()
        self.set_stopped()

    def read_process_output(self) -> None:
        proc = self.process
        if not proc or not proc.stdout:
            return
        for line in proc.stdout:
            self.log_queue.put(line.rstrip())

    def watch_process(self) -> None:
        proc = self.process
        if not proc:
            return
        code = proc.wait()
        self.log_queue.put(
            f"进程已退出：{runtime_safety.describe_exit_code(code)}（代码 {code}）"
        )
        self.root.after(0, self.set_stopped)

    def drain_logs(self) -> None:
        while True:
            try:
                line = self.log_queue.get_nowait()
            except queue.Empty:
                break
            self.add_log(line)
        self.root.after(200, self.drain_logs)

    def add_log(self, line: str) -> None:
        if not line:
            return
        self.log_text.insert("", END, values=(line,))
        children = self.log_text.get_children()
        if len(children) > 300:
            self.log_text.delete(children[0])
        self.log_text.yview_moveto(1.0)

    def set_stopped(self) -> None:
        self.start_button.configure(state="normal")
        self.stop_button.configure(state="disabled")

    def open_subtitle_page(self) -> None:
        if not self.is_running() and not self.start():
            return
        threading.Thread(target=self.wait_and_open_subtitle_page, daemon=True).start()

    def wait_and_open_subtitle_page(self) -> None:
        port_text = self.port.get() or "8765"
        try:
            port = int(port_text)
        except ValueError:
            self.log_queue.put(f"端口无效：{port_text}")
            return
        self.log_queue.put(f"等待字幕页服务：http://127.0.0.1:{port}")
        deadline = time.time() + 90
        while time.time() < deadline:
            if not self.is_running():
                self.log_queue.put("同传进程未运行，字幕页无法打开。请查看上方日志。")
                return
            if self.can_connect("127.0.0.1", port):
                webbrowser.open(f"http://127.0.0.1:{port}")
                self.log_queue.put("字幕页已打开")
                return
            time.sleep(0.5)
        self.log_queue.put("等待字幕页服务超时。请确认同传进程没有报错退出。")

    @staticmethod
    def can_connect(host: str, port: int) -> bool:
        try:
            with socket.create_connection((host, port), timeout=0.5):
                return True
        except OSError:
            return False

    def on_close(self) -> None:
        if self.process and self.process.poll() is None:
            if not messagebox.askyesno(APP_TITLE, "同传仍在运行，是否停止并退出？"):
                return
            self.stop()
        if not self.save_settings():
            messagebox.showwarning(APP_TITLE, "配置未成功保存，下次启动可能需要重新填写。")
        self.close_preview()
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


if __name__ == "__main__":
    Launcher().run()




