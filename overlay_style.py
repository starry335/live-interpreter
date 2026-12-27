"""Shared subtitle colour palette and outline geometry.

The GUI stores the human-readable label; the overlay accepts either the label
or a plain ``#RRGGBB`` colour.  Keeping this in one module avoids the launcher
and the overlay drifting apart when a member colour changes.
"""
from __future__ import annotations

import math
import sys
from typing import AbstractSet, Dict, Iterable, List, Mapping, Optional, Tuple

# Order is intentional: default first, then the member order requested in the UI.
OVERLAY_COLOR_OPTIONS: Tuple[Tuple[str, str], ...] = (
    ("默认（白色）", "#FFFFFF"),
    ("阿拉蕾", "#FFEE55"),
    ("藤都子", "#9977CC"),
    ("野乃花", "#FFBBCC"),
    ("由乃", "#EE5577"),
    ("律", "#4477CC"),
)
DEFAULT_LABEL = OVERLAY_COLOR_OPTIONS[0][0]
DEFAULT_COLOR = OVERLAY_COLOR_OPTIONS[0][1]
DARK_RIM = "#08080C"

# Only fonts shipped with Windows 10/11; no font files need to be installed.
OVERLAY_FONT_OPTIONS: Tuple[Tuple[str, str], ...] = (
    ("微软雅黑（推荐）", "Microsoft YaHei"),
    ("黑体（原方案）", "SimHei"),
)
MACOS_FONT_OPTIONS: Tuple[Tuple[str, str], ...] = (
    ("苹方（推荐）", "PingFang SC"),
    ("冬青黑体", "Hiragino Sans GB"),
    ("黑体-简", "Heiti SC"),
)
DEFAULT_FONT_LABEL = OVERLAY_FONT_OPTIONS[0][0]
DEFAULT_FONT = OVERLAY_FONT_OPTIONS[0][1]
FONT_BY_LABEL = {label: family for label, family in (*OVERLAY_FONT_OPTIONS, *MACOS_FONT_OPTIONS)}
FONT_LABEL_BY_FAMILY = {family: label for label, family in (*OVERLAY_FONT_OPTIONS, *MACOS_FONT_OPTIONS)}
FONT_KEYS = {
    "yahei": "Microsoft YaHei",
    "microsoft yahei": "Microsoft YaHei",
    "jhenghei": "Microsoft YaHei",
    "microsoft jhenghei": "Microsoft YaHei",
    "simhei": "SimHei",
    "黑体": "SimHei",
    "pingfang": "PingFang SC",
    "pingfang sc": "PingFang SC",
    "苹方": "PingFang SC",
    "hiragino": "Hiragino Sans GB",
    "hiragino sans gb": "Hiragino Sans GB",
    "冬青黑体": "Hiragino Sans GB",
    "heiti": "Heiti SC",
    "heiti sc": "Heiti SC",
    "黑体-简": "Heiti SC",
}


def platform_font_options() -> Tuple[Tuple[str, str], ...]:
    return MACOS_FONT_OPTIONS if sys.platform == "darwin" else OVERLAY_FONT_OPTIONS


def resolve_font_for_platform(value: object) -> str:
    family = normalize_font(value)
    if sys.platform == "darwin":
        if family == "Microsoft YaHei":
            return "PingFang SC"
        if family == "SimHei":
            return "Heiti SC"
    return family

# The gradient is the "梦限大" pink→azure band colour, last in the colour list.
# The pair is the official 梦限大MewType combination colour: #FF7788 + #0AAAF0.
# It is sampled top-to-bottom inside every subtitle line, so a longer sentence
# never shifts the colour endpoints (that horizontal version flickered).
GRADIENT_LABEL = "梦限大（渐变）"
TEXT_STYLE_OPTIONS: Tuple[Tuple[str, str], ...] = (
    ("白字黑边", "solid"),
    (GRADIENT_LABEL, "gradient"),
)
DEFAULT_TEXT_STYLE_LABEL = TEXT_STYLE_OPTIONS[0][0]
GRADIENT_START = "#FF7788"
GRADIENT_END = "#0AAAF0"
# Colour ramp of the band gradient, relative to the glyph box (0 = top of the
# letters, 1 = bottom).  Measured off the reference artwork: the pink holds
# through the upper third, the turn-over sits at the middle, and azure only
# arrives at the bottom edge.  A plain two-stop ramp put too much blue in the
# upper half.
GRADIENT_STOPS: Tuple[Tuple[float, str], ...] = (
    (0.00, GRADIENT_START),
    (0.30, GRADIENT_START),
    (0.50, "#BB7DA3"),
    (1.00, GRADIENT_END),
)

COLOR_BY_LABEL = {label: colour for label, colour in OVERLAY_COLOR_OPTIONS}
LABEL_BY_COLOR = {colour: label for label, colour in OVERLAY_COLOR_OPTIONS}
# Labels used by 0.4.3 before the emoji chips were removed.
LEGACY_COLOR_BY_LABEL = {
    "⬜ 默认（白色）": "#FFFFFF",
    "🟨 阿拉蕾": "#FFEE55",
    "🟪 藤都子": "#9977CC",
    "🩷 野乃花": "#FFBBCC",
    "🟥 由乃": "#EE5577",
    "🟦 律": "#4477CC",
}
KEY_TO_COLOR = {
    "default": "#FFFFFF",
    "white": "#FFFFFF",
    "arale": "#FFEE55",
    "miyako": "#9977CC",
    "nonoka": "#FFBBCC",
    "yuno": "#EE5577",
    "ritsu": "#4477CC",
}


def _normalise_hex(value: str) -> str | None:
    text = value.strip()
    if not text.startswith("#"):
        return None
    digits = text[1:]
    if len(digits) == 3 and all(ch in "0123456789abcdefABCDEF" for ch in digits):
        digits = "".join(ch * 2 for ch in digits)
    if len(digits) != 6 or any(ch not in "0123456789abcdefABCDEF" for ch in digits):
        return None
    return "#" + digits.upper()


def normalize(value: object) -> str:
    """Return a ``#RRGGBB`` colour for a label, key, or hex string."""
    if not isinstance(value, str) or not value.strip():
        return DEFAULT_COLOR
    text = value.strip()
    if text in COLOR_BY_LABEL:
        return COLOR_BY_LABEL[text]
    if text in LEGACY_COLOR_BY_LABEL:
        return LEGACY_COLOR_BY_LABEL[text]
    lowered = text.lower()
    if lowered in KEY_TO_COLOR:
        return KEY_TO_COLOR[lowered]
    hex_value = _normalise_hex(text)
    return hex_value if hex_value else DEFAULT_COLOR


def label_for(value: object) -> str:
    return LABEL_BY_COLOR.get(normalize(value), DEFAULT_LABEL)


def color_label(value: object) -> str:
    """Canonical GUI label for a saved label, legacy emoji label, or colour."""
    if not isinstance(value, str) or not value.strip():
        return DEFAULT_LABEL
    text = value.strip()
    if text in COLOR_BY_LABEL:
        return text
    if text in LEGACY_COLOR_BY_LABEL:
        return LABEL_BY_COLOR[LEGACY_COLOR_BY_LABEL[text]]
    for label, _ in OVERLAY_COLOR_OPTIONS:
        if label == text:
            return label
    return label_for(text)


def normalize_font(value: object) -> str:
    """Return a font family for a label, key, or family name.

    The empty fallback is platform-specific: an unset font on macOS must name a
    Mac family, not "Microsoft YaHei", or the first launch renders with a
    substitute face.
    """
    if not isinstance(value, str) or not value.strip():
        return platform_font_options()[0][1]
    text = value.strip()
    if text in FONT_BY_LABEL:
        return FONT_BY_LABEL[text]
    if text in FONT_LABEL_BY_FAMILY:
        return text
    lowered = text.lower()
    if lowered in FONT_KEYS:
        return FONT_KEYS[lowered]
    for family in FONT_LABEL_BY_FAMILY:
        if family.lower() == lowered:
            return family
    return platform_font_options()[0][1]


def font_label_for(value: object) -> str:
    return FONT_LABEL_BY_FAMILY.get(normalize_font(value), DEFAULT_FONT_LABEL)


def color_style(value: object) -> str:
    colour = normalize(value)
    if colour == "#FFFFFF":
        return "default"
    return "light" if colour in {"#FFEE55", "#FFBBCC"} else "normal"


def text_style_value(value: object) -> str:
    text = str(value or "").strip()
    labels = {label: key for label, key in TEXT_STYLE_OPTIONS}
    keys = {key for _, key in TEXT_STYLE_OPTIONS}
    if text in labels:
        return labels[text]
    return text if text in keys else "solid"


def text_style_label(value: object) -> str:
    key = text_style_value(value)
    return next(label for label, candidate in TEXT_STYLE_OPTIONS if candidate == key)


def outline_color(value: object) -> str:
    colour = normalize(value)
    return DARK_RIM if color_style(colour) in {"light", "default"} else colour


HISTORY_DIM = 0.62
LIGHT_HISTORY_DIM = 0.82
ARALE_HISTORY_COLOR = "#B8AA2E"


def default_history_color(theme: object, fill: object) -> str:
    """Default dimmed colour for past lines given the active theme and current fill."""
    norm_theme = normalize(theme)
    norm_fill = normalize(fill)
    if norm_theme == "#FFEE55" and norm_fill == "#FFEE55":
        return ARALE_HISTORY_COLOR
    factor = LIGHT_HISTORY_DIM if color_style(norm_theme) == "light" else HISTORY_DIM
    return dim_color(norm_fill, factor)


def fill_color(value: object, history: bool = False) -> str:
    """Glyph fill of a line: the member colour for light members, else white.

    Past lines keep the same hue but a darker shade (white becomes grey), so
    "old" and "new" are told apart by colour as well as by weight.
    """
    colour = normalize(value)
    fill = colour if color_style(colour) == "light" else "#FFFFFF"
    return default_history_color(colour, fill) if history else fill


def _mix(first: str, last: str, ratio: float) -> str:
    values = []
    for offset in (1, 3, 5):
        start = int(first[offset:offset + 2], 16)
        end = int(last[offset:offset + 2], 16)
        values.append(round(start + (end - start) * ratio))
    return "#" + "".join(f"{value:02X}" for value in values)


def gradient_color(progress: float) -> str:
    """Colour of the band ramp at ``progress`` (0 = top, 1 = bottom)."""
    ratio = max(0.0, min(1.0, float(progress)))
    previous_position, previous_colour = GRADIENT_STOPS[0]
    for position, colour in GRADIENT_STOPS[1:]:
        if ratio <= position:
            span = position - previous_position
            local = 0.0 if span <= 0 else (ratio - previous_position) / span
            return _mix(previous_colour, colour, local)
        previous_position, previous_colour = position, colour
    return GRADIENT_STOPS[-1][1]


def dim_color(value: object, factor: float = 0.58) -> str:
    colour = normalize(value)
    factor = max(0.0, min(1.0, float(factor)))
    red = int(int(colour[1:3], 16) * factor)
    green = int(int(colour[3:5], 16) * factor)
    blue = int(int(colour[5:7], 16) * factor)
    return f"#{red:02X}{green:02X}{blue:02X}"


def outline_widths(font_size: float) -> Tuple[float, float]:
    """Visible theme outline and dark rim widths, in pixels.

    Derived from the chosen 02 sample: 2px theme + 1px rim at 38px, with
    minimums so the 15px default still has a visible edge.
    """
    size = max(1.0, float(font_size))
    theme = max(1.0, size * 0.0526)
    rim = max(0.5, size * 0.0263)
    return theme, rim


def ring_offsets(radius: float, points: int = 16) -> List[Tuple[float, float]]:
    """Points on a circle; used to approximate a rounded outline in Tk/GDI+."""
    radius = max(0.0, float(radius))
    if radius <= 0.0:
        return [(0.0, 0.0)]
    count = max(8, int(points))
    return [
        (radius * math.cos(2.0 * math.pi * index / count),
         radius * math.sin(2.0 * math.pi * index / count))
        for index in range(count)
    ]


def hex_to_rgb(colour: str) -> Tuple[int, int, int]:
    value = normalize(colour)
    return (int(value[1:3], 16), int(value[3:5], 16), int(value[5:7], 16))


def hex_to_argb(colour: str, alpha: int = 255) -> int:
    red, green, blue = hex_to_rgb(colour)
    return ((alpha & 0xFF) << 24) | (red << 16) | (green << 8) | blue


def resolve_overlay_appearance(
    appearance: Optional[Mapping[str, object]] = None,
    *,
    explicit_keys: Optional[AbstractSet[str]] = None,
    fallback_color: object = DEFAULT_COLOR,
    fallback_style: object = "solid",
    fallback_font: object = "",
    fallback_font_size: float = 32,
    fallback_hold_seconds: float = 8,
    fallback_show_source: bool = False,
    default_opacity: Optional[int] = None,
) -> Dict[str, object]:
    """Merge live appearance overrides with startup fallbacks into one render payload.

    Every visual surface (/overlay, /events + browser extension, Windows alpha
    window, macOS native overlay) reads from this resolution so member presets
    — especially the ``normal`` presets (律 #4477CC, 藤都子 #9977CC, 由乃 #EE5577)
    whose colour lives in the ``2 * theme`` outline — never drift or fade out.
    """
    source: Dict[str, object] = dict(appearance) if isinstance(appearance, Mapping) else {}

    def _has_explicit(key: str) -> bool:
        return key in source and (explicit_keys is None or key in explicit_keys)

    raw_color = str(source.get("overlay_color") or "").strip()
    raw_style = str(source.get("overlay_style") or "").strip()
    if raw_color == GRADIENT_LABEL:
        theme = DEFAULT_COLOR
        gradient = True
    else:
        theme = normalize(raw_color) if raw_color else normalize(fallback_color)
        style_key = text_style_value(raw_style) if raw_style else text_style_value(fallback_style)
        gradient = style_key == "gradient"

    raw_font = str(source.get("overlay_font") or "").strip()
    font = resolve_font_for_platform(raw_font if raw_font else fallback_font)

    if _has_explicit("overlay_font_size"):
        font_size_raw = source.get("overlay_font_size")
    else:
        font_size_raw = fallback_font_size
    try:
        font_size = max(15, min(256, int(round(float(font_size_raw or 32)))))
    except (TypeError, ValueError):
        font_size = 32

    if _has_explicit("overlay_hold_seconds"):
        hold_raw = source.get("overlay_hold_seconds")
    else:
        hold_raw = fallback_hold_seconds
    try:
        hold_seconds = max(2, min(30, int(round(float(hold_raw or 8)))))
    except (TypeError, ValueError):
        hold_seconds = 8

    if _has_explicit("overlay_show_source"):
        show_source = bool(source.get("overlay_show_source"))
    else:
        show_source = bool(fallback_show_source)

    if _has_explicit("caption_opacity"):
        opacity_raw = source.get("caption_opacity")
    elif default_opacity is not None:
        opacity_raw = default_opacity
    else:
        opacity_raw = source.get("caption_opacity", 78)
    try:
        caption_opacity = max(0, min(100, int(round(float(opacity_raw)))))
    except (TypeError, ValueError):
        caption_opacity = 0 if default_opacity == 0 else 78

    try:
        outline_percent = max(0, min(250, int(round(float(source.get("outline_percent", 100))))))
    except (TypeError, ValueError):
        outline_percent = 100
    outline_factor = outline_percent / 100.0

    try:
        history_transparency = max(0, min(100, int(round(float(source.get("history_transparency", 0))))))
    except (TypeError, ValueError):
        history_transparency = 0

    custom_outline_hex = _normalise_hex(str(source.get("outline_color") or ""))
    custom_outline = bool(custom_outline_hex)
    custom_ink_hex = _normalise_hex(str(source.get("caption_ink") or ""))
    custom_history_hex = _normalise_hex(str(source.get("history_ink") or ""))

    style = color_style(theme)
    gradient_current = gradient and not bool(custom_ink_hex)
    history_gradient = gradient and not bool(custom_history_hex)
    has_accent = style == "normal" and not gradient and not custom_outline
    outer_rim = custom_outline_hex if custom_outline_hex else DARK_RIM
    stroke = custom_outline_hex if custom_outline_hex else (theme if has_accent else DARK_RIM)
    fill = custom_ink_hex if custom_ink_hex else (theme if (style == "light" and not gradient) else "#FFFFFF")
    if custom_history_hex:
        history_fill = custom_history_hex
    elif custom_ink_hex:
        history_fill = "#646070" if custom_ink_hex == "#22212A" else dim_color(custom_ink_hex, HISTORY_DIM)
    elif gradient:
        history_fill = dim_color("#FFFFFF", HISTORY_DIM)
    else:
        history_fill = default_history_color(theme, fill)

    theme_width, rim_width = outline_widths(font_size)
    outer_stroke_width = round(2.0 * (theme_width + rim_width) * outline_factor, 2)
    accent_stroke_width = round(2.0 * theme_width * outline_factor, 2) if has_accent else 0.0

    resolved: Dict[str, object] = {
        **source,
        "caption_background": _normalise_hex(str(source.get("caption_background") or "")) or "#1A1A1E",
        "caption_align": str(source.get("caption_align") or "center"),
        "caption_opacity": caption_opacity,
        "caption_spacing": int(source.get("caption_spacing") or 0),
        "caption_width": int(source.get("caption_width") or 100),
        "caption_corners": str(source.get("caption_corners") or "round"),
        "caption_presentation": str(source.get("caption_presentation") or "card"),
        "caption_ink": custom_ink_hex or "",
        "history_ink": custom_history_hex or "",
        "history_transparency": history_transparency,
        "outline_color": custom_outline_hex or "",
        "outline_percent": outline_percent,
        "overlay_font_size": font_size,
        "overlay_hold_seconds": hold_seconds,
        "overlay_show_source": show_source,
        "overlay_color": theme,
        "overlay_style": "gradient" if gradient else "solid",
        "overlay_font": font,
        # Resolved visual geometry & colour tokens consumed by web/extension/native renderers.
        "theme": theme,
        "style": style,
        "gradient": gradient_current,
        "history_gradient": history_gradient,
        "color": fill,
        "history_color": history_fill,
        "stroke": stroke,
        "outer_rim": outer_rim,
        "custom_outline": custom_outline,
        "has_accent": has_accent,
        "font": font,
        "font_size": font_size,
        "hold_seconds": hold_seconds,
        "show_source": show_source,
        "theme_width": round(theme_width, 3),
        "rim_width": round(rim_width, 3),
        "outer_stroke_width": outer_stroke_width,
        "accent_stroke_width": accent_stroke_width,
    }
    return resolved


def iter_options() -> Iterable[Tuple[str, str]]:
    return OVERLAY_COLOR_OPTIONS

