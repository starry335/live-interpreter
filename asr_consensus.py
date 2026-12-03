"""Dual-ASR consensus helpers.

The production pipeline has two recognisers for the same audio:
a biased streaming ASR (fast, hotwords enabled) and an unbiased confirmation
ASR.  This module keeps the *decision* logic independent from the workers:

* align a primary final with one or more secondary finals by time overlap;
* compare which hotword surfaces appear in each hypothesis;
* produce an aligned source text plus per-surface evidence, so the Decision API
  and MT layers can decide what to do without hard-coding any specific name.

Nothing here calls a model or touches audio; it is a pure, unit-tested layer.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

DEFAULT_MIN_OVERLAP = 0.35


@dataclass(frozen=True)
class Hypothesis:
    """One final sentence from an ASR engine."""

    text: str
    begin: float  # milliseconds, stream-relative
    end: float
    engine: str = "primary"
    final: bool = True

    @property
    def duration(self) -> float:
        return max(1.0, float(self.end) - float(self.begin))


@dataclass
class Consensus:
    """Result for one primary final."""

    source: str
    primary: Hypothesis
    secondary_text: str = ""
    matched_secondary: List[Hypothesis] = field(default_factory=list)
    primary_only: List[str] = field(default_factory=list)
    secondary_only: List[str] = field(default_factory=list)
    agreed: List[str] = field(default_factory=list)
    # surface -> "agreed" | "unverified" | "secondary_only"
    evidence: Dict[str, str] = field(default_factory=dict)
    reason: str = "primary"

    @property
    def has_conflict(self) -> bool:
        return bool(self.primary_only or self.secondary_only)


def overlap_ms(a: Hypothesis, b: Hypothesis) -> float:
    return max(0.0, min(a.end, b.end) - max(a.begin, b.begin))


def find_secondary(
    primary: Hypothesis,
    secondary: Sequence[Hypothesis],
    min_ratio: float = DEFAULT_MIN_OVERLAP,
) -> List[Hypothesis]:
    """All secondary finals overlapping a primary final enough to compare."""
    matched = [
        item for item in secondary
        if item.final and overlap_ms(primary, item) >= min_ratio * primary.duration
    ]
    matched.sort(key=lambda item: (item.begin, item.end))
    return matched


def join_text(hypotheses: Iterable[Hypothesis]) -> str:
    """Join aligned fragments without inserting artificial spaces."""
    return "".join(item.text.strip() for item in hypotheses if item.text.strip())


def find_surfaces(text: str, surfaces: Iterable[str]) -> Set[str]:
    """Case-insensitive surface scan (regex-free, matches the hotword rules)."""
    folded = (text or "").casefold()
    found: Set[str] = set()
    for surface in surfaces:
        value = str(surface or "").strip()
        if value and value.casefold() in folded:
            found.add(value)
    return found


def consensus_for(
    primary: Hypothesis,
    secondary: Sequence[Hypothesis],
    hotword_surfaces: Iterable[str],
    prefer_secondary_on_conflict: bool = False,
    min_ratio: float = DEFAULT_MIN_OVERLAP,
) -> Consensus:
    """Compare one primary final with the overlapping secondary finals.

    This is an *evidence* layer: by default it keeps the primary text and only
    reports conflicts.  A caller (Decision API / MT layer) may ask for
    ``prefer_secondary_on_conflict=True`` when it wants to use the unbiased text
    to remove a likely hallucinated name.

    Rules (generic, not name-specific):
    * no usable secondary -> primary text, no evidence;
    * both mention a surface -> agreed;
    * only primary mentions it -> unverified (a likely ASR-bias insert);
    * only secondary mentions it -> secondary_only (a possible miss in primary);
    * when ``prefer_secondary_on_conflict`` and primary has unverified surfaces,
      use the secondary text for MT so a biased name cannot leak through.
    """
    surfaces = [str(item).strip() for item in hotword_surfaces if str(item).strip()]
    matched = find_secondary(primary, secondary, min_ratio=min_ratio)
    if not matched:
        return Consensus(source=primary.text, primary=primary, reason="no_secondary")

    secondary_text = join_text(matched)
    if not secondary_text:
        return Consensus(source=primary.text, primary=primary, reason="empty_secondary")

    primary_set = find_surfaces(primary.text, surfaces)
    secondary_set = find_surfaces(secondary_text, surfaces)
    agreed = sorted(primary_set & secondary_set)
    primary_only = sorted(primary_set - secondary_set)
    secondary_only = sorted(secondary_set - primary_set)

    evidence: Dict[str, str] = {}
    for surface in agreed:
        evidence[surface] = "agreed"
    for surface in primary_only:
        evidence[surface] = "unverified"
    for surface in secondary_only:
        evidence[surface] = "secondary_only"

    if primary_only and prefer_secondary_on_conflict:
        source = secondary_text
        reason = "secondary_on_conflict"
    else:
        source = primary.text
        reason = "primary"

    return Consensus(
        source=source,
        primary=primary,
        secondary_text=secondary_text,
        matched_secondary=matched,
        primary_only=primary_only,
        secondary_only=secondary_only,
        agreed=agreed,
        evidence=evidence,
        reason=reason,
    )


def consensus_many(
    primary_finals: Sequence[Hypothesis],
    secondary_finals: Sequence[Hypothesis],
    hotword_surfaces: Iterable[str],
    prefer_secondary_on_conflict: bool = False,
    min_ratio: float = DEFAULT_MIN_OVERLAP,
) -> List[Consensus]:
    surfaces = list(hotword_surfaces)
    return [
        consensus_for(item, secondary_finals, surfaces,
                      prefer_secondary_on_conflict=prefer_secondary_on_conflict,
                      min_ratio=min_ratio)
        for item in sorted(primary_finals, key=lambda item: item.begin)
    ]
