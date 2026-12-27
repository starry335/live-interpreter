"""Pronunciation evidence for cast-name candidates.

This is a **text-only** pronunciation proxy, not audio conditioning: the cloud
ASR API gives us no encoder representations, no n-best list and no per-token
confidence (see ANALYSIS-hy-asr-3.0-hotwords.md).  What we can do cheaply is
compare the kana form of an ASR surface with the kana readings the hotword
glossary already stores for each cast name, and expose the best/second match and
their margin as one structured evidence line for the Decision API judge.

The other half of this module is the shortcut: an *exact* glossary surface that
is long enough and phonetically unambiguous does not need a judge call at all.
That is the only change in this area that can reduce latency.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import hotword_candidates as candidates


@dataclass(frozen=True)
class ReadingEvidence:
    """Best and second-best reading match for one ASR surface."""

    surface: str
    key: str
    best_name: Optional[str]
    best_distance: Optional[int]
    second_name: Optional[str]
    second_distance: Optional[int]
    margin: Optional[int]
    in_own_readings: bool

    def as_state_line(self) -> str:
        if not self.best_name:
            return f"『{self.surface}』读音表中无匹配"
        margin = "-" if self.margin is None else str(self.margin)
        second = self.second_name or "无"
        second_distance = "-" if self.second_distance is None else str(self.second_distance)
        return (f"『{self.surface}』读音最近={self.best_name}(距离{self.best_distance}) "
                f"次近={second}(距离{second_distance}) margin={margin} "
                f"命中自身读音={'是' if self.in_own_readings else '否'}")

    def as_dict(self) -> Dict[str, object]:
        return {
            "surface": self.surface,
            "key": self.key,
            "best_name": self.best_name,
            "best_distance": self.best_distance,
            "second_name": self.second_name,
            "second_distance": self.second_distance,
            "margin": self.margin,
            "in_own_readings": self.in_own_readings,
        }


def _normalise(text: str) -> str:
    return candidates.normalize_kana(str(text or ""))


def _levenshtein(first: str, second: str, limit: int = 24) -> int:
    """Small Levenshtein for short kana strings; clamps at ``limit``."""
    if first == second:
        return 0
    if not first or not second:
        return max(len(first), len(second))
    if abs(len(first) - len(second)) >= limit:
        return limit
    previous = list(range(len(second) + 1))
    for row, left in enumerate(first, 1):
        current = [row]
        best = row
        for column, right in enumerate(second, 1):
            cost = 0 if left == right else 1
            value = min(previous[column] + 1,
                        current[column - 1] + 1,
                        previous[column - 1] + cost)
            current.append(value)
            best = min(best, value)
        if best >= limit:
            return limit
        previous = current
    return min(previous[-1], limit)


def _has_kana(text: str) -> bool:
    return any("\u3040" <= char <= "\u30ff" for char in str(text or ""))


def build_reading_table(entries: Optional[Iterable[object]] = None,
                        entities: Optional[Dict[str, dict]] = None) -> Dict[str, Tuple[str, ...]]:
    """Map canonical name -> normalised kana surfaces.

    ``entities`` (core_name_decision.CORE_ENTITIES) is the preferred source: its
    surfaces are the entity's own written forms, so 梦限大 and 梦限大MewType do
    not compete as two separate "names" and the best/second margin stays
    meaningful.  Glossary ``entries`` then add kana readings whose canonical is
    exactly an entity name.
    """
    table: Dict[str, List[str]] = {}

    def add(name: str, value: str) -> None:
        key = _normalise(value)
        if not key:
            return
        table.setdefault(name, [])
        if key not in table[name]:
            table[name].append(key)

    if entities:
        for name, meta in entities.items():
            for surface in meta.get("surfaces", ()) or ():
                if _has_kana(surface) or str(surface).isascii():
                    add(name, surface)
    for entry in entries or ():
        canonical = str(getattr(entry, "canonical", "") or "").strip()
        if not canonical:
            continue
        if entities is not None and canonical not in entities:
            continue
        for reading in getattr(entry, "readings", ()) or ():
            add(canonical, reading)
    return {name: tuple(values) for name, values in table.items() if values}


def _has_kanji(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text or "")


def _has_kana(text: str) -> bool:
    return any(("\u3040" <= ch <= "\u30ff") for ch in text or "")


def evidence_for(surface: str, table: Dict[str, Tuple[str, ...]],
                 max_distance: int = 3) -> ReadingEvidence:
    """Compare one surface with every name's readings and keep the best two."""
    key = _normalise(surface)
    if not key:
        return ReadingEvidence(surface, key, None, None, None, None, None, False)
    pure_kanji = _has_kanji(surface) and not _has_kana(surface)
    scored: List[Tuple[int, str]] = []
    for name, readings in table.items():
        if pure_kanji:
            # Pure kanji surfaces (e.g. 由乃, 無限大) must not fuzzy-match short
            # hiragana readings by Unicode codepoint distance; only exact table
            # hits count.
            if key in readings:
                scored.append((0, name))
            continue
        distance = min((_levenshtein(key, reading) for reading in readings), default=None)
        if distance is not None:
            scored.append((distance, name))
    scored.sort()
    if not scored or scored[0][0] > max(0, max_distance):
        # A reading that is further than a few edits is not evidence of anything.
        return ReadingEvidence(surface, key, None, None, None, None, None, False)
    best_distance, best_name = scored[0]
    second_distance, second_name = (scored[1] if len(scored) > 1 else (None, None))
    margin = None if second_distance is None else second_distance - best_distance
    in_own = key in table.get(best_name, ()) if best_name else False
    return ReadingEvidence(surface, key, best_name, best_distance,
                           second_name, second_distance, margin, in_own)


def evidence_list(surfaces: Sequence[str], table: Dict[str, Tuple[str, ...]]) -> List[ReadingEvidence]:
    return [evidence_for(surface, table) for surface in surfaces]


def shortcut_keep(evidence: ReadingEvidence, route: str,
                  min_chars: int = 4, min_margin: int = 2) -> bool:
    """Whether an exact, unambiguous, long-enough surface may skip the judge.

    Deliberately conservative: only an *exact* glossary surface (the written
    form appears in the word list) with distance 0 to its own reading, at least
    ``min_chars`` kana characters and no near second candidate qualifies.  Short
    bare kana names (ゆの, りつ) and reading-route matches always go to the judge.
    """
    if route != "exact":
        return False
    if evidence.best_distance != 0 or not evidence.in_own_readings:
        return False
    if len(evidence.key) < max(1, min_chars):
        return False
    if evidence.second_distance is not None and evidence.second_distance < max(1, min_margin):
        return False
    return True
