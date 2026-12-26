"""Local preferences with user-scoped OS secret protection for the API key.

Windows uses DPAPI (``dpapi:<base64>``). macOS uses the user's login Keychain
(``keychain:<account>``) so plaintext API keys are never written to disk.
"""
from __future__ import annotations

import base64
import ctypes as C
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

KEYCHAIN_SERVICE = "LiveInterpreter"
KEYCHAIN_DEFAULT_ACCOUNT = "aliyun_api_key"


def app_data_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "LiveInterpreter"
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "LiveInterpreter"
    return Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / "LiveInterpreter"


def _crypt(data: bytes, protect: bool) -> bytes:
    if os.name != "nt":
        raise OSError("当前平台不支持 Windows DPAPI。")

    from ctypes import wintypes as W

    class Blob(C.Structure):
        _fields_ = [("size", W.DWORD), ("data", C.c_void_p)]

    crypt = C.WinDLL("crypt32", use_last_error=True)
    kernel = C.WinDLL("kernel32", use_last_error=True)
    blob_pointer = C.POINTER(Blob)
    crypt.CryptProtectData.argtypes = [blob_pointer, W.LPCWSTR, blob_pointer, C.c_void_p, C.c_void_p, W.DWORD, blob_pointer]
    crypt.CryptUnprotectData.argtypes = [blob_pointer, C.c_void_p, blob_pointer, C.c_void_p, C.c_void_p, W.DWORD, blob_pointer]
    crypt.CryptProtectData.restype = crypt.CryptUnprotectData.restype = W.BOOL
    kernel.LocalFree.argtypes, kernel.LocalFree.restype = [C.c_void_p], C.c_void_p
    buffer = C.create_string_buffer(data)
    source = Blob(len(data), C.cast(buffer, C.c_void_p))
    result = Blob()
    function = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    description = "Live Interpreter API Key" if protect else None
    # CRYPTPROTECT_UI_FORBIDDEN; omit LOCAL_MACHINE to bind protection to this user.
    if not function(C.byref(source), description, None, None, None, 1, C.byref(result)):
        raise C.WinError(C.get_last_error())
    try:
        return C.string_at(result.data, result.size)
    finally:
        kernel.LocalFree(result.data)


def _keychain_set(account: str, value: str, *, service: str = KEYCHAIN_SERVICE) -> None:
    if not value:
        subprocess.run(
            ["/usr/bin/security", "delete-generic-password", "-s", service, "-a", account],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        return
    # Pass the secret over stdin? `security add-generic-password` takes -w; use -U to update in place.
    proc = subprocess.run(
        ["/usr/bin/security", "add-generic-password", "-U", "-s", service, "-a", account, "-w", value],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if proc.returncode != 0:
        raise OSError(f"写入 macOS 钥匙串失败: {(proc.stderr or '').strip() or proc.returncode}")


def _keychain_get(account: str, *, service: str = KEYCHAIN_SERVICE) -> str:
    proc = subprocess.run(
        ["/usr/bin/security", "find-generic-password", "-s", service, "-a", account, "-w"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if proc.returncode != 0:
        raise OSError(f"读取 macOS 钥匙串失败: {(proc.stderr or '').strip() or proc.returncode}")
    return proc.stdout.rstrip("\r\n")


def protect_api_key(value: str, *, account: str = KEYCHAIN_DEFAULT_ACCOUNT) -> str:
    if not value:
        if sys.platform == "darwin":
            _keychain_set(account, "")
        return ""
    if os.name == "nt":
        return "dpapi:" + base64.b64encode(_crypt(value.encode("utf-8"), True)).decode("ascii")
    if sys.platform == "darwin":
        _keychain_set(account, value)
        return f"keychain:{account}"
    raise OSError("当前平台尚未提供 API Key 加密存储。")


def unprotect_api_key(value: str) -> str:
    if not value:
        return ""
    if value.startswith("dpapi:"):
        return _crypt(base64.b64decode(value[6:], validate=True), False).decode("utf-8")
    if value.startswith("keychain:"):
        if sys.platform != "darwin":
            raise OSError("当前平台不支持 macOS 钥匙串。")
        account = value[9:].strip()
        if not account:
            raise ValueError("无法识别 API Key 钥匙串条目。")
        return _keychain_get(account)
    raise ValueError("无法识别 API Key 加密格式。")


def load(path: Path) -> dict:
    if not path.exists():
        return {}
    if path.stat().st_size > 1_000_000:
        raise ValueError("配置文件过大。")
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("配置文件格式错误。")
    return value


def save(path: Path, value: dict) -> None:
    if "aliyun_api_key" in value:
        raise ValueError("API Key 必须加密后保存。")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()
