import unittest

import core_name_decision as core
import pronunciation_evidence as pe


class FakeClient:
    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def ask(self, state, questions):
        self.calls.append((state, questions))
        return {"answers": self.answers, "latency_ms": 90}


def answers(identity="由乃", confidence=0.9, role="subject_topic", context=0.8, quote=0.1,
            error=0.0, dual="", negation=0.0, contrast=0.0, explain=0.0):
    result = {
        "Q_quote": {"noul": quote},
        "Q1_identity": {"choice": identity, "confidence": confidence},
        "Q1_role": {"choice": role, "confidence": 0.8},
        "Q1_context": {"noul": context},
        "Q1_error": {"noul": error},
    }
    if dual:
        result["Q_dual"] = {"choice": dual, "confidence": 0.9}
    if negation:
        result["Q_negation"] = {"noul": negation}
    if contrast:
        result["Q_contrast"] = {"noul": contrast}
    if explain:
        result["Q_self_explain"] = {"noul": explain}
    return result


class CoreDecisionTests(unittest.TestCase):
    def test_keep_when_identity_is_core_name(self):
        client = FakeClient(answers())
        decider = core.CoreNameDecider(client)
        result = decider.decide("ゆのちゃんが来た。", [], [core.CoreSpan("ゆの", "由乃")])
        self.assertEqual(result.action_for("ゆの"), "keep")
        state, questions = client.calls[0]
        self.assertIn("Q1_identity", questions)
        self.assertIn("由乃", questions["Q1_identity"]["criteria"])

    def test_drop_when_ordinary_word(self):
        client = FakeClient(answers(identity=core.ORDINARY, confidence=0.88))
        decider = core.CoreNameDecider(client)
        result = decider.decide("ゆのでもでも恥ずかしい。", [],
                                [core.CoreSpan("ゆの", "由乃")])
        self.assertEqual(result.action_for("ゆの"), "drop")

    def test_drop_when_other_person(self):
        client = FakeClient(answers(identity=core.OTHER, confidence=0.8))
        decider = core.CoreNameDecider(client)
        result = decider.decide("ゆのセリフが降ってきた。", [],
                                [core.CoreSpan("ゆの", "由乃")])
        self.assertEqual(result.action_for("ゆの"), "drop")

    def test_filler_with_weak_identity_drops(self):
        client = FakeClient(answers(identity=core.UNCERTAIN, confidence=0.2,
                                    role="word_part", quote=0.9))
        decider = core.CoreNameDecider(client)
        result = decider.decide("ゆの", [], [core.CoreSpan("ゆの", "由乃")])
        self.assertEqual(result.action_for("ゆの"), "drop")

    def test_high_error_probability_drops(self):
        client = FakeClient(answers(identity="由乃", confidence=0.9, error=0.9))
        decider = core.CoreNameDecider(client)
        result = decider.decide("ゆのでもでも", [], [core.CoreSpan("ゆの", "由乃")])
        self.assertEqual(result.action_for("ゆの"), "drop")

    def test_dual_secondary_contradicts_primary_only(self):
        client = FakeClient(answers(identity="由乃", confidence=0.9, dual="secondary"))
        decider = core.CoreNameDecider(client)
        result = decider.decide(
            "ゆのでもでも", [], [core.CoreSpan("ゆの", "由乃")],
            secondary_text="でもでも", primary_only=["ゆの"])
        self.assertEqual(result.action_for("ゆの"), "drop")

    def test_question_budget_for_three_spans(self):
        client = FakeClient({})
        decider = core.CoreNameDecider(client)
        spans = [core.CoreSpan("ゆの", "由乃"), core.CoreSpan("あられ", "阿拉蕾"),
                 core.CoreSpan("りつ", "律")]
        decider.decide("ゆのとあられとりつ", [], spans)
        _, questions = client.calls[0]
        self.assertLessEqual(len(questions), 16)

    def test_reading_evidence_in_state_and_questions(self):
        client = FakeClient(answers())
        decider = core.CoreNameDecider(client)
        evidence = [pe.ReadingEvidence("ゆの", "ゆの", "由乃", 0, "由乃亲", 1, 1, True)]
        decider.decide("ゆのが来た", [], [core.CoreSpan("ゆの", "由乃")],
                       reading_evidence=evidence)
        state, questions = client.calls[0]
        self.assertIn("读音证据", state)
        self.assertIn("文本假名距离", state)
        self.assertIn("Q1_reading", questions)
        self.assertIn("由乃", questions["Q1_reading"]["criteria"])

    def test_no_reading_question_without_evidence(self):
        client = FakeClient(answers())
        decider = core.CoreNameDecider(client)
        decider.decide("ゆのが来た", [], [core.CoreSpan("ゆの", "由乃")])
        _, questions = client.calls[0]
        self.assertNotIn("Q1_reading", questions)

    def test_intra_utterance_cues_are_asked_when_enabled(self):
        client = FakeClient(answers())
        decider = core.CoreNameDecider(client)
        decider.decide("ゆのじゃないよ", [], [core.CoreSpan("ゆの", "由乃")], intra_cues=True)
        _, questions = client.calls[0]
        for key in ("Q_negation", "Q_contrast", "Q_self_explain"):
            self.assertIn(key, questions)

    def test_intra_utterance_cues_absent_when_disabled(self):
        client = FakeClient(answers())
        decider = core.CoreNameDecider(client)
        decider.decide("ゆのじゃないよ", [], [core.CoreSpan("ゆの", "由乃")], intra_cues=False)
        _, questions = client.calls[0]
        self.assertNotIn("Q_negation", questions)
        self.assertNotIn("Q_self_explain", questions)

    def test_negated_structure_drops_the_span(self):
        client = FakeClient(answers(identity="由乃", confidence=0.8, error=0.5,
                                    negation=0.9))
        decider = core.CoreNameDecider(client)
        result = decider.decide("ゆのじゃないよ", [], [core.CoreSpan("ゆの", "由乃")],
                                intra_cues=True)
        self.assertEqual(result.action_for("ゆの"), "drop")

    def test_speaker_explaining_the_name_keeps_it(self):
        client = FakeClient(answers(identity="由乃", confidence=0.2, error=0.1,
                                    explain=0.9))
        decider = core.CoreNameDecider(client)
        result = decider.decide("せんごくゆの、千石のユノです", [],
                                [core.CoreSpan("ユノ", "由乃")], intra_cues=True)
        self.assertEqual(result.action_for("ゆの"), "uncertain")
        self.assertEqual(result.action_for("ユノ"), "keep")

    def test_contrast_structure_drops_ordinary_word(self):
        client = FakeClient(answers(identity=core.ORDINARY, confidence=0.6,
                                    error=0.1, contrast=0.9))
        decider = core.CoreNameDecider(client)
        result = decider.decide("あられじゃなくて雨だよ", [],
                                [core.CoreSpan("あられ", "阿拉蕾")], intra_cues=True)
        self.assertEqual(result.action_for("あられ"), "drop")

    def test_question_budget_with_reading_evidence(self):
        client = FakeClient({})
        decider = core.CoreNameDecider(client)
        spans = [core.CoreSpan("ゆの", "由乃"), core.CoreSpan("あられ", "阿拉蕾"),
                 core.CoreSpan("りつ", "律")]
        evidence = [pe.ReadingEvidence(span.surface, span.surface, span.canonical,
                                       0, None, None, None, True) for span in spans]
        decider.decide("ゆのとあられとりつ", [], spans, reading_evidence=evidence,
                       intra_cues=True)
        _, questions = client.calls[0]
        self.assertLessEqual(len(questions), 22)

    def test_stream_context_in_state(self):
        client = FakeClient(answers())
        decider = core.CoreNameDecider(client, stream_mode="solo", stream_type="chat")
        decider.decide("ゆのちゃん", [], [core.CoreSpan("ゆの", "由乃")])
        state, _ = client.calls[0]
        self.assertIn("solo", state)
        self.assertIn("chat", state)


class KindAwareDecisionTests(unittest.TestCase):
    """Entity kind decides which question is asked (person vs game vs band)."""

    def test_game_span_gets_a_kind_question_not_a_member_identity(self):
        client = FakeClient(answers())
        decider = core.CoreNameDecider(client)
        span = core.CoreSpan("ガルパ", "少女乐团派对",
                             kind="game", tier=2)
        decider.decide("ガルパのガチャ引いた", [], [span])
        _, questions = client.calls[0]
        self.assertIn("Q1_kind", questions)
        self.assertNotIn("Q1_identity", questions)
        criteria = questions["Q1_kind"]["criteria"]
        self.assertIn("target", criteria)
        self.assertIn("游戏", criteria["target"])

    def test_band_span_state_carries_the_relationship_tier(self):
        client = FakeClient(answers())
        decider = core.CoreNameDecider(client)
        span = core.CoreSpan("アフターグロー", "Afterglow", kind="band", tier=2)
        decider.decide("アフターグローさんのイベント", [], [span])
        state, questions = client.calls[0]
        self.assertIn("乐队", state)
        self.assertIn("邦多利一度关系", state)
        self.assertIn("Q1_kind", questions)

    def test_person_span_keeps_the_member_identity_question(self):
        client = FakeClient(answers())
        decider = core.CoreNameDecider(client)
        decider.decide("ゆのちゃん", [], [core.CoreSpan("ゆの", "由乃")])
        _, questions = client.calls[0]
        self.assertIn("Q1_identity", questions)
        self.assertNotIn("Q1_kind", questions)

    def test_non_core_person_does_not_offer_the_five_members(self):
        client = FakeClient(answers())
        decider = core.CoreNameDecider(client)
        span = core.CoreSpan("あのんちゃん", "爱音酱", kind="person", tier=2,
                             filler_hazard=True)
        decider.decide("あのんちゃんが来た", [], [span])
        _, questions = client.calls[0]
        criteria = questions["Q1_identity"]["criteria"]
        self.assertIn("爱音酱", criteria)
        self.assertNotIn("由乃", criteria)

    def test_filler_hazard_adds_the_filler_question(self):
        client = FakeClient(answers())
        decider = core.CoreNameDecider(client)
        span = core.CoreSpan("あのんちゃん", "爱音酱", kind="person", tier=2,
                             filler_hazard=True)
        decider.decide("あのんちゃんと、ちゃんと行く", [], [span])
        _, questions = client.calls[0]
        self.assertIn("Q1_filler", questions)
        self.assertIn("口水词", questions["Q1_filler"]["instructions"])

    def test_no_filler_question_without_hazard(self):
        client = FakeClient(answers())
        decider = core.CoreNameDecider(client)
        decider.decide("ゆのちゃん", [], [core.CoreSpan("ゆの", "由乃")])
        _, questions = client.calls[0]
        self.assertNotIn("Q1_filler", questions)

    def test_discourse_and_meta_are_always_asked(self):
        client = FakeClient(answers())
        decider = core.CoreNameDecider(client)
        decider.decide("ゆのちゃん", [], [core.CoreSpan("ゆの", "由乃")])
        _, questions = client.calls[0]
        self.assertIn("Q_discourse", questions)
        self.assertIn("Q_meta", questions)

    def test_proper_span_skips_the_asr_error_question(self):
        client = FakeClient(answers())
        decider = core.CoreNameDecider(client)
        span = core.CoreSpan("アワーノーツ", "Our Notes", kind="game", tier=2)
        decider.decide("アワーノーツのイベント", [], [span])
        _, questions = client.calls[0]
        self.assertNotIn("Q1_error", questions)


class VetoTests(unittest.TestCase):
    def test_tier_one_drop_always_applies(self):
        span = core.CoreSpan("ゆの", "由乃")
        self.assertTrue(core.veto_applies(span))

    def test_filler_hazard_always_applies(self):
        span = core.CoreSpan("あのんちゃん", "爱音酱", kind="person", tier=2,
                             filler_hazard=True)
        self.assertTrue(core.veto_applies(span, {"kind_choice": "target",
                                                 "kind_confidence": 0.9}))

    def test_long_band_noun_is_only_vetoed_when_confidently_ordinary(self):
        span = core.CoreSpan("アフターグロー", "Afterglow", kind="band", tier=2)
        self.assertFalse(core.veto_applies(span, {"kind_choice": "target",
                                                  "kind_confidence": 0.9}))
        self.assertFalse(core.veto_applies(span, {"kind_choice": "ordinary",
                                                  "kind_confidence": 0.4}))
        self.assertTrue(core.veto_applies(span, {"kind_choice": "ordinary",
                                                 "kind_confidence": 0.9}))

    def test_short_non_proper_kana_still_uses_the_length_gate(self):
        span = core.CoreSpan("そよ", "素世", kind="person", tier=2)
        self.assertTrue(core.veto_applies(span, None))
        long_person = core.CoreSpan("あのんちゃん", "爱音酱", kind="person", tier=2)
        self.assertFalse(core.veto_applies(long_person, None))


class FuseTests(unittest.TestCase):
    def fuse(self, **kwargs):
        span = kwargs.pop("span", core.CoreSpan("ゆの", "由乃"))
        defaults = dict(identity="由乃", confidence=0.9, role="subject_topic",
                        context_prob=0.8, quote=0.1)
        defaults.update(kwargs)
        return core.CoreNameDecider._fuse(span, **defaults)

    def test_filler_dominates_drop(self):
        action, reason = self.fuse(filler=0.7)
        self.assertEqual(action, "drop")
        self.assertIn("filler", reason)

    def test_weak_filler_needs_asr_error_to_drop(self):
        self.assertEqual(self.fuse(filler=0.5, error_prob=0.2)[0], "keep")
        self.assertEqual(self.fuse(filler=0.5, error_prob=0.5)[0], "drop")

    def test_filler_only_sentence_drops_a_weak_hit(self):
        action, _ = self.fuse(discourse=0.9, error_prob=0.4)
        self.assertEqual(action, "drop")

    def test_proper_target_keeps_on_kind_target(self):
        span = core.CoreSpan("ガルパ", "少女乐团派对", kind="game", tier=2)
        action, _ = self.fuse(span=span, identity="", confidence=0.0,
                              kind_choice="target", kind_conf=0.7)
        self.assertEqual(action, "keep")

    def test_proper_ordinary_meaning_drops(self):
        span = core.CoreSpan("ガルパ", "少女乐团派对", kind="game", tier=2)
        action, _ = self.fuse(span=span, identity="", confidence=0.0,
                              kind_choice="ordinary", kind_conf=0.7)
        self.assertEqual(action, "drop")

    def test_proper_meta_supports_keep(self):
        span = core.CoreSpan("アワーノーツ", "Our Notes", kind="game", tier=2)
        action, _ = self.fuse(span=span, identity="", confidence=0.0,
                              kind_choice="uncertain", kind_conf=0.3,
                              meta=0.8, context_prob=0.6)
        self.assertEqual(action, "keep")

    def test_proper_unanswered_without_context_stays_uncertain(self):
        span = core.CoreSpan("ガルパ", "少女乐团派对", kind="game", tier=2)
        action, _ = self.fuse(span=span, identity="", confidence=0.0,
                              context_prob=0.2, quote=0.1)
        self.assertEqual(action, "uncertain")

    def test_proper_unanswered_but_strong_role_context_keeps(self):
        span = core.CoreSpan("ガルパ", "少女乐团派对", kind="game", tier=2)
        action, _ = self.fuse(span=span, identity="", confidence=0.0,
                              context_prob=0.8)
        self.assertEqual(action, "keep")


if __name__ == "__main__":
    unittest.main()
