from __future__ import annotations

import argparse
import audioop
import array
import ctypes
import datetime as _dt
import json
import logging
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import BinaryIO, Dict, Iterable, List, Optional, Tuple

import hotwords
import overlay_style
import runtime_safety
import session_config
import subtitle_lines
import subtitle_appearance
import subtitle_units


APP_AUDIO_PATTERN = re.compile(r"^应用音频 \[(\d+):(\d+)\] .+$")
ROOT = Path(__file__).resolve().parent
PROCESS_AUDIO_NAME = "ProcessAudio" if sys.platform == "darwin" else "ProcessAudio.exe"
PROCESS_AUDIO_HELPER = ROOT / "backend" / PROCESS_AUDIO_NAME
FUNASR_ROOT = Path(os.environ.get("FUNASR_ROOT", r"E:\FunAsr"))
ENV_ROOT = Path(os.environ.get("LIVE_INTERPRETER_ENV", r"E:\ANACONDA\envs\funasr_py38"))
GUMMY_WORKER = ROOT / "gummy_realtime_worker.py"
QWEN_LIVE_WORKER = ROOT / "qwen_livetranslate_worker.py"
PARAFORMER_MT_WORKER = ROOT / "paraformer_mt_worker.py"
QWEN_ASR_WORKER = ROOT / "qwen_asr_stream_worker.py"


def local_asr_model_path() -> Optional[Path]:
    """Locate the installed local recogniser archive (shared with the launcher).

    The backend is launched directly by scripts and the benchmark harness, so it
    cannot assume the Tk launcher imported anything: duplicate the lookup here
    rather than importing ``live_interpreter_launcher`` (which needs a display).
    """
    env = os.environ.get("LIVE_INTERPRETER_LOCAL_ASR_MODEL", "").strip()
    candidates = [Path(env).expanduser()] if env else []
    if sys.platform == "darwin":
        candidates.append(Path.home() / "Library" / "Application Support" / "LiveInterpreter"
                          / "models" / LOCAL_ASR_MODEL_FILENAME)
    else:
        try:
            import launcher_settings
            candidates.append(launcher_settings.app_data_dir() / "models" / LOCAL_ASR_MODEL_FILENAME)
        except Exception:
            if os.name == "nt":
                candidates.append(Path(os.environ.get("LOCALAPPDATA", "")) / "LiveInterpreter"
                                  / "models" / LOCAL_ASR_MODEL_FILENAME)
    for candidate in candidates:
        if candidate and candidate.is_file():
            return candidate
    return None
LOCAL_ASR_WORKER = ROOT / "haas_local_worker.py"
LOCAL_ASR_MODEL_FILENAME = "haas-ja-ternary.safetensors"
QWEN_ASR_MODEL = "qwen-audio-3.1-asr-flash-streaming"
QWEN_LIVE_MODELS = {
    "qwen3.5-live": "qwen3.5-livetranslate-flash-realtime",
}


def _resolve_ffmpeg() -> Path:
    if sys.platform != "darwin" and os.name == "nt":
        env_ffmpeg = ENV_ROOT / "Library" / "bin" / "ffmpeg.exe"
        if env_ffmpeg.is_file():
            return env_ffmpeg
    found = shutil.which("ffmpeg")
    if found:
        return Path(found)
    for candidate in (
        Path.home() / ".local" / "bin" / "ffmpeg",
        Path("/opt/homebrew/bin/ffmpeg"),
        Path("/usr/local/bin/ffmpeg"),
        ROOT / "tools" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg"),
        Path(sys.executable).resolve().parent.parent / "Resources" / "tools" / "ffmpeg",
    ):
        if candidate.is_file():
            return candidate
    return Path("ffmpeg")


FFMPEG = _resolve_ffmpeg()
LOOPBACK_DEVICE = "__wasapi_loopback__"
BROWSER_DEVICE = "__edge_tab_audio__"
MODEL_CACHE = FUNASR_ROOT / "models"
QWEN_MODEL = MODEL_CACHE / "Qwen" / "Qwen2___5-3B-Instruct-GPTQ-Int4"
SENSEVOICE_MODEL = MODEL_CACHE / "models" / "iic" / "SenseVoiceSmall"
VAD_MODEL = MODEL_CACHE / "models" / "iic" / "speech_fsmn_vad_zh-cn-16k-common-pytorch"
PARAFORMER_STREAMING_MODEL = (
    MODEL_CACHE
    / "models"
    / "iic"
    / "speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-online"
)
ENV_TCL = ENV_ROOT / "tcl" / "tcl8.6"
ENV_TK = ENV_ROOT / "tcl" / "tk8.6"

TAG_RE = re.compile(r"<\|[^>]+?\|>")
AUDCLNT_E_DEVICE_INVALIDATED = 0x88890004
WASAPI_RESTART_EXIT_CODE = 77
PENDING_TRANSLATION = ""
GUMMY_LANGUAGE_MAP = {
    "auto": "auto",
    "chinese": "zh",
    "中文": "zh",
    "mandarin": "zh",
    "japanese": "ja",
    "日语": "ja",
    "english": "en",
    "英语": "en",
    "korean": "ko",
    "韩语": "ko",
}


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class WAVEFORMATEX(ctypes.Structure):
    _fields_ = [
        ("wFormatTag", ctypes.c_ushort),
        ("nChannels", ctypes.c_ushort),
        ("nSamplesPerSec", ctypes.c_ulong),
        ("nAvgBytesPerSec", ctypes.c_ulong),
        ("nBlockAlign", ctypes.c_ushort),
        ("wBitsPerSample", ctypes.c_ushort),
        ("cbSize", ctypes.c_ushort),
    ]


class WasapiDeviceInvalidated(OSError):
    pass


def make_guid(value: str) -> GUID:
    return GUID.from_buffer_copy(uuid.UUID(value).bytes_le)


def com_call(obj: ctypes.c_void_p, index: int, restype, *argtypes):
    vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[index])


def check_hr(hr: int, action: str) -> None:
    if hr < 0:
        code = hr & 0xFFFFFFFF
        if code == AUDCLNT_E_DEVICE_INVALIDATED:
            raise WasapiDeviceInvalidated(f"{action} failed: HRESULT 0x{code:08X}")
        raise OSError(f"{action} failed: HRESULT 0x{code:08X}")


def configure_environment() -> None:
    os.environ.setdefault("MODELSCOPE_CACHE", str(MODEL_CACHE))
    os.environ.setdefault("HF_HOME", str(MODEL_CACHE / "huggingface"))
    os.environ.setdefault("TRANSFORMERS_CACHE", str(MODEL_CACHE / "huggingface"))
    os.environ["PYTHONIOENCODING"] = "utf-8"
    os.environ["PYTHONUTF8"] = "1"
    if not getattr(sys, "frozen", False):
        if ENV_TCL.is_dir():
            os.environ["TCL_LIBRARY"] = str(ENV_TCL)
        if ENV_TK.is_dir():
            os.environ["TK_LIBRARY"] = str(ENV_TK)
        env_bin = ENV_ROOT / "Library" / "bin"
        if env_bin.is_dir():
            os.environ["PATH"] = str(env_bin) + os.pathsep + os.environ.get("PATH", "")
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def self_command(*args: str) -> List[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, *args]
    return [sys.executable, str(Path(__file__).resolve()), *args]


def bundled_child_options() -> Dict[str, object]:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    options: Dict[str, object] = {"env": env}
    if getattr(sys, "frozen", False):
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        options["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return options


def resolve_device(device: str) -> str:
    if device != "auto":
        return device
    try:
        import torch

        return "cuda:0" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "cpu"


def run_ffmpeg(args: List[str], *, quiet: bool = False) -> subprocess.Popen:
    if not FFMPEG.exists():
        raise RuntimeError(f"FFmpeg not found: {FFMPEG}")
    stderr = subprocess.DEVNULL if quiet else None
    return subprocess.Popen([str(FFMPEG), *args], stdin=subprocess.PIPE, stderr=stderr)


def gummy_language_code(language: str) -> str:
    normalized = (language or "auto").strip()
    return GUMMY_LANGUAGE_MAP.get(normalized.lower(), normalized.lower())


def pcm_bytes_to_mono16(data: bytes, channels: int, bits: int, is_float: bool) -> bytes:
    if not data or channels <= 0:
        return b""
    out = array.array("h")
    if is_float:
        samples = array.array("f")
        samples.frombytes(data)
        frame_count = len(samples) // channels
        for frame in range(frame_count):
            value = 0.0
            base = frame * channels
            for channel in range(channels):
                value += samples[base + channel]
            value = max(-1.0, min(1.0, value / channels))
            out.append(int(value * 32767.0))
    elif bits == 16:
        samples = array.array("h")
        samples.frombytes(data)
        frame_count = len(samples) // channels
        for frame in range(frame_count):
            total = 0
            base = frame * channels
            for channel in range(channels):
                total += samples[base + channel]
            out.append(int(total / channels))
    elif bits == 32:
        samples = array.array("i")
        samples.frombytes(data)
        frame_count = len(samples) // channels
        for frame in range(frame_count):
            total = 0
            base = frame * channels
            for channel in range(channels):
                total += samples[base + channel]
            out.append(int(max(-32768, min(32767, (total / channels) / 65536))))
    else:
        raise RuntimeError(f"Unsupported WASAPI sample format: {bits}-bit")
    return out.tobytes()


def record_wasapi_loopback(
    chunks_dir: Optional[Path],
    chunk_seconds: float,
    max_chunks: Optional[int] = None,
    pcm_output: Optional[BinaryIO] = None,
) -> None:
    ole32 = ctypes.oledll.ole32
    clsid_mmdevice_enumerator = make_guid("BCDE0395-E52F-467C-8E3D-C4579291692E")
    iid_immdevice_enumerator = make_guid("A95664D2-9614-4F35-A746-DE8DB63617E6")
    iid_iaudio_client = make_guid("1CB9AD4C-DBFA-4c32-B178-C2F568A703B2")
    iid_iaudio_capture_client = make_guid("C8ADBD64-E71E-48a0-A4DE-185C395CD317")

    clsctx_all = 23
    e_render = 0
    e_multimedia = 1
    audclnt_sharemode_shared = 0
    audclnt_streamflags_loopback = 0x00020000
    audclnt_bufferflags_silent = 0x00000002

    hr = ole32.CoInitializeEx(None, 0)
    if hr not in (0, 1, 0x80010106):
        check_hr(hr, "CoInitializeEx")

    enumerator = ctypes.c_void_p()
    device = ctypes.c_void_p()
    audio_client = ctypes.c_void_p()
    capture_client = ctypes.c_void_p()
    mix_format_ptr = ctypes.POINTER(WAVEFORMATEX)()
    state = None
    chunk_index = 0

    try:
        check_hr(
            ole32.CoCreateInstance(
                ctypes.byref(clsid_mmdevice_enumerator),
                None,
                clsctx_all,
                ctypes.byref(iid_immdevice_enumerator),
                ctypes.byref(enumerator),
            ),
            "CoCreateInstance(IMMDeviceEnumerator)",
        )
        get_default = com_call(
            enumerator,
            4,
            ctypes.c_long,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_void_p),
        )
        check_hr(get_default(enumerator, e_render, e_multimedia, ctypes.byref(device)), "GetDefaultAudioEndpoint")

        activate = com_call(
            device,
            3,
            ctypes.c_long,
            ctypes.POINTER(GUID),
            ctypes.c_ulong,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        )
        check_hr(
            activate(device, ctypes.byref(iid_iaudio_client), clsctx_all, None, ctypes.byref(audio_client)),
            "IMMDevice.Activate(IAudioClient)",
        )

        get_mix_format = com_call(
            audio_client,
            8,
            ctypes.c_long,
            ctypes.POINTER(ctypes.POINTER(WAVEFORMATEX)),
        )
        check_hr(get_mix_format(audio_client, ctypes.byref(mix_format_ptr)), "IAudioClient.GetMixFormat")
        mix_format = mix_format_ptr.contents
        source_rate = int(mix_format.nSamplesPerSec)
        channels = int(mix_format.nChannels)
        bits = int(mix_format.wBitsPerSample)
        is_float = int(mix_format.wFormatTag) == 3 or bits == 32
        print(
            f"WASAPI loopback: {source_rate} Hz, {channels} ch, {bits}-bit, "
            f"{'float' if is_float else 'pcm'}",
            file=sys.stderr if pcm_output is not None else sys.stdout,
            flush=True,
        )

        initialize = com_call(
            audio_client,
            3,
            ctypes.c_long,
            ctypes.c_int,
            ctypes.c_ulong,
            ctypes.c_longlong,
            ctypes.c_longlong,
            ctypes.POINTER(WAVEFORMATEX),
            ctypes.c_void_p,
        )
        check_hr(
            initialize(
                audio_client,
                audclnt_sharemode_shared,
                audclnt_streamflags_loopback,
                10_000_000,
                0,
                mix_format_ptr,
                None,
            ),
            "IAudioClient.Initialize(loopback)",
        )

        get_service = com_call(
            audio_client,
            14,
            ctypes.c_long,
            ctypes.POINTER(GUID),
            ctypes.POINTER(ctypes.c_void_p),
        )
        check_hr(
            get_service(audio_client, ctypes.byref(iid_iaudio_capture_client), ctypes.byref(capture_client)),
            "IAudioClient.GetService(IAudioCaptureClient)",
        )

        start = com_call(audio_client, 10, ctypes.c_long)
        stop = com_call(audio_client, 11, ctypes.c_long)
        get_next_packet_size = com_call(
            capture_client,
            5,
            ctypes.c_long,
            ctypes.POINTER(ctypes.c_uint32),
        )
        get_buffer = com_call(
            capture_client,
            3,
            ctypes.c_long,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_uint32),
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_uint64),
            ctypes.POINTER(ctypes.c_uint64),
        )
        release_buffer = com_call(capture_client, 4, ctypes.c_long, ctypes.c_uint32)

        if pcm_output is None:
            if chunks_dir is None:
                raise RuntimeError("Chunk output directory is required.")
            chunks_dir.mkdir(parents=True, exist_ok=True)
        check_hr(start(audio_client), "IAudioClient.Start")
        try:
            if pcm_output is not None:
                last_pcm_write = time.monotonic()
                while True:
                    packet_size = ctypes.c_uint32()
                    check_hr(
                        get_next_packet_size(capture_client, ctypes.byref(packet_size)),
                        "GetNextPacketSize",
                    )
                    if packet_size.value == 0:
                        if time.monotonic() - last_pcm_write >= 0.1:
                            pcm_output.write(b"\x00\x00" * 1600)
                            pcm_output.flush()
                            last_pcm_write = time.monotonic()
                        time.sleep(0.005)
                        continue
                    while packet_size.value:
                        data_ptr = ctypes.c_void_p()
                        frames = ctypes.c_uint32()
                        flags = ctypes.c_ulong()
                        device_position = ctypes.c_uint64()
                        qpc_position = ctypes.c_uint64()
                        check_hr(
                            get_buffer(
                                capture_client,
                                ctypes.byref(data_ptr),
                                ctypes.byref(frames),
                                ctypes.byref(flags),
                                ctypes.byref(device_position),
                                ctypes.byref(qpc_position),
                            ),
                            "IAudioCaptureClient.GetBuffer",
                        )
                        try:
                            byte_count = int(frames.value) * int(mix_format.nBlockAlign)
                            if flags.value & audclnt_bufferflags_silent:
                                mono16 = b"\x00\x00" * int(frames.value)
                            else:
                                raw = ctypes.string_at(data_ptr, byte_count)
                                mono16 = pcm_bytes_to_mono16(raw, channels, bits, is_float)
                            converted, state = audioop.ratecv(mono16, 2, 1, source_rate, 16000, state)
                            if converted:
                                pcm_output.write(converted)
                                pcm_output.flush()
                                last_pcm_write = time.monotonic()
                        finally:
                            check_hr(release_buffer(capture_client, frames), "ReleaseBuffer")
                        check_hr(
                            get_next_packet_size(capture_client, ctypes.byref(packet_size)),
                            "GetNextPacketSize",
                        )
            else:
                while max_chunks is None or chunk_index < max_chunks:
                    output = chunks_dir / f"chunk_{chunk_index:06d}.wav"
                    deadline = time.monotonic() + chunk_seconds
                    try:
                        with wave.open(str(output), "wb") as wav:
                            wav.setnchannels(1)
                            wav.setsampwidth(2)
                            wav.setframerate(16000)
                            while time.monotonic() < deadline:
                                packet_size = ctypes.c_uint32()
                                check_hr(
                                    get_next_packet_size(capture_client, ctypes.byref(packet_size)),
                                    "GetNextPacketSize",
                                )
                                if packet_size.value == 0:
                                    time.sleep(0.01)
                                    continue
                                while packet_size.value:
                                    data_ptr = ctypes.c_void_p()
                                    frames = ctypes.c_uint32()
                                    flags = ctypes.c_ulong()
                                    device_position = ctypes.c_uint64()
                                    qpc_position = ctypes.c_uint64()
                                    check_hr(
                                        get_buffer(
                                            capture_client,
                                            ctypes.byref(data_ptr),
                                            ctypes.byref(frames),
                                            ctypes.byref(flags),
                                            ctypes.byref(device_position),
                                            ctypes.byref(qpc_position),
                                        ),
                                        "IAudioCaptureClient.GetBuffer",
                                    )
                                    try:
                                        byte_count = int(frames.value) * int(mix_format.nBlockAlign)
                                        if flags.value & audclnt_bufferflags_silent:
                                            mono16 = b"\x00\x00" * int(frames.value)
                                        else:
                                            raw = ctypes.string_at(data_ptr, byte_count)
                                            mono16 = pcm_bytes_to_mono16(raw, channels, bits, is_float)
                                        converted, state = audioop.ratecv(
                                            mono16, 2, 1, source_rate, 16000, state
                                        )
                                        if converted:
                                            wav.writeframes(converted)
                                    finally:
                                        check_hr(release_buffer(capture_client, frames), "ReleaseBuffer")
                                    check_hr(
                                        get_next_packet_size(capture_client, ctypes.byref(packet_size)),
                                        "GetNextPacketSize",
                                    )
                    except WasapiDeviceInvalidated:
                        try:
                            output.unlink(missing_ok=True)
                        except OSError:
                            pass
                        raise
                    print(f"WASAPI chunk written: {output}", flush=True)
                    chunk_index += 1
        except BrokenPipeError:
            return
        finally:
            stop(audio_client)
    finally:
        if mix_format_ptr:
            ole32.CoTaskMemFree(mix_format_ptr)
        release = lambda obj: com_call(obj, 2, ctypes.c_ulong)(obj) if obj else None
        release(capture_client)
        release(audio_client)
        release(device)
        release(enumerator)
        ole32.CoUninitialize()


def _list_avfoundation_audio_devices() -> List[Tuple[str, str]]:
    """Return [(index_str, device_name), ...] for macOS AVFoundation audio inputs."""
    if not FFMPEG.exists():
        return []
    proc = subprocess.run(
        [str(FFMPEG), "-hide_banner", "-f", "avfoundation", "-list_devices", "true", "-i", ""],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    output = proc.stdout.decode("utf-8", errors="replace")
    devices: List[Tuple[str, str]] = []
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
                devices.append((match.group(1), match.group(2).strip()))
    return devices


def _resolve_avfoundation_audio_spec(audio_device: str) -> str:
    """Resolve an AVFoundation device name or index into ffmpeg `-i :<index>` spec."""
    text = str(audio_device or "").strip()
    if text.startswith(":"):
        return text
    if re.fullmatch(r"\d+", text):
        return f":{text}"
    m = re.match(r"^\[(\d+)\]\s*", text)
    if m:
        return f":{m.group(1)}"
    for index, name in _list_avfoundation_audio_devices():
        if name == text or name.lower() == text.lower():
            return f":{index}"
    return f":{text}"


def list_devices() -> int:
    if sys.platform == "darwin":
        print("macOS audio devices detected:\n")
        print("  --audio-device \"__wasapi_loopback__\"  (macOS 系统声音 / CoreAudio Process Tap)")
        for index, name in _list_avfoundation_audio_devices():
            print(f"  [{index}] {name}")
        return 0
    print("DirectShow devices detected by FFmpeg:\n")
    proc = subprocess.run(
        [str(FFMPEG), "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    output = proc.stdout.decode("utf-8", errors="replace")
    print(output)
    print("Use an audio device exactly as shown, for example:")
    print('  --audio-device "VoiceMeeter Output (VB-Audio VoiceMeeter VAIO)"')
    return 0


class State:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.events: List[Dict[str, object]] = []
        self.status = "starting"
        self.reconnecting_since: Optional[float] = None
        saved = os.environ.pop("LIVEINTERPRETER_RESTART_EVENTS", "").strip()
        if saved:
            try:
                records = json.loads(Path(saved).read_text(encoding="utf-8"))
                now = time.monotonic()
                for record in records[-100:] if isinstance(records, list) else []:
                    if not isinstance(record, dict) or not record.get("final"):
                        continue
                    item = dict(record)
                    item["final"] = True
                    item["updated_at"] = now
                    item["finalized_at"] = now
                    self.events.append(item)
                Path(saved).unlink(missing_ok=True)
            except (OSError, ValueError):
                pass

    def begin_reconnect(self) -> None:
        with self.lock:
            if self.reconnecting_since is None:
                self.reconnecting_since = time.monotonic()

    def finish_reconnect(self) -> None:
        with self.lock:
            if self.reconnecting_since is None:
                return
            now = time.monotonic()
            pause = now - self.reconnecting_since
            for item in self.events:
                item["updated_at"] = float(item["updated_at"]) + pause
                if item.get("finalized_at") is not None:
                    item["finalized_at"] = float(item["finalized_at"]) + pause
                elif not item.get("final"):
                    # A lost session cannot finish its last partial sentence.
                    item["final"] = True
                    item["finalized_at"] = now
            self.reconnecting_since = None

    def set_status(self, status: str) -> None:
        with self.lock:
            if self.reconnecting_since is not None and status.startswith("listening"):
                return
            self.status = status

    def add_event(self, source: str, translated: str, chunk: str) -> None:
        now = time.monotonic()
        item = {
            "time": _dt.datetime.now().strftime("%H:%M:%S"),
            "source": source,
            "translated": translated,
            "chunk": chunk,
            "final": False,
            "updated_at": now,
            "created_at": now,
            "finalized_at": None,
        }
        with self.lock:
            self.events.append(item)
            self.events = self.events[-80:]

    def update_event(self, chunk: str, translated: str) -> None:
        with self.lock:
            for item in reversed(self.events):
                if item.get("chunk") == chunk:
                    now = time.monotonic()
                    item["translated"] = translated
                    item["time"] = _dt.datetime.now().strftime("%H:%M:%S")
                    item["updated_at"] = now
                    item["final"] = True
                    item["finalized_at"] = now
                    return

    def upsert_event(
        self,
        chunk: str,
        source: Optional[str] = None,
        translated: Optional[str] = None,
        final: Optional[bool] = None,
        source_fallback: Optional[bool] = None,
    ) -> None:
        with self.lock:
            now = time.monotonic()
            item = next((event for event in reversed(self.events) if event.get("chunk") == chunk), None)
            if item is None:
                item = {
                    "time": _dt.datetime.now().strftime("%H:%M:%S"),
                    "source": source or "",
                    "translated": translated or "",
                    "chunk": chunk,
                    "final": bool(final),
                    "source_fallback": bool(source_fallback),
                    "updated_at": now,
                    "created_at": now,
                    "finalized_at": now if final else None,
                }
                self.events.append(item)
                self.events = self.events[-80:]
                return
            if source is not None:
                item["source"] = source
            if translated is not None:
                item["translated"] = translated
            if source_fallback is not None:
                item["source_fallback"] = bool(source_fallback)
            if final:
                item["final"] = True
                item["finalized_at"] = now
            item["time"] = _dt.datetime.now().strftime("%H:%M:%S")
            item["updated_at"] = now

    def snapshot(self) -> Dict[str, object]:
        with self.lock:
            return {
                "service": "live-interpreter",
                "api_version": 2,
                "status": self.status,
                "monotonic_now": self.reconnecting_since if self.reconnecting_since is not None else time.monotonic(),
                "reconnecting": self.reconnecting_since is not None,
                "events": [dict(item) for item in self.events],
            }

    def clear_events(self) -> None:
        with self.lock:
            self.events.clear()

    def latest_event(self) -> Optional[Dict[str, object]]:
        with self.lock:
            return self.events[-1] if self.events else None


class BrowserAudioInput:
    def __init__(self) -> None:
        self.frames: "queue.Queue[bytes]" = queue.Queue(maxsize=256)
        self.active = threading.Event()

    def start(self) -> None:
        self.discard_pending()
        self.active.set()

    def discard_pending(self) -> None:
        while True:
            try:
                self.frames.get_nowait()
            except queue.Empty:
                break

    def stop(self) -> None:
        self.active.clear()

    def push(self, frame: bytes) -> bool:
        if not self.active.is_set() or not frame:
            return False
        try:
            self.frames.put_nowait(frame)
        except queue.Full:
            try:
                self.frames.get_nowait()
            except queue.Empty:
                pass
            self.frames.put_nowait(frame)
        return True

    def read(self, timeout: float = 0.5) -> bytes:
        try:
            return self.frames.get(timeout=timeout)
        except queue.Empty:
            return b""


class PcmStream:
    """Long-lived 16 kHz PCM source that survives cloud-worker reconnects.

    A reader thread drains the capture process into a bounded queue.  When the
    worker restarts, the queue still holds the last few seconds of speech, so a
    reconnect does not silently drop the sentence being spoken.
    """

    def __init__(self, audio_device: str, max_frames: int = 50) -> None:
        self.audio_device = audio_device
        self.frames: "queue.Queue[bytes]" = queue.Queue(maxsize=max(5, int(max_frames)))
        self.proc: Optional[subprocess.Popen] = None
        self.reader: Optional[threading.Thread] = None
        self.stderr_reader: Optional[threading.Thread] = None
        self.stop_event = threading.Event()
        self.lock = threading.Lock()

    def start(self) -> None:
        self.stop_event.clear()
        self.proc = start_pcm_audio_capture(self.audio_device)
        self.reader = threading.Thread(target=self._read_loop, args=(self.proc,), daemon=True)
        self.reader.start()
        self.stderr_reader = threading.Thread(
            target=forward_binary_stderr, args=(self.proc, "audio"), daemon=True
        )
        self.stderr_reader.start()

    def _read_loop(self, proc: subprocess.Popen) -> None:
        if not proc.stdout:
            return
        try:
            while not self.stop_event.is_set():
                frame = proc.stdout.read(3200)
                if not frame:
                    break
                try:
                    self.frames.put_nowait(frame)
                except queue.Full:
                    try:
                        self.frames.get_nowait()
                    except queue.Empty:
                        pass
                    try:
                        self.frames.put_nowait(frame)
                    except queue.Full:
                        pass
        finally:
            try:
                if proc.stdout:
                    proc.stdout.close()
            except Exception:
                pass

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def read(self, timeout: float = 0.5) -> bytes:
        try:
            return self.frames.get(timeout=timeout)
        except queue.Empty:
            return b""

    def restart(self) -> None:
        self.stop()
        self.start()

    def stop(self) -> None:
        self.stop_event.set()
        proc, self.proc = self.proc, None
        if proc is not None:
            stop_process(proc, pcm_input=False)
        if self.reader is not None and self.reader is not threading.current_thread():
            self.reader.join(timeout=1)
        if self.stderr_reader is not None and self.stderr_reader is not threading.current_thread():
            self.stderr_reader.join(timeout=1)
        self.reader = None
        self.stderr_reader = None


class BrowserVisualInput:
    def __init__(self, path: Path, enabled: bool) -> None:
        self.path = path
        self.enabled = enabled
        self.active = threading.Event()

    def start(self) -> None:
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass
        if self.enabled:
            self.active.set()

    def stop(self) -> None:
        self.active.clear()

    def push(self, frame: bytes) -> bool:
        if not self.active.is_set() or not frame:
            return False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_bytes(frame)
        os.replace(str(temporary), str(self.path))
        return True


def is_pending_translation(text: str) -> bool:
    normalized = str(text or "").strip().lower()
    return not normalized or normalized in {"翻译中...", "translating...", "缈昏瘧涓?.."}


def compose_live_subtitles(
    events: List[Dict[str, object]],
    minimum_events: int,
    maximum_events: int,
    hold_seconds: float,
    maximum_chars: int,
    now: Optional[float] = None,
) -> Tuple[str, str]:
    current_time = time.monotonic() if now is None else now
    minimum_events = max(1, minimum_events)
    maximum_events = max(minimum_events, maximum_events)
    candidates = [
        item
        for item in events
        if str(item.get("source", "")).strip() or str(item.get("translated", "")).strip()
    ]
    selected: List[Dict[str, object]] = []
    for item in reversed(candidates):
        finalized_at = item.get("finalized_at")
        age = current_time - float(finalized_at) if finalized_at is not None else 0.0
        must_keep = (
            len(selected) < minimum_events
            or not bool(item.get("final"))
            or age < hold_seconds
        )
        if must_keep and len(selected) < maximum_events:
            selected.append(item)
        elif len(selected) >= minimum_events:
            break
    selected.reverse()

    translated_parts = [
        str(item.get("translated", "")).strip()
        for item in selected
        if str(item.get("translated", "")).strip()
        and not is_pending_translation(str(item.get("translated", "")))
    ]
    source_parts = [
        str(item.get("source", "")).strip()
        for item in selected[-2:]
        if str(item.get("source", "")).strip()
    ]
    while len("\n".join(translated_parts)) > maximum_chars and len(translated_parts) > minimum_events:
        translated_parts.pop(0)
    # Short consecutive lines read like broken sentences on screen.  Merge a
    # short line into the previous paragraph even when it already ends with a
    # sentence mark: ASR/MT punctuates every fragment, so requiring an
    # unpunctuated tail made this loop a no-op (the 2026-11 fragmentation bug).
    # A long, properly ended line still starts a new paragraph.
    sentence_end = ("。", "！", "？", "!", "?")
    if len(translated_parts) >= 2:
        merged: List[str] = [translated_parts[0]]
        for part in translated_parts[1:]:
            previous = merged[-1]
            previous_body = previous.rstrip("。！？!?，,、 ")
            if not previous_body:
                merged[-1] = part
            elif len(previous_body) >= 14 and previous.endswith(sentence_end):
                merged.append(part)
            else:
                merged[-1] = previous_body + "，" + part.lstrip("，,、 ")
        translated = "\n".join(merged)
    elif translated_parts:
        translated = translated_parts[0]
    else:
        translated = ""
    source = "\n".join(source_parts)
    # Never echo the Japanese transcript as the main subtitle while a
    # translation is pending: users read it as a broken translation that later
    # "refreshes" into Chinese.  The source is only returned separately for the
    # optional CC line.
    return translated, source


def compose_live_units(
    events: List[Dict[str, object]],
    rows: int = 4,
    hold_seconds: float = 10.0,
    maximum_chars: int = 360,
    now: Optional[float] = None,
    merge_short_chars: int = 4,
    pending_dots: bool = True,
    allow_source: bool = False,
) -> List[Dict[str, object]]:
    """Sentence units for the alpha scrolling subtitle window.

    One translated event == one unit.  Units come back oldest -> newest and
    each one carries its latest text, so a late revision of the same
    sentence_id replaces that unit's text in place (the row order does not
    change).  Pending/empty translations are skipped.

    This is a *rolling* view: finished units are not removed by elapsed time.
    They stay on screen until newer units push them out of the row/character
    budget, so a long pending sentence cannot blank the history the viewer was
    still reading.  ``rows`` only bounds how much history is worth returning.
    """
    current_time = time.monotonic() if now is None else now
    rows = max(1, int(rows))
    # Kept for signature compatibility; the rolling view no longer expires
    # finished units by wall-clock age.
    max_units = max(rows + 12, 20)
    maximum_chars = max(1, int(maximum_chars))
    candidates: List[Dict[str, object]] = []
    for item in events:
        translated = str(item.get("translated", "")).strip()
        item_allow_source = allow_source or bool(item.get("source_fallback"))
        if item_allow_source and (not translated or is_pending_translation(translated)):
            # Zero-cost mode or offline translation fallback: keep the overlay
            # readable with the recognised source text instead of going blank.
            fallback = str(item.get("source", "")).strip()
            if fallback and not is_pending_translation(fallback):
                item = dict(item)
                item["translated"] = fallback
                translated = fallback
        if not translated or is_pending_translation(translated):
            continue
        if subtitle_units.contains_kana(translated) and not item_allow_source:
            # Defensive: never let a raw Japanese/draft line reach the 4-row view.
            continue
        candidates.append(item)
    selected: List[Dict[str, object]] = []
    for item in reversed(candidates):
        selected.append(item)
        if len(selected) >= max_units:
            break
    selected.reverse()
    # Character budget: drop the oldest units first, never cut a unit.
    total = sum(len(str(unit.get("translated", ""))) for unit in selected)
    while len(selected) > 1 and total > maximum_chars:
        total -= len(str(selected.pop(0).get("translated", "")))
    units: List[Dict[str, object]] = []
    for item in selected:
        units.append({
            "key": str(item.get("chunk") or item.get("sentence_id") or ""),
            "text": str(item.get("translated", "")).strip(),
            "final": bool(item.get("final")),
            "finalized_at": item.get("finalized_at"),
        })
    units = _merge_short_units(units, merge_short_chars)
    if pending_dots:
        pending = _newest_pending_source(events)
        if pending is not None:
            dots = _pending_dots(pending, current_time, maximum_chars)
            if units:
                units[-1]["heartbeat"] = dots
            else:
                units.append({"key": "__heartbeat__", "text": "", "final": False,
                              "heartbeat": dots, "finalized_at": None})
    return units


def _newest_pending_source(events: List[Dict[str, object]]) -> Optional[Dict[str, object]]:
    """Newest event that has Japanese source but no Chinese translation yet."""
    for item in reversed(events):
        source = str(item.get("source", "")).strip()
        translated = str(item.get("translated", "")).strip()
        if source and (not translated or is_pending_translation(translated)):
            return item
    return None


def _pending_dots(item: Dict[str, object], now: float,
                  maximum_chars: int) -> int:
    started = float(item.get("created_at") or item.get("updated_at") or now)
    # Heartbeat: one dot per second, capped by the available right margin.
    return max(1, min(int(max(0.0, now - started)) + 1,
                      max(1, min(int(maximum_chars), 30))))


def _merge_short_units(units: List[Dict[str, object]],
                       threshold: int) -> List[Dict[str, object]]:
    """Fold very short final VAD fragments into a neighbouring full sentence.

    A three-character VAD fragment of filler ("呃。", "嗯？") must not consume
    a whole row and push a real sentence away.  Only final units are merged;
    the live draft must keep updating in place.
    """
    limit = max(0, int(threshold))
    if limit <= 0 or not units:
        return units
    merged: List[Dict[str, object]] = []
    pending: Optional[Dict[str, object]] = None
    punctuation = "。！？!?，,、 \t\n"
    for unit in units:
        text = str(unit.get("text") or "").strip()
        core = text.strip(punctuation)
        short = bool(unit.get("final")) and 0 < len(core) <= limit
        if short:
            if merged and bool(merged[-1].get("final")):
                previous = merged[-1]
                previous["text"] = str(previous.get("text") or "") + text
                previous["finalized_at"] = max(
                    float(previous.get("finalized_at") or 0.0),
                    float(unit.get("finalized_at") or 0.0))
            else:
                pending = ({**unit} if pending is None else
                           {**pending, "text": str(pending.get("text") or "") + text})
            continue
        if pending is not None:
            unit = {**unit, "text": str(pending.get("text") or "") + str(unit.get("text") or "")}
            pending = None
        merged.append(unit)
    if pending is not None:
        merged.append(pending)
    return merged


def make_handler(
    state: State,
    browser_audio: BrowserAudioInput,
    stop_event: Optional[threading.Event] = None,
    browser_visual: Optional[BrowserVisualInput] = None,
    overlay_args: Optional[argparse.Namespace] = None,
):
    appearance_path = subtitle_appearance.path_from_env()
    if appearance_path is None and overlay_args is not None:
        candidate = Path(getattr(overlay_args, "appearance_file", "") or
                         (Path(getattr(overlay_args, "work_dir", ROOT)) /
                          subtitle_appearance.FILENAME)).expanduser()
        appearance_path = candidate
    appearance_state = subtitle_appearance.LiveAppearance(appearance_path)
    class Handler(BaseHTTPRequestHandler):
        def respond(self, status: int, body: bytes = b"") -> None:
            self.send_response(status)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if body:
                self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            appearance = appearance_state.refresh()
            fallback_color = getattr(overlay_args, "overlay_color", "#FFFFFF")
            fallback_style = getattr(overlay_args, "overlay_style", "solid")
            fallback_font = getattr(overlay_args, "overlay_font", "")
            fallback_font_size = max(15, getattr(overlay_args, "overlay_font_size", 32))
            fallback_hold_seconds = getattr(overlay_args, "overlay_hold_seconds", 8)
            fallback_show_source = bool(getattr(overlay_args, "overlay_show_source", True))
            if path == "/overlay-state":
                resolved = overlay_style.resolve_overlay_appearance(
                    appearance,
                    explicit_keys=appearance_state.explicit_keys,
                    fallback_color=fallback_color,
                    fallback_style=fallback_style,
                    fallback_font=fallback_font,
                    fallback_font_size=fallback_font_size,
                    fallback_hold_seconds=fallback_hold_seconds,
                    fallback_show_source=fallback_show_source,
                    default_opacity=0,
                )
                snapshot = state.snapshot()
                now = float(snapshot["monotonic_now"])
                text, source = compose_live_subtitles(
                    snapshot["events"], getattr(overlay_args, "overlay_live_events", 3),
                    getattr(overlay_args, "overlay_live_max_events", 6),
                    int(resolved["hold_seconds"]),
                    getattr(overlay_args, "overlay_live_max_chars", 360), now=now,
                )
                allow_source = str(getattr(overlay_args, "translation_engine", "qwen") or "qwen") == "none"
                unit_rows = max(1, int(getattr(overlay_args, "overlay_rows", 4)))
                hold_secs = int(resolved["hold_seconds"])
                unit_objs = compose_live_units(
                    snapshot["events"], unit_rows, hold_secs,
                    getattr(overlay_args, "overlay_live_max_chars", 360), now=now,
                    merge_short_chars=int(getattr(overlay_args, "overlay_merge_short_chars", 4)),
                    pending_dots=False, allow_source=allow_source,
                )
                # Cap /overlay units to recent rows and drop expired finals so
                # OBS Browser Sources never accumulate up to 20 stale sentences.
                active_units = [
                    u for u in unit_objs
                    if str(u.get("text") or "").strip()
                    and (not bool(u.get("final")) or hold_secs <= 0
                         or u.get("finalized_at") is None
                         or (now - float(u.get("finalized_at"))) <= hold_secs)
                ]
                if not active_units and not text:
                    units = []
                else:
                    units = [str(u.get("text") or "") for u in active_units[-unit_rows:]]
                body = json.dumps({
                    "text": text,
                    "units": units,
                    "source": source if bool(resolved["show_source"]) else "",
                    "font": resolved["font"],
                    "font_size": resolved["font_size"],
                    "color": resolved["color"],
                    "history_color": resolved["history_color"],
                    "history_gradient": resolved["history_gradient"],
                    "history_transparency": resolved["history_transparency"],
                    "stroke": resolved["stroke"],
                    "outer_rim": resolved["outer_rim"],
                    "style": resolved["style"],
                    "gradient": resolved["gradient"],
                    "custom_outline": resolved["custom_outline"],
                    "has_accent": resolved["has_accent"],
                    "outer_stroke_width": resolved["outer_stroke_width"],
                    "accent_stroke_width": resolved["accent_stroke_width"],
                    "appearance": resolved,
                }, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path.startswith("/events"):
                resolved = overlay_style.resolve_overlay_appearance(
                    appearance,
                    explicit_keys=appearance_state.explicit_keys,
                    fallback_color=fallback_color,
                    fallback_style=fallback_style,
                    fallback_font=fallback_font,
                    fallback_font_size=fallback_font_size,
                    fallback_hold_seconds=fallback_hold_seconds,
                    fallback_show_source=fallback_show_source,
                    default_opacity=None,
                )
                snapshot = state.snapshot()
                snapshot["visual_enabled"] = bool(browser_visual and browser_visual.enabled)
                snapshot["browser_audio_enabled"] = bool(
                    overlay_args is not None
                    and getattr(overlay_args, "audio_device", "") == BROWSER_DEVICE)
                snapshot["appearance"] = resolved
                body = json.dumps(snapshot, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            body = (TRANSPARENT_OVERLAY_PAGE if path == "/overlay" else HTML_PAGE).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:  # noqa: N802
            if self.headers.get("X-Live-Interpreter") not in {"edge-extension", "session-supervisor"}:
                self.respond(403)
                return
            if self.path == "/audio/start":
                state.clear_events()
                browser_audio.start()
                if browser_visual:
                    browser_visual.start()
                state.set_status("waiting for Edge tab audio")
                self.respond(204)
                return
            if self.path == "/audio/stop":
                browser_audio.stop()
                if browser_visual:
                    browser_visual.stop()
                state.set_status("Edge tab audio stopped")
                self.respond(204)
                return
            if self.path == "/shutdown" and stop_event is not None:
                stop_event.set()
                state.set_status("stopping")
                self.respond(204)
                return
            if self.path not in {"/audio", "/visual"}:
                self.respond(404)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self.respond(400)
                return
            maximum = 512000 if self.path == "/visual" else 131072
            if length <= 0 or length > maximum or (self.path == "/audio" and length % 2):
                self.respond(413)
                return
            frame = self.rfile.read(length)
            if self.path == "/visual":
                if not frame.startswith(b"\xff\xd8") or not frame.endswith(b"\xff\xd9"):
                    self.respond(415)
                    return
                if browser_visual and browser_visual.push(frame):
                    self.respond(204)
                else:
                    self.respond(409)
                return
            if not browser_audio.push(frame):
                self.respond(409)
                return
            state.set_status("listening (Edge tab audio)")
            self.respond(204)

        def log_message(self, fmt: str, *args: object) -> None:
            return

    return Handler


TRANSPARENT_OVERLAY_PAGE = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>Live Interpreter Transparent Subtitles</title>
<style>
html,body { margin:0; width:100%; height:100%; overflow:hidden; background:transparent !important; }
body { color:#FFFFFF; font-family:"PingFang SC","Microsoft YaHei UI","Microsoft YaHei","Hiragino Sans GB","Segoe UI",sans-serif; }
main { position:absolute; left:16px; right:16px; bottom:16px; box-sizing:border-box; text-align:var(--li-align,center); }
.subtitles { display:inline-block; vertical-align:bottom; max-width:100%; box-sizing:border-box;
  text-align:var(--li-align,center); padding:4px 8px; border-radius:var(--li-radius,12px); }
.subtitles:not(.has-text) { display:none; }
.subtitles.has-text.has-bg { background-color:var(--li-bg,transparent); padding:10px 18px; }
.subtitles.by-line.has-text.has-bg { background-color:transparent; padding:4px 8px; }
.caption-content { font-family:var(--li-font,"PingFang SC","Microsoft YaHei UI","Microsoft YaHei",sans-serif);
  width:var(--li-layout-width,100%); margin-left:var(--li-layout-left,0%);
  transform:scaleX(var(--li-scale,1)); transform-origin:var(--li-origin,center);
  letter-spacing:var(--li-spacing,0px); }
#source { font-size:var(--li-source-size,20px); color:var(--li-source-color,#D0D0D0); line-height:1.38;
  margin-bottom:10px; white-space:pre-wrap; overflow-wrap:anywhere;
  text-shadow:-1px -1px 1px #08080C,1px -1px 1px #08080C,-1px 1px 1px #08080C,1px 1px 1px #08080C,0 2px 4px rgba(0,0,0,.65); }
#source:empty { display:none; }
#translation { display:flex; flex-direction:column; gap:6px; }
.line { display:grid; color:var(--li-history,#9E9E9E); font-size:var(--li-font-size,32px);
  font-weight:400; line-height:1.38; white-space:pre-wrap; overflow-wrap:anywhere; }
.line.current { color:var(--li-color,#FFFFFF); font-weight:700; }
.line-bg-layer, .line-ink-stack { grid-area:1 / 1; min-width:0; }
.line-ink-stack { display:grid; }
.line:not(.current) .line-ink-stack { opacity:var(--li-history-opacity,1); }
.paint-layer { grid-area:1 / 1; min-width:0; }
/* 3-layer stack (outer dark rim -> optional member outline -> crisp fill) matches
   native Windows GDI+ and macOS CoreGraphics without depending on paint-order. */
.paint-layer.rim-layer .ink { color:transparent; -webkit-text-stroke:var(--li-rim,0px transparent);
  text-shadow:var(--li-shadow,2px 3px 0 rgba(0,0,0,.33)); }
.paint-layer.accent-layer .ink { color:transparent; -webkit-text-stroke:var(--li-accent,0px transparent); }
.paint-layer.fill-layer .ink { -webkit-text-stroke:0 transparent; }
.subtitles.by-line.has-bg .line-bg-layer .ink,
.subtitles.by-line.has-bg .paint-layer .ink { border-radius:var(--li-line-radius,8px); padding:2px 10px;
  -webkit-box-decoration-break:clone; box-decoration-break:clone; }
.subtitles.by-line.has-bg .line-bg-layer .ink { background:var(--li-bg,transparent); color:transparent; }
.subtitles.by-line.has-bg .paint-layer .ink { background:transparent; }
.subtitles.square, .subtitles.square .line-bg-layer .ink, .subtitles.square .paint-layer .ink { border-radius:0; }
.line.current.use-gradient .fill-layer .glyph {
  background:linear-gradient(180deg,#FF7788 0%,#FF7788 30%,#BB7DA3 50%,#0AAAF0 100%);
  -webkit-background-clip:text; background-clip:text; color:transparent;
  -webkit-box-decoration-break:clone; box-decoration-break:clone; }
.line:not(.current).use-gradient .fill-layer .glyph {
  background:linear-gradient(180deg,#9E4A54 0%,#9E4A54 30%,#744D65 50%,#066995 100%);
  -webkit-background-clip:text; background-clip:text; color:transparent;
  -webkit-box-decoration-break:clone; box-decoration-break:clone; }
</style></head><body><main id="stage"><div class="subtitles" id="subtitles"><div class="caption-content" id="content"><div id="source"></div><div id="translation"></div></div></div></main>
<script>
const stage=document.getElementById('stage'), subtitles=document.getElementById('subtitles'), translation=document.getElementById('translation'), source=document.getElementById('source');
let lastFrame='';
function buildLine(text, isCurrent, useAccent, useGradient, separateBg) {
  const line=document.createElement('div');
  line.className=(isCurrent?'line current':'line')+(useGradient?' use-gradient':'');
  if (separateBg) {
    const bgLayer=document.createElement('div');
    bgLayer.className='line-bg-layer';
    bgLayer.setAttribute('aria-hidden','true');
    const bgInk=document.createElement('span');
    bgInk.className='ink';
    bgInk.textContent=text;
    bgLayer.appendChild(bgInk);
    line.appendChild(bgLayer);
  }
  const stack=document.createElement('div');
  stack.className='line-ink-stack';
  const roles=useAccent?['rim-layer','accent-layer','fill-layer']:['rim-layer','fill-layer'];
  for (const role of roles) {
    const layer=document.createElement('div');
    layer.className='paint-layer '+role;
    if (role!=='fill-layer') layer.setAttribute('aria-hidden','true');
    const ink=document.createElement('span');
    ink.className='ink';
    if (role==='fill-layer') {
      const glyph=document.createElement('span');
      glyph.className='glyph';
      glyph.textContent=text;
      ink.appendChild(glyph);
    } else {
      ink.textContent=text;
    }
    layer.appendChild(ink);
    stack.appendChild(layer);
  }
  line.appendChild(stack);
  return line;
}
async function refresh() {
  try {
    const response=await fetch('/overlay-state',{cache:'no-store'});
    if (!response.ok) throw new Error('disconnected');
    const frame=await response.text();
    if (frame === lastFrame) return;
    lastFrame=frame;
    const data=JSON.parse(frame);
    const a=data.appearance || {};
    const fontSize=Math.max(15, Number(data.font_size || a.overlay_font_size || 32));
    const factor=Math.max(0, Math.min(2.5, Number(a.outline_percent ?? 100) / 100));
    const themeW=Math.max(1, fontSize * 0.0526);
    const rimW=Math.max(0.5, fontSize * 0.0263);
    const gradientCurrent=Boolean(data.gradient) && !a.caption_ink;
    const gradientHistory=typeof data.history_gradient==='boolean' ? data.history_gradient : (Boolean(data.gradient) && !a.history_ink);
    const customOutline=Boolean(data.custom_outline || a.outline_color);
    const hasAccent=typeof data.has_accent==='boolean' ? data.has_accent : (data.style==='normal' && !data.gradient && !customOutline);
    const outerRim=data.outer_rim || (customOutline ? (a.outline_color || data.stroke) : '#08080C') || '#08080C';
    const accentColor=data.stroke || a.overlay_color || outerRim;
    const outerStrokePx=typeof data.outer_stroke_width==='number' ? data.outer_stroke_width : (2 * (themeW + rimW) * factor);
    const accentStrokePx=typeof data.accent_stroke_width==='number' ? data.accent_stroke_width : (hasAccent ? 2 * themeW * factor : 0);
    const fillColor=a.caption_ink || data.color || '#FFFFFF';
    const historyColor=a.history_ink || data.history_color || '#9E9E9E';
    const historyOpacity=Math.max(0, Math.min(1, 1 - Number(data.history_transparency ?? a.history_transparency ?? 0) / 100));
    const bgHex=/^#[0-9a-f]{6}$/i.test(a.caption_background||'') ? a.caption_background : '#1A1A1E';
    const opacity=Math.max(0, Math.min(100, Number(a.caption_opacity ?? 0)));
    const bgRgba=opacity>0 ? (bgHex + Math.round(opacity * 2.55).toString(16).padStart(2,'0')) : 'transparent';
    const align=a.caption_align || 'center';
    const corners=a.caption_corners==='square' ? 'square' : 'round';
    const presentation=a.caption_presentation==='lines' ? 'lines' : 'card';
    const separateBg=opacity > 0 && presentation === 'lines';
    const scale=Math.max(0.5, Math.min(1.8, (Number(a.caption_width) || 100) / 100));
    const spacing=(Number(a.caption_spacing) || 0) / scale;
    const fontName=data.font || a.overlay_font || a.font || '';
    const rawUnits=Array.isArray(data.units) && data.units.length ? data.units.filter(Boolean) : (data.text || '').split(/\r?\n/).filter(Boolean);
    const rawSource=data.source || '';
    const useAccent=hasAccent && accentStrokePx > 0;

    stage.style.setProperty('--li-align', align);
    subtitles.style.setProperty('--li-font-size', fontSize+'px');
    subtitles.style.setProperty('--li-source-size', Math.max(13, Math.round(fontSize*0.65))+'px');
    subtitles.style.setProperty('--li-align', align);
    subtitles.style.setProperty('--li-origin', align);
    subtitles.style.setProperty('--li-bg', bgRgba);
    subtitles.style.setProperty('--li-radius', corners==='square'?'0':'12px');
    subtitles.style.setProperty('--li-line-radius', corners==='square'?'0':'8px');
    subtitles.style.setProperty('--li-layout-width', (100/scale)+'%');
    const layoutLeft = align === 'left' ? '0%' : (align === 'right' ? (100 - 100/scale)+'%' : ((100 - 100/scale)/2)+'%');
    subtitles.style.setProperty('--li-layout-left', layoutLeft);
    subtitles.style.setProperty('--li-scale', String(scale));
    subtitles.style.setProperty('--li-spacing', spacing.toFixed(2)+'px');
    subtitles.style.setProperty('--li-color', fillColor);
    subtitles.style.setProperty('--li-history', historyColor);
    subtitles.style.setProperty('--li-history-opacity', historyOpacity.toFixed(3));
    subtitles.style.setProperty('--li-source-color', a.caption_ink ? historyColor : '#D0D0D0');
    subtitles.style.setProperty('--li-rim', outerStrokePx > 0 ? (outerStrokePx.toFixed(2)+'px '+outerRim) : '0px transparent');
    subtitles.style.setProperty('--li-accent', useAccent ? (accentStrokePx.toFixed(2)+'px '+accentColor) : '0px transparent');
    subtitles.style.setProperty('--li-shadow', '2px 3px 0 rgba(0,0,0,.33)');
    if (fontName) {
      subtitles.style.setProperty('--li-font', JSON.stringify(fontName)+',"PingFang SC","Microsoft YaHei UI","Microsoft YaHei",sans-serif');
    }
    subtitles.classList.toggle('square', corners==='square');
    subtitles.classList.toggle('by-line', presentation==='lines');
    subtitles.classList.toggle('has-bg', opacity > 0);
    source.textContent=rawSource;
    subtitles.classList.toggle('has-text', rawUnits.length > 0 || Boolean(rawSource));
    if (!rawUnits.length) {
      translation.textContent='';
    } else {
      const frag=document.createDocumentFragment();
      rawUnits.forEach((lineText, idx) => {
        const isCurrent=idx === rawUnits.length - 1;
        frag.appendChild(buildLine(lineText, isCurrent, useAccent, isCurrent ? gradientCurrent : gradientHistory, separateBg));
      });
      translation.replaceChildren(frag);
    }
  } catch (error) {
    lastFrame='';
    translation.textContent='';
    source.textContent='';
    subtitles.classList.remove('has-text');
  } finally {
    setTimeout(refresh,100);
  }
}
refresh();
</script></body></html>"""


HTML_PAGE = r"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Live Interpreter</title>
  <style>
    :root {
      color-scheme: dark;
      font-family: "Segoe UI", "Microsoft YaHei", Arial, sans-serif;
      background: #101418;
      color: #f4f7fa;
    }
    body {
      margin: 0;
      min-height: 100vh;
      background: #101418;
    }
    header {
      position: sticky;
      top: 0;
      padding: 14px 20px;
      background: rgba(16, 20, 24, .92);
      border-bottom: 1px solid #28323b;
      backdrop-filter: blur(10px);
      display: flex;
      justify-content: space-between;
      gap: 16px;
      align-items: center;
    }
    h1 {
      margin: 0;
      font-size: 18px;
      font-weight: 650;
    }
    #status {
      color: #9fb2c6;
      font-size: 13px;
    }
    main {
      max-width: 1300px;
      margin: 0 auto;
      padding: 18px 20px 60px;
    }
    .event {
      border-bottom: 1px solid #27323b;
      padding: 16px 0;
    }
    .meta {
      color: #8ba1b7;
      font-size: 12px;
      margin-bottom: 8px;
    }
    .translated {
      font-size: clamp(28px, 5vw, 58px);
      line-height: 1.18;
      font-weight: 760;
      overflow-wrap: anywhere;
    }
    .source {
      margin-top: 8px;
      color: #b9c6d2;
      font-size: clamp(16px, 2.2vw, 24px);
      line-height: 1.35;
      overflow-wrap: anywhere;
    }
    .empty {
      color: #93a6b7;
      margin-top: 20vh;
      text-align: center;
    }
  </style>
</head>
<body>
  <header>
    <h1>Live Interpreter</h1>
    <div id="status">connecting</div>
  </header>
  <main id="events"><div class="empty">等待识别结果</div></main>
  <script>
    const eventsEl = document.getElementById("events");
    const statusEl = document.getElementById("status");

    function escapeHtml(value) {
      return String(value).replace(/[&<>"']/g, ch => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
      }[ch]));
    }

    async function refresh() {
      try {
        const res = await fetch("/events?ts=" + Date.now());
        const data = await res.json();
        statusEl.textContent = data.status;
        if (!data.events.length) return;
        const showSource = !data.appearance || data.appearance.show_source !== false;
        const items = data.events.slice().reverse().filter(item => showSource || (item.translated && item.translated.trim()));
        if (!items.length) {
          eventsEl.innerHTML = '<div class="empty">等待翻译结果</div>';
          return;
        }
        eventsEl.innerHTML = items.map(item => `
          <section class="event">
            <div class="meta">${escapeHtml(item.time)} · ${escapeHtml(item.chunk)}</div>
            <div class="translated">${escapeHtml(item.translated || item.source)}</div>
            ${showSource && item.source ? `<div class="source">${escapeHtml(item.source)}</div>` : ""}
          </section>
        `).join("");
      } catch (err) {
        statusEl.textContent = "browser disconnected";
      }
    }

    refresh();
    setInterval(refresh, 700);
  </script>
</body>
</html>
"""


def parse_geometry(value: str) -> Tuple[int, int, int, int]:
    match = re.fullmatch(r"(\d+)x(\d+)([+-]\d+)([+-]\d+)", value.strip())
    if not match:
        raise argparse.ArgumentTypeError("Expected geometry like 1100x220+120+720")
    width, height, x, y = match.groups()
    return int(width), int(height), int(x), int(y)


def widen_overlay_geometry(width: int, height: int, x: int, y: int,
                           scale: float = 1.2,
                           screen_width: Optional[int] = None,
                           screen_x: int = 0,
                           ) -> Tuple[int, int, int, int]:
    """Widen the overlay around its centre, clamping to the virtual desktop.

    ``screen_x`` is normally ``winfo_vrootx()``.  It lets a window on a monitor
    left of / above the primary monitor keep its negative coordinates instead of
    being forced back to (0, 0).
    """
    new_width = max(480, int(round(max(1, width) * max(1.0, float(scale)))))
    if screen_width is not None and screen_width > 0:
        new_width = min(new_width, max(480, int(screen_width) - 40))
    new_x = int(round(x - (new_width - width) / 2))
    if screen_width is not None and screen_width > 0:
        left = int(screen_x)
        right = left + int(screen_width) - new_width
        new_x = max(left, min(new_x, right))
    else:
        new_x = max(int(screen_x), new_x)
    return new_width, int(height), new_x, int(y)


def resize_geometry(
    mode: str,
    x: int,
    y: int,
    width: int,
    height: int,
    dx: int,
    dy: int,
    min_width: int = 480,
    min_height: int = 180,
) -> Tuple[int, int, int, int]:
    next_x, next_y, next_width, next_height = x, y, width, height
    if "w" in mode:
        next_x, next_width = x + dx, width - dx
    elif "e" in mode:
        next_width = width + dx
    if "n" in mode:
        next_y, next_height = y + dy, height - dy
    elif "s" in mode:
        next_height = height + dy
    if next_width < min_width:
        next_x = x + width - min_width if "w" in mode else x
        next_width = min_width
    if next_height < min_height:
        next_y = y + height - min_height if "n" in mode else y
        next_height = min_height
    return next_x, next_y, next_width, next_height


def visibility_progress(visible: bool, changed_at: float, now: float, duration: float = 0.15) -> float:
    elapsed = min(1.0, max(0.0, (now - changed_at) / duration))
    return elapsed if visible else 1.0 - elapsed


def subtitle_spacing(linespace: int) -> Tuple[int, int]:
    line_height = max(25, round(linespace * 1.35))
    return line_height, max(9, round(line_height * 0.2))


def load_overlay_geometry(path: Path, fallback: Tuple[int, int, int, int]) -> Tuple[int, int, int, int]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        geometry = tuple(data[key] for key in ("width", "height", "x", "y"))
        if all(type(value) is int for value in geometry) and geometry[0] >= 480 and geometry[1] >= 180:
            return geometry
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return fallback


def save_overlay_geometry(path: Path, geometry: Tuple[int, int, int, int]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(dict(zip(("width", "height", "x", "y"), geometry))), encoding="utf-8")
        os.replace(temporary, path)
    except OSError as exc:
        print(f"Could not save subtitle window position: {exc}", file=sys.stderr, flush=True)


def configure_subtitle_window(root, args: argparse.Namespace, geometry: Tuple[int, int, int, int]) -> str:
    from tkinter import TclError

    background = "#010203"
    width, height, x, y = geometry
    root.title("Live Interpreter Overlay")
    root.overrideredirect(True)
    root.geometry(f"{width}x{height}{x:+d}{y:+d}")
    root.minsize(480, 180)
    root.configure(bg=background)
    root.attributes("-topmost", True)
    root.attributes("-alpha", args.overlay_alpha)
    try:
        root.wm_attributes("-transparentcolor", background)
    except TclError:
        pass
    return background


def run_subtitle_mainloop(root, work_dir: Path, stop_event: threading.Event) -> None:
    """A failed Tk callback must not leave a paid cloud session running unseen."""
    import traceback

    failures = []
    previous_handler = root.report_callback_exception

    def callback_failed(kind, error, trace):
        failures.append(error)
        stop_event.set()
        detail = "".join(traceback.format_exception(kind, error, trace))
        message = f"Subtitle window failed; stopping translation.\n{detail}"
        print(message, file=sys.stderr, flush=True)
        try:
            work_dir.mkdir(parents=True, exist_ok=True)
            with (work_dir / "overlay_error.log").open("a", encoding="utf-8") as stream:
                stream.write(f"{_dt.datetime.now().isoformat()} {message}\n")
        except OSError:
            pass  # The stderr copy still reaches the launcher when the directory is unwritable.
        finally:
            root.destroy()

    root.report_callback_exception = callback_failed
    try:
        root.mainloop()
    finally:
        root.report_callback_exception = previous_handler
    if failures:
        raise failures[0]


def draw_outlined_text(
    canvas,
    x_pos: float,
    y_pos: float,
    value: str,
    font,
    fill: str,
    outline: Optional[str] = None,
    theme: float = 1.0,
    rim: float = 0.5,
    mode: str = "normal",
) -> None:
    """Draw one line with a dark rim + optional member colour outline.

    Tk has no text stroke, so the outline is approximated by drawing the same
    text on a ring of offsets.  The fill is drawn last.  ``light`` mode uses a
    black outline directly around the coloured fill (no inner white line).
    """
    canvas.create_text(x_pos + 2, y_pos + 3, text=value, fill="#202024", font=font, anchor="nw")
    if mode in {"light", "default", "gradient"}:
        for offset_x, offset_y in overlay_style.ring_offsets(theme + rim, 16):
            canvas.create_text(x_pos + offset_x, y_pos + offset_y, text=value,
                               fill=overlay_style.DARK_RIM, font=font, anchor="nw")
    elif outline:
        for offset_x, offset_y in overlay_style.ring_offsets(theme + rim, 16):
            canvas.create_text(x_pos + offset_x, y_pos + offset_y, text=value,
                               fill=overlay_style.DARK_RIM, font=font, anchor="nw")
        for offset_x, offset_y in overlay_style.ring_offsets(theme, 16):
            canvas.create_text(x_pos + offset_x, y_pos + offset_y, text=value,
                               fill=outline, font=font, anchor="nw")
    else:
        for offset_x, offset_y in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            canvas.create_text(x_pos + offset_x, y_pos + offset_y, text=value,
                               fill="#0B0C0E", font=font, anchor="nw")
    canvas.create_text(x_pos, y_pos, text=value, fill=fill, font=font, anchor="nw")


def run_overlay_window(args: argparse.Namespace, state: State, stop_event: threading.Event) -> None:
    if args.overlay_window_mode == "alpha" or sys.platform == "darwin":
        from alpha_subtitle_window import run_alpha_subtitle_window
        run_alpha_subtitle_window(args, state, stop_event)
        return
    import tkinter as tk
    from tkinter import font as tkfont

    geometry_path = args.work_dir / "overlay_window.json"
    had_saved_geometry = geometry_path.exists()
    width, height, x, y = load_overlay_geometry(geometry_path, args.overlay_geometry)
    width_marker = args.work_dir / "overlay_width_25pct_v2"
    if not width_marker.exists():
        if had_saved_geometry or width < 1350:
            width, height, x, y = widen_overlay_geometry(
                width, height, x, y,
                scale=float(getattr(args, "overlay_width_scale", 1.25)),
            )
            save_overlay_geometry(geometry_path, (width, height, x, y))
        try:
            width_marker.write_text("1", encoding="utf-8")
        except OSError:
            pass
    drag_offset = {"x": None, "y": None}
    resize_state = {
        "mode": "",
        "pointer_x": 0,
        "pointer_y": 0,
        "x": x,
        "y": y,
        "width": width,
        "height": height,
    }
    pointer_state = {"x": 0, "y": 0, "moved": False, "controls_were_visible": False}
    last_rendered = {"text": ""}
    display_state = {"count": 0, "translated": "", "source": "", "updated_at": 0.0}
    now = time.monotonic()
    ui_state = {
        "show_source": bool(args.overlay_show_source),
        "locked": False,
        "expanded": False,
        "restore_height": height,
        "controls_visible": False,
        "controls_changed_at": now - 0.15,
        "controls_deadline": 0.0,
        "toolbar_hover": False,
        "hover": "",
        "pressed": "",
        "sentence_count": 0,
        "fade_started": 0.0,
        "empty_since": now,
        "had_text": False,
        "status": "",
        "status_changed_at": now,
    }
    button_bounds: Dict[str, Tuple[int, int, int, int]] = {}
    panel_radius = 8

    root = tk.Tk()
    transparent_color = configure_subtitle_window(root, args, (width, height, x, y))

    canvas = tk.Canvas(root, bg=transparent_color, bd=0, highlightthickness=0)
    canvas.pack(fill="both", expand=True)
    subtitle_font = tkfont.Font(family=args.overlay_font, size=-max(15, args.overlay_font_size), weight="bold")
    history_font = tkfont.Font(family=args.overlay_font, size=-max(15, args.overlay_font_size), weight="normal")
    source_font = tkfont.Font(family=args.overlay_font, size=-13, weight="normal")
    toolbar_font = tkfont.Font(family=args.overlay_font, size=-12, weight="normal")
    icon_font = tkfont.Font(family="Segoe UI Symbol", size=-16, weight="normal")
    subtitle_line_height, subtitle_sentence_gap = subtitle_spacing(subtitle_font.metrics("linespace"))
    source_line_height = max(20, source_font.metrics("linespace") + 2)
    geometry_save_timer = None

    def persist_geometry() -> None:
        nonlocal geometry_save_timer
        geometry_save_timer = None
        save_overlay_geometry(geometry_path, (root.winfo_width(), root.winfo_height(), root.winfo_x(), root.winfo_y()))

    def window_configured(event: tk.Event) -> None:
        nonlocal geometry_save_timer
        if event.widget is not root:
            return
        if geometry_save_timer is not None:
            root.after_cancel(geometry_save_timer)
        geometry_save_timer = root.after(150, persist_geometry)

    root.bind("<Configure>", window_configured)

    def rounded_rect(x1: int, y1: int, x2: int, y2: int, radius: int, **kwargs) -> int:
        points = [
            x1 + radius, y1,
            x2 - radius, y1,
            x2, y1,
            x2, y1 + radius,
            x2, y2 - radius,
            x2, y2,
            x2 - radius, y2,
            x1 + radius, y2,
            x1, y2,
            x1, y2 - radius,
            x1, y1 + radius,
            x1, y1,
        ]
        return canvas.create_polygon(points, smooth=True, splinesteps=12, **kwargs)

    def wrap_pixels(text: str, font: tkfont.Font, max_width: int) -> List[str]:
        lines: List[str] = []
        for paragraph in text.splitlines() or [text]:
            tokens = re.findall(r"\S+\s*|\s+", paragraph)
            current = ""
            for token in tokens:
                if font.measure(token) > max_width:
                    for char in token:
                        if current and font.measure(current + char) > max_width:
                            lines.append(current.rstrip())
                            current = ""
                        current += char
                elif current and font.measure(current + token) > max_width:
                    lines.append(current.rstrip())
                    current = token.lstrip()
                else:
                    current += token
            if current.strip() or not lines:
                lines.append(current.rstrip())
        return lines

    def mix_color(start: str, end: str, progress: float) -> str:
        values = []
        for index in (1, 3, 5):
            first = int(start[index : index + 2], 16)
            last = int(end[index : index + 2], 16)
            values.append(round(first + (last - first) * progress))
        return "#" + "".join(f"{value:02x}" for value in values)

    def hit_test(x_pos: int, y_pos: int) -> str:
        for name, (x1, y1, x2, y2) in button_bounds.items():
            if x1 <= x_pos <= x2 and y1 <= y_pos <= y2:
                return name
        return ""

    def resize_mode(x_pos: int, y_pos: int) -> str:
        edge = 12
        west = x_pos <= edge
        east = x_pos >= canvas.winfo_width() - edge
        north = y_pos <= edge
        south = y_pos >= canvas.winfo_height() - edge
        return (
            ("n" if north else "s" if south else "")
            + ("w" if west else "e" if east else "")
        )

    def invalidate() -> None:
        last_rendered["text"] = ""

    def show_controls() -> None:
        current = time.monotonic()
        if not ui_state["controls_visible"]:
            ui_state["controls_visible"] = True
            ui_state["controls_changed_at"] = current
        ui_state["controls_deadline"] = current + 4.0
        invalidate()

    def hide_controls(event: Optional[tk.Event] = None) -> None:
        if ui_state["controls_visible"]:
            ui_state["controls_visible"] = False
            ui_state["controls_changed_at"] = time.monotonic()
            ui_state["hover"] = ""
            ui_state["pressed"] = ""
            invalidate()

    def close_overlay(event: Optional[tk.Event] = None) -> None:
        persist_geometry()
        stop_event.set()
        state.set_status("stopping")
        root.destroy()

    def toggle_expand() -> None:
        current_width = root.winfo_width()
        current_x = root.winfo_x()
        current_y = root.winfo_y()
        if ui_state["expanded"]:
            next_height = int(ui_state["restore_height"])
        else:
            ui_state["restore_height"] = root.winfo_height()
            next_height = max(400, root.winfo_height())
        ui_state["expanded"] = not bool(ui_state["expanded"])
        root.geometry(f"{current_width}x{next_height}{current_x:+d}{current_y:+d}")
        invalidate()

    def run_action(name: str) -> None:
        if name == "close":
            close_overlay()
        elif name == "expand":
            toggle_expand()
        elif name == "lock":
            ui_state["locked"] = not bool(ui_state["locked"])
            invalidate()
        elif name == "cc":
            ui_state["show_source"] = not bool(ui_state["show_source"])
            invalidate()
        if name != "close":
            show_controls()

    def begin_pointer(event: tk.Event) -> None:
        controls_were_visible = bool(ui_state["controls_visible"])
        pointer_state.update(
            x=event.x_root,
            y=event.y_root,
            moved=False,
            controls_were_visible=controls_were_visible,
        )
        show_controls()
        name = hit_test(event.x, event.y) if controls_were_visible else ""
        if name:
            ui_state["pressed"] = name
            invalidate()
            return
        mode = resize_mode(event.x, event.y)
        if not ui_state["locked"] and mode:
            resize_state.update(
                mode=mode,
                pointer_x=event.x_root,
                pointer_y=event.y_root,
                x=root.winfo_x(),
                y=root.winfo_y(),
                width=root.winfo_width(),
                height=root.winfo_height(),
            )
            return
        if not ui_state["locked"]:
            drag_offset["x"] = event.x_root - root.winfo_x()
            drag_offset["y"] = event.y_root - root.winfo_y()

    def move_pointer(event: tk.Event) -> None:
        if abs(event.x_root - int(pointer_state["x"])) > 3 or abs(event.y_root - int(pointer_state["y"])) > 3:
            pointer_state["moved"] = True
        if resize_state["mode"] or drag_offset.get("x") is not None:
            show_controls()
        if resize_state["mode"]:
            next_x, next_y, next_width, next_height = resize_geometry(
                str(resize_state["mode"]),
                int(resize_state["x"]),
                int(resize_state["y"]),
                int(resize_state["width"]),
                int(resize_state["height"]),
                event.x_root - int(resize_state["pointer_x"]),
                event.y_root - int(resize_state["pointer_y"]),
            )
            root.geometry(f"{next_width}x{next_height}{next_x:+d}{next_y:+d}")
            return
        if drag_offset.get("x") is not None and not ui_state["pressed"] and not ui_state["locked"]:
            next_x = event.x_root - int(drag_offset["x"])
            next_y = event.y_root - int(drag_offset["y"])
            root.geometry(f"{next_x:+d}{next_y:+d}")

    def hover_pointer(event: tk.Event) -> None:
        ui_state["toolbar_hover"] = bool(ui_state["controls_visible"] and event.y <= 52)
        if ui_state["toolbar_hover"]:
            ui_state["controls_deadline"] = time.monotonic() + 4.0
        name = hit_test(event.x, event.y) if ui_state["controls_visible"] else ""
        if name != ui_state["hover"]:
            ui_state["hover"] = name
            invalidate()
        if name:
            canvas.configure(cursor="hand2")
        elif not ui_state["locked"] and resize_mode(event.x, event.y):
            cursors = {
                "n": "size_ns",
                "s": "size_ns",
                "e": "size_we",
                "w": "size_we",
                "nw": "size_nw_se",
                "se": "size_nw_se",
                "ne": "size_ne_sw",
                "sw": "size_ne_sw",
            }
            canvas.configure(cursor=cursors[resize_mode(event.x, event.y)])
        elif not ui_state["locked"]:
            canvas.configure(cursor="fleur")
        else:
            canvas.configure(cursor="arrow")

    def end_pointer(event: tk.Event) -> None:
        pressed = str(ui_state["pressed"])
        moved = bool(pointer_state["moved"])
        controls_were_visible = bool(pointer_state["controls_were_visible"])
        ui_state["pressed"] = ""
        resize_state["mode"] = ""
        drag_offset["x"] = None
        drag_offset["y"] = None
        if pressed and hit_test(event.x, event.y) == pressed:
            run_action(pressed)
        elif not moved and controls_were_visible:
            hide_controls()
        if moved:
            persist_geometry()
        invalidate()

    def leave_pointer(event: tk.Event) -> None:
        ui_state["hover"] = ""
        ui_state["toolbar_hover"] = False
        invalidate()

    def status_view(status: str) -> Tuple[str, str]:
        lowered = status.lower()
        if "error" in lowered or "failed" in lowered:
            return "连接异常", "#E56A6A"
        if "reconnect" in lowered or "changed" in lowered:
            return "正在重连", "#D9A441"
        if "no audible" in lowered or "waiting" in lowered or "starting" in lowered:
            return "等待声音", "#9AA1AA"
        if "stopping" in lowered:
            return "正在停止", "#9AA1AA"
        return "正在监听", "#63B58A"

    def draw_text(
        text: str,
        source: str,
        status: str,
        fade_progress: float,
        control_progress: float,
        current_time: float,
        max_visible_lines: Optional[int] = None,
    ) -> None:
        canvas.delete("all")
        button_bounds.clear()
        current_width = max(canvas.winfo_width(), 1)
        current_height = max(canvas.winfo_height(), 1)
        panel_x1, panel_y1 = 7, 7
        panel_x2, panel_y2 = current_width - 9, current_height - 10
        toolbar_height = 40
        content_x = panel_x1 + 20
        content_width = max(300, panel_x2 - content_x - 20)
        content_top = panel_y1 + toolbar_height + 14
        content_bottom = max(content_top + 25, panel_y2 - 18)
        subtitle_theme, subtitle_rim = overlay_style.outline_widths(max(15, args.overlay_font_size))
        subtitle_color = overlay_style.normalize(getattr(args, "overlay_color", "#FFFFFF"))
        gradient_mode = getattr(args, "overlay_style", "solid") == "gradient"
        subtitle_mode = "gradient" if gradient_mode else overlay_style.color_style(subtitle_color)
        subtitle_outline = overlay_style.outline_color(subtitle_color)
        # Past lines are the same hue in a darker shade (white turns grey), so
        # old and new are told apart by colour as well as by weight.
        subtitle_history = overlay_style.fill_color(subtitle_color, history=True)

        def outlined_line(x_pos: int, y_pos: int, value: str, font: tkfont.Font, fill: str,
                          outline: Optional[str] = None) -> None:
            draw_outlined_text(canvas, x_pos, y_pos, value, font, fill, outline,
                               subtitle_theme, subtitle_rim, subtitle_mode)

        if control_progress > 0.0:
            toolbar_bottom = panel_y1 + toolbar_height
            control_fill = mix_color(transparent_color, "#141619", control_progress)
            control_shadow = mix_color(transparent_color, "#070809", control_progress)
            control_border = mix_color(transparent_color, "#44484F", control_progress)
            control_text = mix_color(transparent_color, "#E7E9EC", control_progress)
            control_muted = mix_color(transparent_color, "#969DA6", control_progress)
            rounded_rect(panel_x1 + 2, panel_y1 + 3, panel_x2 + 2, toolbar_bottom + 3, panel_radius, fill=control_shadow, outline="")
            rounded_rect(panel_x1, panel_y1, panel_x2, toolbar_bottom, panel_radius, fill=control_fill, outline=control_border, width=1)
            rounded_rect(panel_x1, panel_y1, panel_x2, panel_y2, panel_radius, fill="", outline=control_border, width=1)

            globe_x, globe_y = panel_x1 + 20, panel_y1 + 20
            canvas.create_oval(globe_x - 7, globe_y - 7, globe_x + 7, globe_y + 7, outline=control_text, width=1)
            canvas.create_arc(globe_x - 4, globe_y - 7, globe_x + 4, globe_y + 7, start=90, extent=180, style="arc", outline=control_text)
            canvas.create_arc(globe_x - 4, globe_y - 7, globe_x + 4, globe_y + 7, start=270, extent=180, style="arc", outline=control_text)
            canvas.create_line(globe_x - 6, globe_y, globe_x + 6, globe_y, fill=control_text)
            target_label = "中文" if str(args.target_language).lower() in {"chinese", "zh", "中文"} else str(args.target_language)
            canvas.create_text(globe_x + 14, globe_y, text=f"翻译为：{target_label}", fill=control_text, font=toolbar_font, anchor="w")

            cc_x1 = globe_x + 122
            cc_x2 = cc_x1 + 72
            if ui_state["controls_visible"]:
                button_bounds["cc"] = (cc_x1, panel_y1 + 5, cc_x2, panel_y1 + 35)
            if ui_state["hover"] == "cc" or ui_state["pressed"] == "cc":
                rounded_rect(cc_x1, panel_y1 + 6, cc_x2, panel_y1 + 34, 6, fill=mix_color(transparent_color, "#2A2D31", control_progress), outline="")
            cc_active = "#F0F2F4" if ui_state["show_source"] else "#757C85"
            canvas.create_text(cc_x1 + 8, globe_y, text="CC", fill=mix_color(transparent_color, cc_active, control_progress), font=toolbar_font, anchor="w")
            canvas.create_text(cc_x1 + 34, globe_y, text="原文", fill=mix_color(transparent_color, "#D5D9DE" if ui_state["show_source"] else "#757C85", control_progress), font=toolbar_font, anchor="w")
            if ui_state["show_source"]:
                canvas.create_line(cc_x1 + 8, panel_y1 + 33, cc_x2 - 8, panel_y1 + 33, fill=mix_color(transparent_color, "#63B58A", control_progress), width=2)

            icons = [("close", "×"), ("expand", "↙" if ui_state["expanded"] else "↗"), ("lock", "●" if ui_state["locked"] else "⌖")]
            for index, (name, glyph) in enumerate(icons):
                x2 = panel_x2 - 8 - index * 34
                x1 = x2 - 30
                if ui_state["controls_visible"]:
                    button_bounds[name] = (x1, panel_y1 + 5, x2, panel_y1 + 35)
                if ui_state["hover"] == name or ui_state["pressed"] == name:
                    hover_fill = "#503033" if name == "close" else "#2A2D31"
                    rounded_rect(x1, panel_y1 + 6, x2, panel_y1 + 34, 6, fill=mix_color(transparent_color, hover_fill, control_progress), outline="")
                icon_color = "#63B58A" if name == "lock" and ui_state["locked"] else "#F0F2F4"
                canvas.create_text((x1 + x2) // 2, globe_y, text=glyph, fill=mix_color(transparent_color, icon_color, control_progress), font=icon_font, anchor="center")

            tooltip_names = {
                "lock": "解除锁定" if ui_state["locked"] else "锁定位置",
                "expand": "收起字幕" if ui_state["expanded"] else "展开字幕",
                "close": "关闭",
            }
            hovered = str(ui_state["hover"])
            status_text, status_color = status_view(status)
            status_x = panel_x2 - 220
            if hovered in tooltip_names:
                canvas.create_text(panel_x2 - 118, globe_y, text=tooltip_names[hovered], fill=control_text, font=toolbar_font, anchor="e")
            elif current_width >= 760:
                canvas.create_oval(status_x - 7, globe_y - 3, status_x - 1, globe_y + 3, fill=mix_color(transparent_color, status_color, control_progress), outline="")
                canvas.create_text(status_x + 5, globe_y, text=status_text, fill=control_muted, font=toolbar_font, anchor="w")

            if not ui_state["locked"]:
                grip_color = mix_color(transparent_color, "#737A83", control_progress)
                grip_x, grip_y = panel_x2 - 9, panel_y2 - 9
                canvas.create_line(grip_x - 8, grip_y, grip_x, grip_y - 8, fill=grip_color)
                canvas.create_line(grip_x - 4, grip_y, grip_x, grip_y - 4, fill=grip_color)

        status_lower = status.lower()
        show_error = (
            ("error" in status_lower or "failed" in status_lower)
            and current_time - float(ui_state["status_changed_at"]) < 4.0
        )
        if show_error:
            error_text, _ = status_view(status)
            outlined_line(content_x, content_top, error_text, toolbar_font, "#E56A6A")
            content_top += 22

        if not text:
            if ui_state["controls_visible"] or current_time - float(ui_state["empty_since"]) < 3.0:
                outlined_line(content_x, content_bottom - 25, "等待声音", subtitle_font, "#8E959E")
            return

        line_height = subtitle_line_height
        sentence_gap = subtitle_sentence_gap
        source_gap = 16
        source_lines: List[str] = []
        if ui_state["show_source"] and source:
            wrapped_source = wrap_pixels(source, source_font, content_width)[-3:]
            max_source_lines = max(0, int((content_bottom - content_top - line_height - source_gap) // source_line_height))
            source_lines = wrapped_source[-min(len(wrapped_source), max_source_lines) :] if max_source_lines else []
        source_height = len(source_lines) * source_line_height
        available_height = max(line_height, content_bottom - content_top - source_height - (source_gap if source_lines else 0))
        if max_visible_lines:
            available_height = min(
                available_height,
                max_visible_lines * line_height
                + max(0, max_visible_lines - 1) * sentence_gap,
            )

        sentences = subtitle_lines.merge_single_character_lines(
            [part.strip() for part in text.splitlines() if part.strip()])
        blocks = [(sentence, wrap_pixels(sentence, subtitle_font, content_width)) for sentence in sentences]
        visible: List[Tuple[str, List[str]]] = []
        used_height = 0
        for sentence, lines in reversed(blocks):
            block_height = len(lines) * line_height + (sentence_gap if visible else 0)
            if used_height + block_height <= available_height:
                visible.append((sentence, lines))
                used_height += block_height
                continue
            if not visible:
                max_lines = max(1, int(available_height // line_height))
                visible.append((sentence, lines[-max_lines:]))
                used_height = min(available_height, len(lines[-max_lines:]) * line_height)
            break
        visible.reverse()

        text_y = content_bottom - used_height
        if source_lines:
            source_y = text_y - source_gap - source_height
            for line in source_lines:
                outlined_line(content_x, source_y, line, source_font, "#AEB4BD")
                source_y += source_line_height

        gradient_span = max(1, sum(len(lines) for _, lines in visible) - 1)
        gradient_index = 0
        for index, (_, lines) in enumerate(visible):
            is_current = index == len(visible) - 1
            for line in lines:
                if subtitle_mode == "gradient":
                    # Desktop Tk cannot fill glyphs with a real gradient, so the
                    # band colour is split per line (top line pink, bottom line
                    # azure).  The alpha window renders the true gradient.
                    fill = overlay_style.gradient_color(gradient_index / gradient_span)
                elif is_current:
                    if subtitle_mode == "normal":
                        start, end = "#777D85", "#FFFFFF"
                    elif subtitle_mode == "default":
                        start, end = "#3A3A42", "#FFFFFF"
                    else:
                        start, end = overlay_style.dim_color(subtitle_color), subtitle_color
                    fill = mix_color(start, end, fade_progress)
                else:
                    fill = subtitle_history
                outlined_line(content_x, text_y, line,
                              subtitle_font if is_current else history_font,
                              fill, outline=subtitle_outline)
                text_y += line_height
                gradient_index += 1
            if index < len(visible) - 1:
                text_y += sentence_gap

    def compose_batch(events: List[Dict[str, object]], start: int) -> Tuple[str, str, int]:
        translated_parts: List[str] = []
        source_parts: List[str] = []
        index = start
        while index < len(events):
            item = events[index]
            translated = str(item.get("translated", ""))
            source_text = str(item.get("source", ""))
            if translated and not is_pending_translation(translated):
                translated_parts.append(translated)
            if source_text:
                source_parts.append(source_text)
            index += 1
            translated_text = " ".join(translated_parts)
            if (
                len(translated_text) >= args.overlay_batch_min_chars
                or len(translated_text) >= args.overlay_batch_max_chars
                or index - start >= args.overlay_batch_max_events
            ):
                break
        return (
            " ".join(translated_parts)[: args.overlay_batch_max_chars],
            " ".join(source_parts)[: args.overlay_batch_max_chars],
            index,
        )

    def compose_live(events: List[Dict[str, object]], now: float) -> Tuple[str, str]:
        # Keep the old paragraph merge / translation-only display, but retain
        # more events so three lines stay on screen instead of being pushed
        # out after the 8 s hold.
        return compose_live_subtitles(
            events,
            args.overlay_live_events,
            max(20, args.overlay_live_max_events),
            max(60.0, args.overlay_hold_seconds),
            max(1125, args.overlay_live_max_chars),
            now=now,
        )

    def refresh() -> None:
        if stop_event.is_set():
            persist_geometry()
            root.destroy()
            return
        snapshot = state.snapshot()
        current_time = time.monotonic()
        current_status = str(snapshot["status"])
        if current_status != ui_state["status"]:
            ui_state["status"] = current_status
            ui_state["status_changed_at"] = current_time
        events = snapshot["events"]
        if args.overlay_live_mode:
            text, source = compose_live(events, float(snapshot["monotonic_now"]))
            paragraphs = [part for part in text.splitlines() if part.strip()]
            if len(paragraphs) > 2:
                text = "\n".join(paragraphs[-2:])
        else:
            if len(events) < int(display_state["count"]):
                display_state["count"] = 0
                display_state["translated"] = ""
                display_state["source"] = ""
            now = time.monotonic()
            has_pending = len(events) > int(display_state["count"])
            should_update = (
                has_pending
                and (
                    not display_state["translated"]
                    or now - float(display_state["updated_at"]) >= args.overlay_hold_seconds
                )
            )
            if should_update:
                translated, source, next_count = compose_batch(events, int(display_state["count"]))
                if translated or source:
                    display_state["translated"] = translated
                    display_state["source"] = source
                    display_state["count"] = next_count
                    display_state["updated_at"] = now
            text = str(display_state["translated"])
            source = str(display_state["source"])
        has_text = bool(text.strip())
        if has_text != bool(ui_state["had_text"]):
            ui_state["had_text"] = has_text
            if not has_text:
                ui_state["empty_since"] = current_time
        interaction_active = bool(
            ui_state["toolbar_hover"]
            or ui_state["pressed"]
            or resize_state["mode"]
            or drag_offset.get("x") is not None
        )
        if (
            ui_state["controls_visible"]
            and not interaction_active
            and current_time >= float(ui_state["controls_deadline"])
        ):
            hide_controls()
        sentence_count = len([part for part in text.splitlines() if part.strip()])
        if sentence_count > int(ui_state["sentence_count"]):
            ui_state["fade_started"] = current_time
        ui_state["sentence_count"] = sentence_count
        fade_progress = min(1.0, (current_time - float(ui_state["fade_started"])) / 0.16) if ui_state["fade_started"] else 1.0
        control_progress = visibility_progress(
            bool(ui_state["controls_visible"]),
            float(ui_state["controls_changed_at"]),
            current_time,
        )
        render_key = f"{current_status}\n{text}\n{source}\n{canvas.winfo_width()}x{canvas.winfo_height()}\n{ui_state['show_source']}\n{ui_state['locked']}\n{ui_state['expanded']}\n{ui_state['hover']}\n{ui_state['controls_visible']}\n{round(fade_progress, 1)}\n{round(control_progress, 1)}\n{int(current_time - float(ui_state['empty_since']))}\n{int(current_time - float(ui_state['status_changed_at']))}"
        if render_key != last_rendered["text"]:
            draw_text(text, source, current_status, fade_progress, control_progress,
                      current_time, max_visible_lines=2)
            last_rendered["text"] = render_key
        animating = fade_progress < 1.0 or 0.0 < control_progress < 1.0
        root.after(30 if animating else (100 if ui_state["controls_visible"] else 200), refresh)

    canvas.bind("<ButtonPress-1>", begin_pointer)
    canvas.bind("<B1-Motion>", move_pointer)
    canvas.bind("<ButtonRelease-1>", end_pointer)
    canvas.bind("<Motion>", hover_pointer)
    canvas.bind("<Leave>", leave_pointer)
    root.bind("<Button-3>", close_overlay)
    root.bind("<Escape>", hide_controls)
    canvas.bind("<Button-3>", close_overlay)
    root.protocol("WM_DELETE_WINDOW", close_overlay)
    canvas.bind("<Configure>", lambda event: invalidate())
    root.after(100, refresh)
    run_subtitle_mainloop(root, args.work_dir, stop_event)


class AsrEngine:
    def __init__(self, engine: str, language: str, device: str, args: argparse.Namespace) -> None:
        from funasr import AutoModel

        actual_device = resolve_device(device)
        self.engine = engine
        self.language = language
        self.cache: Dict[str, object] = {}
        self.streaming_chunk_size = [
            args.streaming_chunk_pad_left,
            args.streaming_chunk_stride,
            args.streaming_chunk_pad_right,
        ]
        self.encoder_chunk_look_back = args.streaming_encoder_lookback
        self.decoder_chunk_look_back = args.streaming_decoder_lookback
        if engine == "streaming":
            model_name = str(
                PARAFORMER_STREAMING_MODEL
                if PARAFORMER_STREAMING_MODEL.exists()
                else "paraformer-zh-streaming"
            )
            print(f"Loading FunASR streaming ASR on {actual_device}: {model_name}", flush=True)
            self.model = AutoModel(
                model=model_name,
                trust_remote_code=True,
                device=actual_device,
                disable_update=True,
            )
            if language not in ("auto", "zh", "cn", "Chinese", "chinese"):
                print(
                    "Warning: paraformer-zh-streaming is optimized for Chinese speech. "
                    "Use --asr-engine sensevoice for multilingual videos.",
                    flush=True,
                )
        else:
            print(f"Loading FunASR SenseVoice on {actual_device} ...", flush=True)
            self.model = AutoModel(
                model=str(SENSEVOICE_MODEL if SENSEVOICE_MODEL.exists() else "iic/SenseVoiceSmall"),
                vad_model=str(VAD_MODEL if VAD_MODEL.exists() else "fsmn-vad"),
                vad_kwargs={"max_single_segment_time": 12000},
                trust_remote_code=True,
                device=actual_device,
                disable_update=True,
            )

    def transcribe(self, wav_path: Path) -> str:
        if self.engine == "streaming":
            samples = read_wav_float32_mono16k(wav_path)
            if samples.size == 0:
                return ""
            result = self.model.generate(
                input=samples,
                cache=self.cache,
                is_final=False,
                chunk_size=self.streaming_chunk_size,
                encoder_chunk_look_back=self.encoder_chunk_look_back,
                decoder_chunk_look_back=self.decoder_chunk_look_back,
                fs=16000,
            )
            return clean_asr_text(extract_text(result))
        result = self.model.generate(
            input=str(wav_path),
            cache={},
            language=self.language,
            use_itn=True,
            batch_size_s=30,
            merge_vad=True,
            merge_length_s=6,
        )
        return clean_asr_text(extract_text(result))

    def close(self) -> None:
        return


class Translator:
    def __init__(self, engine: str, target_language: str, device: str, max_new_tokens: int) -> None:
        self.engine = engine
        self.target_language = target_language
        self.max_new_tokens = max_new_tokens
        self.tokenizer = None
        self.model = None
        if engine == "qwen":
            if not QWEN_MODEL.exists():
                raise RuntimeError(f"Qwen model not found: {QWEN_MODEL}")
            from transformers import AutoModelForCausalLM, AutoTokenizer

            actual_device = resolve_device(device)
            print(f"Loading Qwen translator on {actual_device} ...", flush=True)
            self.tokenizer = AutoTokenizer.from_pretrained(str(QWEN_MODEL), local_files_only=True)
            if "GPTQ" in QWEN_MODEL.name.upper():
                if not actual_device.startswith("cuda"):
                    raise RuntimeError("Qwen GPTQ-Int4 requires CUDA in this build. Set translate-device to cuda:0.")
                self.model = AutoModelForCausalLM.from_pretrained(
                    str(QWEN_MODEL),
                    local_files_only=True,
                    torch_dtype="auto",
                    device_map=actual_device,
                )
            else:
                self.model = AutoModelForCausalLM.from_pretrained(
                    str(QWEN_MODEL),
                    local_files_only=True,
                    torch_dtype="auto",
                )
                if actual_device.startswith("cuda"):
                    self.model = self.model.to(actual_device)
                else:
                    self.model = self.model.to("cpu")
            self.model.generation_config.do_sample = False
            self.model.generation_config.temperature = None
            self.model.generation_config.top_p = None
            self.model.generation_config.top_k = None

    def translate(self, text: str) -> str:
        if not text or self.engine == "none":
            return text
        if self.engine != "qwen":
            raise RuntimeError(f"Unsupported translation engine: {self.engine}")
        assert self.tokenizer is not None and self.model is not None
        messages = [
            {
                "role": "system",
                "content": (
                    "You are a simultaneous interpreter. Translate the user's text into "
                    f"{self.target_language}. Return only the translation. Keep it concise and natural. "
                    "Keep names and numbers accurate. The text may be an imperfect ASR fragment from live audio; "
                    "translate the understandable part directly. Never refuse, never apologize, and never explain "
                    "that context is insufficient. If the text is already in the target language, return it unchanged."
                ),
            },
            {"role": "user", "content": text},
        ]
        prompt = self.tokenizer.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True
        )
        inputs = self.tokenizer([prompt], return_tensors="pt").to(self.model.device)
        output_ids = self.model.generate(
            **inputs,
            max_new_tokens=self.max_new_tokens,
            do_sample=False,
            repetition_penalty=1.05,
        )
        new_ids = output_ids[:, inputs.input_ids.shape[1] :]
        translated = self.tokenizer.batch_decode(new_ids, skip_special_tokens=True)[0].strip()
        if looks_like_translation_refusal(translated):
            return text
        return translated or text


def extract_text(result: object) -> str:
    texts: List[str] = []
    if isinstance(result, list):
        for item in result:
            if isinstance(item, dict):
                value = item.get("text") or item.get("sentence_info") or ""
                if isinstance(value, str):
                    texts.append(value)
                elif isinstance(value, list):
                    texts.extend(str(part.get("text", "")) for part in value if isinstance(part, dict))
    elif isinstance(result, dict):
        value = result.get("text", "")
        if isinstance(value, str):
            texts.append(value)
    return " ".join(part for part in texts if part)


def clean_asr_text(text: str) -> str:
    text = TAG_RE.sub("", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip(" \t\r\n。,.，")


def looks_like_translation_refusal(text: str) -> bool:
    lowered = text.lower()
    refusal_markers = (
        "无法提供翻译",
        "不能提供翻译",
        "无法翻译",
        "不能翻译",
        "对不起",
        "抱歉",
        "sorry",
        "cannot provide",
        "can't provide",
        "unable to translate",
        "insufficient context",
    )
    return any(marker in lowered for marker in refusal_markers)


def is_valid_wav(path: Path, min_seconds: float) -> bool:
    try:
        size = path.stat().st_size
        if size < 4096:
            return False
        with wave.open(str(path), "rb") as wav:
            frames = wav.getnframes()
            rate = wav.getframerate()
            return rate > 0 and (frames / float(rate)) >= min_seconds
    except Exception:
        return False


def wav_level(path: Path) -> Tuple[float, int]:
    try:
        with wave.open(str(path), "rb") as wav:
            frames = wav.readframes(wav.getnframes())
            width = wav.getsampwidth()
            if not frames or width <= 0:
                return 0.0, 0
            return float(audioop.rms(frames, width)), int(audioop.max(frames, width))
    except Exception:
        return 0.0, 0


def read_wav_float32_mono16k(path: Path):
    import numpy as np

    with wave.open(str(path), "rb") as wav:
        channels = wav.getnchannels()
        width = wav.getsampwidth()
        rate = wav.getframerate()
        frames = wav.readframes(wav.getnframes())
    if not frames or width <= 0:
        return np.zeros(0, dtype=np.float32)
    if channels > 1:
        frames = audioop.tomono(frames, width, 1.0 / channels, 1.0 / channels)
        channels = 1
    if rate != 16000:
        frames, _ = audioop.ratecv(frames, width, channels, rate, 16000, None)
        rate = 16000
    if width != 2:
        frames = audioop.lin2lin(frames, width, 2)
    samples = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    return samples


def iter_ready_chunks(chunks_dir: Path, processed: set, min_age: float, min_seconds: float) -> Iterable[Path]:
    now = time.time()
    for path in sorted(chunks_dir.glob("chunk_*.wav")):
        if path in processed:
            continue
        try:
            if now - path.stat().st_mtime < min_age:
                continue
        except FileNotFoundError:
            continue
        if is_valid_wav(path, min_seconds):
            yield path


def start_audio_capture(audio_device: str, chunks_dir: Path, chunk_seconds: float) -> subprocess.Popen:
    if audio_device.startswith("应用音频") and _app_audio_target(audio_device) is None:
        # A display label ("应用音频 · Chrome (PID 123)") is not a device: ffmpeg
        # would fail with "Error opening input file" and the session would spin
        # on capture restarts. Say what is wrong instead.
        raise RuntimeError(
            "单应用音频参数无效：需要 `应用音频 [pid:created] 名称` 形式的原生标识，"
            f"收到的却是 {audio_device!r}。请重新选择应用，或改用系统音频。")
    target = _app_audio_target(audio_device)
    if target is not None:
        chunks_dir.mkdir(parents=True, exist_ok=True)
        child = _start_process_audio(target)
        size = max(1, int(round(16000 * chunk_seconds)) * 2)

        def pump() -> None:
            index = 0
            while True:
                data = child.stdout.read(size) if child.stdout else b""
                if not data:
                    break
                output = chunks_dir / f"chunk_{index:06d}.wav"
                try:
                    with wave.open(str(output), "wb") as wav:
                        wav.setnchannels(1)
                        wav.setsampwidth(2)
                        wav.setframerate(16000)
                        wav.writeframes(data)
                except OSError:
                    break
                index += 1

        threading.Thread(target=pump, name="app-audio-chunks", daemon=True).start()
        return child
    if audio_device == LOOPBACK_DEVICE:
        if sys.platform == "darwin":
            chunks_dir.mkdir(parents=True, exist_ok=True)
            child = _start_macos_system_audio()
            size = max(1, int(round(16000 * chunk_seconds)) * 2)

            def pump_sys() -> None:
                index = 0
                while True:
                    data = child.stdout.read(size) if child.stdout else b""
                    if not data:
                        break
                    output = chunks_dir / f"chunk_{index:06d}.wav"
                    try:
                        with wave.open(str(output), "wb") as wav:
                            wav.setnchannels(1)
                            wav.setsampwidth(2)
                            wav.setframerate(16000)
                            wav.writeframes(data)
                    except OSError:
                        break
                    index += 1

            threading.Thread(target=pump_sys, name="macos-sys-audio-chunks", daemon=True).start()
            return child
        return subprocess.Popen(
            self_command(
                "--loopback-capture",
                "--loopback-chunks-dir",
                str(chunks_dir),
                "--loopback-chunk-seconds",
                str(chunk_seconds),
            ),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            **bundled_child_options(),
        )
    pattern = str(chunks_dir / "chunk_%06d.wav")
    input_fmt = "avfoundation" if sys.platform == "darwin" else "dshow"
    input_spec = _resolve_avfoundation_audio_spec(audio_device) if sys.platform == "darwin" else f"audio={audio_device}"
    args = [
        "-hide_banner",
        "-loglevel",
        "warning",
        "-y",
        "-f",
        input_fmt,
        "-i",
        input_spec,
        "-ac",
        "1",
        "-ar",
        "16000",
        "-sample_fmt",
        "s16",
        "-f",
        "segment",
        "-segment_time",
        str(chunk_seconds),
        "-reset_timestamps",
        "1",
        pattern,
    ]
    return run_ffmpeg(args)


def _app_audio_target(device: str) -> Optional[re.Match]:
    if not device:
        return None
    return APP_AUDIO_PATTERN.match(str(device).strip())


def _process_audio_helper() -> Path:
    exe_dir = Path(sys.executable).resolve().parent
    meipass = getattr(sys, "_MEIPASS", None)
    candidates = [
        PROCESS_AUDIO_HELPER,
        ROOT / "tools" / PROCESS_AUDIO_NAME,
        ROOT / PROCESS_AUDIO_NAME,
        exe_dir / "backend" / PROCESS_AUDIO_NAME,
        exe_dir / "tools" / PROCESS_AUDIO_NAME,
        exe_dir.parent / "Resources" / "tools" / PROCESS_AUDIO_NAME,
        exe_dir.parent.parent / "Resources" / "tools" / PROCESS_AUDIO_NAME,
    ]
    if meipass:
        candidates.append(Path(meipass) / "tools" / PROCESS_AUDIO_NAME)
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]


def _start_macos_system_audio(seconds: float = 0.0) -> subprocess.Popen:
    helper = _process_audio_helper()
    if not helper.exists():
        raise RuntimeError(f"找不到 {PROCESS_AUDIO_NAME}，无法采集 macOS 系统音频。")
    args = [str(helper), "--system", str(os.getpid()), str(max(0, int(round(seconds * 1000))))]
    return subprocess.Popen(
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=0,
        **bundled_child_options(),
    )


def _start_process_audio(target: re.Match, seconds: float = 0.0) -> subprocess.Popen:
    helper = _process_audio_helper()
    if not helper.exists():
        raise RuntimeError(f"找不到 {PROCESS_AUDIO_NAME}，无法按应用采集音频。")
    args = [str(helper), *target.groups(), str(os.getpid()),
            str(max(0, int(round(seconds * 1000))))]
    return subprocess.Popen(
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=0,
        **bundled_child_options(),
    )


def start_pcm_audio_capture(audio_device: str) -> subprocess.Popen:
    target = _app_audio_target(audio_device)
    if target is not None:
        return _start_process_audio(target)
    if audio_device == LOOPBACK_DEVICE:
        if sys.platform == "darwin":
            return _start_macos_system_audio()
        return subprocess.Popen(
            self_command("--loopback-pcm-stream"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
            **bundled_child_options(),
        )
    if not FFMPEG.exists():
        raise RuntimeError(f"FFmpeg not found: {FFMPEG}")
    input_fmt = "avfoundation" if sys.platform == "darwin" else "dshow"
    input_spec = _resolve_avfoundation_audio_spec(audio_device) if sys.platform == "darwin" else f"audio={audio_device}"
    return subprocess.Popen(
        [
            str(FFMPEG),
            "-hide_banner",
            "-loglevel",
            "warning",
            "-f",
            input_fmt,
            "-i",
            input_spec,
            "-ac",
            "1",
            "-ar",
            "16000",
            "-sample_fmt",
            "s16",
            "-f",
            "s16le",
            "pipe:1",
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=0,
    )


def no_audio_hint(device: str) -> str:
    """Explain an empty audio test in terms the current platform actually has.

    The Windows advice (route output to VoiceMeeter) is meaningless on macOS,
    where the usual cause is the system-audio recording permission, and a
    permission denial shows up as silence rather than as an error.
    """
    if sys.platform == "darwin":
        if device in (BROWSER_DEVICE, LOOPBACK_DEVICE):
            return ("No audible system playback was detected. On macOS this is usually the "
                    "\"Screen & System Audio Recording\" permission: enable Live Interpreter in "
                    "System Settings → Privacy & Security, then test again. Also make sure the "
                    "player is actually sounding and its volume is not muted.")
        return ("No audible audio was detected on this input device. Check the input source and "
                "its volume, and that Live Interpreter has microphone access in "
                "System Settings → Privacy & Security.")
    return ("No audible system playback was detected on this device. "
            "If a browser video is playing, route Windows output to VoiceMeeter Input "
            "and select VoiceMeeter Output in this app.")


def test_audio_device(audio_device: str, work_dir: Path, seconds: float = 3.0) -> Tuple[float, int, Path]:
    work_dir.mkdir(parents=True, exist_ok=True)
    target = _app_audio_target(audio_device)
    if target is not None:
        output = work_dir / "audio_probe.wav"
        child = _start_process_audio(target, seconds)
        try:
            try:
                data, errors = child.communicate(timeout=max(1.0, seconds + 12))
            except subprocess.TimeoutExpired:
                child.kill()
                child.communicate()
                if sys.platform == "darwin":
                    raise RuntimeError("应用音频采集超时，请检查「系统设置 → 隐私与安全性 → 屏幕与系统录音」权限并重试。")
                raise RuntimeError("应用音频采集超时")
        finally:
            if child.poll() is None:
                child.kill()
        if child.returncode or not data:
            message = (errors or b"").decode("utf-8", errors="replace").strip()
            raise RuntimeError(message or "未收到应用音频")
        with wave.open(str(output), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(16000)
            wav.writeframes(data)
        rms, peak = wav_level(output)
        return rms, peak, output
    if audio_device == LOOPBACK_DEVICE:
        if sys.platform == "darwin":
            output = work_dir / "audio_probe.wav"
            child = _start_macos_system_audio(seconds)
            try:
                try:
                    data, errors = child.communicate(timeout=max(1.0, seconds + 12))
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.communicate()
                    raise RuntimeError("macOS 系统音频采集超时，请检查「系统设置 → 隐私与安全性 → 屏幕与系统录音」权限。")
            finally:
                if child.poll() is None:
                    child.kill()
            if child.returncode or not data:
                message = (errors or b"").decode("utf-8", errors="replace").strip()
                raise RuntimeError(message or "未收到系统音频")
            with wave.open(str(output), "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(16000)
                wav.writeframes(data)
            rms, peak = wav_level(output)
            return rms, peak, output
        record_wasapi_loopback(work_dir, seconds, max_chunks=1)
        output = work_dir / "chunk_000000.wav"
        rms, peak = wav_level(output)
        return rms, peak, output
    if not FFMPEG.is_file() and shutil.which(str(FFMPEG)) is None:
        raise RuntimeError("找不到 ffmpeg，无法测试非 Loopback DirectShow 设备。请改用默认电脑声音 (WASAPI Loopback) 或安装 ffmpeg。")
    output = work_dir / "audio_probe.wav"
    input_fmt = "avfoundation" if sys.platform == "darwin" else "dshow"
    input_spec = _resolve_avfoundation_audio_spec(audio_device) if sys.platform == "darwin" else f"audio={audio_device}"
    proc = subprocess.run(
        [
            str(FFMPEG),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            input_fmt,
            "-t",
            str(seconds),
            "-i",
            input_spec,
            "-ac",
            "1",
            "-ar",
            "16000",
            str(output),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    if proc.returncode != 0:
        message = proc.stdout.decode("utf-8", errors="replace")
        raise RuntimeError(message.strip() or f"FFmpeg exited with {proc.returncode}")
    rms, peak = wav_level(output)
    return rms, peak, output


def start_screen_recording(recordings_dir: Path, fps: int) -> subprocess.Popen:
    stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    output = recordings_dir / f"screen_{stamp}.mp4"
    args = [
        "-hide_banner",
        "-loglevel",
        "warning",
        "-y",
        "-f",
        "gdigrab",
        "-framerate",
        str(fps),
        "-i",
        "desktop",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        str(output),
    ]
    print(f"Screen recording: {output}", flush=True)
    return run_ffmpeg(args)


def stop_process(proc: Optional[subprocess.Popen], *, pcm_input: bool = False) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        if proc.stdin:
            if pcm_input:
                proc.stdin.close()
            else:
                proc.stdin.write(b"q")
                proc.stdin.flush()
    except Exception:
        pass
    try:
        proc.wait(timeout=15 if pcm_input else 5)
    except subprocess.TimeoutExpired:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def monitor_capture_process(
    audio_holder: Dict[str, Optional[subprocess.Popen]],
    args: argparse.Namespace,
    state: State,
    stop_event: threading.Event,
) -> None:
    restart_count = 0
    while not stop_event.is_set():
        proc = audio_holder.get("proc")
        if proc is None:
            time.sleep(0.5)
            continue
        code = proc.poll()
        if code is not None:
            if args.audio_device == LOOPBACK_DEVICE and code == WASAPI_RESTART_EXIT_CODE:
                restart_count += 1
                state.set_status("audio device changed; reconnecting")
                print(
                    f"WASAPI loopback device was invalidated; restarting audio capture "
                    f"(attempt {restart_count}).",
                    flush=True,
                )
                time.sleep(min(3.0, 0.5 * restart_count))
                if stop_event.is_set():
                    return
                try:
                    new_proc = start_audio_capture(args.audio_device, args.chunks_dir, args.chunk_seconds)
                    audio_holder["proc"] = new_proc
                    threading.Thread(target=forward_capture_output, args=(new_proc,), daemon=True).start()
                    state.set_status("listening")
                    continue
                except Exception as exc:
                    state.set_status(f"audio restart failed: {exc}")
                    print(f"Failed to restart audio capture: {exc}", file=sys.stderr, flush=True)
            else:
                state.set_status(f"audio capture stopped: {code}")
            stop_event.set()
            return
        time.sleep(0.5)


def forward_capture_output(proc: subprocess.Popen) -> None:
    if not proc.stdout:
        return
    for line in proc.stdout:
        print(line.rstrip(), flush=True)


def forward_binary_stderr(proc: subprocess.Popen, prefix: str) -> None:
    if not proc.stderr:
        return
    for raw in iter(proc.stderr.readline, b""):
        line = raw.decode("utf-8", errors="replace").rstrip()
        if line:
            print(f"[{prefix}] {line}", flush=True)


def handle_cloud_output(
    proc: subprocess.Popen,
    state: State,
    ready: threading.Event,
    connection_state: Dict[str, object],
    translation_enabled: bool,
    engine_name: str,
    session_id: str = "",
) -> None:
    if not proc.stdout:
        return
    for raw in iter(proc.stdout.readline, b""):
        line = raw.decode("utf-8", errors="replace").strip()
        if not line:
            continue
        connection_state["last_output"] = time.monotonic()
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            print(f"[{engine_name}] {line}", flush=True)
            continue
        event = message.get("event")
        if event == "heartbeat":
            continue
        if event == "ready":
            connection_state["ok"] = True
            connection_state["connected_at"] = time.monotonic()
            state.finish_reconnect()
            state.set_status(f"listening ({engine_name})")
            ready.set()
            print(f"{engine_name} realtime translation connected.", flush=True)
        elif event == "result":
            sentence_id = message.get("sentence_id")
            chunk = f"{engine_name}-{session_id}-{sentence_id}"
            source = message.get("source") if "source" in message else None
            translated = message.get("translation") if "translation" in message else None
            final = bool(
                message.get("translation_final")
                if translation_enabled
                else message.get("source_final")
            )
            state.upsert_event(
                chunk,
                source=str(source) if source is not None else None,
                translated=str(translated) if translated is not None else None,
                final=final,
                source_fallback=(
                    True if (message.get("source_fallback") or message.get("translation_disabled"))
                    else None
                ),
            )
            label = "final" if final else "partial"
            if message.get("fallback"):
                label = f"fallback {label}"
            text = translated if translated is not None else source
            if text:
                state.set_status(f"listening ({engine_name})")
                # Streaming/draft updates redraw the overlay but would flood the
                # console; only finals and source partials are worth logging.
                provisional = (
                    translated is not None
                    and not final
                    and (message.get("streaming") or message.get("draft"))
                )
                if not provisional:
                    if final and source and translated and str(source).strip() != str(translated).strip():
                        print(f"{engine_name} {label} {sentence_id}: {source} => {translated}", flush=True)
                    else:
                        print(f"{engine_name} {label} {sentence_id}: {text}", flush=True)
        elif event == "translation_started":
            sid = message.get("sentence_id")
            src = str(message.get("source") or "").strip()
            if src:
                print(f"{engine_name} translating [{sid}]: {src[:80]}", flush=True)
        elif event == "sentence_state":
            sentence_id = str(message.get("sentence_id") or "")
            committed = str(message.get("committed") or "")
            live = str(message.get("live") or "")
            translated = committed + (("\n" + live) if committed and live else live)
            final = bool(message.get("sentence_final"))
            chunk = f"{engine_name}-{session_id}-{sentence_id}"
            state.upsert_event(chunk, translated=translated or None, final=final)
            state.set_status(f"listening ({engine_name})")
            if final:
                print(f"{engine_name} sentence {sentence_id}: {translated}", flush=True)
        elif event == "chunk_result":
            # Internal diagnostics only; the overlay consumes sentence_state so
            # one VAD sentence stays one visual block.
            sentence_id = str(message.get("sentence_id") or "")
            chunk_index = int(message.get("chunk_index") or 0)
            if bool(message.get("chunk_final")):
                print(f"{engine_name} chunk {sentence_id}#{chunk_index}: "
                      f"{message.get('translation')}", flush=True)
        elif event == "asr_stall_handover":
            backup_label = str(message.get("engine") or "backup")
            state.set_status(f"listening ({engine_name}, {backup_label} fallback)")
            print(f"{engine_name} fallback: {backup_label} took over after "
                  f"{message.get('age_s')}s without 3.1 results", flush=True)
        elif event == "asr_fallback":
            backup_label = str(message.get("engine") or "backup")
            state.set_status(f"listening ({engine_name}, {backup_label} fallback)")
            print(f"{engine_name} fallback: {backup_label} active "
                  f"(replayed {message.get('replayed_ms')} ms)", flush=True)
        elif event == "asr_fallback_done":
            print(f"{engine_name} fallback: recycling the worker after "
                  f"{message.get('after_s')}s to return to 3.1", flush=True)
        elif event == "session_config":
            hints = message.get("language_hints") or []
            print(f"{engine_name} session: model={message.get('model')} "
                  f"source={message.get('source_language')} hints={hints} mt={message.get('mt_mode')}", flush=True)
        elif event == "hotword_vocabulary":
            asr_list = message.get("asr_term_list") or []
            print(f"{engine_name} hotwords: {message.get('asr_terms')} ASR terms, "
                  f"{message.get('mt_terms')} translation terms, vocabulary={message.get('vocabulary_id')}",
                  flush=True)
            if asr_list:
                sample = "、".join(str(term) for term in asr_list[:12])
                print(f"{engine_name} hotword list: {sample} …（共 {len(asr_list)} 条）", flush=True)
        elif event == "hotword_hit":
            terms = message.get("terms") or []
            pairs = "，".join(f"{term.get('source')}=>{term.get('target')}" for term in terms)
            print(f"{engine_name} hotword hit [{message.get('sentence_id')}]: {pairs}", flush=True)
        elif event in {"translation_usage", "usage_summary"}:
            print(f"{engine_name} usage: {json.dumps(message, ensure_ascii=True)}", flush=True)
        elif event == "translation_failed":
            print(f"{engine_name} translation failed [{message.get('sentence_id')}]: "
                  f"{message.get('reason', '')}", file=sys.stderr, flush=True)
        elif event == "warning":
            print(f"{engine_name} warning: {message.get('message', '')}", file=sys.stderr, flush=True)
        elif event in {"error", "fatal_error"}:
            error = str(message.get("message") or "unknown error")
            if message.get("code"):
                error = f"{message['code']}: {error}"
            connection_state["ok"] = False
            connection_state["error"] = error
            connection_state["ended"] = True
            connection_state["fatal"] = event == "fatal_error"
            state.begin_reconnect()
            state.set_status(f"{engine_name} error: {error}")
            ready.set()
            print(f"{engine_name} error: {error}", file=sys.stderr, flush=True)
        elif event == "finished":
            connection_state["ended"] = True
            connection_state["error"] = "cloud session finished"
            print(f"{engine_name} realtime translation finished.", flush=True)
    connection_state["ended"] = True
    ready.set()


def cloud_retry_delay(failures: int) -> float:
    return min(30.0, 2.0 ** min(max(0, failures - 1), 5))


def check_worker_alive(connection_state: Dict[str, object], proc: subprocess.Popen,
                       seconds: float = 25.0) -> None:
    if proc.poll() is not None:
        return
    last = float(connection_state.get("last_output") or 0.0)
    if last and time.monotonic() - last > seconds:
        raise RuntimeError(f"worker stopped responding for {seconds:g}s (no heartbeat)")


def cloud_stream_loop(
    args: argparse.Namespace,
    state: State,
    stop_event: threading.Event,
    audio_holder: Dict[str, Optional[subprocess.Popen]],
    cloud_holder: Dict[str, Optional[subprocess.Popen]],
    browser_audio: BrowserAudioInput,
) -> None:
    is_qwen_live = args.asr_engine in QWEN_LIVE_MODELS
    is_paraformer_mt = args.asr_engine == "paraformer-mt"
    is_qwen_asr = args.asr_engine == "qwen3.1-audio"
    is_local_asr = args.asr_engine == "local-asr"
    engine_name = (
        f"Paraformer + {args.mt_model}" if is_paraformer_mt else
        f"Qwen ASR 3.1 + {args.mt_model}" if is_qwen_asr else
        "本地识别 (Haas-ja)" if is_local_asr else
        args.asr_engine.replace("qwen", "Qwen").replace("-live", " LiveTranslate") if is_qwen_live else "Gummy"
    )
    worker_path = (
        PARAFORMER_MT_WORKER if is_paraformer_mt else
        QWEN_ASR_WORKER if is_qwen_asr else
        LOCAL_ASR_WORKER if is_local_asr else
        QWEN_LIVE_WORKER if is_qwen_live else GUMMY_WORKER
    )
    if not is_local_asr and not os.environ.get("DASHSCOPE_API_KEY", "").strip():
        state.set_status("missing Alibaba Cloud API key")
        print("Missing DASHSCOPE_API_KEY. Enter the API key in the launcher.", file=sys.stderr, flush=True)
        stop_event.set()
        return
    if is_paraformer_mt and args.aliyun_region != "beijing":
        state.set_status("Paraformer requires Beijing region")
        print("Paraformer-Realtime-V2 requires a Beijing API key and region.", file=sys.stderr, flush=True)
        stop_event.set()
        return
    if is_qwen_live and not args.aliyun_workspace_id.strip():
        state.set_status("missing Alibaba Cloud Workspace ID")
        print("Missing Alibaba Cloud Workspace ID.", file=sys.stderr, flush=True)
        stop_event.set()
        return
    if is_qwen_asr and not args.aliyun_workspace_id.strip():
        print("Qwen3.1 is using the shared dashscope.aliyuncs.com endpoint; "
              "fill Workspace ID for the workspace-specific (recommended, more stable) endpoint.",
              file=sys.stderr, flush=True)
    if not getattr(sys, "frozen", False) and not worker_path.exists():
        state.set_status(f"{engine_name} worker missing")
        print(f"{engine_name} worker not found: {worker_path}", file=sys.stderr, flush=True)
        stop_event.set()
        return

    command = [
        sys.executable,
        # The frozen build dispatches on this flag, so every engine needs a
        # case here: a missing arm silently launched the Gummy worker with the
        # local engine's flags ("unrecognized arguments: --model").
        "--paraformer-mt-worker" if is_paraformer_mt else
        "--qwen-asr-worker" if is_qwen_asr else
        "--local-asr-worker" if is_local_asr else
        "--qwen-worker" if is_qwen_live else "--gummy-worker",
    ] if getattr(sys, "frozen", False) else [
        sys.executable,
        str(worker_path),
    ]
    command.extend([
        "--source-language",
        gummy_language_code(args.source_language),
        "--target-language",
        gummy_language_code(args.target_language),
    ])
    if is_local_asr:
        command.extend(["--max-end-silence", str(int(args.gummy_max_end_silence))])
        model_path = local_asr_model_path()
        if model_path is not None:
            command.extend(["--model", str(model_path)])
        repo = os.environ.get("HAAS_REPO", "").strip()
        if repo:
            command.extend(["--haas-repo", repo])
        threads = os.environ.get("LIVE_INTERPRETER_LOCAL_ASR_THREADS", "").strip()
        if threads:
            command.extend(["--threads", threads])
        # Localising the recogniser does NOT localise the pipeline: the worker
        # still translates each final sentence, so it needs the same MT settings
        # and the same glossary as the cloud workers.
        command.extend(["--mt-model", args.mt_model, "--mt-mode", args.mt_mode,
                        "--context-turns", str(args.context_turns),
                        # The decision/translation models live on the workspace
                        # endpoint; without the id they 404 on the public host.
                        "--workspace-id", str(args.aliyun_workspace_id or ""),
                        "--region", str(args.aliyun_region or "beijing")])
        if not bool(getattr(args, "translation_enabled", True)):
            command.append("--no-translation")
    elif is_qwen_live:
        command.extend(
            [
                "--model",
                QWEN_LIVE_MODELS[args.asr_engine],
                "--silence-duration-ms",
                str(args.gummy_max_end_silence),
                "--workspace-id",
                args.aliyun_workspace_id,
                "--region",
                args.aliyun_region,
            ]
        )
        if args.visual_input and args.audio_device == BROWSER_DEVICE:
            command.extend(["--visual-file", str(args.work_dir / "visual_frame.jpg")])
    else:
        # 3.1 uses the user's end-silence directly: the GUI recommends 300 ms
        # for the near-field VAD, and silently forcing 200 ms made captions
        # fragment into one-word lines.
        silence = int(args.gummy_max_end_silence)
        command.extend(["--max-end-silence", str(silence)])
    if is_paraformer_mt:
        command.extend([
            "--workspace-id", args.aliyun_workspace_id, "--region", args.aliyun_region,
            "--log-file", str(args.work_dir / "paraformer_mt.jsonl"),
            "--mt-model", args.mt_model,
            "--mt-mode", args.mt_mode,
            "--context-turns", str(args.context_turns),
        ])
    elif is_qwen_asr:
        command.extend([
            "--model", QWEN_ASR_MODEL,
            # Loopback / single-streamer audio is near-field and clean; the
            # far-field default keeps whole monologues in one segment.
            "--vad-model", "near_meeting_16k",
            "--workspace-id", args.aliyun_workspace_id, "--region", args.aliyun_region,
            "--log-file", str(args.work_dir / "qwen_asr.jsonl"),
            "--mt-model", args.mt_model,
            # Cost-tuned production profile: reference glossary without extra
            # context, measured at the Paraformer baseline.
            "--mt-mode", "reference",
            "--context-turns", str(args.context_turns),
        ])
    if is_paraformer_mt or is_qwen_asr:
        # A public Paraformer main model has no backup: running the same
        # endpoint twice would share the failure.  A workspace Paraformer or
        # Qwen main model gets a public Paraformer backup.
        backup_allowed = bool(getattr(args, "asr_backup", True)) and not (
            is_paraformer_mt and not args.aliyun_workspace_id.strip())
        backup_engine = str(getattr(args, "asr_backup_engine", "paraformer-mt") or "")
        if backup_engine and backup_engine == args.asr_engine:
            # Mutual exclusion is a launcher invariant, but the backend is also
            # reachable from scripts: a self-pairing is not a backup.
            #
            # The worker-side backup of a Paraformer main *is* a Paraformer: it
            # is a SECOND endpoint (public vs workspace), not the same stream,
            # so it keeps the long-standing behaviour.  Only the local engine
            # would collide with a local main, and the launcher never pairs it.
            backup_engine = "paraformer-mt" if args.asr_engine == "paraformer-mt" else ""
        command.append("--asr-backup" if backup_allowed and backup_engine else "--no-asr-backup")
        if backup_allowed and backup_engine:
            command.extend(["--asr-backup-engine", backup_engine,
                            "--asr-backup-max-end-silence", str(int(args.gummy_max_end_silence))])
    if is_qwen_asr or is_paraformer_mt or is_local_asr:
        # The decision model is not engine-specific: every worker that can call
        # it gets the same flags, and the capability matrix keeps the UI honest
        # about which engines implement it.
        command.append("--core-name-decision" if bool(getattr(args, "core_name_decision", False))
                       else "--no-core-name-decision")
        command.extend(["--term-decision-tier",
                        str(max(1, int(getattr(args, "term_decision_tier", 2) or 2)))])
    if is_qwen_asr:
        command.extend(["--chunk-commit" if bool(getattr(args, "chunk_commit", True))
                        else "--no-chunk-commit", "--no-stream-translation"])
        command.append("--precision-hotwords" if bool(
            getattr(args, "precision_hotwords", False)) else "--no-precision-hotwords")
    if is_local_asr:
        # The recogniser has no speech-biasing input, but the glossary is still
        # needed for the MT terms and the Decision layer: pass the file, and let
        # the worker skip only the ASR vocabulary.
        if args.hotwords:
            command.extend(["--hotwords", str(Path(args.hotwords).expanduser().resolve())])
        elif args.hotwords_file:
            command.extend(["--hotwords-file", args.hotwords_file])
        command.append("--hotwords-injection")
        command.append("off")
    elif str(getattr(args, "hotwords_injection", "auto")) == "off":
        pass
    elif args.hotwords:
        command.extend(["--hotwords", str(Path(args.hotwords).expanduser().resolve())])
    elif args.hotwords_file:
        command.extend(["--hotwords-file", args.hotwords_file])
    if not is_qwen_live and args.translation_engine == "none":
        command.append("--no-translation")

    logger = logging.Logger("cloud-recovery")
    args.work_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(args.work_dir / "cloud_recovery.log", maxBytes=512000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    logger.addHandler(handler)
    failures = 0
    rapid_failures: List[float] = []
    pcm_stream: Optional[PcmStream] = None
    reload_file = args.work_dir / "hotword_reload.json"
    reload_state: Dict[str, object] = {"revision": 0}
    try:
        if reload_file.is_file():
            existing_reload = json.loads(reload_file.read_text(encoding="utf-8"))
            if isinstance(existing_reload, dict):
                reload_state["revision"] = int(existing_reload.get("revision") or 0)
    except Exception:
        pass

    def _set_hotword_command(cmd: List[str], hotword_path: str) -> List[str]:
        updated: List[str] = []
        skip_next = False
        for token in cmd:
            if skip_next:
                skip_next = False
                continue
            if token in {"--hotwords", "--hotwords-file"}:
                skip_next = True
                continue
            updated.append(token)
        if hotword_path and Path(hotword_path).expanduser().is_file():
            updated.extend(["--hotwords", str(Path(hotword_path).expanduser().resolve())])
        return updated

    def _check_hotword_reload() -> Optional[Dict[str, object]]:
        try:
            if not reload_file.is_file():
                return None
            data = json.loads(reload_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return None
            rev = int(data.get("revision") or 0)
            if rev > int(reload_state.get("revision") or 0):
                reload_state["revision"] = rev
                return data
        except Exception:
            return None
        return None

    try:
        if args.audio_device != BROWSER_DEVICE:
            pcm_stream = PcmStream(args.audio_device)
        while not stop_event.is_set():
            session_id = uuid.uuid4().hex[:12]
            connection_state: Dict[str, object] = {
                "ok": False, "ended": False, "error": "", "connected_at": None,
                "last_output": time.monotonic(), "hotword_reload": False,
            }
            watch_stop = threading.Event()

            def _watch_hotwords() -> None:
                while not watch_stop.wait(0.5) and not stop_event.is_set():
                    req = _check_hotword_reload()
                    if req is None:
                        continue
                    nonlocal command
                    new_hw = str(req.get("hotwords") or "").strip()
                    new_tax = str(req.get("taxonomy") or "").strip()
                    if new_tax:
                        os.environ["LIVEINTERPRETER_HOTWORD_TAXONOMY"] = new_tax
                    command = _set_hotword_command(command, new_hw)
                    args.hotwords = new_hw
                    connection_state["hotword_reload"] = True
                    connection_state["ended"] = True
                    state.set_status(f"{engine_name}: 热词已更新，正在实时重载…")
                    print(f"{engine_name}: hotword glossary updated, reloading worker live…", flush=True)
                    proc = cloud_holder.get("proc")
                    if proc is not None and proc.poll() is None:
                        try:
                            proc.terminate()
                        except OSError:
                            pass
                    return

            watcher = threading.Thread(target=_watch_hotwords, name="hotword-reload-watch", daemon=True)
            watcher.start()
            try:
                run_cloud_session(args, state, stop_event, audio_holder, cloud_holder, browser_audio,
                                  pcm_stream, command, engine_name, session_id, connection_state)
            except Exception as exc:
                connection_state["error"] = str(exc)
            finally:
                watch_stop.set()
            if connection_state.get("fatal"):
                stop_event.set()
            if stop_event.is_set():
                break
            if connection_state.get("hotword_reload"):
                failures = 0
                print(f"{engine_name}: hotword update applied.", flush=True)
                continue
            connected_at = connection_state.get("connected_at")
            if connected_at is not None and time.monotonic() - float(connected_at) >= 60:
                failures = 0
            now = time.monotonic()
            if connected_at is None or now - float(connected_at) < 60:
                rapid_failures.append(now)
            rapid_failures = [item for item in rapid_failures if now - item < 300]
            failures += 1
            delay = cloud_retry_delay(failures)
            reason = str(connection_state.get("error") or "cloud worker exited")
            reason = reason.replace(os.environ.get("DASHSCOPE_API_KEY", ""), "[redacted]")
            state.begin_reconnect()
            state.set_status(f"{engine_name} reconnecting in {delay:g}s (attempt {failures})")
            latest = state.latest_event()
            message = f"{engine_name} session {session_id}: {reason}; retry in {delay:g}s; last subtitle={latest.get('chunk') if latest else 'none'}"
            logger.warning(message)
            print(message, file=sys.stderr, flush=True)
            if len(rapid_failures) >= 5:
                stop_event.set()
                state.set_status(f"{engine_name} crashed 5 times in 5 minutes; stopped")
                print(f"{engine_name} crashed 5 times within 5 minutes; giving up. "
                      f"See {args.work_dir / 'crash.log'}.", file=sys.stderr, flush=True)
                break
            if stop_event.wait(delay):
                break
    finally:
        if pcm_stream is not None:
            pcm_stream.stop()
            audio_holder["proc"] = None
        handler.close()
        logger.removeHandler(handler)


def run_cloud_session(
    args: argparse.Namespace,
    state: State,
    stop_event: threading.Event,
    audio_holder: Dict[str, Optional[subprocess.Popen]],
    cloud_holder: Dict[str, Optional[subprocess.Popen]],
    browser_audio: BrowserAudioInput,
    pcm_stream: Optional[PcmStream],
    command: List[str],
    engine_name: str,
    session_id: str,
    connection_state: Dict[str, object],
) -> None:
    if not state.snapshot()["reconnecting"]:
        state.set_status(f"connecting to Alibaba Cloud {engine_name}")
    child_options = bundled_child_options()
    child_env = child_options.setdefault("env", os.environ.copy())
    child_env["LIVE_INTERPRETER_WORK_DIR"] = str(args.work_dir)
    child_env["LIVE_INTERPRETER_CRASH_LOG"] = str(args.work_dir / "crash.log")
    cloud_proc = subprocess.Popen(
        command,
        cwd=str(ROOT),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=0,
        **child_options,
    )
    cloud_holder["proc"] = cloud_proc
    ready = threading.Event()
    output_thread = threading.Thread(
        target=handle_cloud_output,
        args=(
            cloud_proc,
            state,
            ready,
            connection_state,
            args.asr_engine in QWEN_LIVE_MODELS
            or (
                args.translation_engine != "none"
                and (
                    args.asr_engine != "local-asr"
                    or bool(os.environ.get("DASHSCOPE_API_KEY", "").strip())
                )
            ),
            engine_name,
            session_id,
        ),
        daemon=True,
    )
    output_thread.start()
    stderr_thread = threading.Thread(
        target=forward_binary_stderr, args=(cloud_proc, engine_name), daemon=True
    )
    stderr_thread.start()

    restart_count = 0
    try:
        # Vocabulary list/create requests can take up to 30s before the WebSocket opens.
        startup_timeout = 90 if args.asr_engine in {"paraformer-mt", "qwen3.1-audio"} and (
        args.hotwords or args.hotwords_file) else 25
        if args.asr_engine == "local-asr":
            # No websocket and no vocabulary upload, but torch import plus a
            # 176 MB archive unpack can take a few seconds on a cold start.
            startup_timeout = 45
        deadline = time.monotonic() + startup_timeout
        while not ready.wait(0.1):
            if stop_event.is_set():
                return
            if cloud_proc.poll() is not None or time.monotonic() >= deadline:
                break
        if stop_event.is_set():
            return
        if not connection_state["ok"] or connection_state["ended"] or cloud_proc.poll() is not None:
            if not connection_state["error"]:
                connection_state["error"] = "connection initialization timed out or worker exited"
            return
        if args.audio_device == BROWSER_DEVICE:
            state.set_status("waiting for Edge tab audio")
            if not cloud_proc.stdin:
                raise RuntimeError(f"{engine_name} stream pipe is unavailable.")
            while not stop_event.is_set() and not connection_state["ended"] and cloud_proc.poll() is None:
                check_worker_alive(connection_state, cloud_proc)
                frame = browser_audio.read()
                if not frame:
                    continue
                cloud_proc.stdin.write(frame)
                cloud_proc.stdin.flush()
            return
        if pcm_stream is None:
            raise RuntimeError("PCM audio source is unavailable.")
        if not pcm_stream.alive():
            pcm_stream.start()
            audio_holder["proc"] = pcm_stream.proc
        while not stop_event.is_set() and not connection_state["ended"] and cloud_proc.poll() is None:
            if not pcm_stream.alive():
                restart_count += 1
                audio_holder["proc"] = None
                state.set_status("audio device changed; restarting capture")
                print(f"Realtime audio capture stopped; restarting (attempt {restart_count}).",
                      file=sys.stderr, flush=True)
                pcm_stream.restart()
                audio_holder["proc"] = pcm_stream.proc
            if not cloud_proc.stdin:
                raise RuntimeError(f"{engine_name} stream pipe is unavailable.")
            try:
                while not stop_event.is_set() and not connection_state["ended"] and cloud_proc.poll() is None:
                    check_worker_alive(connection_state, cloud_proc)
                    frame = pcm_stream.read(timeout=0.5)
                    if not frame:
                        if not pcm_stream.alive():
                            break
                        continue
                    cloud_proc.stdin.write(frame)
                    cloud_proc.stdin.flush()
            except (BrokenPipeError, OSError) as exc:
                raise RuntimeError(f"audio stream interrupted: {exc}") from exc
            if stop_event.is_set() or connection_state["ended"] or cloud_proc.poll() is not None:
                break
            stop_event.wait(min(3.0, 0.5 * max(1, restart_count)))
    except Exception as exc:
        if stop_event.is_set():
            return
        if not connection_state["error"]:
            connection_state["error"] = str(exc)
        print(f"{engine_name} stream error: {exc}", file=sys.stderr, flush=True)
    finally:
        if cloud_proc.stdin:
            try:
                cloud_proc.stdin.close()
            except OSError:
                pass
        stop_process(cloud_proc, pcm_input=True)
        output_thread.join(timeout=1)
        stderr_thread.join(timeout=1)
        if not connection_state["error"] and not stop_event.is_set():
            code = cloud_proc.returncode
            connection_state["error"] = (
                f"cloud worker exited: {runtime_safety.describe_exit_code(code)} (code {code})"
            )
        cloud_holder["proc"] = None
        for stream in (cloud_proc.stdout, cloud_proc.stderr):
            if stream:
                stream.close()


def translation_worker(
    args: argparse.Namespace,
    state: State,
    stop_event: threading.Event,
    jobs: "queue.Queue[Optional[Tuple[str, str]]]",
) -> None:
    translator = Translator(
        args.translation_engine,
        args.target_language,
        args.translate_device,
        args.translation_max_new_tokens,
    )
    while not stop_event.is_set():
        try:
            job = jobs.get(timeout=0.2)
        except queue.Empty:
            continue
        if job is None:
            return
        chunk_name, text = job
        try:
            started = time.monotonic()
            translated = translator.translate(text)
            elapsed_ms = int((time.monotonic() - started) * 1000)
            state.update_event(chunk_name, translated)
            if translated and translated != text:
                print(f"MT {chunk_name}: {elapsed_ms} ms -> {translated}", flush=True)
        except Exception as exc:
            state.set_status(f"translation error: {exc}")
            print(f"Failed to translate {chunk_name}: {exc}", file=sys.stderr, flush=True)


def enqueue_translation(jobs: "queue.Queue[Optional[Tuple[str, str]]]", item: Tuple[str, str]) -> None:
    try:
        jobs.put_nowait(item)
        return
    except queue.Full:
        pass
    try:
        jobs.get_nowait()
    except queue.Empty:
        pass
    try:
        jobs.put_nowait(item)
    except queue.Full:
        pass


def is_chinese_source(language: str) -> bool:
    return language in ("zh", "cn", "Chinese", "chinese")


def normalize_runtime_args(args: argparse.Namespace) -> None:
    if args.asr_engine == "streaming" and not is_chinese_source(args.source_language):
        print(
            f"Streaming ASR is Chinese-only; source language is {args.source_language}. "
            "Using SenseVoice multilingual ASR instead.",
            flush=True,
        )
        args.asr_engine = "sensevoice"

def worker_loop(args: argparse.Namespace, state: State, stop_event: threading.Event) -> None:
    effective_asr_engine = args.asr_engine
    asr: Optional[AsrEngine] = None
    try:
        asr = AsrEngine(effective_asr_engine, args.source_language, args.device, args)
    except Exception as exc:
        if effective_asr_engine != "streaming":
            raise
        print(f"{effective_asr_engine} ASR unavailable: {exc}", file=sys.stderr, flush=True)
        print("Falling back to SenseVoice ASR.", flush=True)
        effective_asr_engine = "sensevoice"
        asr = AsrEngine("sensevoice", args.source_language, args.device, args)
    translation_jobs: "queue.Queue[Optional[Tuple[str, str]]]" = queue.Queue(maxsize=args.translation_queue_size)
    translation_thread = threading.Thread(
        target=translation_worker, args=(args, state, stop_event, translation_jobs), daemon=True
    )
    translation_thread.start()
    processed: set = set()
    quiet_chunks = 0
    min_age = 0.15 if effective_asr_engine == "streaming" else 0.45
    min_seconds = (
        max(0.2, args.chunk_seconds * 0.35)
        if effective_asr_engine == "streaming"
        else max(0.25, args.chunk_seconds * 0.35)
    )
    state.set_status("listening")
    while not stop_event.is_set():
        did_work = False
        for chunk in iter_ready_chunks(args.chunks_dir, processed, min_age=min_age, min_seconds=min_seconds):
            processed.add(chunk)
            did_work = True
            try:
                rms, peak = wav_level(chunk)
                print(f"Audio level {chunk.name}: rms={rms:.1f}, peak={peak}", flush=True)
                if peak < args.min_audio_peak or rms < args.min_audio_rms:
                    quiet_chunks += 1
                    if quiet_chunks == 3 or quiet_chunks % 8 == 0:
                        message = (
                            "No audible input detected. The selected recording device is probably not receiving "
                            "system playback audio. Route Windows/Chrome output to VoiceMeeter Input, then select "
                            "VoiceMeeter Output here."
                        )
                        state.set_status("no audible input")
                        print(message, flush=True)
                    continue
                quiet_chunks = 0
                asr_started = time.monotonic()
                text = asr.transcribe(chunk)
                asr_elapsed_ms = int((time.monotonic() - asr_started) * 1000)
                if not text:
                    continue
                state.add_event(text, PENDING_TRANSLATION, chunk.name)
                print(f"ASR {chunk.name}: {asr_elapsed_ms} ms -> {text}", flush=True)
                if args.translation_engine == "none":
                    state.update_event(chunk.name, text)
                else:
                    enqueue_translation(translation_jobs, (chunk.name, text))
            except Exception as exc:
                state.set_status(f"error: {exc}")
                print(f"Failed to process {chunk}: {exc}", file=sys.stderr, flush=True)
        if not did_work:
            time.sleep(0.05 if effective_asr_engine == "streaming" else 0.12)
    if asr is not None:
        asr.close()
    try:
        translation_jobs.put_nowait(None)
    except queue.Full:
        pass


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Live desktop audio interpreter with optional screen recording.")
    parser.add_argument("--list-devices", action="store_true", help="List FFmpeg DirectShow devices and exit.")
    parser.add_argument("--audio-device", default="", help="DirectShow audio device name.")
    parser.add_argument("--loopback-capture", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--loopback-pcm-stream", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--loopback-chunks-dir", default="", help=argparse.SUPPRESS)
    parser.add_argument("--loopback-chunk-seconds", type=float, default=1.0, help=argparse.SUPPRESS)
    parser.add_argument("--source-language", default="auto", help="FunASR language: auto, zh, en, ja, ko, yue.")
    parser.add_argument(
        "--asr-engine",
        choices=[*QWEN_LIVE_MODELS, "gummy", "paraformer-mt", "qwen3.1-audio",
                 "local-asr", "streaming", "sensevoice"],
        default=session_config.DEFAULT_ENGINE,
    )
    parser.add_argument(
        "--asr-backup-engine",
        choices=["paraformer-mt", "local-asr"],
        default="paraformer-mt",
        help="Engine the primary hands over to when it stalls.  Main and backup are "
             "mutually exclusive; the launcher keeps them distinct.",
    )
    parser.add_argument(
        "--hotwords-injection",
        choices=["auto", "off"],
        default="auto",
        help="'off' disables ASR-stage glossary injection (the local engine has no "
             "speech-biasing input); the MT glossary is unaffected.",
    )
    parser.add_argument("--target-language", default="Chinese", help="Translation target language.")
    parser.add_argument("--translation-engine", choices=["qwen", "none"], default="qwen")
    #: Mirror of ``--translation-engine`` for callers that think in a switch;
    #: asr_fallback builds a backup command from these args and needs the same
    #: answer whichever spelling the caller used.
    parser.set_defaults(translation_enabled=True)
    parser.add_argument("--mt-model", default="qwen3.8-max", help="Text translation model for paraformer-mt / qwen-audio-stream.")
    parser.add_argument("--mt-mode", default="reference", choices=["force", "reference", "background"],
                        help="Translation prompt mode; reference is the precision-first default.")
    parser.add_argument("--asr-backup", action=argparse.BooleanOptionalAction, default=True,
                        help="Start a public Paraformer backup when the main ASR stalls.")
    parser.add_argument("--core-name-decision", action=argparse.BooleanOptionalAction,
                        default=True,
                        help="Low-false-alarm mode: ask the Decision API whether to drop "
                             "short-kana false insertions of the five members/MewType.")
    parser.add_argument("--chunk-commit", action=argparse.BooleanOptionalAction,
                        default=True,
                        help="Translate stable clause chunks while the VAD sentence is "
                             "still open; --no-chunk-commit restores sentence-level finals.")
    parser.add_argument("--precision-hotwords", action=argparse.BooleanOptionalAction,
                        default=True,
                        help="Precision-first hotword profile: drop short kana ASR "
                             "surfaces and ambiguous aliases.")
    parser.add_argument("--term-decision-tier", type=int, default=2,
                        help="Decision-gated hotword relationship tier: 1=core, "
                             "2=also first-degree terms (default 2).")
    parser.add_argument("--context-turns", type=int, default=0,
                        help="Previous subtitles sent as context; 0 disables it (default).")
    glossary_group = parser.add_mutually_exclusive_group()
    glossary_group.add_argument("--hotwords-file", default="", help="Saved source/target terminology JSON file.")
    glossary_group.add_argument("--hotwords", default="", help="External hotword glossary (.txt or JSON).")
    parser.add_argument("--device", default="auto", help="ASR device: auto, cpu, cuda:0.")
    parser.add_argument("--translate-device", default="auto", help="Translator device: auto, cpu, cuda:0.")
    parser.add_argument("--chunk-seconds", type=float, default=0.6)
    parser.add_argument("--streaming-chunk-pad-left", type=int, default=0)
    parser.add_argument("--streaming-chunk-stride", type=int, default=10)
    parser.add_argument("--streaming-chunk-pad-right", type=int, default=5)
    parser.add_argument("--streaming-encoder-lookback", type=int, default=4)
    parser.add_argument("--streaming-decoder-lookback", type=int, default=1)
    parser.add_argument("--gummy-max-end-silence", type=int, default=500)
    parser.add_argument("--aliyun-workspace-id", default=os.environ.get("DASHSCOPE_WORKSPACE_ID", ""))
    parser.add_argument("--aliyun-region", choices=["beijing", "singapore"], default="beijing")
    parser.add_argument("--visual-input", dest="visual_input", action="store_true", default=False)
    parser.add_argument("--no-visual-input", dest="visual_input", action="store_false")
    parser.add_argument("--translation-queue-size", type=int, default=6)
    parser.add_argument("--translation-max-new-tokens", type=int, default=72)
    parser.add_argument("--min-audio-rms", type=float, default=20.0)
    parser.add_argument("--min-audio-peak", type=int, default=200)
    parser.add_argument("--test-audio", action="store_true", help="Record a short sample and print input level.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--work-dir", default=str(ROOT / "runtime"))
    parser.add_argument("--record-screen", action="store_true", help="Record the desktop video while interpreting.")
    parser.add_argument("--screen-fps", type=int, default=12)
    parser.add_argument("--overlay", dest="overlay", action="store_true", default=True)
    parser.add_argument("--no-overlay", dest="overlay", action="store_false", help="Disable the draggable overlay window.")
    parser.add_argument("--overlay-window-mode", choices=["desktop", "alpha"], default="desktop",
                        help="Desktop transparent overlay or per-pixel alpha window for OBS/streaming capture.")
    parser.add_argument("--preview-overlay", action="store_true", help="Show local sample subtitles without audio or model calls.")
    parser.add_argument(
        "--overlay-geometry",
        type=parse_geometry,
        default=parse_geometry("1350x260+45+620"),
        help="Overlay size and position, for example 1350x260+45+620.",
    )
    parser.add_argument("--overlay-font", default="Microsoft YaHei")
    parser.add_argument("--overlay-font-size", type=int, default=15)
    parser.add_argument("--overlay-hold-seconds", type=float, default=8.0)
    parser.add_argument("--overlay-batch-min-chars", type=int, default=100)
    parser.add_argument("--overlay-batch-max-chars", type=int, default=215)
    parser.add_argument("--overlay-batch-max-events", type=int, default=4)
    parser.add_argument("--overlay-live-mode", dest="overlay_live_mode", action="store_true", default=True)
    parser.add_argument("--overlay-batch-mode", dest="overlay_live_mode", action="store_false")
    parser.add_argument("--overlay-live-events", type=int, default=3)
    parser.add_argument("--overlay-live-max-events", type=int, default=6)
    parser.add_argument("--overlay-live-max-chars", type=int, default=450)
    parser.add_argument("--overlay-rows", type=int, default=4,
                        help="Alpha subtitle window: maximum visual rows of scrolling sentence units.")
    parser.add_argument("--overlay-min-font-size", type=int, default=28,
                        help="Alpha subtitle window: minimum auto-shrunk glyph size for long units.")
    parser.add_argument("--overlay-final-hold-ms", type=int, default=1200,
                        help="Minimum time a final subtitle block stays before newer blocks replace it.")
    parser.add_argument("--overlay-merge-short-chars", type=int, default=4,
                        help="Fold final VAD fragments this short into a neighbouring sentence "
                             "instead of giving them their own row.")
    parser.add_argument("--overlay-width-scale", type=float, default=1.25,
                        help="One-time overlay width multiplier (default 1.25, +25%).")
    parser.add_argument("--overlay-color", default="#ffffff")
    parser.add_argument("--overlay-style", choices=("solid", "gradient"), default="solid")
    parser.add_argument("--overlay-alpha", type=float, default=0.94)
    parser.add_argument(
        "--overlay-show-source",
        action="store_true",
        default=True,
        help="Show recognized source text above the translation in the overlay (default: on).",
    )
    parser.add_argument("--overlay-hide-source", dest="overlay_show_source", action="store_false")
    args = parser.parse_args(argv)
    args.translation_enabled = bool(args.translation_engine != "none")
    raw_work_dir = str(args.work_dir or "").strip() or os.environ.get("LIVE_INTERPRETER_WORK_DIR", "").strip()
    args.work_dir = Path(raw_work_dir) if raw_work_dir else (ROOT / "runtime")
    args.chunks_dir = args.work_dir / "chunks"
    args.recordings_dir = args.work_dir / "recordings"
    return args


def main(argv: Optional[List[str]] = None) -> int:
    configure_environment()
    args = parse_args(argv)
    # One capability matrix decides what an engine implements; anything ticked
    # that this engine cannot honour is reported here rather than silently
    # ignored (the UI greys it out too, but scripts reach this path directly).
    for warning in session_config.unsupported_warnings({
            "asr_engine": args.asr_engine,
            "core_name_decision": bool(getattr(args, "core_name_decision", False)),
            "chunk_commit": bool(getattr(args, "chunk_commit", False)),
            "precision_hotwords": bool(getattr(args, "precision_hotwords", False))}):
        print(f"[warn] {warning}", file=sys.stderr, flush=True)
    glossary_path = args.hotwords or args.hotwords_file
    if glossary_path and not args.preview_overlay:
        try:
            config = hotwords.load(glossary_path)
        except hotwords.HotwordError as exc:
            print(f"Hotword file error: {exc}", file=sys.stderr, flush=True)
            return 2
        for warning in config.warnings:
            print(f"Hotword warning: {warning}", file=sys.stderr, flush=True)
        print(f"Hotwords: {config.summary()}", flush=True)
    if args.preview_overlay:
        args.overlay_hold_seconds = 86400
        state = State()
        state.add_event("これは前の字幕のプレビューです。", "这是字幕捕获测试（上一句历史预览，拖动可调整位置）。", "preview-history")
        state.update_event("preview-history", "这是字幕捕获测试（上一句历史预览，拖动可调整位置）。")
        state.add_event("これは字幕キャプチャのテストです。", "这是当前最新字幕：中文、English、123。", "preview")
        state.update_event("preview", "这是当前最新字幕：中文、English、123。")
        state.set_status("listening: local preview")
        preview_stop = threading.Event()
        threading.Thread(
            target=runtime_safety.watch_parent,
            args=(preview_stop, preview_stop.set),
            daemon=True,
        ).start()
        run_overlay_window(args, state, preview_stop)
        return 0
    if args.loopback_capture:
        if not args.loopback_chunks_dir:
            print("Missing --loopback-chunks-dir", file=sys.stderr)
            return 2
        try:
            record_wasapi_loopback(Path(args.loopback_chunks_dir), args.loopback_chunk_seconds)
        except WasapiDeviceInvalidated as exc:
            print(f"WASAPI loopback device invalidated: {exc}", flush=True)
            return WASAPI_RESTART_EXIT_CODE
        return 0
    if args.loopback_pcm_stream:
        try:
            record_wasapi_loopback(None, 0.0, pcm_output=sys.stdout.buffer)
        except WasapiDeviceInvalidated as exc:
            print(f"WASAPI loopback device invalidated: {exc}", file=sys.stderr, flush=True)
            return WASAPI_RESTART_EXIT_CODE
        except BrokenPipeError:
            return 0
        return 0
    if args.list_devices:
        return list_devices()
    if not args.audio_device:
        print("Missing --audio-device. Run --list-devices first.", file=sys.stderr)
        return 2
    if args.test_audio:
        try:
            rms, peak, path = test_audio_device(args.audio_device, args.work_dir)
        except RuntimeError as exc:
            print(str(exc), flush=True)
            return 3
        print(f"Audio test: rms={rms:.1f}, peak={peak}, file={path}", flush=True)
        if peak < args.min_audio_peak or rms < args.min_audio_rms:
            print(no_audio_hint(args.audio_device), flush=True)
            return 3
        print("Audio input looks active.", flush=True)
        return 0

    normalize_runtime_args(args)
    args.chunks_dir.mkdir(parents=True, exist_ok=True)
    args.recordings_dir.mkdir(parents=True, exist_ok=True)
    for old_chunk in args.chunks_dir.glob("chunk_*.wav"):
        try:
            old_chunk.unlink()
        except OSError:
            pass

    state = State()
    browser_audio = BrowserAudioInput()
    browser_visual = BrowserVisualInput(
        args.work_dir / "visual_frame.jpg",
        args.visual_input and args.asr_engine in QWEN_LIVE_MODELS and args.audio_device == BROWSER_DEVICE,
    )
    stop_event = threading.Event()
    server = ThreadingHTTPServer(
        ("127.0.0.1", args.port),
        make_handler(state, browser_audio, stop_event, browser_visual, args),
    )
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    print(f"Subtitle page: http://127.0.0.1:{args.port}", flush=True)

    audio_proc: Optional[subprocess.Popen] = None
    audio_holder: Dict[str, Optional[subprocess.Popen]] = {"proc": None}
    cloud_holder: Dict[str, Optional[subprocess.Popen]] = {"proc": None}
    screen_proc: Optional[subprocess.Popen] = None
    # Two different questions, two different sets:
    #   cloud_engines        needs the cloud (API key, Edge-tab audio allowed);
    #   worker_channel_engines  is driven by cloud_stream_loop, which owns the
    #                        PCM pump.  The local recogniser answers yes to the
    #                        second and no to the first -- it is offline, so no
    #                        key, but its audio still arrives through the loop.
    cloud_engines = {"gummy", "paraformer-mt", "qwen3.1-audio", *QWEN_LIVE_MODELS}
    worker_channel_engines = {*cloud_engines, "local-asr"}
    if args.asr_engine in worker_channel_engines:
        worker = threading.Thread(
            target=cloud_stream_loop,
            args=(args, state, stop_event, audio_holder, cloud_holder, browser_audio),
            daemon=True,
        )
    else:
        worker = threading.Thread(target=worker_loop, args=(args, state, stop_event), daemon=True)
    capture_monitor: Optional[threading.Thread] = None

    def request_stop(signum: int, frame: object) -> None:
        stop_event.set()
        state.set_status("stopping")

    threading.Thread(
        target=runtime_safety.watch_parent,
        args=(stop_event, lambda: request_stop(0, None)),
        kwargs={"interval": 2.0},
        name="parent-watchdog", daemon=True).start()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, request_stop)

    try:
        if args.record_screen:
            screen_proc = start_screen_recording(args.recordings_dir, args.screen_fps)
        if args.audio_device == BROWSER_DEVICE and args.asr_engine not in cloud_engines:
            raise RuntimeError("Edge tab audio requires a cloud realtime translation engine.")
        if args.asr_engine not in worker_channel_engines:
            audio_proc = start_audio_capture(args.audio_device, args.chunks_dir, args.chunk_seconds)
            audio_holder["proc"] = audio_proc
            capture_monitor = threading.Thread(
                target=monitor_capture_process, args=(audio_holder, args, state, stop_event), daemon=True
            )
            capture_monitor.start()
            threading.Thread(target=forward_capture_output, args=(audio_proc,), daemon=True).start()
        worker.start()
        if args.overlay:
            print("Transparent window: Live Interpreter Subtitles; use an alpha-capable WGC capture method." if args.overlay_window_mode == "alpha"
                  else "Overlay window: drag with left mouse button, right-click to exit.", flush=True)
            run_overlay_window(args, state, stop_event)
        else:
            while not stop_event.is_set():
                current_audio_proc = audio_holder.get("proc")
                if args.asr_engine not in worker_channel_engines and current_audio_proc is not None and current_audio_proc.poll() is not None:
                    raise RuntimeError(f"Audio capture stopped with exit code {current_audio_proc.returncode}")
                time.sleep(0.5)
    except KeyboardInterrupt:
        stop_event.set()
    except Exception as exc:
        state.set_status(f"error: {exc}")
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        stop_event.set()
        stop_process(audio_holder.get("proc") or audio_proc)
        stop_process(cloud_holder.get("proc"), pcm_input=True)
        stop_process(screen_proc)
        server.shutdown()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(runtime_safety.guard("backend-main", main))
