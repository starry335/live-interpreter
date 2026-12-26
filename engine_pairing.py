"""Engine pairing rules for the launcher's main/backup ASR choice.

Why this is its own module
--------------------------
The launcher is a Tk window: everything it touches needs a display, so a rule
that lives inside a method is only testable by hand.  The mutual-exclusion
rules the user cares about (main and backup can never be the same engine, the
local engine cannot inject ASR hotwords, the local engine can only sit on one
side) are pure functions over two strings, so they live here and are covered by
``test_launcher_engines.py`` without a display.
"""
from __future__ import annotations

from typing import Optional, Dict, List, Sequence

#: Engines that translate inside the cloud worker (they speak the
#: "translation_final" dialect and can carry the MT glossary themselves).
CLOUD_TRANSLATING_ENGINES = ("paraformer-mt", "qwen3.1-audio")

#: Engines that run as a cloud worker.  Distinct from the translating pair
#: above: Gummy is cloud-hosted but does its translation elsewhere.
CLOUD_ENGINES: Tuple[str, ...] = ("paraformer-mt", "qwen3.1-audio", "gummy")

#: The local recogniser.  It has no ASR speech-biasing and no translation, so
#: the launcher has to hold the rules below for it.
LOCAL_ENGINE = "local-asr"

#: Engines that accept an ASR-stage hotword vocabulary.
ASR_HOTWORD_ENGINES = ("paraformer-mt", "qwen3.1-audio", "gummy")

#: Engines a stall may hand over to.
#:
#: Both entry points exist in ``asr_fallback``: the public Paraformer worker, and
#: the local recogniser (``build_local_command``), which keeps working when the
#: cloud itself is unreachable.  The main engine is still excluded from this
#: list for a given session, so an engine never backs up itself.
BACKUP_CAPABLE_ENGINES = ("paraformer-mt", "local-asr")

#: What a pairing uses when the user has not chosen anything.
DEFAULT_BACKUP = "paraformer-mt"

ENGINE_LABELS: Dict[str, str] = {
    "local-asr": "本地识别（离线 / 无热词）",
    "paraformer-mt": "Paraformer",
    "qwen3.1-audio": "Qwen3.1",
    "gummy": "Gummy",
    "sensevoice": "SenseVoice",
    "streaming": "Streaming",
}


#: Order the shells present the engines in. One list for Tk, SwiftUI and the
#: web page -- they used to disagree (Gummy first on macOS, Qwen first in Tk).
MAIN_ENGINE_ORDER: Tuple[str, ...] = (
    "qwen3.1-audio", "paraformer-mt", "gummy", "local-asr",
    "sensevoice", "streaming",
)

#: The FunASR pair needs the Windows environment the frozen build cannot carry,
#: so a bundled app offers the other four only.
BUNDLED_ENGINES: Tuple[str, ...] = ("qwen3.1-audio", "paraformer-mt", "gummy",
                                    "local-asr")


def main_choices(bundled: Optional[bool] = None) -> Tuple[str, ...]:
    """Engines a shell may offer as the main recogniser, in display order."""
    if bundled is None:
        import sys as _sys
        bundled = bool(getattr(_sys, "frozen", False))
    return BUNDLED_ENGINES if bundled else MAIN_ENGINE_ORDER


def label_of(engine: str) -> str:
    return ENGINE_LABELS.get(engine, engine)


def hotwords_supported(engine: str) -> bool:
    """Whether ASR-stage glossary injection exists for this engine."""
    return engine in ASR_HOTWORD_ENGINES


def backup_options(main_engine: str, all_engines: Sequence[str]) -> List[str]:
    """Backup choices for ``main_engine``: implemented, paired, and not the main.

    The local engine is never offered twice: if it is the main engine there is
    nothing left to hand over to for it, and if a cloud engine is main the local
    worker has no hand-over path yet (``asr_fallback`` launches Paraformer).
    """
    if main_engine == LOCAL_ENGINE:
        # Product rule: the local recogniser is offered on ONE side only.
        return []
    # Paraformer first: it is the default backup, and list order is UI order.
    ordered = [DEFAULT_BACKUP] + [e for e in all_engines
                                  if e != DEFAULT_BACKUP and e in BACKUP_CAPABLE_ENGINES]
    return [engine for engine in ordered
            if engine != main_engine and engine in BACKUP_CAPABLE_ENGINES]


def main_options(all_engines: Sequence[str]) -> List[str]:
    """Main choices, in the launcher's own order."""
    return [engine for engine in all_engines]


def reconcile_backup(main_engine: str, desired: str,
                     all_engines: Sequence[str]) -> str:
    """Return the backup to actually use.

    ``desired`` is honoured when it is still a legal pairing; otherwise the
    first legal option wins (Paraformer by list order), and an empty string
    when no backup is possible at all.
    """
    options = backup_options(main_engine, all_engines)
    if desired in options:
        return desired
    return options[0] if options else ""


def describe_pair(main_engine: str, backup_engine: str) -> str:
    """Short human-readable summary used in the launcher log."""
    main = label_of(main_engine)
    if not backup_engine:
        return f"主 ASR={main}；无备用识别引擎"
    return f"主 ASR={main}；备用 ASR={label_of(backup_engine)}"