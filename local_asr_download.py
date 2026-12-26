"""Hugging Face download of the local recogniser archive.

The local ASR engine needs a 176 MB safetensors file.  Shipping it inside the
installer would double the download for users who never pick the local engine,
so it is fetched on demand instead -- only after the user has explicitly agreed
to a network download (see the launcher's confirmation window).

Name of the file, byte size and SHA-256 come from the Hugging Face LFS metadata
of ``StudioYebisu-ship-it/Haas-ja-v1.5-Ternary-4bit`` and are pinned here, so a
silently replaced upstream file is rejected rather than loaded.
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Dict, Optional

REPO_ID = "StudioYebisu-ship-it/Haas-ja-v1.5-Ternary-4bit"
MODEL_FILENAME = "haas-ja-ternary.safetensors"
REPO_PATH = f"output/{MODEL_FILENAME}"
# Hugging Face LFS metadata (oid == sha256), fetched 2026-12-20.
MODEL_BYTES = 176_211_094
MODEL_SHA256 = "7336e3c5430803d504587f0365b16488f444116f6c6b8f087c57ceb62f0ab1c7"
MODEL_SIZE_LABEL = "176 MB"
RESOLVE_URL = f"https://huggingface.co/{REPO_ID}/resolve/main/{REPO_PATH}"
CHUNK_BYTES = 1 << 18
#: Abort when no byte arrives for this long.  A cross-border link can stall
#: mid-transfer without closing the socket; without this the UI would spin
#: forever (observed: stuck at 158 MB with no progress and no error).
STALL_SECONDS = float(os.environ.get("LIVE_INTERPRETER_DOWNLOAD_STALL", "45") or 45)
PART_SUFFIX = ".part"

Progress = Callable[[int, int], None]  # (bytes_done, bytes_total)


class DownloadError(RuntimeError):
    """Download failed; the message is user-facing and already redacted."""


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(CHUNK_BYTES), b""):
            digest.update(block)
    return digest.hexdigest()


def looks_complete(path: Path) -> bool:
    """Cheap check used before the expensive hash: size only."""
    try:
        return path.is_file() and path.stat().st_size == MODEL_BYTES
    except OSError:
        return False


def macos_system_proxy() -> str:
    """Proxy URL from the macOS network settings, or "" when none applies.

    A Finder-launched app inherits no shell environment, so ``HTTPS_PROXY`` is
    usually absent even when Clash/Surge is running and the system proxy is on.
    China-to-Hugging-Face downloads depend on that proxy, so read it from
    ``scutil`` instead of failing with a confusing SSL error.
    """
    if sys.platform != "darwin":
        return ""
    if os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy"):
        return ""  # the environment already wins; do not override it
    try:
        output = subprocess.run(["scutil", "--proxy"], capture_output=True,
                                text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    for scheme, enable, host, port in (
        ("https", "HTTPSEnable", "HTTPSProxy", "HTTPSPort"),
        ("http", "HTTPEnable", "HTTPProxy", "HTTPPort"),
    ):
        if not re.search(rf"{enable}\s*:\s*1", output):
            continue
        host_match = re.search(rf"{host}\s*:\s*(\S+)", output)
        port_match = re.search(rf"{port}\s*:\s*(\d+)", output)
        if host_match and port_match:
            return f"http://{host_match.group(1)}:{port_match.group(1)}"
    return ""


def _opener():
    proxy = macos_system_proxy()
    if proxy:
        return urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    return urllib.request.build_opener()


def verify(path: Path) -> bool:
    """True when the archive is exactly the pinned file."""
    if not looks_complete(path):
        return False
    return sha256_of(path) == MODEL_SHA256


def part_path(target: Path) -> Path:
    """Stable partial file, so a retry resumes instead of restarting."""
    return target.with_name("." + target.name + PART_SUFFIX)


def download(url: str = RESOLVE_URL, target: Path = None,  # type: ignore[assignment]
             progress: Optional[Progress] = None,
             timeout: float = 30.0,
             stall_seconds: float = STALL_SECONDS) -> Dict[str, object]:
    """Download ``url`` to ``target``, resuming a previous attempt, then verify.

    The body accumulates in a stable ``.<name>.part`` file, so a dropped
    cross-border link can continue with an HTTP Range request instead of
    spending the whole 176 MB again.  The finished file is moved into place only
    after the byte count and SHA-256 match, so a half archive can never look
    installed.

    ``stall_seconds`` bounds how long a single read may block without data: a
    stalled socket is turned into a clear, retryable error.
    """
    if target is None:
        raise ValueError("target is required")
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = part_path(target)
    resumed_from = partial.stat().st_size if partial.is_file() else 0
    if resumed_from >= MODEL_BYTES:
        # A complete-length partial from a previous run: verify or start over.
        if verify(partial):
            os.replace(partial, target)
            return {"path": str(target), "bytes": MODEL_BYTES,
                    "sha256": MODEL_SHA256, "resumed_from": resumed_from}
        resumed_from = 0
    if resumed_from == 0 and partial.is_file():
        # Length beyond the expected size cannot be resumed from; start clean.
        try:
            partial.unlink()
        except OSError:
            pass

    headers = {
        "User-Agent": "LiveInterpreter/local-asr-download",
        "Accept": "*/*",
    }
    if resumed_from:
        headers["Range"] = f"bytes={resumed_from}-"
    request = urllib.request.Request(url, headers=headers)
    done = resumed_from
    try:
        open_timeout = min(timeout, stall_seconds) if stall_seconds and stall_seconds > 0 else timeout
        try:
            with _opener().open(request, timeout=open_timeout) as response:
                sock = getattr(getattr(getattr(response, "fp", None), "raw", None), "_sock", None)
                if sock is not None and stall_seconds and stall_seconds > 0:
                    try:
                        sock.settimeout(stall_seconds)
                    except OSError:
                        pass
                if resumed_from and response.status != 206:
                    # Server ignored the Range header; restart cleanly.
                    resumed_from = done = 0
                with partial.open("ab" if resumed_from else "wb") as sink:
                    while True:
                        block = response.read(CHUNK_BYTES)
                        if not block:
                            break
                        sink.write(block)
                        done += len(block)
                        if progress is not None:
                            progress(done, MODEL_BYTES)
        except urllib.error.HTTPError as exc:
            raise DownloadError(f"Hugging Face 返回 HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            raise DownloadError(f"无法连接 Hugging Face：{reason}") from exc
        except (TimeoutError, OSError) as exc:
            raise DownloadError(
                f"网络停滞超过 {stall_seconds:.0f} 秒，已中断（可重试续传）："
                f"{type(exc).__name__}") from exc
        size = partial.stat().st_size
        if size != MODEL_BYTES:
            raise DownloadError(
                f"下载不完整：已收到 {size} / {MODEL_BYTES} 字节（可重试续传）")
        digest = sha256_of(partial)
        if digest != MODEL_SHA256:
            try:
                partial.unlink()
            except OSError:
                pass
            raise DownloadError("下载文件校验失败（SHA-256 不一致），已丢弃。")
        os.replace(partial, target)
        return {"path": str(target), "bytes": size, "sha256": digest,
                "resumed_from": resumed_from}
    except BaseException:
        # Keep the partial file: the next attempt resumes from it.
        raise


def human_bytes(value: int) -> str:
    """Decimal units, so the label matches the model card (176 MB, not 168 MiB)."""
    if value >= 1_000_000_000:
        return f"{value / 1_000_000_000:.2f} GB"
    if value >= 1_000_000:
        return f"{value / 1_000_000:.0f} MB"
    if value >= 1_000:
        return f"{value / 1_000:.0f} KB"
    return f"{value} B"
