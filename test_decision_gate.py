"""The shared decision gate mirrors the Qwen3.1 worker's verdict policy.

The Qwen path is benchmarked and must not change, so its policy lives there and
this module re-implements it for the other engines. These cases pin the rules
both sides share; if they diverge, one of them stops matching the product.
"""
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

import core_name_decision
import decision_gate
import hotword_candidates
import hotword_taxonomy
import hotwords

ROOT = Path(__file__).resolve().parent


class StubDecider:
    """Answers every span with the queued action, so policy is what is tested."""

    def __init__(self, action="keep", confidence=0.95, error_prob=0.1, error=""):
        self.action = action
        self.confidence = confidence
        self.error_prob = error_prob
        self.error = error
        self.seen = []

    def decide(self, text, history, spans, **kwargs):
        self.seen.append(list(spans))
        actions = [{"surface": span.surface, "canonical": span.canonical,
                    "action": self.action, "identity_confidence": self.confidence,
                    "error_prob": self.error_prob} for span in spans]
        return core_name_decision.CoreDecision(actions=actions, error=self.error)


def make_gate(decider, tier=2):
    config = hotwords.load(hotwords.builtin_path())
    gate = decision_gate.DecisionGate(object(), config, term_decision_tier=tier)
    gate.decider = decider
    return gate


class GatePolicyTests(unittest.TestCase):
    def test_a_confident_keep_unlocks_a_kana_glued_name(self):
        # 「ゆのむれあ」: the rules see a kana fragment; the judge re-admits it.
        gate = make_gate(StubDecider("keep", confidence=0.95))
        info = gate.gate("ゆのむれあの方、ありがとう", "s1")
        self.assertIn("由乃", info["term_confirmed"])
        self.assertIn("ゆの", info["term_forced_surfaces"])

    def test_a_low_confidence_keep_does_not_unlock(self):
        gate = make_gate(StubDecider("keep", confidence=0.3))
        info = gate.gate("ゆのむれあの方、ありがとう", "s1")
        self.assertNotIn("ゆの", info["term_forced_surfaces"])

    def test_a_tier1_drop_withholds_a_short_kana_term(self):
        gate = make_gate(StubDecider("drop", error_prob=0.9))
        info = gate.gate("ありがとう、りつ", "s1")
        self.assertEqual(info["term_blocked"], ["律"])

    def test_a_long_surface_is_never_blocked_by_a_drop(self):
        # あられちゃん is a real name far more often than a misfire; the judge
        # is not reliable enough to withhold a long proper noun.
        gate = make_gate(StubDecider("drop", error_prob=0.9))
        info = gate.gate("ありがとう、あられちゃん", "s1")
        self.assertEqual(info["term_blocked"], [])

    def test_sentences_without_candidates_never_call_the_model(self):
        decider = StubDecider()
        gate = make_gate(decider)
        self.assertEqual(gate.gate("今日はいい天気ですね", "s1"), {})
        self.assertEqual(decider.seen, [])

    def test_entity_memory_skips_the_model_for_an_unambiguous_name(self):
        decider = StubDecider("keep", confidence=0.95)
        gate = make_gate(decider)
        gate.gate("アラレちゃんが来た", "s1")
        calls = len(decider.seen)
        info = gate.gate("アラレちゃんが来た", "s2")
        self.assertEqual(len(decider.seen), calls, "memory hit must not re-ask")
        self.assertTrue(info["term_confirmed"])

    def test_a_bare_two_mora_surface_keeps_asking(self):
        # ゆの is a homophone hazard, so memory deliberately does not skip it.
        decider = StubDecider("keep", confidence=0.95)
        gate = make_gate(decider)
        gate.gate("ゆのむれあの方、ありがとう", "s1")
        gate.gate("ゆのむれあの方、どうぞ", "s2")
        self.assertEqual(len(decider.seen), 2)

    def test_a_client_error_is_reported_and_the_session_continues(self):
        events = []
        gate = make_gate(StubDecider(error="HTTPError: HTTP Error 404: Not Found"))
        gate.emit = events.append
        info = gate.gate("ゆのむれあの方、ありがとう", "s1")
        self.assertEqual(info, {})
        self.assertTrue(any(e.get("code") == "decision_unavailable" for e in events))

    def test_repeated_failures_disable_the_gate(self):
        events = []
        gate = make_gate(StubDecider(error="HTTPError: HTTP Error 404"))
        gate.emit = events.append
        for index in range(3):
            gate.gate("ゆのむれあの方", f"s{index}")
        self.assertTrue(gate.disabled)
        self.assertTrue(any(e.get("code") == "decision_disabled" for e in events))


class GateWiringTests(unittest.TestCase):
    """Every engine that can translate must be able to run the same gate."""

    def test_every_worker_composes_the_shared_stages(self):
        # Both workers must assemble the same stage objects rather than keep
        # their own copy of the decision/glossary/translation wiring.
        for name in ("paraformer_mt_worker.py", "haas_local_worker.py"):
            source = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn("decision_gate.DecisionGate.from_args", source, name)
            self.assertIn("pipeline.SentencePipeline", source, name)
            self.assertIn("stages.TranslationStage", source, name)
            self.assertIn("stages.GlossaryStage", source, name)

    def test_the_backend_forwards_decision_flags_to_them(self):
        source = (ROOT / "live_interpreter.py").read_text(encoding="utf-8")
        self.assertIn("if is_qwen_asr or is_paraformer_mt or is_local_asr:", source)

    def test_the_workspace_id_reaches_the_local_worker(self):
        # decision-model and qwen-mt only exist on the workspace host; without
        # the id every judgement 404s on the public endpoint.
        source = (ROOT / "live_interpreter.py").read_text(encoding="utf-8")
        start = source.index("    if is_local_asr:\n        command.extend([\"--max-end-silence\"")
        block = source[start:start + 1200]
        self.assertIn("--workspace-id", block)


if __name__ == "__main__":
    unittest.main()


class CandidateParityTests(unittest.TestCase):
    """Qwen3.1 and the shared gate must judge the same spans.

    Both implementations used to carry their own copy of the candidate filter and
    the span construction. A change on one side would make the two engines
    disagree about the same audio without any test noticing.
    """

    def setUp(self):
        self.config = hotwords.load(hotwords.builtin_path())
        self.index = hotword_candidates.build_index(self.config)

    def test_candidates_respect_the_tier_and_the_core_cast(self):
        for text in ("ゆのむれあの方、ありがとう", "戦国ユーノです", "今日はいい天気ですね"):
            for tier in (1, 2, 3):
                items = decision_gate.select_candidates(self.index, text, tier)
                for item in items:
                    self.assertTrue(
                        item.canonical in core_name_decision.CORE_NAMES
                        or hotword_taxonomy.tier_of(item.canonical) <= tier)

    def test_span_construction_carries_the_judge_inputs(self):
        items = decision_gate.select_candidates(self.index, "ゆのむれあの方", 2)
        spans = decision_gate.build_spans(items, self.config)
        self.assertTrue(spans)
        for span, item in zip(spans, items):
            self.assertEqual(span.surface, item.surface)
            self.assertEqual(span.tier, hotword_taxonomy.tier_of(item.canonical))
            self.assertEqual(span.filler_hazard, hotwords.is_filler_homophone(item.surface))

    def test_the_qwen_worker_uses_the_shared_helpers(self):
        source = (ROOT / "qwen_asr_stream_worker.py").read_text(encoding="utf-8")
        self.assertIn("decision_gate.select_candidates(", source)
        self.assertIn("decision_gate.build_spans(", source)
        self.assertIn("decision_gate.is_ambiguous_candidate(", source)
        # The inline copies would silently diverge again.
        self.assertTrue("or hotword_taxonomy.tier_of(item.canonical) <= max_tier"
                        not in source, "candidate filter is duplicated in the Qwen worker")
