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
import shutil
import tempfile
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


def verify(path: Path) -> bool:
    """True when the archive is exactly the pinned file."""
    if not looks_complete(path):
        return False
    return sha256_of(path) == MODEL_SHA256


def download(url: str = RESOLVE_URL, target: Path = None,  # type: ignore[assignment]
             progress: Optional[Progress] = None,
             timeout: float = 60.0) -> Dict[str, object]:
    """Download ``url`` to ``target`` atomically, then verify the hash.

    Progress is reported per chunk.  The file is written to a temporary name in
    the destination directory and moved into place only after the size and
    SHA-256 match, so an interrupted download can never leave a half archive
    that later looks installed.
    """
    if target is None:
        raise ValueError("target is required")
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={
        "User-Agent": "LiveInterpreter/local-asr-download",
        "Accept": "*/*",
    })
    handle, temp_name = tempfile.mkstemp(prefix=".haas-", suffix=".part",
                                         dir=str(target.parent))
    os.close(handle)
    temporary = Path(temp_name)
    done = 0
    try:
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                total = int(response.headers.get("Content-Length") or MODEL_BYTES)
                with temporary.open("wb") as sink:
                    while True:
                        block = response.read(CHUNK_BYTES)
                        if not block:
                            break
                        sink.write(block)
                        done += len(block)
                        if progress is not None:
                            progress(done, total)
        except urllib.error.HTTPError as exc:
            raise DownloadError(f"Hugging Face 返回 HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            raise DownloadError(f"无法连接 Hugging Face：{reason}") from exc
        except (TimeoutError, OSError) as exc:
            raise DownloadError(f"下载中断：{type(exc).__name__}: {exc}") from exc
        size = temporary.stat().st_size
        if size != MODEL_BYTES:
            raise DownloadError(f"下载大小不符：期望 {MODEL_BYTES} 字节，实际 {size} 字节")
        digest = sha256_of(temporary)
        if digest != MODEL_SHA256:
            raise DownloadError("下载文件校验失败（SHA-256 不一致），已丢弃。")
        os.replace(temporary, target)
        return {"path": str(target), "bytes": size, "sha256": digest}
    finally:
        if temporary.exists():
            try:
                temporary.unlink()
            except OSError:
                pass


def human_bytes(value: int) -> str:
    """Decimal units, so the label matches the model card (176 MB, not 168 MiB)."""
    if value >= 1_000_000_000:
        return f"{value / 1_000_000_000:.2f} GB"
    if value >= 1_000_000:
        return f"{value / 1_000_000:.0f} MB"
    if value >= 1_000:
        return f"{value / 1_000:.0f} KB"
    return f"{value} B"