import unittest

import core_name_decision as core


class FakeClient:
    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def ask(self, state, questions):
        self.calls.append((state, questions))
        return {"answers": self.answers, "latency_ms": 90}


def answers(identity="由乃", confidence=0.9, role="subject_topic", context=0.8, quote=0.1,
            error=0.0, dual=""):
    result = {
        "Q_quote": {"noul": quote},
        "Q1_identity": {"choice": identity, "confidence": confidence},
        "Q1_role": {"choice": role, "confidence": 0.8},
        "Q1_context": {"noul": context},
        "Q1_error": {"noul": error},
    }
    if dual:
        result["Q_dual"] = {"choice": dual, "confidence": 0.9}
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

    def test_stream_context_in_state(self):
        client = FakeClient(answers())
        decider = core.CoreNameDecider(client, stream_mode="solo", stream_type="chat")
        decider.decide("ゆのちゃん", [], [core.CoreSpan("ゆの", "由乃")])
        state, _ = client.calls[0]
        self.assertIn("solo", state)
        self.assertIn("chat", state)


if __name__ == "__main__":
    unittest.main()
