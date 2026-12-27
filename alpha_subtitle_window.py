"""Per-pixel alpha subtitle surface (Windows GDI+ / macOS native AppKit+CoreText)."""
from __future__ import annotations

import argparse
import ctypes as C
from ctypes import wintypes as W
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import overlay_style
import subtitle_appearance
import subtitle_lines
import subtitle_view


class RectF(C.Structure):
    _fields_ = [("x", C.c_float), ("y", C.c_float), ("width", C.c_float), ("height", C.c_float)]


class PointF(C.Structure):
    _fields_ = [("x", C.c_float), ("y", C.c_float)]


class BitmapHeader(C.Structure):
    _fields_ = [("size", W.DWORD), ("width", W.LONG), ("height", W.LONG),
                ("planes", W.WORD), ("bits", W.WORD), ("compression", W.DWORD),
                ("image_size", W.DWORD), ("xppm", W.LONG), ("yppm", W.LONG),
                ("colors", W.DWORD), ("important", W.DWORD)]


class StartupInput(C.Structure):
    _fields_ = [("version", W.UINT), ("callback", C.c_void_p), ("background", W.BOOL), ("codecs", W.BOOL)]


class Blend(C.Structure):
    _fields_ = [("operation", W.BYTE), ("flags", W.BYTE), ("opacity", W.BYTE), ("alpha", W.BYTE)]


class MonitorInfo(C.Structure):
    _fields_ = [("size", W.DWORD), ("monitor", W.RECT), ("work", W.RECT), ("flags", W.DWORD)]


def fit_monitor(rect: tuple[int, int, int, int],
                area: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """Clamp a window rect into a monitor work area when completely off-screen."""
    x, y, w, h = rect
    left, top, right, bottom = area
    x = max(left, min(x, max(left, right - w)))
    y = max(top, min(y, max(top, bottom - h)))
    return (x, y, w, h)


def monitor_area(user, monitor_handle) -> tuple[int, int, int, int]:
    info = MonitorInfo()
    info.size = C.sizeof(MonitorInfo)
    user.GetMonitorInfoW.argtypes = [W.HANDLE, C.POINTER(MonitorInfo)]
    user.GetMonitorInfoW.restype = W.BOOL
    if monitor_handle and user.GetMonitorInfoW(monitor_handle, C.byref(info)):
        return (info.work.left, info.work.top, info.work.right, info.work.bottom)
    return (0, 0, max(640, int(user.GetSystemMetrics(0))), max(480, int(user.GetSystemMetrics(1))))


def recover_if_offscreen(user, rect: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """Allow multi-monitor and partial off-screen placement; only recover if totally detached."""
    x, y, w, h = rect
    user.MonitorFromRect.argtypes = [C.POINTER(W.RECT), W.DWORD]
    user.MonitorFromRect.restype = W.HANDLE
    bounds = W.RECT(x, y, x + w, y + h)
    # MONITOR_DEFAULTTONULL = 0: returns NULL only if rect intersects no display at all.
    if user.MonitorFromRect(C.byref(bounds), 0):
        return rect
    # MONITOR_DEFAULTTONEAREST = 2: pull back onto nearest display work area.
    nearest = user.MonitorFromRect(C.byref(bounds), 2)
    return fit_monitor(rect, monitor_area(user, nearest))


def cursor_position(user) -> tuple[int, int]:
    point = W.POINT()
    user.GetCursorPos.argtypes = [C.POINTER(W.POINT)]
    user.GetCursorPos.restype = W.BOOL
    if not user.GetCursorPos(C.byref(point)):
        raise C.WinError(C.get_last_error())
    return (int(point.x), int(point.y))


def drag_target(cursor: tuple[int, int], offset: tuple[int, int],
                size: tuple[int, int]) -> tuple[int, int, int, int]:
    return (cursor[0] - offset[0], cursor[1] - offset[1], size[0], size[1])


def native_functions():
    user, gdi = C.WinDLL("user32", use_last_error=True), C.WinDLL("gdi32", use_last_error=True)
    signatures = (
        (user, "GetAncestor", W.HWND, [W.HWND, W.UINT]),
        (user, "GetWindowLongPtrW", C.c_ssize_t, [W.HWND, C.c_int]),
        (user, "SetWindowLongPtrW", C.c_ssize_t, [W.HWND, C.c_int, C.c_ssize_t]),
        (user, "SetWindowPos", W.BOOL, [W.HWND, W.HWND, C.c_int, C.c_int, C.c_int, C.c_int, W.UINT]),
        (user, "UpdateLayeredWindow", W.BOOL, [W.HWND, W.HDC, C.POINTER(W.POINT), C.POINTER(W.SIZE),
                                              W.HDC, C.POINTER(W.POINT), W.DWORD, C.POINTER(Blend), W.DWORD]),
        (gdi, "CreateCompatibleDC", W.HDC, [W.HDC]),
        (gdi, "CreateDIBSection", W.HANDLE, [W.HDC, C.POINTER(BitmapHeader), W.UINT,
                                          C.POINTER(C.c_void_p), W.HANDLE, W.DWORD]),
        (gdi, "SelectObject", W.HANDLE, [W.HDC, W.HANDLE]),
        (gdi, "DeleteObject", W.BOOL, [W.HANDLE]),
        (gdi, "DeleteDC", W.BOOL, [W.HDC]),
    )
    for library, name, result, arguments in signatures:
        function = getattr(library, name)
        function.restype, function.argtypes = result, arguments
    return user, gdi


def make_capturable(root) -> int:
    """Keep Tk's borderless HWND in normal capture/taskbar lists."""
    user, unused = native_functions()
    root.update_idletasks()
    hwnd = user.GetAncestor(root.winfo_id(), 2)
    style = user.GetWindowLongPtrW(hwnd, -20)
    C.set_last_error(0)
    previous = user.SetWindowLongPtrW(hwnd, -20, (style & ~0x80) | 0x40000 | 0x80000)
    if not previous and C.get_last_error():
        raise C.WinError(C.get_last_error())
    if not user.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x37):
        raise C.WinError(C.get_last_error())
    return hwnd


def _format_geometry(value: object) -> str:
    if isinstance(value, (tuple, list)) and len(value) == 4:
        w, h, x, y = (int(v) for v in value)
        return f"{w}x{h}{x:+d}{y:+d}"
    return str(value or "").strip()


def _system_dpi(user) -> int:
    if hasattr(user, "GetDpiForSystem"):
        try:
            user.GetDpiForSystem.argtypes = []
            user.GetDpiForSystem.restype = W.UINT
            dpi = int(user.GetDpiForSystem())
            if 48 <= dpi <= 480:
                return dpi
        except Exception:
            pass
    return 96


def _window_dpi(user, hwnd: int) -> int:
    if hwnd and hasattr(user, "GetDpiForWindow"):
        try:
            user.GetDpiForWindow.argtypes = [W.HWND]
            user.GetDpiForWindow.restype = W.UINT
            dpi = int(user.GetDpiForWindow(hwnd))
            if 48 <= dpi <= 480:
                return dpi
        except Exception:
            pass
    return _system_dpi(user)


def _scale_geometry(rect: tuple[int, int, int, int], scale: float) -> tuple[int, int, int, int]:
    """Scale logical 96-DPI (w, h, x, y) into physical pixels."""
    w, h, x, y = rect
    s = max(0.5, min(4.0, float(scale or 1.0)))
    return (
        max(1, int(round(w * s))),
        max(1, int(round(h * s))),
        int(round(x * s)),
        int(round(y * s)),
    )


class AlphaSurface:
    def __init__(self, width: int, height: int, family: str, font_size: int, color: str = "#FFFFFF",
                 gradient: bool = False, rows: int = 4, min_font_size: int = 28,
                 appearance: dict | None = None, dpi_scale: float = 1.0):
        self.width, self.height = width, height
        self.dpi_scale = max(0.5, min(4.0, float(dpi_scale or 1.0)))
        self.margin = 20.0 * self.dpi_scale
        self.gradient_mode = bool(gradient)
        self.rows = max(1, int(rows))
        self.min_font_size = max(15, int(min_font_size))
        self._fonts = {}
        base_theme_w, base_rim_w = overlay_style.outline_widths(font_size)
        self.theme_width = base_theme_w * self.dpi_scale
        self.rim_width = base_rim_w * self.dpi_scale
        self.text_size = float(font_size) * self.dpi_scale
        self.source_size = float(max(13.0, font_size * 0.65)) * self.dpi_scale
        if appearance is None:
            appearance = {**subtitle_appearance.DEFAULTS, "caption_opacity": 0}
        self.appearance = subtitle_appearance.normalize(appearance)
        palette = overlay_style.resolve_overlay_appearance(
            self.appearance,
            fallback_color=color,
            fallback_style="gradient" if gradient else "solid",
            fallback_font_size=font_size,
            default_opacity=int(self.appearance.get("caption_opacity", 0)),
        )
        self.theme_color = str(palette["theme"])
        self.mode = str(palette["style"])
        self.gradient_mode = bool(palette["gradient"])
        self.history_gradient = bool(palette["history_gradient"])
        self.outline_color = overlay_style.outline_color(self.theme_color)
        self.outline_factor = max(0.0, min(2.5, int(palette["outline_percent"]) / 100.0))
        self.custom_outline = bool(palette["custom_outline"])
        self.has_accent = bool(palette["has_accent"])
        self.rim_color = str(palette["outer_rim"])
        self.history_color = str(palette["history_color"])
        self.fade = max(0.0, min(1.0, 1.0 - int(palette["history_transparency"]) / 100.0))
        self.history_image = None
        self.history_graphics = None
        self.fade_attributes = None
        self.user, self.gdi = native_functions()
        self.gp = C.WinDLL("gdiplus")
        ptr = C.c_void_p
        output = C.POINTER(ptr)
        signatures = {
            "GdiplusStartup": [C.POINTER(C.c_size_t), C.POINTER(StartupInput), ptr],
            "GdipCreateBitmapFromScan0": [C.c_int, C.c_int, C.c_int, C.c_int, ptr, output],
            "GdipGetImageGraphicsContext": [ptr, output],
            "GdipCreateImageAttributes": [output],
            "GdipSetImageAttributesColorMatrix": [ptr, C.c_int, W.BOOL, C.POINTER(C.c_float), ptr, C.c_int],
            "GdipDrawImageRectRectI": [ptr, ptr, C.c_int, C.c_int, C.c_int, C.c_int,
                                       C.c_int, C.c_int, C.c_int, C.c_int, C.c_int, ptr, ptr, ptr],
            "GdipCreateFontFamilyFromName": [W.LPCWSTR, ptr, output],
            "GdipGetGenericFontFamilySansSerif": [output],
            "GdipCreateFont": [ptr, C.c_float, C.c_int, C.c_int, output],
            "GdipCreateSolidFill": [W.DWORD, output],
            "GdipCreateLineBrush": [C.POINTER(PointF), C.POINTER(PointF), W.DWORD, W.DWORD,
                                    C.c_int, output],
            "GdipSetLinePresetBlend": [ptr, C.POINTER(W.DWORD), C.POINTER(C.c_float), C.c_int],
            "GdipDeleteBrush": [ptr],
            "GdipGetPathWorldBounds": [ptr, C.POINTER(RectF), ptr, ptr],
            "GdipCreateStringFormat": [C.c_int, W.WORD, output],
            "GdipSetTextRenderingHint": [ptr, C.c_int],
            "GdipSetSmoothingMode": [ptr, C.c_int],
            "GdipGraphicsClear": [ptr, W.DWORD],
            "GdipDrawString": [ptr, W.LPCWSTR, C.c_int, ptr, C.POINTER(RectF), ptr, ptr],
            "GdipMeasureString": [ptr, W.LPCWSTR, C.c_int, ptr, C.POINTER(RectF), ptr,
                                  C.POINTER(RectF), C.POINTER(C.c_int), C.POINTER(C.c_int)],
            "GdipCreatePath": [C.c_int, output],
            "GdipDeletePath": [ptr],
            "GdipAddPathArc": [ptr, C.c_float, C.c_float, C.c_float, C.c_float, C.c_float, C.c_float],
            "GdipClosePathFigure": [ptr],
            "GdipAddPathString": [ptr, W.LPCWSTR, C.c_int, ptr, C.c_int, C.c_float,
                                  C.POINTER(RectF), ptr],
            "GdipWidenPath": [ptr, ptr, ptr, C.c_float],
            "GdipFillPath": [ptr, ptr, ptr],
            "GdipFillRectangle": [ptr, ptr, C.c_float, C.c_float, C.c_float, C.c_float],
            "GdipDrawPath": [ptr, ptr, ptr],
            "GdipCreatePen1": [W.DWORD, C.c_float, C.c_int, output],
            "GdipDeletePen": [ptr],
            "GdipSetPenLineJoin": [ptr, C.c_int],
            "GdipSetPenStartCap": [ptr, C.c_int],
            "GdipSetPenEndCap": [ptr, C.c_int],
            "GdipFlush": [ptr, C.c_int],
        }
        for name, arguments in signatures.items():
            function = getattr(self.gp, name)
            function.argtypes, function.restype = arguments, C.c_int
        self.gp.GdiplusShutdown.argtypes = [C.c_size_t]
        self.token = C.c_size_t()
        self.resources = []
        self.dc = self.bitmap = self.previous = None
        try:
            self.call("GdiplusStartup", C.byref(self.token), C.byref(StartupInput(1, None, False, False)), None)
            self.dc = self.gdi.CreateCompatibleDC(None)
            header = BitmapHeader(C.sizeof(BitmapHeader), width, -height, 1, 32, 0, width * height * 4, 0, 0, 0, 0)
            self.bits = ptr()
            self.bitmap = self.gdi.CreateDIBSection(self.dc, C.byref(header), 0, C.byref(self.bits), None, 0)
            if not self.dc or not self.bitmap:
                raise C.WinError(C.get_last_error())
            self.previous = self.gdi.SelectObject(self.dc, self.bitmap)
            self.image = self.create("GdipCreateBitmapFromScan0", "GdipDisposeImage", width, height, width * 4, 0xE200B, self.bits)
            self.graphics = self.create("GdipGetImageGraphicsContext", "GdipDeleteGraphics", self.image)
            self.call("GdipSetTextRenderingHint", self.graphics, 4)  # Grayscale antialias; ClearType is unsuitable for alpha.
            self.call("GdipSetSmoothingMode", self.graphics, 4)  # Smooth path outlines.
            if 0.0 < self.fade < 1.0:
                self.history_image = self.create(
                    "GdipCreateBitmapFromScan0", "GdipDisposeImage", width, height, 0, 0xE200B, None)
                self.history_graphics = self.create(
                    "GdipGetImageGraphicsContext", "GdipDeleteGraphics", self.history_image)
                self.call("GdipSetTextRenderingHint", self.history_graphics, 4)
                self.call("GdipSetSmoothingMode", self.history_graphics, 4)
                self.fade_attributes = self.create("GdipCreateImageAttributes", "GdipDisposeImageAttributes")
                matrix = (C.c_float * 25)(
                    1.0, 0.0, 0.0, 0.0, 0.0,
                    0.0, 1.0, 0.0, 0.0, 0.0,
                    0.0, 0.0, 1.0, 0.0, 0.0,
                    0.0, 0.0, 0.0, float(self.fade), 0.0,
                    0.0, 0.0, 0.0, 0.0, 1.0,
                )
                self.call("GdipSetImageAttributesColorMatrix",
                          self.fade_attributes, 1, True, matrix, None, 0)
            self.family = ptr()
            if self.gp.GdipCreateFontFamilyFromName(family, None, C.byref(self.family)):
                self.call("GdipGetGenericFontFamilySansSerif", C.byref(self.family))
            self.resources.append(("GdipDeleteFontFamily", self.family))
            self.font = self.create("GdipCreateFont", "GdipDeleteFont", self.family, float(self.text_size), 1, 2)
            self._fonts[int(round(self.text_size))] = self.font
            self.source_font = self.create("GdipCreateFont", "GdipDeleteFont", self.family, float(self.source_size), 0, 2)
            self.white = self.create("GdipCreateSolidFill", "GdipDeleteBrush", 0xFFFFFFFF)
            self.gray = self.create("GdipCreateSolidFill", "GdipDeleteBrush", 0xFFD0D0D0)
            self.black = self.create("GdipCreateSolidFill", "GdipDeleteBrush", 0xFF000000)
            self.outline = self.create("GdipCreateSolidFill", "GdipDeleteBrush",
                                       overlay_style.hex_to_argb(self.outline_color))
            self.shadow = self.create("GdipCreateSolidFill", "GdipDeleteBrush", 0x55000000)
            self.rim = self.create("GdipCreateSolidFill", "GdipDeleteBrush",
                                   overlay_style.hex_to_argb(self.rim_color))
            self.theme = self.create("GdipCreateSolidFill", "GdipDeleteBrush",
                                     overlay_style.hex_to_argb(self.theme_color))
            self.history = self.create("GdipCreateSolidFill", "GdipDeleteBrush",
                                       overlay_style.hex_to_argb(self.history_color))
            self.dim = self.create("GdipCreateSolidFill", "GdipDeleteBrush",
                                   overlay_style.hex_to_argb(overlay_style.dim_color(self.theme_color)))
            ink = str(self.appearance.get("caption_ink") or "")
            if ink:
                self.caption_ink = self.create("GdipCreateSolidFill", "GdipDeleteBrush",
                                               overlay_style.hex_to_argb(ink))
            else:
                self.caption_ink = None
            background = str(self.appearance.get("caption_background") or "#1A1A1E")
            opacity = max(0, min(100, int(self.appearance.get("caption_opacity") or 0)))
            argb = ((int(round(opacity * 2.55)) & 0xFF) << 24) | (
                int(background[1:], 16) & 0xFFFFFF)
            self.caption_background = self.create(
                "GdipCreateSolidFill", "GdipDeleteBrush", argb)
            self.format = self.create("GdipCreateStringFormat", "GdipDeleteStringFormat", 0, 0)
            pen_scale = max(0.01, self.outline_factor)
            self.rim_pen = self.create("GdipCreatePen1", "GdipDeletePen", 0xFF000000,
                                       max(0.5, (self.theme_width + self.rim_width) * 2.0 * pen_scale), 2)
            self.theme_pen = self.create("GdipCreatePen1", "GdipDeletePen", 0xFF000000,
                                         max(0.5, self.theme_width * 2.0 * pen_scale), 2)
            self.black_pen = self.create("GdipCreatePen1", "GdipDeletePen", 0xFF000000,
                                         max(0.5, 4.0 * self.dpi_scale * pen_scale), 2)
            self.shadow_pen = self.create("GdipCreatePen1", "GdipDeletePen", 0xFF000000,
                                          max(0.5, (self.theme_width + self.rim_width) * 2.0 * pen_scale), 2)
            for pen in (self.rim_pen, self.theme_pen, self.black_pen, self.shadow_pen):
                self.call("GdipSetPenLineJoin", pen, 2)
                self.call("GdipSetPenStartCap", pen, 2)
                self.call("GdipSetPenEndCap", pen, 2)
        except Exception:
            self.close()
            raise

    def call(self, name, *args):
        status = getattr(self.gp, name)(*args)
        if status:
            raise RuntimeError(f"{name} failed: GDI+ status {status}")

    def create(self, name, destructor, *args):
        value = C.c_void_p()
        self.call(name, *args, C.byref(value))
        self.resources.append((destructor, value))
        return value

    def measure(self, text, font, width):
        bounds, fitted, lines = RectF(), C.c_int(), C.c_int()
        self.call("GdipMeasureString", self.graphics, text, -1, font,
                  C.byref(RectF(0, 0, width, 100000)), self.format,
                  C.byref(bounds), C.byref(fitted), C.byref(lines))
        return bounds.height

    def font_for_size(self, size: int):
        key = int(size)
        font = self._fonts.get(key)
        if font is None:
            font = self.create("GdipCreateFont", "GdipDeleteFont", self.family,
                               float(key), 1, 2)
            self._fonts[key] = font
        return font

    def measure_width(self, text, font):
        bounds, fitted, lines = RectF(), C.c_int(), C.c_int()
        self.call("GdipMeasureString", self.graphics, text, -1, font,
                  C.byref(RectF(0, 0, 1_000_000, 1_000_000)), self.format,
                  C.byref(bounds), C.byref(fitted), C.byref(lines))
        return bounds.width

    def wrap(self, text, font, width):
        """Split the text into visual lines that fit ``width``.

        The surface owns the layout: every visual line is its own path, drawn at
        its own y.  Letting GDI+ wrap a paragraph inside a rectangle instead
        would make the whole paragraph one path, so one gradient would be spread
        over several visual lines (first line pink, second already blue).
        """
        lines = []
        for paragraph in text.splitlines():
            paragraph = paragraph.strip()
            if not paragraph:
                continue
            current = ""
            for character in paragraph:
                if not current:
                    current = character
                elif self.measure_width(current + character, font) > width:
                    lines.append(current)
                    current = character
                else:
                    current += character
            if current:
                lines.append(current)
        return lines

    def _line_gradient(self, top: float, height: float, dim: bool = False):
        """Ramp brush spanning exactly [top, top + height] of the surface.

        GDI+ only offers tiling for a line-gradient brush, so anything reaching
        outside this segment would repeat the ramp and show a hard pink step in
        the middle of a glyph.  Every caller therefore passes the measured glyph
        box (plus a margin), which the filled path can never exceed.  ``dim``
        uses the darker version of the same ramp for past lines.
        """
        point1 = PointF(20, top)
        point2 = PointF(20, top + max(1.0, height))
        stops = overlay_style.GRADIENT_STOPS
        colours = []
        for _, colour in stops:
            if dim:
                colour = overlay_style.dim_color(colour, overlay_style.HISTORY_DIM)
            colours.append(overlay_style.hex_to_argb(colour))
        brush = C.c_void_p()
        self.call("GdipCreateLineBrush", C.byref(point1), C.byref(point2),
                  colours[0], colours[-1], 0, C.byref(brush))
        colours = (W.DWORD * len(stops))(*colours)
        positions = (C.c_float * len(stops))(*[position for position, _ in stops])
        self.call("GdipSetLinePresetBlend", brush, colours, positions, len(stops))
        return brush

    def _fill_gradient(self, value: str, y: float, width: float, block_height: float,
                       style: int, size: float, dim: bool = False, x: float = 20.0,
                       graphics=None) -> None:
        """Fill one line with the band ramp, pinned to that line's glyph box.

        The box comes from the very path that gets filled, so the ramp always
        covers every pixel of the line and can never repeat.  No font metrics,
        no per-font constants, nothing to drift when the text changes.
        """
        target = graphics or self.graphics
        path = self._make_path(value, y, width, block_height, style, size, x)
        brush = None
        try:
            bounds = RectF()
            try:
                self.call("GdipGetPathWorldBounds", path, C.byref(bounds), None, None)
            except Exception:
                bounds = RectF()
            if bounds.height > 1.0:
                top, height = float(bounds.y), float(bounds.height)
            else:  # Measurement unavailable: fall back to the line box.
                top, height = y + block_height * 0.12, max(1.0, block_height * 0.76)
            margin = max(0.75, height * 0.02)
            brush = self._line_gradient(top - margin, height + margin * 2, dim=dim)
            self.call("GdipFillPath", target, brush, path)
        finally:
            if brush is not None:
                self.call("GdipDeleteBrush", brush)
            self.call("GdipDeletePath", path)

    def _make_path(self, value: str, y: float, width: float, block_height: float,
                   style: int, size: float, x: float = 20.0):
        path = C.c_void_p()
        self.call("GdipCreatePath", 0, C.byref(path))
        try:
            self.call("GdipAddPathString", path, value, -1, self.family, style, size,
                      C.byref(RectF(x, y, width, block_height + 8)), self.format)
        except Exception:
            self.call("GdipDeletePath", path)
            raise
        return path

    def _fill_widened(self, value: str, y: float, width: float, block_height: float,
                      style: int, size: float, pen, brush, dx: float = 0.0,
                      dy: float = 0.0, x: float = 20.0, graphics=None) -> None:
        target = graphics or self.graphics
        path = self._make_path(value, y + dy, width, block_height, style, size, x + dx)
        try:
            self.call("GdipWidenPath", path, pen, None, 0.25)
            self.call("GdipFillPath", target, brush, path)
        finally:
            self.call("GdipDeletePath", path)

    def _fill_path(self, value: str, y: float, width: float, block_height: float,
                   style: int, size: float, brush, x: float = 20.0, graphics=None) -> None:
        target = graphics or self.graphics
        path = self._make_path(value, y, width, block_height, style, size, x)
        try:
            self.call("GdipFillPath", target, brush, path)
        finally:
            self.call("GdipDeletePath", path)

    def draw(self, text: str = "", source: str = "", units=None):
        self.call("GdipGraphicsClear", self.graphics, 0)
        s = self.dpi_scale
        margin = self.margin
        width, height = max(1.0, self.width - margin * 2.0), max(1.0, self.height - margin * 2.0)
        text_unit = max(1.0, self.measure("国", self.font, width))
        source_unit = max(1.0, self.measure("国", self.source_font, width))

        source_lines = []
        if source:
            source_lines = self.wrap(source, self.source_font, width)
            limit = int((height * 0.3) // source_unit)
            if limit <= 0:
                source_lines = []
            else:
                source_lines = source_lines[-limit:]
        source_height = len(source_lines) * source_unit
        gap = (12.0 * s) if source_lines else 0.0
        room = max(text_unit, height - source_height - gap)

        if units is None:
            # Legacy paragraph view (desktop-equivalent merged text).  Kept for
            # compatibility and used by the current tests.
            text_lines = []
            if text:
                text_lines = self.wrap(text, self.font, width)
                limit = max(1, int(room // text_unit))
                text_lines = text_lines[-limit:]
                # Post-processing: a row with a single character is folded onto
                # the newest row before anything is painted.
                text_lines = subtitle_lines.merge_single_character_lines(text_lines)
                if text_lines and self.measure_width(text_lines[-1], self.font) > width:
                    # The carried characters made the newest row too wide: re-wrap
                    # it at the same width and keep the newest rows.
                    text_lines = (text_lines[:-1] + self.wrap(text_lines[-1], self.font, width))[-limit:]
            rows = [{"text": line, "newest": index == len(text_lines) - 1,
                     "truncated": False} for index, line in enumerate(text_lines)]
        else:
            # Sentence-unit view: whole units, bottom row = newest unit.
            # Keep the font size fixed for the whole sentence block.  If we
            # re-fit as the text grows, the already-frozen prefix visibly
            # re-wraps and jumps; the block should instead scroll.
            active_font = self.font
            active_size = float(self.text_size)
            text_unit = max(1.0, self.measure("国", active_font, width))
            budget = min(self.rows, max(0, int(room // text_unit)))
            blocks = subtitle_view.pack_lines(
                units, lambda value: self.measure_width(value, active_font), width, budget,
            ) if budget > 0 else []
            rows = []
            for index, block in enumerate(blocks):
                newest = index == len(blocks) - 1
                for line in block["lines"]:
                    rows.append({"text": line, "newest": newest,
                                 "truncated": bool(block.get("truncated"))})
        text_height = len(rows) * text_unit
        y = self.height - margin - text_height - source_height - gap
        content_top = y
        opacity = int(self.appearance.get("caption_opacity") or 0)
        presentation = str(self.appearance.get("caption_presentation") or "card")
        row_font = active_font if units is not None else self.font
        if opacity > 0 and (source_lines or rows):
            pad_edge = 6.0 * s
            pad_x = 10.0 * s
            pad_y = 2.0 * s
            boxes = []
            cur_y = content_top
            for line in source_lines:
                lx = self._line_x(line, self.source_font, width)
                lw = min(float(width), self.measure_width(line, self.source_font))
                boxes.append((max(pad_edge, lx - pad_x), cur_y - pad_y,
                              min(self.width - pad_edge * 2.0, lw + pad_x * 2.0), source_unit + pad_y * 2.0))
                cur_y += source_unit
            if source_lines:
                cur_y += gap
            for row in rows:
                if not row["newest"] and self.fade <= 0.0:
                    cur_y += text_unit
                    continue
                lx = self._line_x(row["text"], row_font, width)
                lw = min(float(width), self.measure_width(row["text"], row_font))
                boxes.append((max(pad_edge, lx - pad_x), cur_y - pad_y,
                              min(self.width - pad_edge * 2.0, lw + pad_x * 2.0), text_unit + pad_y * 2.0))
                cur_y += text_unit
            if presentation == "lines":
                for bx, by, bw, bh in boxes:
                    self._fill_rect(bx, by, bw, bh)
            elif boxes:
                left = max(pad_edge, min(b[0] for b in boxes) - pad_edge)
                top = max(pad_edge, min(b[1] for b in boxes) - 4.0 * s)
                right = min(self.width - pad_edge, max(b[0] + b[2] for b in boxes) + pad_edge)
                bottom = min(self.height - pad_edge, max(b[1] + b[3] for b in boxes) + 4.0 * s)
                self._fill_rect(left, top, max(1.0, right - left), max(1.0, bottom - top))
        for line in source_lines:
            sx = self._line_x(line, self.source_font, width)
            if self.outline_factor > 0:
                self._fill_widened(line, y, width, source_unit, 0, self.source_size,
                                   self.black_pen, self.black, x=sx)
            self._fill_path(line, y, width, source_unit, 0, self.source_size, self.gray, x=sx)
            y += source_unit
        if source_lines:
            y += gap
        use_fade_layer = self.history_graphics is not None and any(not row["newest"] for row in rows)
        if use_fade_layer:
            self.call("GdipGraphicsClear", self.history_graphics, 0)
        # Draw history rows first and composite fade layer BEFORE current rows so thick
        # history outlines/shadows never overlap on top of the active newest subtitle.
        row_positions = []
        row_y = y
        for row in rows:
            row_positions.append((row, row_y))
            row_y += text_unit
        y = row_y
        for row, ry in row_positions:
            if row["newest"] or self.fade <= 0.0:
                continue
            target = self.history_graphics if use_fade_layer else self.graphics
            if units is not None:
                self._draw_text_line(row["text"], ry, width, active_font,
                                     text_unit, False, active_size, graphics=target)
            else:
                self._draw_text_line(row["text"], ry, width, self.font,
                                     text_unit, False, self.text_size, graphics=target)
        if use_fade_layer:
            self.call("GdipFlush", self.history_graphics, 1)
            self.call("GdipDrawImageRectRectI",
                      self.graphics, self.history_image,
                      0, 0, self.width, self.height,
                      0, 0, self.width, self.height,
                      2, self.fade_attributes, None, None)
        for row, ry in row_positions:
            if not row["newest"]:
                continue
            if units is not None:
                self._draw_text_line(row["text"], ry, width, active_font,
                                     text_unit, True, active_size, graphics=self.graphics)
            else:
                self._draw_text_line(row["text"], ry, width, self.font,
                                     text_unit, True, self.text_size, graphics=self.graphics)
        if units is not None:
            heartbeat = int(units[-1].get("heartbeat") or 0) if units else 0
            if heartbeat > 0:
                last_row_y = (y - text_unit) if rows else (self.height - margin - text_unit)
                self._draw_heartbeat(heartbeat, last_row_y, width, text_unit)
        self.call("GdipFlush", self.graphics, 1)

    def _draw_heartbeat(self, count: int, y: float, width: float,
                        text_unit: float) -> None:
        """Draw waiting dots in the right margin, never as a new wrapped row."""
        text = "·" * max(1, min(int(count), 30))
        dot_width = max(1.0, self.measure_width(text, self.source_font))
        x = max(self.margin, self.width - self.margin - dot_width)
        path = self._make_path(text, y, width, text_unit, 0, self.source_size, x)
        try:
            self.call("GdipFillPath", self.graphics, self.dim, path)
        finally:
            self.call("GdipDeletePath", path)

    def _fill_rect(self, x: float, y: float, width: float, height: float) -> None:
        if height <= 0 or width <= 0:
            return
        w = float(max(1.0, width))
        h = float(max(1.0, height))
        if str(self.appearance.get("caption_corners") or "round") == "square":
            self.call("GdipFillRectangle", self.graphics, self.caption_background,
                      float(x), float(y), w, h)
            return
        diameter = min(24.0 * self.dpi_scale, w, h)
        if diameter <= 1.0:
            self.call("GdipFillRectangle", self.graphics, self.caption_background,
                      float(x), float(y), w, h)
            return
        left, top = float(x), float(y)
        right, bottom = left + w, top + h
        path = C.c_void_p()
        self.call("GdipCreatePath", 0, C.byref(path))
        try:
            self.call("GdipAddPathArc", path, left, top, diameter, diameter, 180.0, 90.0)
            self.call("GdipAddPathArc", path, right - diameter, top, diameter, diameter, 270.0, 90.0)
            self.call("GdipAddPathArc", path, right - diameter, bottom - diameter, diameter, diameter, 0.0, 90.0)
            self.call("GdipAddPathArc", path, left, bottom - diameter, diameter, diameter, 90.0, 90.0)
            self.call("GdipClosePathFigure", path)
            self.call("GdipFillPath", self.graphics, self.caption_background, path)
        finally:
            self.call("GdipDeletePath", path)

    def _line_x(self, line: str, font, width: float) -> float:
        align = str(self.appearance.get("caption_align") or "center")
        if align == "left":
            return self.margin
        measured = min(float(width), self.measure_width(line, font))
        if align == "right":
            return self.margin + max(0.0, float(width) - measured)
        return self.margin + max(0.0, (float(width) - measured) / 2.0)

    def _draw_text_line(self, line: str, y: float, width: float, font,
                        text_unit: float, current: bool, size: float,
                        graphics=None) -> None:
        target = graphics or self.graphics
        style = 1 if current else 0
        x = self._line_x(line, font, width)
        sdx = 2.0 * self.dpi_scale
        sdy = 3.0 * self.dpi_scale
        if self.outline_factor > 0:
            self._fill_widened(line, y, width, text_unit, style, size,
                               self.shadow_pen, self.shadow, dx=sdx, dy=sdy, x=x, graphics=target)
            self._fill_widened(line, y, width, text_unit, style, size,
                               self.rim_pen, self.rim, x=x, graphics=target)
            if self.has_accent:
                self._fill_widened(line, y, width, text_unit, style, size,
                                   self.theme_pen, self.outline, x=x, graphics=target)
        else:
            self._fill_path(line, y + sdy, width, text_unit, style, size,
                            self.shadow, x=x + sdx, graphics=target)
        use_gradient = self.gradient_mode if current else self.history_gradient
        if use_gradient:
            self._fill_gradient(line, y, width, text_unit, style, size, dim=not current, x=x, graphics=target)
            return
        if current:
            if self.caption_ink is not None:
                fill = self.caption_ink
            elif self.mode == "light":
                fill = self.theme
            else:
                fill = self.white
        else:
            fill = self.history
        self._fill_path(line, y, width, text_unit, style, size, fill, x=x, graphics=target)

    def present(self, hwnd: int, x: int, y: int):
        blend = Blend(0, 0, 255, 1)  # AC_SRC_ALPHA, not a color key or global opacity fade.
        if not self.user.UpdateLayeredWindow(hwnd, None, C.byref(W.POINT(x, y)),
                                             C.byref(W.SIZE(self.width, self.height)), self.dc,
                                             C.byref(W.POINT(0, 0)), 0, C.byref(blend), 2):
            raise C.WinError(C.get_last_error())

    def pixels(self):
        return C.string_at(self.bits, self.width * self.height * 4)

    def close(self):
        for name, value in reversed(self.resources):
            function = getattr(self.gp, name)
            function.argtypes = [C.c_void_p]
            function(value)
        self.resources.clear()
        if self.previous:
            self.gdi.SelectObject(self.dc, self.previous)
        if self.bitmap:
            self.gdi.DeleteObject(self.bitmap)
        if self.dc:
            self.gdi.DeleteDC(self.dc)
        self.bitmap = self.dc = self.previous = None
        if self.token.value:
            self.gp.GdiplusShutdown(self.token)
            self.token.value = 0


def _macos_overlay_helper() -> Path:
    here = Path(__file__).resolve().parent
    candidates = [
        here / "tools" / "SubtitleOverlay",
        here / "SubtitleOverlay",
    ]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "tools" / "SubtitleOverlay")
    exe_dir = Path(sys.executable).resolve().parent
    candidates.extend([
        exe_dir / "tools" / "SubtitleOverlay",
        exe_dir.parent / "Resources" / "tools" / "SubtitleOverlay",
        exe_dir.parent.parent / "Resources" / "tools" / "SubtitleOverlay",
    ])
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0]


def _estimate_text_width(text: str, font_size: float) -> float:
    """Approximate display width in points for CJK/ASCII packing in macOS helper."""
    width = 0.0
    for ch in text:
        code = ord(ch)
        if code < 128:
            width += font_size * 0.54
        else:
            width += font_size * 1.02
    return width


def source_fallback_enabled(args) -> bool:
    """Whether the overlay may show recognised text instead of a translation.

    Only when translation is switched off entirely (zero-cost mode).  While a
    translation is merely queued its slot stays empty on purpose: showing the
    raw Japanese there leaked untranslated lines into a translated view.
    """
    return str(getattr(args, "translation_engine", "qwen") or "qwen") == "none"


def _run_macos_alpha_subtitle_window(args, state, stop_event):
    from live_interpreter import (compose_live_units, load_overlay_geometry,
                                  save_overlay_geometry, widen_overlay_geometry)

    helper = _macos_overlay_helper()
    if not helper.is_file():
        raise RuntimeError(f"找不到 macOS 透明字幕组件：{helper}（请运行 ./build_mac.sh 编译 tools/SubtitleOverlay）")

    is_desktop = getattr(args, "overlay_window_mode", "alpha") == "desktop"
    geom_filename = "overlay_window.json" if is_desktop else "alpha_window.json"
    geom_path = Path(args.work_dir) / geom_filename
    appearance_path = (
        subtitle_appearance.path_from_env()
        or Path(args.work_dir) / subtitle_appearance.FILENAME
    )
    live_appearance = subtitle_appearance.LiveAppearance(appearance_path)
    had_saved_geom = geom_path.exists()
    width, height, x, y = load_overlay_geometry(geom_path, args.overlay_geometry)
    width_marker = Path(args.work_dir) / (
        "overlay_width_25pct_v2" if is_desktop else "alpha_width_25pct_v2"
    )
    if not width_marker.exists():
        if had_saved_geom or width < 1350:
            width, height, x, y = widen_overlay_geometry(
                width, height, x, y,
                scale=float(getattr(args, "overlay_width_scale", 1.25)),
            )
            save_overlay_geometry(geom_path, (width, height, x, y))
        try:
            width_marker.write_text("1", encoding="utf-8")
        except OSError:
            pass
    font_size = max(15, int(getattr(args, "overlay_font_size", 32)))
    color = overlay_style.normalize(getattr(args, "overlay_color", "#FFFFFF"))
    style = getattr(args, "overlay_style", "solid")
    font_family = overlay_style.resolve_font_for_platform(getattr(args, "overlay_font", "PingFang SC"))
    rows = max(1, int(getattr(args, "overlay_rows", 4)))
    is_preview = bool(getattr(args, "preview_overlay", False))

    default_opacity = 78 if is_desktop else 0
    cmd = [
        str(helper),
        "--geometry", f"{width}x{height}{x:+d}{y:+d}",
        "--geometry-file", str(geom_path),
        "--font", font_family,
        "--font-size", str(font_size),
        "--color", color,
        "--style", style,
        "--opacity", str(default_opacity),
        "--title", "Live Interpreter Subtitles" if not is_desktop else "Live Interpreter Overlay",
    ]
    if appearance_path and appearance_path.exists():
        cmd.extend(["--appearance-file", str(appearance_path)])
    if bool(getattr(args, "overlay_show_source", False)) and is_desktop:
        cmd.append("--show-source")
    if is_preview:
        cmd.append("--preview")

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )

    def _watch_stdout() -> None:
        if not proc.stdout:
            return
        for raw in proc.stdout:
            try:
                msg = json.loads(raw)
                if isinstance(msg, dict) and msg.get("event") == "closed":
                    stop_event.set()
                    return
            except ValueError:
                continue

    threading.Thread(target=_watch_stdout, name="macos-overlay-watch", daemon=True).start()

    hold_state = {"key": "", "until": 0.0}
    last_sent = None
    try:
        if is_preview:
            while not stop_event.is_set() and proc.poll() is None:
                time.sleep(0.15)
            return

        while not stop_event.is_set() and proc.poll() is None:
            snapshot = state.snapshot()
            now = float(snapshot["monotonic_now"])
            events = snapshot["events"]
            units = compose_live_units(
                events, rows, args.overlay_hold_seconds,
                args.overlay_live_max_chars, now=now,
                merge_short_chars=int(getattr(args, "overlay_merge_short_chars", 4)),
                allow_source=source_fallback_enabled(args),
            )
            hold_ms = max(0, int(getattr(args, "overlay_final_hold_ms", 1200)))
            finals = [unit for unit in units if bool(unit.get("final"))]
            if hold_state["key"] and now < hold_state["until"]:
                keep = []
                found = False
                for unit in units:
                    keep.append(unit)
                    if str(unit.get("key") or "") == hold_state["key"]:
                        found = True
                        break
                if found:
                    units = keep
            elif finals:
                latest_final = finals[-1]
                latest_key = str(latest_final.get("key") or "")
                if latest_key != hold_state["key"]:
                    hold_state["key"] = latest_key
                    hold_state["until"] = now + hold_ms / 1000.0
            elif hold_state["key"] and now >= hold_state["until"]:
                hold_state["key"] = ""

            raw_settings = live_appearance.refresh()
            settings = overlay_style.resolve_overlay_appearance(
                raw_settings,
                explicit_keys=live_appearance.explicit_keys,
                fallback_color=color,
                fallback_style=style,
                fallback_font=font_family,
                fallback_font_size=font_size,
                fallback_hold_seconds=args.overlay_hold_seconds,
                fallback_show_source=bool(getattr(args, "overlay_show_source", False)) and is_desktop,
                default_opacity=default_opacity,
            )

            active_font_size = max(15, int(settings.get("overlay_font_size") or font_size))
            width_scale = max(0.5, min(1.8, float(settings.get("caption_width", 100)) / 100.0))
            usable_width = max(120.0, (width - 48.0) / width_scale)

            packed = subtitle_view.pack_lines(
                units,
                lambda txt: _estimate_text_width(txt, float(active_font_size)),
                usable_width,
                rows,
            )
            line_payloads = []
            for b_idx, block in enumerate(packed):
                is_newest_block = (b_idx == len(packed) - 1)
                blines = list(block.get("lines") or [])
                hb = int(block.get("heartbeat") or 0)
                for l_idx, line_text in enumerate(blines):
                    line_payloads.append({
                        "text": str(line_text),
                        "newest": is_newest_block,
                        "heartbeat": hb if (is_newest_block and l_idx == len(blines) - 1) else 0,
                    })

            show_src = bool(settings.get("overlay_show_source", False))
            source_text = ""
            if show_src and events:
                originals = [str(e.get("source") or "").strip() for e in events if str(e.get("source") or "").strip()][-2:]
                source_text = "\n".join(originals)

            if not line_payloads and not source_text:
                line_payloads = [{"text": "等待声音", "newest": True, "heartbeat": 0}]

            signature = (
                subtitle_view.unit_signature(units),
                source_text,
                live_appearance.revision,
                tuple((lp["text"], lp["newest"], lp["heartbeat"]) for lp in line_payloads),
            )
            if signature != last_sent:
                payload = {
                    "lines": line_payloads,
                    "source": source_text,
                    "appearance": settings,
                }
                if proc.stdin:
                    try:
                        proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
                        proc.stdin.flush()
                    except OSError:
                        break
                last_sent = signature
            time.sleep(0.1)
    finally:
        if proc.poll() is None:
            if proc.stdin:
                try:
                    proc.stdin.write('{"quit":true}\n')
                    proc.stdin.flush()
                    proc.stdin.close()
                except OSError:
                    pass
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
        if proc.returncode and not stop_event.is_set():
            err_msg = ""
            if proc.stderr:
                try:
                    err_msg = proc.stderr.read().strip()
                except OSError:
                    pass
            if err_msg:
                raise RuntimeError(f"macOS 字幕窗口异常退出：{err_msg}")


def run_alpha_subtitle_window(args, state, stop_event):
    if sys.platform == "darwin":
        _run_macos_alpha_subtitle_window(args, state, stop_event)
        return
    import tkinter as tk
    from live_interpreter import (compose_live_units, load_overlay_geometry,
                                  parse_geometry, save_overlay_geometry,
                                  run_subtitle_mainloop)

    path = args.work_dir / "alpha_window.json"
    configured_path = path.with_name("alpha_configured_geometry.txt")
    appearance_path = (subtitle_appearance.path_from_env()
                       or args.work_dir / subtitle_appearance.FILENAME)
    live_appearance = subtitle_appearance.LiveAppearance(appearance_path)
    initial_settings = live_appearance.refresh()
    configured_geom = _format_geometry(
        initial_settings.get("overlay_geometry") or getattr(args, "overlay_geometry", "")
    )
    try:
        old_configured = configured_path.read_text(encoding="utf-8").strip()
    except OSError:
        old_configured = ""

    def remember_configured(value: str) -> None:
        if not value:
            return
        try:
            configured_path.write_text(value, encoding="utf-8")
        except OSError:
            pass

    user, _ = native_functions()
    if hasattr(user, "SetThreadDpiAwarenessContext"):
        try:
            user.SetThreadDpiAwarenessContext.argtypes = [C.c_void_p]
            user.SetThreadDpiAwarenessContext.restype = C.c_void_p
            user.SetThreadDpiAwarenessContext(C.c_void_p(-4))  # PER_MONITOR_AWARE_V2
        except Exception:
            pass

    initial_dpi = _system_dpi(user)
    initial_scale = initial_dpi / 96.0

    def save_physical_geometry(pw: int, ph: int, px: int, py: int, dpi_val: int) -> None:
        scale_val = max(0.5, float(dpi_val or 96) / 96.0)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps({
                    "width": int(pw),
                    "height": int(ph),
                    "x": int(px),
                    "y": int(py),
                    "dpi": int(dpi_val),
                    "physical": True,
                    "logical_width": max(1, int(round(pw / scale_val))),
                    "logical_height": max(1, int(round(ph / scale_val))),
                }, indent=2),
                encoding="utf-8",
            )
        except OSError:
            pass

    def load_physical_geometry() -> tuple[int, int, int, int]:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                w = int(raw["width"])
                h = int(raw["height"])
                x = int(raw["x"])
                y = int(raw["y"])
                if w >= 200 and h >= 80:
                    if raw.get("physical"):
                        return (w, h, x, y)
                    # Legacy 96-DPI saved geometry: scale once to physical pixels.
                    return _scale_geometry((w, h, x, y), initial_scale)
        except (OSError, ValueError, KeyError, TypeError):
            pass
        fallback = load_overlay_geometry(path, args.overlay_geometry)
        return _scale_geometry(fallback, initial_scale)

    if configured_geom and configured_geom != old_configured:
        try:
            lw, lh, lx, ly = parse_geometry(configured_geom)
            width, height, x, y = _scale_geometry((lw, lh, lx, ly), initial_scale)
            save_physical_geometry(width, height, x, y, initial_dpi)
            remember_configured(configured_geom)
        except (argparse.ArgumentTypeError, ValueError):
            width, height, x, y = load_physical_geometry()
    else:
        width, height, x, y = load_physical_geometry()
        if configured_geom and not old_configured:
            remember_configured(configured_geom)

    min_w = max(480, int(round(480 * initial_scale)))
    min_h = max(180, int(round(180 * initial_scale)))
    root = tk.Tk()
    x, y, width, height = recover_if_offscreen(user, (x, y, max(min_w, width), max(min_h, height)))
    root.title("Live Interpreter Subtitles")
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.geometry(f"{width}x{height}+0+0")
    root.minsize(min_w, min_h)
    hwnd = make_capturable(root)

    user.GetWindowRect.argtypes = [W.HWND, C.POINTER(W.RECT)]
    user.GetWindowRect.restype = W.BOOL
    user.IsIconic.argtypes = [W.HWND]
    user.IsIconic.restype = W.BOOL
    user.GetAsyncKeyState.argtypes = [C.c_int]
    user.GetAsyncKeyState.restype = C.c_short

    def position() -> tuple[int, int, int, int]:
        rect = W.RECT()
        if not user.GetWindowRect(hwnd, C.byref(rect)):
            raise C.WinError(C.get_last_error())
        return (int(rect.left), int(rect.top), max(1, int(rect.right - rect.left)), max(1, int(rect.bottom - rect.top)))

    def move_window(nx: int, ny: int, nw: int, nh: int) -> None:
        # SWP_NOZORDER (0x04) | SWP_NOACTIVATE (0x10) = 0x14 (20)
        if not user.SetWindowPos(hwnd, None, int(nx), int(ny), int(nw), int(nh), 20):
            raise C.WinError(C.get_last_error())

    move_window(x, y, width, height)
    surface, rendered = None, None
    surface_revision = -1
    surface_dpi = 0
    applied_configured = configured_geom
    drag: dict = {}
    drag_grace_until = 0.0
    rows = max(1, int(getattr(args, "overlay_rows", 4)))
    hold_state = {"key": "", "until": 0.0}

    def place(target: tuple[int, int, int, int]) -> None:
        tx, ty, tw, th = target
        move_window(tx, ty, tw, th)
        if surface is not None and (tw, th) == (surface.width, surface.height):
            surface.present(hwnd, tx, ty)

    def close():
        try:
            if not user.IsIconic(hwnd):
                px, py, pw, ph = position()
                save_physical_geometry(pw, ph, px, py, _window_dpi(user, hwnd))
        except OSError:
            pass
        stop_event.set()
        root.destroy()

    def refresh():
        nonlocal surface, rendered, surface_revision, surface_dpi, applied_configured
        if stop_event.is_set():
            close()
            return
        if user.IsIconic(hwnd):
            root.after(200, refresh)
            return
        if not drag and time.monotonic() >= drag_grace_until:
            try:
                cur_rect = position()
                recovered = recover_if_offscreen(user, cur_rect)
                if recovered != cur_rect:
                    place(recovered)
            except OSError:
                pass
        raw_settings = live_appearance.refresh()
        resolved = overlay_style.resolve_overlay_appearance(
            raw_settings,
            explicit_keys=live_appearance.explicit_keys,
            fallback_color=getattr(args, "overlay_color", "#FFFFFF"),
            fallback_style=getattr(args, "overlay_style", "solid"),
            fallback_font=getattr(args, "overlay_font", ""),
            fallback_font_size=max(15, getattr(args, "overlay_font_size", 32)),
            fallback_hold_seconds=getattr(args, "overlay_hold_seconds", 8),
            fallback_show_source=bool(getattr(args, "overlay_show_source", False)),
            default_opacity=0,
        )
        current_dpi = _window_dpi(user, hwnd)
        current_scale = current_dpi / 96.0
        # Apply live geometry edits from AppearanceView without fighting manual drags.
        new_geom = str(resolved.get("overlay_geometry") or "").strip()
        if new_geom and new_geom != applied_configured and not drag:
            applied_configured = new_geom
            try:
                lw, lh, lx, ly = parse_geometry(new_geom)
                if lw >= 480 and lh >= 180 and all(abs(v) < 100000 for v in (lw, lh, lx, ly)):
                    gw, gh, gx, gy = _scale_geometry((lw, lh, lx, ly), current_scale)
                    gx, gy, gw, gh = recover_if_offscreen(user, (gx, gy, gw, gh))
                    move_window(gx, gy, gw, gh)
                    save_physical_geometry(gw, gh, gx, gy, current_dpi)
                    remember_configured(new_geom)
                    rendered = None
            except (argparse.ArgumentTypeError, ValueError, OSError):
                pass

        snapshot = state.snapshot()
        now = float(snapshot["monotonic_now"])
        events = snapshot["events"]
        units = compose_live_units(
            events, rows, int(resolved["hold_seconds"]), args.overlay_live_max_chars,
            now=now,
            merge_short_chars=int(getattr(args, "overlay_merge_short_chars", 4)),
            allow_source=source_fallback_enabled(args),
        )
        hold_ms = max(0, int(getattr(args, "overlay_final_hold_ms", 1200)))
        finals = [unit for unit in units if bool(unit.get("final"))]
        if hold_state["key"] and now < hold_state["until"]:
            keep = []
            found = False
            for unit in units:
                keep.append(unit)
                if str(unit.get("key") or "") == hold_state["key"]:
                    found = True
                    break
            if found:
                units = keep
        elif finals:
            latest_final = finals[-1]
            latest_key = str(latest_final.get("key") or "")
            if latest_key != hold_state["key"]:
                hold_state["key"] = latest_key
                hold_state["until"] = now + hold_ms / 1000.0
        elif hold_state["key"] and now >= hold_state["until"]:
            hold_state["key"] = ""

        source = ""
        if bool(resolved.get("show_source")) and events:
            originals = [str(e.get("source") or "").strip() for e in events if str(e.get("source") or "").strip()][-2:]
            source = "\n".join(originals)

        if not units and not source and not bool(getattr(args, "preview_overlay", False)):
            units = [{"key": "__waiting__", "text": "等待声音", "final": True}]

        try:
            px, py, pw, ph = position()
        except OSError:
            root.after(100, refresh)
            return
        size = (max(1, pw), max(1, ph))
        key = (subtitle_view.unit_signature(units), source, size,
               live_appearance.revision, current_dpi)
        if key != rendered:
            if (surface is None or size != (surface.width, surface.height)
                    or live_appearance.revision != surface_revision
                    or current_dpi != surface_dpi):
                if surface:
                    surface.close()
                surface_revision = live_appearance.revision
                surface_dpi = current_dpi
                surface = AlphaSurface(*size, str(resolved["font"]), max(15, int(resolved["font_size"])),
                                       str(resolved["theme"]),
                                       gradient=bool(resolved["gradient"]),
                                       rows=rows,
                                       min_font_size=int(getattr(args, "overlay_min_font_size", 28)),
                                       appearance=resolved,
                                       dpi_scale=current_scale)
            surface.draw("", source, units=units)
            surface.present(hwnd, px, py)
            rendered = key
        root.after(100, refresh)

    def begin(_event):
        try:
            cx, cy = cursor_position(user)
            px, py, pw, ph = position()
        except OSError:
            return
        drag.update(offset=(cx - px, cy - py), size=(pw, ph), last=(px, py, pw, ph))
        root.after(16, track_drag)

    def motion(_event=None):
        if not drag:
            return
        try:
            pt = cursor_position(user)
        except OSError:
            return
        target = drag_target(pt, drag["offset"], drag["size"])
        if target != drag.get("last"):
            drag["last"] = target
            try:
                place(target)
            except OSError:
                pass

    def release(_event=None):
        nonlocal drag_grace_until
        if not drag:
            return
        try:
            pt = cursor_position(user)
            target = drag_target(pt, drag["offset"], drag["size"])
            place(target)
        except OSError:
            pass
        drag.clear()
        drag_grace_until = time.monotonic() + 0.5
        try:
            px, py, pw, ph = position()
            save_physical_geometry(pw, ph, px, py, _window_dpi(user, hwnd))
        except OSError:
            pass

    def track_drag():
        if not drag:
            return
        primary_vk = 2 if user.GetSystemMetrics(23) else 1  # SM_SWAPBUTTON
        if not (user.GetAsyncKeyState(primary_vk) & 0x8000):
            release()
            return
        motion()
        root.after(16, track_drag)

    root.bind("<ButtonPress-1>", begin)
    root.bind("<B1-Motion>", motion)
    root.bind("<ButtonRelease-1>", release)
    def remap(event):
        nonlocal hwnd, rendered
        if event.widget is root:
            hwnd = make_capturable(root)
            rendered = None
    root.bind("<Map>", remap)
    root.protocol("WM_DELETE_WINDOW", close)
    root.after(0, refresh)
    try:
        run_subtitle_mainloop(root, args.work_dir, stop_event)
    finally:
        if surface:
            surface.close()

