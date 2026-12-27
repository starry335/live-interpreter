"""Small, cached Windows and macOS application icons for the local audio picker."""
from __future__ import annotations

import base64
import ctypes as C
from functools import lru_cache
import os
from pathlib import Path
import struct
import subprocess
import sys
from typing import Dict, List, Optional, Tuple
import zlib

SIZE = 32
_MAC_ICON_CACHE: Dict[Tuple[str, str], str] = {}
_MAC_ICON_CACHE_MAX = 160
_WIN_WINDOW_ICON_CACHE: Dict[Tuple[int, str], str] = {}
_WIN_WINDOW_ICON_CACHE_MAX = 160


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def _png(black: bytes, white: bytes) -> str:
    """Reconstruct a true RGBA PNG from black-matted and white-matted BGRA renders."""
    scan = bytearray()
    visible = False
    for y in range(SIZE):
        scan.append(0)
        row_offset = y * SIZE * 4
        for x in range(SIZE):
            i = row_offset + x * 4
            b0, g0, r0 = black[i], black[i + 1], black[i + 2]
            b1, g1, r1 = white[i], white[i + 1], white[i + 2]
            # On black matte: c0 = a*C. On white matte: c1 = a*C + (255 - a).
            # Therefore a = 255 - (c1 - c0).
            alpha = max(
                0,
                min(
                    255,
                    255 - round(((r1 - r0) + (g1 - g0) + (b1 - b0)) / 3.0),
                ),
            )
            if alpha > 0:
                visible = True
                r = min(255, round(r0 * 255.0 / alpha))
                g = min(255, round(g0 * 255.0 / alpha))
                b = min(255, round(b0 * 255.0 / alpha))
            else:
                r = g = b = 0
            scan.extend((r, g, b, alpha))
    if not visible:
        return ""
    header = struct.pack(">IIBBBBB", SIZE, SIZE, 8, 6, 0, 0, 0)
    data = (
        bytes.fromhex("89504e470d0a1a0a")
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(bytes(scan), 6))
        + _chunk(b"IEND", b"")
    )
    return "data:image/png;base64," + base64.b64encode(data).decode("ascii")


@lru_cache(maxsize=1)
def _bindings():
    from ctypes import wintypes as W
    from alpha_subtitle_window import native_functions

    user, gdi = native_functions()
    kernel = C.WinDLL("kernel32", use_last_error=True)
    shell = C.WinDLL("shell32", use_last_error=True)

    kernel.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
    kernel.OpenProcess.restype = W.HANDLE
    kernel.CloseHandle.argtypes = [W.HANDLE]
    kernel.CloseHandle.restype = W.BOOL
    kernel.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD)]
    kernel.QueryFullProcessImageNameW.restype = W.BOOL

    shell.ExtractIconExW.argtypes = [W.LPCWSTR, C.c_int, C.POINTER(W.HICON), C.POINTER(W.HICON), W.UINT]
    shell.ExtractIconExW.restype = W.UINT

    user.DrawIconEx.argtypes = [
        W.HDC, C.c_int, C.c_int, W.HICON, C.c_int, C.c_int, W.UINT, W.HBRUSH, W.UINT,
    ]
    user.DrawIconEx.restype = W.BOOL
    user.DestroyIcon.argtypes = [W.HICON]
    user.DestroyIcon.restype = W.BOOL
    gdi.GdiFlush.argtypes = []
    gdi.GdiFlush.restype = W.BOOL

    callback_type = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    user.EnumWindows.argtypes = [callback_type, W.LPARAM]
    user.EnumWindows.restype = W.BOOL
    user.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
    user.GetWindowThreadProcessId.restype = W.DWORD
    user.IsWindowVisible.argtypes = [W.HWND]
    user.IsWindowVisible.restype = W.BOOL
    user.GetClassLongPtrW.argtypes = [W.HWND, C.c_int]
    user.GetClassLongPtrW.restype = C.c_size_t
    user.SendMessageTimeoutW.argtypes = [
        W.HWND, W.UINT, W.WPARAM, W.LPARAM, W.UINT, W.UINT, C.POINTER(C.c_size_t),
    ]
    user.SendMessageTimeoutW.restype = C.c_size_t
    return user, gdi, kernel, shell, callback_type


def _render(icon) -> str:
    if not icon:
        return ""
    from alpha_subtitle_window import BitmapHeader

    user, gdi, _, _, _ = _bindings()
    dc = gdi.CreateCompatibleDC(None)
    if not dc:
        return ""
    bitmap = previous = None
    try:
        header = BitmapHeader(
            C.sizeof(BitmapHeader), SIZE, -SIZE, 1, 32, 0, SIZE * SIZE * 4, 0, 0, 0, 0,
        )
        bits = C.c_void_p()
        bitmap = gdi.CreateDIBSection(dc, C.byref(header), 0, C.byref(bits), None, 0)
        if not bitmap or not bits.value:
            return ""
        previous = gdi.SelectObject(dc, bitmap)
        size = SIZE * SIZE * 4
        mattes: List[bytes] = []
        for matte in (0, 255):
            C.memset(bits, matte, size)
            if not user.DrawIconEx(dc, 0, 0, icon, SIZE, SIZE, 0, None, 3):
                return ""
            gdi.GdiFlush()
            mattes.append(C.string_at(bits, size))
        return _png(mattes[0], mattes[1])
    except Exception:
        return ""
    finally:
        if previous:
            gdi.SelectObject(dc, previous)
        if bitmap:
            gdi.DeleteObject(bitmap)
        gdi.DeleteDC(dc)


@lru_cache(maxsize=160)
def _from_exe(path: str, modified: int) -> str:
    from ctypes import wintypes as W

    user, _, _, shell, _ = _bindings()
    icon = W.HICON()
    count = shell.ExtractIconExW(path, 0, C.byref(icon), None, 1)
    if not count or not icon.value:
        return ""
    try:
        return _render(icon.value)
    finally:
        user.DestroyIcon(icon.value)


def process_icon(pid: int) -> str:
    """Return a cached 32x32 PNG data URI for a Windows process executable."""
    if os.name != "nt":
        return ""
    from ctypes import wintypes as W

    try:
        _, _, kernel, _, _ = _bindings()
        # PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = kernel.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return ""
        try:
            length = W.DWORD(4096)
            buf = C.create_unicode_buffer(length.value)
            if not kernel.QueryFullProcessImageNameW(handle, 0, buf, C.byref(length)):
                return ""
            path = buf.value
        finally:
            kernel.CloseHandle(handle)
        if not path or path.startswith("\\"):
            return ""
        modified = os.stat(path).st_mtime_ns
        return _from_exe(path, modified)
    except (OSError, ValueError, AttributeError):
        return ""


def fill_window_icons(apps: List[Dict[str, object]]) -> None:
    """Use icons supplied by running Windows HWNDs for executables without an icon."""
    if os.name != "nt":
        return
    missing = {}
    cache_keys: Dict[int, Tuple[int, str]] = {}
    for app in apps:
        if app.get("icon"):
            continue
        try:
            pid = int(app["pid"])
        except (KeyError, TypeError, ValueError):
            continue
        ck = (pid, str(app.get("created") or "").strip())
        if ck in _WIN_WINDOW_ICON_CACHE:
            cached = _WIN_WINDOW_ICON_CACHE[ck]
            if cached:
                app["icon"] = cached
            continue
        missing[pid] = app
        cache_keys[pid] = ck
    if not missing:
        return
    from ctypes import wintypes as W

    try:
        user, _, _, _, callback_type = _bindings()

        handles: Dict[int, List[int]] = {}

        def visit(hwnd, _):
            if not user.IsWindowVisible(hwnd):
                return True
            pid = W.DWORD(0)
            user.GetWindowThreadProcessId(hwnd, C.byref(pid))
            if pid.value in missing:
                handles.setdefault(pid.value, []).append(hwnd)
            return True

        cb = callback_type(visit)
        user.EnumWindows(cb, 0)

        for pid, app in missing.items():
            found_icon = ""
            for hwnd in handles.get(pid, ()):
                icon_handle = 0
                # WM_GETICON (0x7F = 127): ICON_BIG=1, ICON_SMALL2=2, ICON_SMALL=0
                for kind in (1, 2, 0):
                    result = C.c_size_t(0)
                    if user.SendMessageTimeoutW(hwnd, 127, kind, 0, 2, 35, C.byref(result)):
                        if result.value:
                            icon_handle = result.value
                            break
                if not icon_handle:
                    # GCLP_HICON=-14, GCLP_HICONSM=-34
                    for idx in (-14, -34):
                        val = user.GetClassLongPtrW(hwnd, idx)
                        if val:
                            icon_handle = val
                            break
                if icon_handle:
                    rendered = _render(icon_handle)
                    if rendered:
                        found_icon = rendered
                        app["icon"] = rendered
                        break
            if len(_WIN_WINDOW_ICON_CACHE) >= _WIN_WINDOW_ICON_CACHE_MAX:
                _WIN_WINDOW_ICON_CACHE.clear()
            _WIN_WINDOW_ICON_CACHE[cache_keys[pid]] = found_icon
    except (OSError, ValueError, AttributeError):
        return


def _fill_macos_icons(apps: List[Dict[str, object]], helper_path: Optional[Path]) -> None:
    """Populate 32x32 PNG app icons on macOS via ProcessAudio --icons."""
    if sys.platform != "darwin" or helper_path is None or not helper_path.exists():
        return
    uncached: List[Dict[str, object]] = []
    for app in apps:
        pid = str(app.get("pid") or "").strip()
        created = str(app.get("created") or "").strip()
        if not pid:
            continue
        cache_key = (pid, created)
        if cache_key in _MAC_ICON_CACHE:
            icon = _MAC_ICON_CACHE[cache_key]
            if icon:
                app["icon"] = icon
        else:
            uncached.append(app)
    if not uncached:
        return
    pids = ",".join(str(app["pid"]) for app in uncached)
    try:
        completed = subprocess.run(
            [str(helper_path), "--icons", pids],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return
    if completed.returncode != 0:
        return
    fetched: Dict[str, str] = {}
    for line in (completed.stdout or "").splitlines():
        parts = line.split("\t", 1)
        if len(parts) == 2 and parts[1].startswith("data:image/png;base64,"):
            fetched[parts[0].strip()] = parts[1].strip()
    if len(_MAC_ICON_CACHE) > _MAC_ICON_CACHE_MAX:
        _MAC_ICON_CACHE.clear()
    for app in uncached:
        pid = str(app.get("pid") or "").strip()
        created = str(app.get("created") or "").strip()
        icon = fetched.get(pid, "")
        _MAC_ICON_CACHE[(pid, created)] = icon
        if icon:
            app["icon"] = icon


def populate_app_icons(
    apps: List[Dict[str, object]],
    *,
    helper_path: Optional[Path] = None,
) -> None:
    """Best-effort icon enrichment for audio_sources() on both Windows and macOS."""
    if not apps:
        return
    if os.name == "nt":
        for app in apps:
            try:
                icon = process_icon(int(app["pid"]))
            except (KeyError, TypeError, ValueError):
                icon = ""
            if icon:
                app["icon"] = icon
        fill_window_icons(apps)
    elif sys.platform == "darwin":
        _fill_macos_icons(apps, helper_path)
