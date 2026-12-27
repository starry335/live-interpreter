"""The glossary decision gate, usable by any recogniser.

Why this exists
---------------
The system runs one recogniser at a time (Qwen3.1, Paraformer or the local
Haas-ja) but the same downstream contract: a sentence reaches the translator,
and a *decision model* may veto or confirm glossary terms for it.  Only the
Qwen3.1 worker implemented that gate, so ticking 专名判定层 with any other engine
silently did nothing.

This module carries the verdict policy for the engines that do not have it
inline.  It is deliberately a faithful port of
``qwen_asr_stream_worker._apply_core_decision`` -- same candidate selection, same
tier rules, same filler guard, same entity memory -- because the Qwen path is
benchmarked and must not change.  ``test_decision_gate.py`` pins the rules on
both sides so the two cannot drift apart unnoticed.

What it does NOT do: rewrite the ASR text.  Cloud and local workers keep the
recognised sentence as the subtitle; the gate only decides which glossary terms
may be injected for that sentence (plus the confident-keep unlock for short kana
surfaces).
"""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

import core_name_decision
import hotword_candidates
import hotword_taxonomy
import hotwords
import name_decision

_KANA_ONLY = re.compile(r"^[\u3040-\u30ffー\s]+$")


def is_kana_only(surface: str) -> bool:
    return bool(_KANA_ONLY.match(str(surface or "").strip()))


def select_candidates(index, text: str, max_tier: int):
    """Glossary entries this sentence may be judged on.

    Core cast (always tier 1) plus every term within ``max_tier``.  One
    definition: the Qwen3.1 worker and this gate must agree about *which* spans
    reach the judge, or the two engines silently disagree on the same audio.
    """
    return [item for item in index.find(text)
            if (item.canonical in core_name_decision.CORE_NAMES
                or hotword_taxonomy.is_custom_target(item.canonical)
                or hotword_taxonomy.tier_of(item.canonical) <= max_tier)]


def is_ambiguous_candidate(item, config) -> bool:
    """Whether a surface is a known homophone hazard rather than a clear name."""
    if config is None:
        return False
    candidate_surfaces = {term.source for term in config.candidates}
    return (item.surface in candidate_surfaces
            or config.is_bare_kana_surface(item.surface, 2))


def build_spans(items, config) -> List[core_name_decision.CoreSpan]:
    """Turn glossary matches into the judge's input rows."""
    return [core_name_decision.CoreSpan(
        surface=item.surface, canonical=item.canonical,
        start=item.start, end=item.end, route=item.route,
        tier=hotword_taxonomy.tier_of(item.canonical),
        kind=hotword_taxonomy.kind_of(item.canonical),
        filler_hazard=hotwords.is_filler_homophone(item.surface),
        candidate=is_ambiguous_candidate(item, config))
        for item in items]


class DecisionGate:
    """Per-session verdict cache: sentence -> glossary decisions."""

    def __init__(self, client, hotword_config, *,
                 background: str = "", synopsis: str = "",
                 stream_mode: str = "unknown", stream_type: str = "unknown",
                 term_decision_tier: int = 2,
                 term_memory: bool = True,
                 min_error: float = 0.0,
                 asr_biased: bool = True,
                 emit=None) -> None:
        self.config = hotword_config
        self.index = hotword_candidates.build_index(hotword_config)
        self.decider = core_name_decision.CoreNameDecider(
            client, background=background, synopsis=synopsis,
            stream_mode=stream_mode, stream_type=stream_type,
            asr_biased=asr_biased)
        self.max_tier = max(1, int(term_decision_tier or 1))
        self.term_memory = bool(term_memory)
        self.min_error = float(min_error or 0.0)
        self.emit = emit or (lambda payload: None)
        self.entity_memory: Set[str] = set()
        self.history: List[str] = []
        self.history_pairs: List[List[str]] = []
        self.prior_verdicts: List[List[str]] = []
        self.calls = 0
        self.errors = 0
        self.consecutive_errors = 0
        self.disabled = False

    # -- construction --------------------------------------------------------
    @classmethod
    def from_args(cls, args, hotword_config, api_key: str, base_url: str,
                  emit=None, *, asr_biased: bool = True) -> Optional["DecisionGate"]:
        """Build a gate for the given worker args, or None when disabled."""
        if not bool(getattr(args, "core_name_decision", False)):
            return None
        if hotword_config is None:
            return None
        if not str(api_key or "").strip():
            return None
        try:
            client = name_decision.NameDecisionClient(
                api_key, base_url,
                model=str(getattr(args, "decision_model", "decision-model")),
                timeout=float(getattr(args, "decision_timeout", 5.0)))
        except Exception as exc:  # a bad credential must not kill the session
            if emit:
                emit({"event": "warning",
                      "message": f"decision layer disabled: {type(exc).__name__}: {exc}"})
            return None
        return cls(client, hotword_config,
                   background=str(getattr(args, "background_context", "") or "")[:1600],
                   synopsis=str(getattr(args, "synopsis", "") or "")[:600],
                   stream_mode=str(getattr(args, "stream_mode_hint", "unknown")),
                   stream_type=str(getattr(args, "stream_type_hint", "unknown")),
                   term_decision_tier=int(getattr(args, "term_decision_tier", 2) or 2),
                   term_memory=bool(getattr(args, "term_memory", True)),
                   min_error=float(getattr(args, "core_decision_min_error", 0.0) or 0.0),
                   asr_biased=asr_biased,
                   emit=emit)

    # -- policy --------------------------------------------------------------
    def _ambiguous_candidate(self, item) -> bool:
        return is_ambiguous_candidate(item, self.config)

    def gate(self, text: str, sentence_id: str = "") -> Dict[str, object]:
        """Verdicts for one final sentence (empty dict when nothing applies)."""
        if not text or self.disabled:
            return {}
        candidates = select_candidates(self.index, text, self.max_tier)
        if not candidates:
            return {}
        history = tuple(self.history[-2:])
        remembered: Set[str] = set()
        if self.term_memory and self.entity_memory:
            pending = []
            for item in candidates:
                entity = hotword_taxonomy.entity_of(item.canonical)
                if (entity in self.entity_memory
                        and not hotwords.is_filler_homophone(item.surface)
                        and not self._ambiguous_candidate(item)):
                    remembered.add(item.canonical)
                else:
                    pending.append(item)
            if not pending:
                info = {"actions": [], "drops": [], "memory_hit": len(remembered),
                        "term_blocked": [], "term_confirmed": sorted(remembered),
                        "term_forced_surfaces": [], "latency_ms": 0.0}
                self._emit(sentence_id, text, info, memory_hit=len(remembered))
                return info
            candidates = pending

        spans = build_spans(candidates, self.config)
        self.calls += 1
        try:
            decision = self.decider.decide(
                text, list(history), spans,
                history_pairs=self.history_pairs[-2:],
                prior_verdicts=self.prior_verdicts[-4:],
                confirmed_entities=(sorted(self.entity_memory)[-8:]
                                    if self.term_memory else ()))
        except Exception as exc:  # noqa: BLE001 - best effort, keep subtitling
            self.errors += 1
            self.consecutive_errors += 1
            self.emit({"event": "warning",
                       "message": f"core name decision failed: {type(exc).__name__}: {exc}"})
            return {}
        if getattr(decision, "error", ""):
            # decide() folds client failures into CoreDecision.error, which used
            # to look exactly like "the model found nothing to act on". The
            # usual cause is a model that only exists on the workspace endpoint
            # (public dashscope answers 404 for decision-model).
            self.errors += 1
            self.consecutive_errors += 1
            message = str(decision.error)[:200]
            self.emit({"event": "warning", "code": "decision_unavailable",
                       "message": ("专名判定层不可用，已跳过判定：" + message
                                   + "（decision-model 需要填 Workspace ID 使用工作区域名）")})
            if self.consecutive_errors >= 3:
                self.disabled = True
                self.emit({"event": "warning", "code": "decision_disabled",
                           "message": "专名判定层连续失败，本场已停用。"})
            return {}

        self.consecutive_errors = 0
        blocked: Set[str] = set()
        confirmed: Set[str] = set()
        forced: Set[str] = set()
        for action, span in zip(decision.actions, spans):
            verdict = str(action.get("action") or "")
            core_span = span.canonical in core_name_decision.CORE_NAMES
            if verdict == "drop":
                if span.proper or (span.tier > 1 and not core_span):
                    # Proper nouns and Tier 2/3 never rewrite text; only an ambiguous
                    # surface loses its glossary term.
                    if core_name_decision.veto_applies(span, action):
                        blocked.add(span.canonical)
                    continue
                # Tier 1: the sentence text is kept either way (this gate never
                # rewrites it), so a drop means "withhold the glossary term".
                if float(action.get("error_prob") or 0.0) < self.min_error:
                    continue
                if not (is_kana_only(span.surface) and len(span.surface.strip()) <= 2):
                    # Long/strong surfaces are usually real names.
                    continue
                blocked.add(span.canonical)
                continue
            if verdict == "keep":
                if (span.tier <= 1
                        and float(action.get("identity_confidence") or 0.0)
                        >= core_name_decision.UNLOCK_MIN_CONFIDENCE):
                    forced.add(span.surface)
                if self.term_memory:
                    self.entity_memory.add(hotword_taxonomy.entity_of(span.canonical))
                if span.candidate or span.filler_hazard:
                    confirmed.add(span.canonical)
        for action in decision.actions:
            if action.get("error"):
                continue
            self.prior_verdicts.append([
                str(action.get("surface") or ""),
                str(action.get("action") or ""),
                str(action.get("identity") or action.get("kind_choice") or ""),
            ])
        self.prior_verdicts = self.prior_verdicts[-8:]

        info = {
            "actions": decision.actions,
            "drops": [],
            "term_blocked": sorted(blocked),
            "term_confirmed": sorted(confirmed | remembered),
            "term_forced_surfaces": sorted(forced),
            "latency_ms": round(decision.latency_ms, 1),
        }
        self._emit(sentence_id, text, info)
        return info

    def _emit(self, sentence_id: str, text: str, info: Dict[str, object],
              memory_hit: int = 0) -> None:
        self.emit({"event": "core_name_decision", "sentence_id": sentence_id,
                   "source": text[:160], "actions": info.get("actions") or [],
                   "drops": [], "memory_hit": memory_hit or 0,
                   "term_blocked": info.get("term_blocked") or [],
                   "term_confirmed": info.get("term_confirmed") or [],
                   "term_forced_surfaces": info.get("term_forced_surfaces") or [],
                   "latency_ms": info.get("latency_ms", 0.0)})

    def remember(self, sentence: str, translation: str = "") -> None:
        """Keep a small window of previous sentences for the judge's context."""
        src = str(sentence)[:200]
        zh = str(translation or "")[:200]
        if self.history_pairs and self.history_pairs[-1][0] == src and zh:
            self.history_pairs[-1][1] = zh
            if not self.history or self.history[-1] != src:
                self.history.append(src)
                self.history = self.history[-4:]
        else:
            self.history.append(src)
            self.history = self.history[-4:]
            self.history_pairs.append([src, zh])
            self.history_pairs = self.history_pairs[-4:]