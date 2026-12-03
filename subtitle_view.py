"""Sentence-unit layout for the alpha subtitle window.

Pure functions only - no GDI+, no Tk - so the packing rules can be unit
tested without a display.  A "unit" is one translated sentence (one ASR
final / one state event).  Units are laid out bottom-up: the newest unit sits
on the bottom rows, older units scroll up, and a unit is never cut between its
own visual lines: when a unit does not fit, the whole unit (and every older
unit) is dropped instead of slicing one sentence into two rows.
"""
from __future__ import annotations

from typing import Callable, Dict, List, Optional, Sequence

# A unit is a dict with at least "key" and "text"; "final" is optional.
Measure = Callable[[str], float]


def wrap_text(text: str, measure_width: Measure, max_width: float) -> List[str]:
    """Split ``text`` into visual lines that fit ``max_width``.

    Character based, the same rule the alpha surface always used.  Paragraph
    breaks inside one unit are kept (they are real sentence breaks).
    """
    lines: List[str] = []
    for paragraph in str(text or "").splitlines():
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        first = len(lines)
        current = ""
        for character in paragraph:
            if not current:
                current = character
            elif measure_width(current + character) > max_width:
                lines.append(current)
                current = character
            else:
                current += character
        if current:
            lines.append(current)
        # A one/two/three-character tail row wastes a whole subtitle row; borrow
        # characters from the previous line so no visual line is nearly empty.
        if len(lines) - first >= 2:
            _balance_tail_line(lines, measure_width, max_width, first)
    return lines


def _balance_tail_line(lines: List[str], measure_width: Measure,
                       max_width: float, first: int = 0,
                       min_chars: int = 5) -> None:
    """Move characters from the previous visual line to a short tail line."""
    if len(lines) - first < 2:
        return
    tail = lines[-1]
    previous = lines[-2]
    while (len(tail.strip("。！？!?，,、 ")) < min_chars
           and len(previous.strip("。！？!?，,、 ")) > min_chars):
        candidate = previous[-1] + tail
        if measure_width(candidate) > max_width:
            break
        previous = previous[:-1]
        tail = candidate
    lines[-2] = previous
    lines[-1] = tail


def pack_units(
    units: Sequence[Dict[str, object]],
    measure_width: Measure,
    max_width: float,
    rows: int,
) -> List[Dict[str, object]]:
    """Pack units into at most ``rows`` visual rows.

    Returns blocks ordered oldest -> newest; every block has ``key``, ``text``,
    ``lines`` and ``truncated``.  A block always contains whole visual lines of
    that unit.  The newest unit can itself exceed ``rows``: in that extreme
    case only its last ``rows`` lines are kept (documented fallback) and
    ``truncated`` is set.
    """
    rows = max(1, int(rows))
    prepared: List[Dict[str, object]] = []
    for unit in units:
        text = str(unit.get("text") or "").strip()
        if not text:
            continue
        lines = wrap_text(text, measure_width, max_width)
        if not lines:
            continue
        prepared.append({
            "key": str(unit.get("key") or ""),
            "text": text,
            "final": bool(unit.get("final")),
            "lines": lines,
        })
    if not prepared:
        return []

    used = 0
    accepted: List[Dict[str, object]] = []
    for unit in reversed(prepared):
        lines = list(unit["lines"])
        truncated = False
        if len(lines) > rows:
            # Extreme fallback: a single unit longer than the whole window.
            lines = lines[-rows:]
            truncated = True
        if used + len(lines) > rows:
            if not accepted:
                # The newest unit alone cannot fit everything: keep its last
                # rows rather than dropping it entirely.
                lines = lines[-rows:]
                truncated = truncated or len(unit["lines"]) > rows
                accepted.append({**unit, "lines": lines, "truncated": truncated})
                used = len(lines)
            break
        accepted.append({**unit, "lines": lines, "truncated": truncated})
        used += len(lines)
        if used >= rows:
            break
    accepted.reverse()
    return accepted


def fit_font_size(
    units: Sequence[Dict[str, object]],
    rows: int,
    max_width: float,
    measure_for_size: Callable[[int], Measure],
    base_size: int,
    min_size: int,
    step: int = 2,
) -> tuple[int, List[Dict[str, object]]]:
    """Choose the largest font size whose newest unit is not truncated.

    Older units may be dropped to make room; that is normal scrolling.  Only
    the newest unit must fit, because a newer unit longer than the window is
    what causes the beginning of a long sentence to disappear.
    """
    base = max(1, int(base_size))
    floor = max(1, min(base, int(min_size)))
    step = max(1, int(step))
    sizes = list(range(base, floor - 1, -step))
    if not sizes or sizes[-1] != floor:
        sizes.append(floor)
    last_blocks: List[Dict[str, object]] = []
    for size in sizes:
        measure = measure_for_size(size)
        blocks = pack_units(units, measure, max_width, rows)
        last_blocks = blocks
        if not blocks or not bool(blocks[-1].get("truncated")):
            return size, blocks
    return floor, last_blocks


def pack_lines(
    units: Sequence[Dict[str, object]],
    measure_width: Measure,
    max_width: float,
    rows: int,
) -> List[Dict[str, object]]:
    """Pack visual lines bottom-up, evicting the oldest *line* first.

    This is the scrolling view for long live sentences: when the active block
    gains a line, only the oldest visible line leaves; an older sentence is not
    removed all at once just because a newer unit no longer fits as a whole.
    """
    rows = max(1, int(rows))
    prepared: List[Dict[str, object]] = []
    for unit in units:
        text = str(unit.get("text") or "").strip()
        if not text:
            continue
        lines = wrap_text(text, measure_width, max_width)
        if not lines:
            continue
        prepared.append({
            "key": str(unit.get("key") or ""),
            "text": text,
            "final": bool(unit.get("final")),
            "lines": lines,
            "heartbeat": int(unit.get("heartbeat") or 0),
        })
    flat = [(block_index, line_index)
            for block_index, block in enumerate(prepared)
            for line_index in range(len(block["lines"]))]
    if not flat:
        return []
    chosen = flat[-rows:]
    grouped: List[Dict[str, object]] = []
    for block_index, line_index in chosen:
        block = prepared[block_index]
        if not grouped or grouped[-1]["key"] != block["key"]:
            grouped.append({
                "key": block["key"],
                "text": block["text"],
                "final": block["final"],
                "lines": [],
                "truncated": False,
                "heartbeat": block["heartbeat"],
                "_indices": [],
            })
        grouped[-1]["lines"].append(block["lines"][line_index])
        grouped[-1]["_indices"].append(line_index)
    for block in grouped:
        indices = block.pop("_indices")
        block["truncated"] = (len(indices) != len(next(
            item for item in prepared if item["key"] == block["key"])["lines"]))
    return grouped


def visible_rows(blocks: Sequence[Dict[str, object]]) -> int:
    return sum(len(block.get("lines") or []) for block in blocks)


def unit_signature(units: Sequence[Dict[str, object]]) -> tuple:
    """Refresh-key fingerprint: text, identity and final flag of every unit."""
    return tuple(
        (str(unit.get("key") or ""), str(unit.get("text") or ""), bool(unit.get("final")))
        for unit in units
    )
