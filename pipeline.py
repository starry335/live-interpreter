"""Sentence pipeline: composes ASR, decision, glossary and translation stages.

The pipeline is the single place that turns a recognised sentence into subtitle
events, so a worker never re-implements the wiring.  Every stage is optional and
independent:

    recogniser  ->  [decision]  ->  [glossary]  ->  [translation]  ->  events

Any combination is legal (local ASR + remote judge + Qwen-MT, cloud ASR + local
judge, translation off, ...), because no stage knows which recogniser produced
the sentence.  That is the abstraction the UIs and the workers are supposed to
share.
"""
from __future__ import annotations

import queue
import threading
import time
from typing import Callable, Dict, List, Optional, Sequence

import stages


class SentencePipeline:
    """Ordered, single-threaded sentence processing with an async worker.

    ``submit()`` queues a sentence; the worker thread runs the stages in order
    and emits the same events the inline workers used to emit, so the frontend
    contract is unchanged.
    """

    def __init__(self, decision: Optional[stages.DecisionStage] = None,
                 glossary: Optional[stages.GlossaryStage] = None,
                 translation: Optional[stages.TranslationStage] = None,
                 emit: Optional[Callable[[Dict[str, object]], None]] = None,
                 history_size: int = 8) -> None:
        self.decision = decision or stages.DecisionStage(None)
        self.glossary = glossary
        self.translation = translation
        self.emit = emit or (lambda payload: None)
        self.queue: "queue.Queue[stages.Sentence]" = queue.Queue(maxsize=64)
        self.stop = threading.Event()
        self.history: List[str] = []
        self.history_size = max(1, int(history_size))
        self._thread: Optional[threading.Thread] = None
        self.translated = 0
        self.failed = 0
        self.dropped = 0

    # -- lifecycle -----------------------------------------------------------
    def start(self, name: str = "pipeline") -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)
        self._thread.start()

    def stop_after_drain(self, timeout: float = 8.0) -> None:
        self.stop.set()
        if self._thread is not None:
            self._thread.join(timeout=max(0.0, timeout))

    def close(self) -> None:
        self.stop.set()

    # -- input ---------------------------------------------------------------
    def submit(self, sentence: stages.Sentence) -> bool:
        if not sentence.source.strip():
            return False
        try:
            self.queue.put_nowait(sentence)
        except queue.Full:
            self.dropped += 1
            self.emit({"event": "warning", "code": "pipeline_full",
                       "message": "翻译排队已满，丢弃了一句字幕。"})
            return False
        if self._translation_enabled():
            self.emit({"event": "translation_queued",
                       "sentence_id": sentence.sentence_id})
        return True

    # -- processing ----------------------------------------------------------
    def _run(self) -> None:
        while not self.stop.is_set() or not self.queue.empty():
            try:
                sentence = self.queue.get(timeout=0.1)
            except queue.Empty:
                continue
            self.handle(sentence)

    def handle(self, sentence: stages.Sentence) -> Optional[str]:
        """Run one sentence through the stages; returns the emitted text."""
        verdict = self.decision.apply(sentence, self.history)
        text_in = sentence.source
        terms: Sequence = []
        if self.glossary is not None and self.glossary.enabled:
            text_in = self.glossary.prepare(sentence.source)
            terms = self.glossary.terms_for(text_in, verdict, self.history)
            if terms:
                self.emit({"event": "hotword_hit", "sentence_id": sentence.sentence_id,
                           "source": text_in[:120],
                           "terms": [{"source": t.source, "target": t.target}
                                     for t in terms]})

        timings = self._timings(sentence)
        if not self._translation_enabled():
            self._remember(sentence.source)
            self.emit({"event": "result", "sentence_id": sentence.sentence_id,
                       "source": sentence.source, "translation": "",
                       "source_final": True, "translation_final": False,
                       "translation_disabled": True, "source_fallback": True,
                       **timings})
            return None

        self.emit({"event": "translation_started", "sentence_id": sentence.sentence_id})
        started = time.monotonic()
        try:
            translated = self.translation.translate(text_in, terms)
        except Exception as exc:  # noqa: BLE001 - never lose the source line
            self.failed += 1
            self._remember(sentence.source)
            reason = f"{type(exc).__name__}: {exc}"[:200]
            self.emit({"event": "translation_failed",
                       "sentence_id": sentence.sentence_id,
                       "reason": reason, "fallback": True})
            self.emit({"event": "result", "sentence_id": sentence.sentence_id,
                       "source": sentence.source, "translation": sentence.source,
                       "source_final": True, "translation_final": True,
                       "fallback": True, "source_fallback": True, **timings})
            return None

        if self.glossary is not None:
            allow_hard = not bool(verdict.blocked & {"梦限大", "梦限大MewType"})
            translated = self.glossary.postprocess(translated, allow_hard_readings=allow_hard) or translated
        if not translated:
            translated = sentence.source
        self.translated += 1
        self._remember(sentence.source)
        if self.decision.gate is not None and sentence.final:
            try:
                self.decision.gate.remember(sentence.source, translated)
            except TypeError:
                pass
        self.emit({"event": "translation_usage",
                   "model": getattr(self.translation, "model", ""),
                   "latency_ms": round((time.monotonic() - started) * 1000)})
        self.emit({"event": "result", "sentence_id": sentence.sentence_id,
                   "source": sentence.source, "translation": translated,
                   "source_final": True, "translation_final": True, **timings})
        return translated

    @staticmethod
    def _timings(sentence: stages.Sentence) -> Dict[str, int]:
        """ASR timestamps, when the recogniser supplied them."""
        out: Dict[str, int] = {}
        if sentence.begin_ms or sentence.end_ms:
            out["begin_time"] = int(sentence.begin_ms)
            out["end_time"] = int(sentence.end_ms)
        return out

    def _translation_enabled(self) -> bool:
        """Duck-typed: a stage only has to say whether it can translate."""
        return self.translation is not None and bool(
            getattr(self.translation, "enabled", True))

    def _remember(self, text: str) -> None:
        self.history.append(str(text)[:200])
        if len(self.history) > self.history_size:
            del self.history[: len(self.history) - self.history_size]