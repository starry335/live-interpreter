"""One definition of a live session: settings schema, normalisation, argv.

Why this module exists
----------------------
The Windows launcher and the macOS app each grew their own copy of the same
three things: which settings exist, what a legal value is, and which backend
flags that value produces.  They drifted (the backup engine had to be added
twice, and the engines' flag grids were maintained by hand in two languages).

This module is the single source of truth for all three.  A UI is expected to:

1. render its widgets from :func:`schema`;
2. collect values into a plain dict (the same keys everywhere);
3. call :func:`normalize` and show its ``notes``;
4. call :func:`build_backend_argv` to get the backend command line.

Platform-specific *resolution* (which audio device label maps to which capture
backend, how a hotword file gets written) stays with the caller and is passed
in, so the decisions live here and only the side effects live there.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import engine_pairing
import hotwords
import overlay_style

SCHEMA_VERSION = 2
#: Persisted settings.json schema version. When local settings carry an older
#: version (or none), upgrade migration falls back outdated defaults cleanly.
SETTINGS_VERSION = 7

#: Previous shipping default overlay geometries that should auto-upgrade to the
#: +25% wider v0.8.0 default when local settings are older than SETTINGS_VERSION.
LEGACY_DEFAULT_GEOMETRIES = frozenset({
    "980x280+240+620",
    "1080x260+180+620",
})

#: Platform-dependent UI labels.  Kept here so the backend argument mapping and
#: both UIs agree on one spelling.
LOOPBACK_LABEL_WINDOWS = "默认电脑声音 (WASAPI Loopback)"
LOOPBACK_LABEL_MACOS = "默认电脑声音 (macOS 系统音频)"
EDGE_TAB_LABEL_WINDOWS = "Edge 当前标签页 (浏览器扩展)"
EDGE_TAB_LABEL_MACOS = "Chrome/Edge 当前标签页 (浏览器扩展)"
#: The product default recogniser: Qwen3.1 with Paraformer armed as the backup.
#: One constant so the backend CLI, the Tk shell and the macOS app cannot start
#: from different engines.
DEFAULT_ENGINE = "qwen3.1-audio"

LOOPBACK_DEVICE = "__wasapi_loopback__"
EDGE_TAB_DEVICE = "__edge_tab_audio__"

OVERLAY_MODE_LABELS: Tuple[Tuple[str, str], ...] = (
    ("直播透明窗口（免抠像）", "alpha"),
)

MIN_END_SILENCE, MAX_END_SILENCE = 200, 6000
MIN_HOLD, MAX_HOLD = 2.0, 30.0

#: Engines the Qwen3.1 streaming worker implements chunk/decision flags for.
LIVE_CHUNK_ENGINES = ("qwen3.1-audio",)
#: Engines that run as a cloud worker and translate inside that worker.
TRANSLATING_ENGINES = ("paraformer-mt", "qwen3.1-audio")


def loopback_label(platform: Optional[str] = None) -> str:
    return LOOPBACK_LABEL_MACOS if (platform or sys.platform) == "darwin" else LOOPBACK_LABEL_WINDOWS


def edge_tab_label(platform: Optional[str] = None) -> str:
    return EDGE_TAB_LABEL_MACOS if (platform or sys.platform) == "darwin" else EDGE_TAB_LABEL_WINDOWS


@dataclass(frozen=True)
class SettingSpec:
    """One user-facing setting: name, kind, default and, if applicable, choices."""

    name: str
    kind: str  # "str" | "bool"
    default: object
    choices: Tuple[str, ...] = ()
    label: str = ""

    def as_dict(self) -> Dict[str, object]:
        return {"name": self.name, "kind": self.kind, "default": self.default,
                "choices": list(self.choices), "label": self.label}


#: The complete set of persisted settings.  Adding a field here is the only way
#: to add one; both UIs render what they find and persist what they collect.
_SETTINGS: Tuple[SettingSpec, ...] = (
    SettingSpec("audio_device", "str", "", label="音频设备"),
    # The product is a Japanese->Chinese interpreter and both shells default to
    # "ja"; "auto" only reaches the contract through headless callers, where a
    # missing hint measurably hurt recognition.
    SettingSpec("source_language", "str", "ja", ("ja", "auto", "en", "zh", "ko", "yue")),
    SettingSpec("target_language", "str", "Chinese"),
    # Product default: Qwen3.1 as the main recogniser with Paraformer armed as
    # the backup; a workspace id is expected in the normal setup.
    SettingSpec("asr_engine", "str", "qwen3.1-audio",
                tuple(engine_pairing.ENGINE_LABELS), label="识别引擎"),
    SettingSpec("asr_backup_engine", "str", "paraformer-mt", label="备用识别引擎"),
    SettingSpec("mt_model", "str", "qwen3.8-max", label="翻译模型"),
    SettingSpec("aliyun_workspace_id", "str", ""),
    SettingSpec("aliyun_region", "str", "beijing", ("beijing", "singapore")),
    SettingSpec("gummy_max_end_silence", "str", "500"),
    SettingSpec("chunk_seconds", "str", "1"),
    # One subtitle bar for every platform: widened +25% (1080 -> 1350) so longer
    # Japanese->Chinese lines fit comfortably without premature wrapping.
    SettingSpec("overlay_geometry", "str", "1350x260+45+620"),
    SettingSpec("overlay_font_size", "str", "32"),
    SettingSpec("overlay_hold_seconds", "str", "8"),
    SettingSpec("port", "str", "8765"),
    SettingSpec("overlay_mode", "str", "直播透明窗口（免抠像）",
                tuple(label for label, _ in OVERLAY_MODE_LABELS)),
    SettingSpec("overlay_font", "str", ""),
    SettingSpec("overlay_color", "str", ""),
    SettingSpec("work_dir", "str", ""),
    SettingSpec("hotwords", "str", ""),
    SettingSpec("overlay_enabled", "bool", True),
    SettingSpec("overlay_show_source", "bool", True, label="同时显示日文原文"),
    SettingSpec("record_screen", "bool", False),
    SettingSpec("translate_enabled", "bool", True),
    SettingSpec("visual_enabled", "bool", False),
    SettingSpec("asr_backup", "bool", True),
    SettingSpec("core_name_decision", "bool", True),
    SettingSpec("chunk_commit", "bool", True),
    SettingSpec("precision_hotwords", "bool", True),
    SettingSpec("hotword_mewtype", "bool", True),
    SettingSpec("hotword_bangdream", "bool", False),
    SettingSpec("hotword_family", "bool", False),
)

SETTINGS: Dict[str, SettingSpec] = {spec.name: spec for spec in _SETTINGS}
STRING_KEYS: Tuple[str, ...] = tuple(spec.name for spec in _SETTINGS if spec.kind == "str")
BOOL_KEYS: Tuple[str, ...] = tuple(spec.name for spec in _SETTINGS if spec.kind == "bool")


def schema(platform: Optional[str] = None) -> Dict[str, object]:
    """Machine-readable schema for a UI to render itself from."""
    defaults = default_settings(platform)
    return {
        "version": SCHEMA_VERSION,
        "settings_version": SETTINGS_VERSION,
        "settings": [spec.as_dict() for spec in _SETTINGS],
        "defaults": defaults,
        "engines": {
            "main": list(engine_pairing.main_choices()),
            "main_all": list(engine_pairing.MAIN_ENGINE_ORDER),
            # Per-main lists so a frontend never re-derives the pairing rule
            # (it did: "main == local -> no backup" was hard-coded in each UI).
            "backup_options": {
                engine: engine_pairing.backup_options(
                    engine, engine_pairing.ENGINE_LABELS)
                for engine in engine_pairing.ENGINE_LABELS
            },
            "default_backup": {
                engine: backup_engine_for(engine)
                for engine in engine_pairing.ENGINE_LABELS
            },
            "backup_capable": list(engine_pairing.BACKUP_CAPABLE_ENGINES),
            "hotword_capable": list(engine_pairing.ASR_HOTWORD_ENGINES),
            "labels": dict(engine_pairing.ENGINE_LABELS),
        },
        "features": {name: {"engines": list(entry[0]), "label": entry[1]}
                     for name, entry in FEATURES.items()},
        "labels": {
            "loopback": loopback_label(platform),
            "overlay_modes": [{"label": label, "value": value}
                              for label, value in OVERLAY_MODE_LABELS],
        },
    }


def default_settings(platform: Optional[str] = None) -> Dict[str, object]:
    defaults = {spec.name: spec.default for spec in _SETTINGS}
    defaults["audio_device"] = loopback_label(platform)
    return defaults


def coerce_settings(raw: Dict[str, object], platform: Optional[str] = None) -> Dict[str, object]:
    """Fill missing keys from the schema and drop type mismatches.

    Loading a settings file written by an older build is the common case: unknown
    keys are ignored and absent ones take their default rather than failing.
    """
    settings = default_settings(platform)
    for name, spec in SETTINGS.items():
        if name not in raw:
            continue
        value = raw[name]
        if spec.kind == "bool":
            if isinstance(value, bool):
                settings[name] = value
        elif isinstance(value, str):
            settings[name] = value
    return settings


@dataclass
class Normalized:
    """A session request after validation, ready to become argv."""

    settings: Dict[str, object]
    notes: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def _as_float(value: object, fallback: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return fallback


def _as_int(value: object, fallback: int) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return fallback


def _parse_settings_version(raw: Dict[str, object]) -> int:
    try:
        return int(raw.get("settings_version", 0))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0


def migrate_settings(raw: Dict[str, object],
                     platform: Optional[str] = None) -> Tuple[Dict[str, object], List[str], bool]:
    """Upgrade outdated local settings to ``SETTINGS_VERSION`` via fallback defaults.

    When the application upgrades but the user's local ``settings.json`` is still
    on an older ``settings_version``, retired choices and superseded defaults
    fall back to the current product defaults while preserving user choices that
    are still valid.
    """
    notes: List[str] = []
    if not isinstance(raw, dict) or not raw:
        return default_settings(platform), notes, False

    saved_version = _parse_settings_version(raw)
    migrated = saved_version < SETTINGS_VERSION
    settings = coerce_settings(raw, platform)

    if migrated:
        # 1. Retired main engines (e.g. paraformer-mt / gummy / qwen-audio-stream)
        #    fall back to the current product default (Qwen3.1 + Paraformer backup).
        main_allowed = set(engine_pairing.MAIN_ENGINE_ORDER)
        old_engine = str(settings.get("asr_engine") or "")
        if old_engine not in main_allowed:
            settings["asr_engine"] = DEFAULT_ENGINE
            settings["asr_backup_engine"] = engine_pairing.DEFAULT_BACKUP
            settings["asr_backup"] = True
            if old_engine:
                notes.append(
                    f"检测到本地配置版本较旧（v{saved_version} → v{SETTINGS_VERSION}），"
                    f"主识别引擎 {old_engine} 已自动回退为默认引擎 Qwen3.1（Paraformer 保留在备用引擎中）。"
                )

        # 2. Legacy default narrow geometries auto-upgrade to the +25% wider default.
        old_geom = str(settings.get("overlay_geometry") or "").strip()
        if old_geom in LEGACY_DEFAULT_GEOMETRIES:
            settings["overlay_geometry"] = str(SETTINGS["overlay_geometry"].default)
            notes.append(
                f"字幕显示宽度已从旧默认 {old_geom} 自动升级为宽屏默认 {settings['overlay_geometry']}。"
            )

        # 3. Retired DeepSeek 1017 -> 1214.
        if settings.get("mt_model") == "deepseek-v4.1-flash-1017":
            settings["mt_model"] = "deepseek-v4.1-flash-1214"
            notes.append("翻译模型已从 deepseek-v4.1-flash-1017 自动升级为 deepseek-v4.1-flash-1214。")

        # 4. Clamp/reconcile outdated choices (e.g. legacy region or source_language).
        for name, spec in SETTINGS.items():
            if spec.choices and name != "asr_engine" and settings.get(name) not in spec.choices:
                settings[name] = spec.default
                notes.append(f"配置项 {name} 已回退为默认值。")

    return settings, notes, migrated


def normalize(raw: Dict[str, object], platform: Optional[str] = None) -> Normalized:
    """Clamp values, coerce engines, reconcile the backup pairing.

    Everything a UI would otherwise be tempted to re-derive per platform:
    the silence/hold ranges, retired-engine fallback to defaults, the
    edge-tab-needs-cloud rule, and the main/backup mutual exclusion.
    """
    notes: List[str] = []
    errors: List[str] = []
    if isinstance(raw, dict) and "settings_version" in raw:
        settings, migration_notes, _ = migrate_settings(raw, platform)
        notes.extend(migration_notes)
    else:
        settings = coerce_settings(raw, platform)

    main_allowed = tuple(engine_pairing.MAIN_ENGINE_ORDER)
    engine = str(settings["asr_engine"] or DEFAULT_ENGINE)
    if engine not in main_allowed:
        fallback = fallback_engine(main_allowed)
        if engine == "paraformer-mt":
            notes.append(
                f"Paraformer 已改为备用引擎，主识别引擎已自动回退为默认引擎 {engine_pairing.label_of(fallback)}。"
            )
        else:
            notes.append(
                f"主 ASR 引擎 {engine} 不可用，已自动回退为默认引擎 {engine_pairing.label_of(fallback)}。"
            )
        engine = fallback

    device = str(settings["audio_device"] or "")
    if device in (EDGE_TAB_LABEL_WINDOWS, EDGE_TAB_LABEL_MACOS, EDGE_TAB_DEVICE):
        settings["audio_device"] = loopback_label(platform)
        notes.append("已移除标签页采集，音频设备改为默认电脑声音。")

    settings["overlay_mode"] = OVERLAY_MODE_LABELS[0][0]
    settings["overlay_enabled"] = True
    settings["visual_enabled"] = False

    silence = min(MAX_END_SILENCE, max(MIN_END_SILENCE,
                                       _as_int(settings["gummy_max_end_silence"], 500)))
    hold = min(MAX_HOLD, max(MIN_HOLD, _as_float(settings["overlay_hold_seconds"], 8.0)))
    chunk_seconds = _as_float(settings["chunk_seconds"], 1.0)
    raw_port = _as_int(settings.get("port"), 8765)
    port_str = str(raw_port if 1024 <= raw_port <= 65535 else 8765)

    stored_backup = str(settings["asr_backup_engine"] or "")
    backup_requested = bool(settings["asr_backup"])
    backup_engine = resolve_backup_engine(engine, stored_backup)
    if not stored_backup and backup_engine:
        # "Never chosen" is not "chosen and switched off": the product default is
        # Paraformer as the backup, so a fresh pairing must come up armed instead
        # of showing 无 while a legal default exists.
        backup_requested = True
    if backup_requested and not backup_engine:
        notes.append("当前主引擎没有可用的备用引擎，已关闭自动热备。")

    mt_model = str(settings["mt_model"] or "qwen3.8-max")
    if mt_model == "deepseek-v4.1-flash-1017":
        mt_model = "deepseek-v4.1-flash-1214"
        notes.append("翻译模型已从 deepseek-v4.1-flash-1017 自动升级为 deepseek-v4.1-flash-1214。")

    settings.update({
        "asr_engine": engine,
        "asr_backup_engine": backup_engine,
        "asr_backup": bool(backup_engine) and backup_requested,
        "mt_model": mt_model,
        "port": port_str,
        "gummy_max_end_silence": str(silence),
        "overlay_hold_seconds": f"{hold:g}",
        "chunk_seconds": f"{chunk_seconds:g}",
        "aliyun_workspace_id": hotwords.normalize_workspace_id(
            str(settings["aliyun_workspace_id"] or "")),
    })
    return Normalized(settings=settings, notes=notes, errors=errors)


def backup_engine_for(engine: str) -> Optional[str]:
    """The engine that backs ``engine`` by default, or None when nothing does.

    Two different things share the word "backup":

    * a **worker-side** hand-over performed by ``asr_fallback`` inside the cloud
      worker.  A workspace Paraformer main is backed by the *public* Paraformer
      endpoint: same engine name, different endpoint.  The UI therefore never
      offers it as an alternative, yet the flag must still be sent (pinned by
      test_cloud_recovery.test_backup_is_enabled_for_a_workspace_paraformer_main);
    * a **cross-engine** backup (Qwen3.1 -> Paraformer), which the UI does offer
      as a choice.

    Only the translating engines arm a backup today: Gummy keeps the fallback
    code in its worker, but the launch path never sends it the flag.
    """
    if engine not in TRANSLATING_ENGINES:
        return None
    if engine == "paraformer-mt":
        return "paraformer-mt"
    return engine_pairing.reconcile_backup(
        engine, "", engine_pairing.ENGINE_LABELS) or None


def fallback_engine(available: Sequence[str] = ()) -> str:
    """The engine to fall back to when a stored choice is not legal.

    The product default first: hardcoding Paraformer here (as the Tk shell did)
    silently undid the "Qwen3.1 by default" decision whenever a solver migrated an
    older settings file.
    """
    choices = list(available) or list(engine_pairing.main_choices())
    if DEFAULT_ENGINE in choices:
        return DEFAULT_ENGINE
    return choices[0] if choices else DEFAULT_ENGINE


def recommended_engine(workspace_id: str,
                       available: Sequence[str] = ()) -> str:
    """Which recogniser the product suggests for this setup.

    Qwen3.1 is the primary cloud engine in v0.8.0+ (Paraformer is reserved for
    automatic backup), so upgrades and fresh installs default to Qwen3.1.
    """
    choices = list(available) or list(engine_pairing.main_choices())
    if DEFAULT_ENGINE in choices:
        return DEFAULT_ENGINE
    return fallback_engine(choices)


def backup_needs_local_runtime(engine: str, backup: str) -> bool:
    """True when this pairing would hand over to the local recogniser."""
    return backup == engine_pairing.LOCAL_ENGINE and engine != engine_pairing.LOCAL_ENGINE


def resolve_backup_engine(engine: str, desired: str) -> str:
    """Honour ``desired`` when legal, else fall back to the default pairing.

    The default is deliberately *not* ``options[0]``: an empty setting must keep
    the long-standing Paraformer backup (worker-side for a Paraformer main),
    while an explicit choice -- including the local recogniser -- is respected.
    """
    default = backup_engine_for(engine)
    if default is None:
        return ""  # this engine has no backup at all
    options = engine_pairing.backup_options(engine, engine_pairing.ENGINE_LABELS)
    if desired and (desired in options or desired == default):
        return desired
    return default


def audio_device_argument(device: str, platform: Optional[str] = None,
                          application_device: Optional[Sequence[str]] = None) -> str:
    """Map a UI label to the backend's device id.

    ``application_device`` is the ``(label, raw_device_spec)`` pair a UI gets
    from the single-app picker; it wins over the plain label.

    Both platforms' labels are accepted on either platform: a settings file
    carried between machines keeps working instead of being treated as a raw
    device name.
    """
    if application_device and len(application_device) == 2:
        label, raw = application_device
        if device == label:
            return str(raw)
    if device in (EDGE_TAB_LABEL_WINDOWS, EDGE_TAB_LABEL_MACOS, EDGE_TAB_DEVICE):
        return LOOPBACK_DEVICE
    if device in (loopback_label("darwin"), loopback_label("win32")):
        return LOOPBACK_DEVICE
    return device


def build_backend_argv(normalized: Normalized, *,
                       audio_arg: str,
                       hotwords_argv: Iterable[str] = (),
                       platform: Optional[str] = None) -> List[str]:
    """The backend command line for a normalised session.

    ``hotwords_argv`` is whatever the caller resolved (``--hotwords PATH`` or
    ``--hotwords-file PATH``, or nothing).  Passing it in keeps file side
    effects with the UI while every *decision* that produces flags stays here.
    """
    settings = normalized.settings
    engine = str(settings["asr_engine"])
    gradient = str(settings["overlay_color"] or "") == overlay_style.GRADIENT_LABEL
    overlay_mode = dict(OVERLAY_MODE_LABELS).get(
        str(settings["overlay_mode"] or ""), "alpha")

    argv: List[str] = [
        "--audio-device", audio_arg,
        "--source-language", str(settings["source_language"] or "auto"),
        "--target-language", str(settings["target_language"] or "Chinese"),
        "--asr-engine", engine,
        "--gummy-max-end-silence", str(settings["gummy_max_end_silence"]),
        "--aliyun-workspace-id", str(settings["aliyun_workspace_id"] or ""),
        "--aliyun-region", str(settings["aliyun_region"] or "beijing"),
        "--chunk-seconds", str(settings["chunk_seconds"]),
        "--streaming-chunk-stride", "10",
        "--streaming-encoder-lookback", "4",
        "--streaming-decoder-lookback", "1",
        "--translation-max-new-tokens", "72",
        "--overlay-geometry", str(settings["overlay_geometry"] or "1350x260+45+620"),
        "--overlay-window-mode", overlay_mode,
        "--overlay-font-size", str(settings["overlay_font_size"] or "15"),
        "--overlay-font", overlay_style.normalize_font(str(settings["overlay_font"] or "")),
        "--overlay-color", "#FFFFFF" if gradient else overlay_style.normalize(
            str(settings["overlay_color"] or "")),
        "--overlay-style", "gradient" if gradient else "solid",
        "--overlay-hold-seconds", str(settings["overlay_hold_seconds"]),
        "--overlay-batch-min-chars", "100",
        "--overlay-batch-max-chars", "215",
        "--overlay-live-mode",
        "--overlay-live-events", "3",
        "--overlay-live-max-events", "20",
        "--overlay-live-max-chars", "1500",
        "--port", str(settings["port"] or "8765"),
        "--work-dir", str(settings["work_dir"] or ""),
    ]

    if not bool(settings["overlay_enabled"]):
        argv.append("--no-overlay")
    argv.append("--overlay-show-source" if settings["overlay_show_source"]
                else "--overlay-hide-source")
    if settings["record_screen"]:
        argv.append("--record-screen")

    if settings["core_name_decision"] and engine_supports(engine, "decision"):
        argv.extend(["--core-name-decision",
                     # Also judge first-degree terms (other bands, cast,
                     # ガルパ / アワーノーツ): their verdict withholds the
                     # glossary term for that sentence instead of rewriting
                     # the ASR source.
                     "--term-decision-tier", "2"])
    else:
        argv.append("--no-core-name-decision")

    if engine in LIVE_CHUNK_ENGINES:
        argv.append("--chunk-commit" if settings["chunk_commit"] else "--no-chunk-commit")
        argv.append("--precision-hotwords" if settings["precision_hotwords"]
                    else "--no-precision-hotwords")
    else:
        # The backend CLI defaults these switches to True; emit explicit --no-*
        # for engines that do not implement them so logs never emit false warnings.
        argv.extend(["--no-chunk-commit", "--no-precision-hotwords"])

    use_visual = bool(settings["visual_enabled"]) and engine not in TRANSLATING_ENGINES
    argv.append("--visual-input" if use_visual else "--no-visual-input")
    if not settings["translate_enabled"]:
        argv.extend(["--translation-engine", "none"])

    if engine_supports(engine, "translation"):
        argv.extend(["--mt-model", str(settings["mt_model"] or "qwen3.8-max"),
                     "--mt-mode", "reference"])
    if engine in TRANSLATING_ENGINES:
        backup_engine = str(settings["asr_backup_engine"] or "")
        argv.append("--asr-backup" if backup_engine and settings["asr_backup"]
                    else "--no-asr-backup")
        if backup_engine and settings["asr_backup"]:
            argv.extend(["--asr-backup-engine", backup_engine])

    if engine == engine_pairing.LOCAL_ENGINE:
        # Localising the recogniser only removes ASR-stage biasing.  The
        # glossary still drives the MT terms (and the Decision layer), so the
        # file is passed and only the ASR vocabulary is switched off.
        argv.extend(hotwords_argv)
        argv.extend(["--hotwords-injection", "off"])
    else:
        argv.extend(hotwords_argv)
    return argv


#: One table for "which engine actually implements which feature".
#:
#: The system has several frontends, recognisers, a decision model and several
#: translation models; before this table each surface answered "is X supported"
#: differently (or not at all), so a checkbox could be ticked and silently do
#: nothing.  Everything now derives from here: the UI greys controls out, the
#: backend logs a warning, and the schema publishes the matrix.
#:
#: value = (engines that implement it, user-facing label)
FEATURES: Dict[str, Tuple[Tuple[str, ...], str]] = {
    "asr_hotwords": (engine_pairing.ASR_HOTWORD_ENGINES, "ASR 热词注入"),
    # The gate is engine-independent: decision_gate.py runs it for Paraformer
    # and the local recogniser exactly as the Qwen worker does inline.
    "decision": (("qwen3.1-audio", "paraformer-mt", "local-asr"),
                 "专名判定层（低虚警）"),
    "chunk_commit": (("qwen3.1-audio",), "分块即时上屏"),
    "precision_hotwords": (("qwen3.1-audio",), "精确热词模式"),
    "translation": (("paraformer-mt", "qwen3.1-audio", "local-asr"), "翻译"),
    "visual": (("gummy", "sensevoice", "streaming"), "扩展画面辅助"),
}

#: Settings that request a feature, so a mismatch can be reported.
FEATURE_SWITCHES: Dict[str, str] = {
    "decision": "core_name_decision",
    "chunk_commit": "chunk_commit",
    "precision_hotwords": "precision_hotwords",
}


def engine_supports(engine: str, feature: str) -> bool:
    if feature == "backup":
        return bool(backup_engine_for(engine))
    entry = FEATURES.get(feature)
    return bool(entry) and engine in entry[0]


def unsupported_warnings(settings: Dict[str, object]) -> List[str]:
    """Ticked features the chosen engine does not implement.

    Silently ignoring a switch is the worst outcome: the user believes the low
    false-alarm guard is on while every sentence goes through the plain path.
    """
    engine = str(settings.get("asr_engine") or "")
    out: List[str] = []
    for feature, switch in FEATURE_SWITCHES.items():
        if not settings.get(switch):
            continue
        if engine_supports(engine, feature):
            continue
        label = FEATURES[feature][1]
        supported = "、".join(FEATURES[feature][0]) or "无"
        out.append(f"已勾选「{label}」，但当前引擎 {engine} 不支持（仅 {supported} 支持），"
                   f"本次不会生效。")
    return out


def flag_eligibility(settings: Dict[str, object]) -> Dict[str, bool]:
    """Which controls actually do something for the chosen engine.

    A UI greys out what is false instead of presenting a switch that silently
    changes nothing.
    """
    engine = str(settings.get("asr_engine") or "")
    return {
        "live_chunk": engine in LIVE_CHUNK_ENGINES,
        "asr_hotwords": engine_pairing.hotwords_supported(engine),
        "translating": engine in TRANSLATING_ENGINES,
        "backup_available": bool(backup_engine_for(engine)),
        "visual": engine not in TRANSLATING_ENGINES,
        "needs_cloud_key": engine != engine_pairing.LOCAL_ENGINE,
        "decision": engine_supports(engine, "decision"),
        "chunk_commit": engine_supports(engine, "chunk_commit"),
        "precision_hotwords": engine_supports(engine, "precision_hotwords"),
    }


def local_engine_available() -> Tuple[bool, str]:
    """Whether the local recogniser can start right now.

    Both halves are required: the packaged runtime (torch and friends, installed
    on demand) and the model weights.  The installers deliberately exclude torch
    (hundreds of MB for users who never pick this engine), so "the app ships
    without it" is the normal state, not an error -- the UI offers a one-click
    preparation instead of pretending the engine works.
    """
    import local_runtime
    if not local_runtime.installed():
        return False, "本地识别需要先安装运行环境与模型（一次性下载）"
    missing = local_runtime.missing_modules()
    if missing:
        return False, ("本地识别运行环境不完整（缺少 " + "、".join(missing)
                       + "），请重新安装")
    import launcher_settings
    import local_asr_download
    weights = (launcher_settings.app_data_dir() / "models"
               / local_asr_download.MODEL_FILENAME)
    if not local_asr_download.looks_complete(weights):
        return False, "本地识别模型权重尚未下载"
    return True, ""
