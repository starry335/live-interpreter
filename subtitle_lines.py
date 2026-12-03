"""Post-processing for the lines that go on screen.

Both overlays first decide which lines to show (wrapping, height limit), then
call :func:`merge_single_character_lines` and only then render.  Keeping this
out of the renderers means the colour, font and outline logic never sees a
"one character on its own row" case.
"""
from __future__ import annotations

from typing import List, Sequence


def merge_single_character_lines(lines: Sequence[str]) -> List[str]:
    """Move one-character lines onto the newest line.

    A row that holds a single character (a stray piece of punctuation or a lone
    syllable) wastes a line and reads like a broken sentence, so its text is
    carried onto the newest line in the original order.  The newest line itself
    is kept as-is: it is still being written.  Lines with two or more characters
    stay independent history rows.
    """
    cleaned = [line for line in (str(item) for item in lines) if line.strip()]
    if len(cleaned) < 2:
        return cleaned
    carried: List[str] = []
    kept: List[str] = []
    for line in cleaned[:-1]:
        if len(line.strip()) == 1:
            carried.append(line.strip())
        else:
            kept.append(line)
    if not carried:
        return cleaned
    return kept + ["".join(carried) + cleaned[-1]]
