"""Regression tests locking all P0 online runtime & evaluation bug fixes."""
from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

import core_name_decision as core
import decision_gate
import haas_local_worker
import hotword_candidates
import hotword_taxonomy
import hotwords
import name_decision
import pronunciation_evidence
import qwen_asr_stream_worker as qwen

ROOT = Path(__file__).resolve().parent


def _load_accuracy_harness():
    name = "text_name_accuracy"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "bench" / "analysis" / "text_name_accuracy.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class RecordingDecider:
    def __init__(self, actions_fn=None, error: str = ""):
        self.actions_fn = actions_fn
        self.error = error
        self.calls = []

    def decide(self, source, context, spans, **kwargs):
        self.calls.append({
            "source": source,
            "context": list(context),
            "spans": list(spans),
            **kwargs,
        })
        if self.error:
            return core.CoreDecision(actions=[], error=self.error)
        if self.actions_fn is not None:
            actions = self.actions_fn(spans)
        else:
            actions = [
                {"surface": s.surface, "canonical": s.canonical,
                 "action": "keep", "identity_confidence": 0.95,
                 "error_prob": 0.05}
                for s in spans
            ]
        return core.CoreDecision(actions=actions)


def _make_qwen_conn(argv=(), decider=None):
    args = qwen.parse_args(["--no-asr-backup", "--core-name-decision",
                            "--term-decision-tier", "2", *argv])
    conn = qwen.QwenASRStreamConnection(args, "test-key")
    config = hotwords.load(hotwords.builtin_path())
    conn.hotword_config = config
    conn.core_candidate_index = hotword_candidates.build_index(config)
    conn.core_reading_table = pronunciation_evidence.build_reading_table(
        hotword_candidates.entries_from_hotword_config(config),
        entities=core.CORE_ENTITIES)
    if decider is not None:
        conn.core_decider = decider
    conn.source_history = []
    conn.core_decision_cache = {}
    return conn


def _mock_mt_response(content: str):
    payload = json.dumps({
        "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }).encode("utf-8")

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return payload

    return _Resp()


class OnlineDecisionPipelineRegressionTests(unittest.TestCase):
    def test_core_decision_does_not_trigger_legacy_name_decision(self):
        conn = _make_qwen_conn()
        self.assertIsNotNone(conn.decision_client)
        self.assertFalse(conn.legacy_name_decision)
        with mock.patch.object(conn, "_apply_name_decision") as legacy_mock, \
                mock.patch("urllib.request.urlopen",
                           return_value=_mock_mt_response("千石由乃来了")):
            out = conn.translate("千石ユノが来た", "s1", stream_override=False)
        self.assertEqual(out, "千石由乃来了")
        legacy_mock.assert_not_called()

    def test_shortcut_keep_publishes_candidates_and_remembered_verdicts(self):
        decider = RecordingDecider()
        conn = _make_qwen_conn(decider=decider)
        # First confirm 峰月律 into entity_memory so it becomes remembered.
        conn.entity_memory.add("ritsu")
        # Non-candidate exact surface 「ムゲンダイミュータイプ」 (exact long katakana)
        # combined with remembered 峰月律 takes shortcut_keep and publishes remembered.
        text, info = conn._apply_core_decision("峰月律とムゲンダイミュータイプが来た", "s-short")
        self.assertEqual(text, "峰月律とムゲンダイミュータイプが来た")
        self.assertTrue(info.get("shortcut"))
        self.assertEqual(decider.calls, [])
        self.assertIn("峰月律", info.get("term_confirmed") or [])
        _, confirmed, _ = conn._term_verdicts("s-short")
        self.assertIn("峰月律", confirmed)

        # Ambiguous [candidates] / weak surfaces like 「ゆめみた」 ("had a dream")
        # and 「あられん」 must NOT shortcut past the Decision judge.
        decider2 = RecordingDecider()
        conn2 = _make_qwen_conn(decider=decider2)
        _, info_weak = conn2._apply_core_decision("昨日ゆめみたよ", "s-weak")
        self.assertFalse(info_weak.get("shortcut"))
        self.assertEqual(len(decider2.calls), 1)

    def test_decision_error_is_not_cached_and_increments_counter(self):
        decider = RecordingDecider(error="HTTPError: HTTP Error 500")
        conn = _make_qwen_conn(decider=decider)
        text, info = conn._apply_core_decision("ゆのが来た", "s-err-1")
        self.assertEqual(text, "ゆのが来た")
        self.assertEqual(info, {})
        self.assertEqual(conn.core_decision_errors, 1)
        self.assertEqual(conn.core_decision_cache, {})
        # Next call with healthy decider must actually re-run (not hit cache).
        decider.error = ""
        conn._apply_core_decision("ゆのが来た", "s-err-2")
        self.assertEqual(len(decider.calls), 2)

    def test_tier1_drop_rollback_still_blocks_canonical_in_mt(self):
        decider = RecordingDecider(
            actions_fn=lambda spans: [
                {"surface": s.surface, "canonical": s.canonical,
                 "action": "drop", "error_prob": 0.95}
                for s in spans
            ]
        )
        conn = _make_qwen_conn(decider=decider)
        # Dropping 「ゆの」 from 「ゆの」 shrinks text below 35% and rolls back
        # source text; blocked_canonicals must STILL block 「由乃」 for MT.
        text, info = conn._apply_core_decision("ゆの", "s-rb")
        self.assertEqual(text, "ゆの")
        self.assertEqual(info["drops"], [])
        self.assertIn("由乃", info["term_blocked"])
        blocked, _, _ = conn._term_verdicts("s-rb")
        self.assertIn("由乃", blocked)

    def test_production_wires_history_pairs_prior_verdicts_and_memory(self):
        decider = RecordingDecider()
        conn = _make_qwen_conn(decider=decider)
        conn.translation_context = [{"source": "今日は配信です", "translation": "今天是直播"}]
        conn._apply_core_decision("ゆのが来た", "s-ctx-1")
        conn._apply_core_decision("りつが来た", "s-ctx-2")
        self.assertEqual(len(decider.calls), 2)
        second = decider.calls[1]
        self.assertEqual(second["history_pairs"], [["今日は配信です", "今天是直播"]])
        self.assertTrue(second["prior_verdicts"])
        self.assertIn("yuno", second["confirmed_entities"])

    def test_decision_gate_wires_context_and_unbiased_asr_flag(self):
        args = haas_local_worker.parse_args([
            "--hotwords", str(hotwords.builtin_path()),
            "--core-name-decision", "--no-translation",
        ])
        with mock.patch.dict(os.environ, {"DASHSCOPE_API_KEY": "test-key"}):
            pipe = haas_local_worker.build_pipeline(args)
        self.assertIsNotNone(pipe.decision.gate)
        self.assertFalse(pipe.decision.gate.decider.asr_biased)
        state = pipe.decision.gate.decider.build_state(
            "ゆのが来た", [], [core.CoreSpan("ゆの", "由乃")])
        self.assertIn("无热词偏置", state)
        self.assertNotIn("带热词偏置", state)
        questions = pipe.decision.gate.decider.build_questions(
            [core.CoreSpan("ゆの", "由乃")])
        self.assertNotIn("带热词偏置", questions["Q1_error"]["instructions"])

        # Offline local-asr without API key must skip DecisionGate instead of
        # stalling 3 sentences on unauthenticated HTTP requests.
        with mock.patch.dict(os.environ, {"DASHSCOPE_API_KEY": ""}):
            offline_pipe = haas_local_worker.build_pipeline(args)
        self.assertIsNone(offline_pipe.decision.gate)

    def test_q_reading_parsed_and_toggleable(self):
        class FakeClient:
            def __init__(self):
                self.last_questions = None

            def ask(self, state, questions):
                self.last_questions = questions
                return {
                    "answers": {
                        "Q1_identity": {"choice": "由乃", "confidence": 0.9},
                        "Q1_reading": {"choice": "由乃", "confidence": 0.88},
                    },
                    "latency_ms": 12.0,
                }

        client = FakeClient()
        ev = [pronunciation_evidence.ReadingEvidence(
            "ゆの", "ゆの", "由乃", 0, "由乃亲", 1, 1, True)]
        decider = core.CoreNameDecider(client, ask_reading_question=True)
        res = decider.decide("ゆのが来た", [], [core.CoreSpan("ゆの", "由乃")],
                             reading_evidence=ev)
        self.assertEqual(res.actions[0]["reading_choice"], "由乃")
        self.assertAlmostEqual(res.actions[0]["reading_confidence"], 0.88)

        decider_no_q = core.CoreNameDecider(client, ask_reading_question=False)
        decider_no_q.decide("ゆのが来た", [], [core.CoreSpan("ゆの", "由乃")],
                            reading_evidence=ev)
        self.assertNotIn("Q1_reading", client.last_questions)

        # Tier-2 non-core person spans (e.g. 须贺) must NOT get Q1_reading
        # because Q1_reading only offers CORE_NAMES as options.
        tier2_span = core.CoreSpan("すが", "须贺", tier=2, kind="person")
        decider.decide("聞こえますが", [], [tier2_span], reading_evidence=ev)
        self.assertNotIn("Q1_reading", client.last_questions)

    def test_tier2_short_kana_drop_does_not_report_false_source_drop(self):
        decider = RecordingDecider(
            actions_fn=lambda spans: [
                {"surface": s.surface, "canonical": s.canonical,
                 "action": "drop", "error_prob": 0.9,
                 "kind_choice": "ordinary", "kind_confidence": 0.9}
                for s in spans
            ]
        )
        conn = _make_qwen_conn(decider=decider)
        text, info = conn._apply_core_decision("聞こえますか？", "s-t2")
        self.assertEqual(text, "聞こえますか？")
        self.assertEqual(info["drops"], [])
        self.assertIn("须贺", info["term_blocked"])

    def test_decision_veto_blocks_mugendai_hard_rewrite(self):
        # End-to-end: Tier-1 proper noun 無限大 dropped as ordinary by Decision
        # must populate term_blocked AND skip both pre-MT and postprocess rewrite.
        decider = RecordingDecider(
            actions_fn=lambda spans: [
                {"surface": s.surface, "canonical": s.canonical,
                 "action": "drop", "kind_choice": "ordinary",
                 "kind_confidence": 0.98, "error_prob": 0.0}
                for s in spans
            ]
        )
        conn = _make_qwen_conn(decider=decider)
        text, info = conn._apply_core_decision("無限大の宇宙", "s-block")
        self.assertEqual(text, "無限大の宇宙")
        self.assertIn("梦限大", info.get("term_blocked") or [])
        captured = {}

        def fake_urlopen(request, **kwargs):
            body = json.loads(request.data.decode("utf-8"))
            captured["user_msg"] = body["messages"][-1]["content"]
            return _mock_mt_response("无限大的宇宙")

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            translated = conn.translate("無限大の宇宙", "s-block", stream_override=False)
        self.assertIn("無限大の宇宙", captured["user_msg"])
        self.assertNotIn("夢限大", captured["user_msg"])
        self.assertEqual(translated, "无限大的宇宙")

    def test_blocked_target_also_blocks_dynamic_honorific_expansion(self):
        config = hotwords.load(hotwords.builtin_path())
        terms = config.select_mt_terms("ゆのさんですね", blocked={"由乃"})
        self.assertNotIn("由乃桑", [t.target for t in terms])
        self.assertNotIn("由乃", [t.target for t in terms])

    def test_decision_gate_remembers_drops_and_deduplicates_history(self):
        decider = RecordingDecider(
            actions_fn=lambda spans: [
                {"surface": s.surface, "canonical": s.canonical,
                 "action": "drop", "error_prob": 0.92,
                 "kind_choice": "ordinary", "kind_confidence": 0.92}
                for s in spans
            ]
        )
        config = hotwords.load(hotwords.builtin_path())
        gate = decision_gate.DecisionGate(
            name_decision.NameDecisionClient("k", "https://example.invalid"),
            config, emit=lambda _ev: None,
        )
        gate.decider = decider
        info = gate.gate("ゆのが来た", "s1")
        self.assertIn("由乃", info.get("term_blocked") or [])
        self.assertTrue(any(v[1] == "drop" for v in gate.prior_verdicts))
        gate.remember("最初の文")
        gate.remember("最初の文", "第一句")
        self.assertEqual(gate.history, ["最初の文"])
        self.assertEqual(gate.history_pairs, [["最初の文", "第一句"]])


class LexicalAndTaxonomyRegressionTests(unittest.TestCase):
    def test_kana_length_guard_keeps_full_kana_readings_and_rejects_rana_mismatch(self):
        config = hotwords.load(hotwords.builtin_path())
        self.assertTrue(hotwords._has_kana_length_mismatch("ラーナちゃん", "乐奈酱", config))
        self.assertFalse(hotwords._has_kana_length_mismatch("らなちゃん", "乐奈酱", config))
        self.assertFalse(hotwords._has_kana_length_mismatch("なかまちあられ", "仲町阿拉蕾", config))
        self.assertFalse(hotwords._has_kana_length_mismatch("せんごくゆの", "千石由乃", config))

    def test_punctuated_band_names_resolve_to_canonical_entities(self):
        self.assertEqual(hotword_taxonomy.entity_of("Poppin'Party"), "popipa")
        self.assertEqual(hotword_taxonomy.entity_of("Poppin Party"), "popipa")
        self.assertEqual(hotword_taxonomy.entity_of("Pastel*Palettes"), "pastel")
        self.assertEqual(hotword_taxonomy.entity_of("Hello, Happy World!"), "harohapi")
        self.assertEqual(hotword_taxonomy.entity_of("RAISE A SUILEN"), "ras")
        self.assertEqual(hotword_taxonomy.profile_for("Poppin'Party").kind,
                         hotword_taxonomy.KIND_BAND)


class EvalHarnessRegressionTests(unittest.TestCase):
    def test_true_precision_vs_specificity_and_no_denominator_shrinkage(self):
        harness = _load_accuracy_harness()
        pipeline = harness.build_pipeline(None, "", "", 2, "decision-model")
        # Sample 1: positive with a name NOT in the index (must stay in pos & lower recall)
        # Sample 2: positive with literal 千石ユノ (hit)
        # Sample 3: negative with forbidden target falsely injected
        samples = [
            harness.Sample("test-base", "p1", "p_yuno", "pos",
                           "全く関係ない文です", expected=["由乃"], forbidden=[]),
            harness.Sample("test-base", "p2", "p_yuno", "pos",
                           "千石ユノが来た", expected=["由乃"], forbidden=[]),
            harness.Sample("test-base", "n1", "p_yuno", "neg",
                           "千石ユノが来た", expected=[], forbidden=["由乃"]),
            harness.Sample("test-base", "n2", "p_yuno", "neg",
                           "今日は晴れです", expected=[], forbidden=["由乃"]),
        ]
        dump = []
        res = harness.score(samples, pipeline, False, 1, dump)
        # Unindexed p1 must NOT be silently dropped from pos.
        self.assertEqual(res["pos"], 2)
        self.assertEqual(res["index_recalled_pos"], 1)
        self.assertAlmostEqual(res["recall"], 0.5)
        self.assertAlmostEqual(res["conditional_recall_given_index"], 1.0)
        # True entity precision = TP / (TP + FP) = 1 / (1 + 1) = 0.5
        # Specificity = 1 - false/neg = 1 - 1/2 = 0.5
        self.assertEqual(res["entity_tp"], 1)
        self.assertEqual(res["entity_fp"], 1)
        self.assertAlmostEqual(res["precision"], 0.5)
        # Also verify exhaustive=True penalizes cross-entity FPs on pos samples.
        ex_samples = [
            harness.Sample("dense20-gt", "e1", "p_yuno", "pos",
                           "千石ユノと峰月律が来た", expected=["由乃"], forbidden=[],
                           exhaustive=True),
        ]
        ex_res = harness.score(ex_samples, pipeline, False, 1, [])
        self.assertEqual(ex_res["entity_tp"], 1)
        self.assertGreaterEqual(ex_res["entity_fp"], 1)
        self.assertLess(ex_res["precision"], 1.0)

    def test_harness_sets_candidate_flag_and_isolates_forced_and_memory(self):
        harness = _load_accuracy_harness()
        pipeline = harness.build_pipeline(None, "", "", 2, "decision-model")
        pipeline.memory_mode = "on"
        seen_spans = []

        class SpyDecider:
            def decide(self, text, history, spans, **kwargs):
                seen_spans.append(list(spans))
                # High-confidence keep on first call, uncertain on second.
                conf = 0.95 if len(seen_spans) == 1 else 0.3
                action = "keep" if len(seen_spans) == 1 else "uncertain"
                return core.CoreDecision(actions=[
                    {"surface": s.surface, "canonical": s.canonical,
                     "action": action, "identity_confidence": conf}
                    for s in spans
                ])

        pipeline.decider = SpyDecider()
        # Two independent test-base clips: forced_surfaces from clip 1 MUST NOT
        # unlock bare ゆの in clip 2, and memory MUST NOT leak across test-base.
        t1, _ = pipeline.glossary_targets("ゆのむれあの方", [], use_decision=True, stream_key=None)
        t2, _ = pipeline.glossary_targets("ゆのむれあの方", [], use_decision=True, stream_key=None)
        self.assertIn("由乃", t1)
        self.assertEqual(t2, [])
        self.assertTrue(seen_spans[0][0].candidate)
        self.assertEqual(pipeline.memory, {})


if __name__ == "__main__":
    unittest.main()
