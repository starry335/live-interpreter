"""Text-level hotword candidate recall (post-ASR, language-aware).

Borrows the three-route design used by subtitle-correction tools:

1. ASCII token matching (English / model names);
2. exact canonical/alias matching (any script);
3. pronunciation (kana reading) sliding-window matching for Japanese.

The module only *recalls* candidates with spans.  A later LLM/Decision step
decides whether to replace, keep, or drop a candidate; keeping recall and
decision separate is what lets the caller treat ordinary words (あられ = rice
cracker) differently from names.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

ASCII_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9'&*._!-]*")
KATAKANA_START, KATAKANA_END = 0x30A1, 0x30F6
HIRAGANA_OFFSET = 0x30A1 - 0x3041
SMALL_KANA = {
    "ぁ": "あ", "ぃ": "い", "ぅ": "う", "ぇ": "え", "ぉ": "お",
    "ゃ": "や", "ゅ": "ゆ", "ょ": "よ", "っ": "つ", "ゎ": "わ",
    "ゕ": "か", "ゖ": "け",
}


def kata_to_hira(text: str) -> str:
    chars = []
    for char in str(text or ""):
        code = ord(char)
        if KATAKANA_START <= code <= KATAKANA_END:
            chars.append(chr(code - HIRAGANA_OFFSET))
        else:
            chars.append(char)
    return "".join(chars)


def normalize_kana(text: str, fold_voicing: bool = True) -> str:
    """Normalise katakana/long vowels/small kana/voicing for reading matching."""
    text = kata_to_hira(text or "")
    text = unicodedata.normalize("NFD", text)
    chars = []
    for char in text:
        if unicodedata.combining(char):
            # Dakuten/handakuten are dropped: か/が share the same reading slot.
            if fold_voicing:
                continue
            chars.append(char)
            continue
        if char == "ー" or char in " 　\t\r\n・、。！？!?.,:;\"'“”「」『』()（）":
            continue
        chars.append(SMALL_KANA.get(char, char))
    return "".join(chars)


@dataclass(frozen=True)
class HotwordEntry:
    canonical: str
    aliases: Tuple[str, ...] = ()
    readings: Tuple[str, ...] = ()
    lang: str = "ja"

    def all_surfaces(self) -> Tuple[str, ...]:
        values = [self.canonical, *self.aliases]
        return tuple(dict.fromkeys(item for item in values if item))


@dataclass
class Candidate:
    canonical: str
    surface: str
    start: int
    end: int
    route: str  # exact | ascii | reading
    matched: str = ""

    def as_dict(self) -> Dict[str, object]:
        return {
            "canonical": self.canonical, "surface": self.surface,
            "start": self.start, "end": self.end,
            "route": self.route, "matched": self.matched,
        }


@dataclass
class HotwordCandidateIndex:
    entries: List[HotwordEntry] = field(default_factory=list)
    _ascii: Dict[str, List[Tuple[str, str]]] = field(default_factory=dict, init=False)
    _exact: List[Tuple[str, str, str]] = field(default_factory=list, init=False)
    _readings: List[Tuple[str, str, str]] = field(default_factory=list, init=False)

    def __post_init__(self):
        self._build()

    def _build(self) -> None:
        ascii_map: Dict[str, List[Tuple[str, str]]] = {}
        exact: List[Tuple[str, str, str]] = []
        readings: List[Tuple[str, str, str]] = []
        seen_exact = set()
        seen_readings = set()
        for entry in self.entries:
            for surface in entry.all_surfaces():
                key = surface.casefold()
                if re.fullmatch(r"[A-Za-z0-9'&*._!-]+", surface):
                    ascii_map.setdefault(key, []).append((entry.canonical, surface))
                if (key, entry.canonical) not in seen_exact:
                    exact.append((surface, entry.canonical, surface))
                    seen_exact.add((key, entry.canonical))
                reading = normalize_kana(surface)
                if len(reading) >= 2 and (reading, entry.canonical) not in seen_readings:
                    readings.append((reading, entry.canonical, surface))
                    seen_readings.add((reading, entry.canonical))
            for reading in entry.readings:
                normal = normalize_kana(reading)
                if len(normal) >= 2 and (normal, entry.canonical) not in seen_readings:
                    readings.append((normal, entry.canonical, reading))
                    seen_readings.add((normal, entry.canonical))
        self._ascii = ascii_map
        self._exact = sorted(exact, key=lambda item: len(item[0]), reverse=True)
        self._readings = sorted(readings, key=lambda item: len(item[0]), reverse=True)

    def find(self, text: str) -> List[Candidate]:
        value = str(text or "")
        candidates: List[Candidate] = []
        folded = value.casefold()

        # Route 1: exact canonical/alias (any script, longest first).
        for surface, canonical, _ in self._exact:
            start = 0
            key = surface.casefold()
            while key and (index := folded.find(key, start)) >= 0:
                candidates.append(Candidate(canonical, value[index:index + len(surface)],
                                            index, index + len(surface), "exact", surface))
                start = index + max(1, len(surface))

        # Route 2: ASCII tokens.
        for match in ASCII_TOKEN.finditer(value):
            token = match.group(0)
            for canonical, surface in self._ascii.get(token.casefold(), []):
                candidates.append(Candidate(canonical, token, match.start(), match.end(),
                                            "ascii", surface))

        # Route 3: kana reading sliding windows on a normalised projection.
        normal, index_map = _normalise_with_map(value)
        for reading, canonical, surface in self._readings:
            start = 0
            while reading and (index := normal.find(reading, start)) >= 0:
                begin = index_map[index]
                end = index_map[index + len(reading) - 1] + 1
                candidates.append(Candidate(canonical, value[begin:end], begin, end,
                                            "reading", surface))
                start = index + max(1, len(reading))

        return _merge(candidates)


def _normalise_with_map(text: str) -> Tuple[str, List[int]]:
    chars: List[str] = []
    index_map: List[int] = []
    for index, char in enumerate(text):
        normal = normalize_kana(char)
        for item in normal:
            chars.append(item)
            index_map.append(index)
    return "".join(chars), index_map


def _merge(candidates: Sequence[Candidate]) -> List[Candidate]:
    # Prefer exact > ascii > reading for identical span+canonical.
    priority = {"exact": 0, "ascii": 1, "reading": 2}
    best: Dict[Tuple[int, int, str], Candidate] = {}
    for candidate in candidates:
        key = (candidate.start, candidate.end, candidate.canonical)
        current = best.get(key)
        if current is None or priority[candidate.route] < priority[current.route]:
            best[key] = candidate
    result = sorted(best.values(), key=lambda item: (item.start, item.end))
    # Drop candidates fully inside a longer candidate (e.g. ゆの inside ゆのちゃん,
    # or 律 inside 峰月律); the longer surface is the more specific recall.
    kept: List[Candidate] = []
    for candidate in result:
        if any(other.start <= candidate.start and other.end >= candidate.end
               and (other.end - other.start) > (candidate.end - candidate.start)
               for other in result):
            continue
        kept.append(candidate)
    return kept


def entries_from_hotword_config(config) -> List[HotwordEntry]:
    """Group pairs/aliases from a HotwordConfig by canonical target."""
    grouped: Dict[str, List[str]] = {}
    group_terms = (list(getattr(config, "pairs", []) or [])
                   + list(getattr(config, "aliases", []) or [])
                   + list(getattr(config, "candidates", []) or []))
    for term in group_terms:
        canonical = str(getattr(term, "target", "") or "").strip()
        source = str(getattr(term, "source", "") or "").strip()
        if canonical and source:
            grouped.setdefault(canonical, []).append(source)
    entries: List[HotwordEntry] = []
    for canonical, sources in grouped.items():
        readings = tuple(source for source in sources
                         if any("\u3040" <= char <= "\u30ff" for char in source))
        entries.append(HotwordEntry(
            canonical=canonical, aliases=tuple(dict.fromkeys(sources)),
            readings=readings, lang="ja"))
    return entries


def build_index(config) -> HotwordCandidateIndex:
    return HotwordCandidateIndex(entries_from_hotword_config(config))
