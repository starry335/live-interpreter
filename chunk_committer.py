"""Stable-prefix chunking for long ASR utterances.

The VAD decides where an utterance ends; this module decides when a *clause*
inside that utterance is stable enough to be translated and frozen.  The
semantic decision is delegated to the Decision API; this class only tracks
the mechanical stable prefix, timing, and already-frozen blocks.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional


def common_prefix_length(first: str, second: str) -> int:
    limit = min(len(first), len(second))
    index = 0
    while index < limit and first[index] == second[index]:
        index += 1
    return index


@dataclass
class FrozenChunk:
    index: int
    source: str
    translation: str = ""
    final: bool = True

    def as_dict(self) -> dict:
        return {"index": self.index, "source": self.source,
                "translation": self.translation, "final": self.final}


@dataclass
class BoundaryRequest:
    sentence_id: str
    chunk_index: int
    source: str
    tail: str
    context: List[dict] = field(default_factory=list)


@dataclass
class DraftState:
    chunk_index: int
    text: str
    count: int = 0
    last_at: float = 0.0


class ChunkCommitter:
    def __init__(self, *, min_seconds: float = 4.5, target_seconds: float = 7.5,
                 min_chars: int = 8, check_interval: float = 2.0,
                 stable_seconds: float = 0.8, max_drafts: int = 2):
        self.min_seconds = max(0.0, min_seconds)
        self.target_seconds = max(self.min_seconds, target_seconds)
        self.min_chars = max(1, int(min_chars))
        self.check_interval = max(0.1, check_interval)
        self.stable_seconds = max(0.0, stable_seconds)
        self.max_drafts = max(0, int(max_drafts))
        self.reset("", 0.0)

    def reset(self, sentence_id: str, started_at: float) -> None:
        self.sentence_id = sentence_id
        self.started_at = started_at
        self.last_text = ""
        self.last_partial_at = started_at
        self._last_feed_text = ""
        self._last_feed_at = started_at
        self.stable_end = 0
        self.stable_since = started_at
        self.committed_end = 0
        self.frozen: List[FrozenChunk] = []
        self.last_check_at = 0.0
        self.last_checked_end = 0
        self.in_flight = False
        self.draft: Optional[DraftState] = None
        self.draft_translation = ""

    def candidate(self, text: str) -> str:
        return text[self.committed_end:self.stable_end]

    def tail(self, text: str) -> str:
        return text[self.stable_end:]

    def feed(self, text: str, now: float) -> Optional[BoundaryRequest]:
        """Consume a partial and return a boundary request when due."""
        text = str(text or "").strip()
        if not text:
            return None
        if not self._last_feed_text:
            self.stable_end = 0
            self.stable_since = now
        else:
            previous_at = self._last_feed_at
            prefix = common_prefix_length(self._last_feed_text, text)
            if prefix > self.stable_end:
                self.stable_end = prefix
                self.stable_since = previous_at
        self.last_text = text
        self.last_partial_at = now
        self._last_feed_text = text
        self._last_feed_at = now
        return self._request_if_due(now)

    def tick(self, now: float) -> Optional[BoundaryRequest]:
        """Periodic semantic-boundary check, independent of new ASR text."""
        return self._request_if_due(now)

    def _request_if_due(self, now: float) -> Optional[BoundaryRequest]:
        if self.in_flight:
            return None
        elapsed = max(0.0, now - self.started_at)
        stable_for = max(0.0, now - self.stable_since)
        if elapsed < self.min_seconds and stable_for < self.stable_seconds:
            return None
        if stable_for < self.stable_seconds:
            return None
        if self.stable_end <= self.committed_end:
            return None
        if (self.stable_end - self.committed_end) < self.min_chars:
            return None
        if now - self.last_check_at < self.check_interval:
            return None
        self.last_check_at = now
        self.last_checked_end = self.stable_end
        self.in_flight = True
        source = self.candidate(self.last_text)
        if not source.strip():
            self.in_flight = False
            return None
        return BoundaryRequest(
            sentence_id=self.sentence_id,
            chunk_index=len(self.frozen),
            source=source,
            tail=self.tail(self.last_text),
            context=[chunk.as_dict() for chunk in self.frozen[-2:]],
        )

    def resolve(self, commit: bool, *, translation: str = "") -> Optional[FrozenChunk]:
        self.in_flight = False
        if not commit or not translation.strip():
            return None
        start = self.committed_end
        length = self.stable_end - start
        source = self.last_text[start:self.stable_end]
        chunk = FrozenChunk(len(self.frozen), source, translation.strip())
        self.frozen.append(chunk)
        self.committed_end = self.stable_end
        self.draft = None
        self.draft_translation = ""
        return chunk

    def draft_request(self, now: float, *, after_seconds: float = 4.0,
                      interval: float = 4.0, min_chars: int = 8) -> Optional[dict]:
        """Return a live-draft request for the uncommitted candidate."""
        if len(self.frozen) > 0 and self.committed_end >= self.stable_end:
            return None
        if self.stable_end - self.committed_end < min_chars:
            return None
        if now - self.started_at < after_seconds:
            return None
        if self.draft is not None:
            if self.draft.count >= self.max_drafts:
                return None
            if now - self.draft.last_at < interval:
                return None
        text = self.last_text[self.committed_end:self.stable_end]
        if not text:
            return None
        index = len(self.frozen)
        count = 0 if self.draft is None or self.draft.chunk_index != index else self.draft.count
        self.draft = DraftState(index, text, count + 1, now)
        return {"sentence_id": self.sentence_id, "chunk_index": index,
                "source": text, "count": count + 1}

    def flush_source(self, text: str) -> str:
        return str(text or "")[self.committed_end:].strip()

    def flush(self, text: str, translation: str) -> Optional[FrozenChunk]:
        source = self.flush_source(text)
        if not source:
            return None
        if not translation.strip():
            return None
        chunk = FrozenChunk(len(self.frozen), source, translation.strip())
        self.frozen.append(chunk)
        self.committed_end = len(str(text or ""))
        self.stable_end = max(self.stable_end, self.committed_end)
        self.draft = None
        self.draft_translation = ""
        return chunk

    def set_draft_translation(self, translation: str) -> None:
        self.draft_translation = str(translation or "")

    def committed_text(self) -> str:
        return "".join(chunk.translation for chunk in self.frozen)

    @property
    def frozen_translations(self) -> List[str]:
        return [chunk.translation for chunk in self.frozen]

    def context_pairs(self, count: int = 2) -> List[dict]:
        return [chunk.as_dict() for chunk in self.frozen[-max(1, count):]]
