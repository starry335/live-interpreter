"""Shared subtitle appearance settings.

The launcher writes one JSON file; the alpha window and web/extension clients
read it.  Keeping the schema in one module prevents the five visual surfaces
from drifting apart.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Dict, FrozenSet, Optional, Tuple

import overlay_style

ENV_PATH = "LIVEINTERPRETER_SUBTITLE_APPEARANCE"
FILENAME = "subtitle-appearance.json"

DEFAULTS: Dict[str, object] = {
    "active_preset": "",
    "preset_colors": {},
    "caption_background": "#1A1A1E",
    "caption_align": "center",
    "caption_opacity": 78,
    "caption_spacing": 0,
    "caption_width": 100,
    "caption_corners": "round",
    "caption_presentation": "card",
    "caption_ink": "",
    "history_ink": "",
    "history_transparency": 0,
    "outline_color": "",
    "outline_percent": 100,
    "overlay_font_size": 15,
    "overlay_hold_seconds": 8,
    "overlay_show_source": False,
    "overlay_color": "",
    "overlay_style": "",
    "overlay_font": "",
    "overlay_geometry": "",
}

COLOR_FIELDS: Tuple[str, ...] = (
    "caption_ink",
    "history_ink",
    "outline_color",
    "caption_background",
)
PRESET_IDS: Tuple[str, ...] = (
    "default",
    "arale",
    "miyako",
    "nonoka",
    "yuno",
    "ritsu",
    "gradient",
)

_HEX = set("0123456789abcdefABCDEF")


def _hex(value: object) -> str:
    text = str(value or "").strip().upper()
    if len(text) == 7 and text.startswith("#") and all(ch in _HEX for ch in text[1:]):
        return text
    return ""


def colors_of(data: Optional[Dict[str, object]]) -> Dict[str, str]:
    """Extract the four per-preset colour fields with safe defaults."""
    source = data if isinstance(data, dict) else {}
    return {
        key: _hex(source.get(key)) or str(DEFAULTS[key])
        for key in COLOR_FIELDS
    }


def _number(value: object, low: float, high: float, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number or number in (float("inf"), float("-inf")):
        return default
    return max(low, min(high, number))


def normalize(data: Optional[Dict[str, object]]) -> Dict[str, object]:
    source = data if isinstance(data, dict) else {}
    result = {**DEFAULTS, "preset_colors": {}}
    background = _hex(source.get("caption_background"))
    if background:
        result["caption_background"] = background
    align = str(source.get("caption_align") or "center")
    result["caption_align"] = align if align in {"left", "center", "right"} else "center"
    presentation = str(source.get("caption_presentation") or "card")
    result["caption_presentation"] = presentation if presentation in {"card", "lines"} else "card"
    corners = str(source.get("caption_corners") or "round")
    result["caption_corners"] = corners if corners in {"round", "square"} else "round"
    ink = _hex(source.get("caption_ink"))
    if ink:
        result["caption_ink"] = ink
    history_ink = _hex(source.get("history_ink"))
    if history_ink:
        result["history_ink"] = history_ink
    outline = _hex(source.get("outline_color"))
    if outline:
        result["outline_color"] = outline
    raw_color = str(source.get("overlay_color") or "").strip()
    if raw_color == overlay_style.GRADIENT_LABEL:
        result["overlay_color"] = "#FFFFFF"
        result["overlay_style"] = "gradient"
    elif raw_color:
        hex_color = _hex(raw_color)
        if hex_color:
            result["overlay_color"] = hex_color
        elif (
            raw_color in overlay_style.COLOR_BY_LABEL
            or raw_color in overlay_style.LEGACY_COLOR_BY_LABEL
            or raw_color.lower() in overlay_style.KEY_TO_COLOR
        ):
            result["overlay_color"] = overlay_style.normalize(raw_color)
    overlay_style_value = str(source.get("overlay_style") or "").strip()
    if overlay_style_value in {"solid", "gradient"}:
        result["overlay_style"] = overlay_style_value
    font = str(source.get("overlay_font") or "").strip()
    if font:
        result["overlay_font"] = font
    geom = str(source.get("overlay_geometry") or "").strip()
    if geom:
        result["overlay_geometry"] = geom
    result["caption_opacity"] = int(round(_number(
        source.get("caption_opacity"), 0, 100, float(DEFAULTS["caption_opacity"]))))
    result["caption_spacing"] = int(round(_number(
        source.get("caption_spacing"), -4, 20, float(DEFAULTS["caption_spacing"]))))
    result["caption_width"] = int(round(_number(
        source.get("caption_width"), 50, 180, float(DEFAULTS["caption_width"]))))
    result["history_transparency"] = int(round(_number(
        source.get("history_transparency"), 0, 100, float(DEFAULTS["history_transparency"]))))
    result["outline_percent"] = int(round(_number(
        source.get("outline_percent"), 0, 250, float(DEFAULTS["outline_percent"]))))
    result["overlay_font_size"] = int(round(_number(
        source.get("overlay_font_size"), 15, 256, float(DEFAULTS["overlay_font_size"]))))
    result["overlay_hold_seconds"] = int(round(_number(
        source.get("overlay_hold_seconds"), 2, 30, float(DEFAULTS["overlay_hold_seconds"]))))
    result["overlay_show_source"] = bool(source.get("overlay_show_source", False))

    active = str(source.get("active_preset") or "").strip()
    if active in PRESET_IDS:
        result["active_preset"] = active
    raw_profiles = source.get("preset_colors")
    profiles: Dict[str, Dict[str, str]] = {}
    if isinstance(raw_profiles, dict):
        for key, bank in raw_profiles.items():
            if key in PRESET_IDS and isinstance(bank, dict):
                profiles[key] = colors_of(bank)
    result["preset_colors"] = profiles
    return result


def path_from_env() -> Optional[Path]:
    value = os.environ.get(ENV_PATH, "").strip()
    return Path(value).expanduser() if value else None


def load(path: Optional[Path]) -> Dict[str, object]:
    if path is None:
        return normalize(None)
    try:
        return normalize(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return normalize(None)


class LiveAppearance:
    """Reads the appearance file only when its identity changes."""

    def __init__(self, path: Optional[Path]):
        self.path = path
        self._lock = threading.RLock()
        self._key: Tuple[object, ...] = ()
        self.settings: Dict[str, object] = dict(DEFAULTS)
        self.explicit_keys: FrozenSet[str] = frozenset()
        self.loaded: bool = False
        self.revision = 0

    def refresh(self) -> Dict[str, object]:
        if self.path is None:
            return self.settings
        with self._lock:
            try:
                stat = self.path.stat()
                key = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
            except FileNotFoundError:
                if self.loaded:
                    self.loaded = False
                    self._key = ()
                    self.explicit_keys = frozenset()
                    defaults = dict(DEFAULTS)
                    if defaults != self.settings:
                        self.settings = defaults
                        self.revision += 1
                return self.settings
            except OSError:
                # Transient sharing/permission error on Windows: keep last good settings
                # and retry on the next poll tick without committing a stale key.
                return self.settings
            if key != self._key:
                prev_explicit = self.explicit_keys
                prev_loaded = self.loaded
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                except OSError:
                    # Windows os.replace sharing violation: retry next tick.
                    return self.settings
                except ValueError:
                    if self.loaded:
                        return self.settings
                    raw = None
                self._key = key
                if isinstance(raw, dict):
                    self.loaded = True
                    self.explicit_keys = frozenset(raw.keys())
                    loaded = normalize(raw)
                else:
                    self.loaded = False
                    self.explicit_keys = frozenset()
                    loaded = dict(DEFAULTS)
                if (loaded != self.settings
                        or self.explicit_keys != prev_explicit
                        or self.loaded != prev_loaded):
                    self.settings = loaded
                    self.revision += 1
            return self.settings


def save(path: Path, data: Dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(normalize(data), ensure_ascii=False, indent=2)
    temporary = path.with_name(
        f".{path.name}.{os.getpid()}.{threading.get_ident()}.{time.time_ns()}.tmp"
    )
    try:
        temporary.write_text(payload, encoding="utf-8")
        last_error: Optional[OSError] = None
        for attempt in range(6):
            try:
                os.replace(temporary, path)
                last_error = None
                break
            except PermissionError as exc:
                last_error = exc
                time.sleep(0.015 * (attempt + 1))
            except OSError as exc:
                last_error = exc
                time.sleep(0.015 * (attempt + 1))
        if last_error is not None:
            raise last_error
    finally:
        try:
            if temporary.exists():
                temporary.unlink()
        except OSError:
            pass
