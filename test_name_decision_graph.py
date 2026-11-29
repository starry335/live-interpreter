import unittest

import name_decision_graph as graph


class FakeClient:
    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def ask(self, state, questions):
        self.calls.append((state, questions))
        return {"answers": self.answers, "latency_ms": 80}


def base_answers(**overrides):
    answers = {
        "U1_person_ref": {"noul": 0.9},
        "U2_quote": {"noul": 0.1},
        "U5_repeat": {"noul": 0.1},
        "U8_context": {"noul": 0.8},
        "C1_role": {"choice": "subject_topic", "confidence": 0.9},
        "C1_entity": {"choice": "member_or_program_person", "confidence": 0.9},
        "C1_replace": {"noul": 0.1},
    }
    answers.update(overrides)
    return answers


class GraphTests(unittest.TestCase):
    def test_keep_member_span(self):
        client = FakeClient(base_answers())
        decider = graph.NameDecisionGraph(client)
        result = decider.decide("ゆのちゃんが来た。", [],
                                [graph.GraphCandidate("ゆの", "由乃")])
        self.assertEqual(result.actions[0].action, "keep")

    def test_ordinary_word_drops(self):
        client = FakeClient(base_answers(
            C1_entity={"choice": "ordinary_word", "confidence": 0.9}))
        decider = graph.NameDecisionGraph(client)
        result = decider.decide("ゆのでもでも", [],
                                [graph.GraphCandidate("ゆの", "由乃")])
        self.assertEqual(result.actions[0].action, "drop")

    def test_filler_role_drops(self):
        client = FakeClient(base_answers(
            C1_role={"choice": "word_part", "confidence": 0.9}))
        decider = graph.NameDecisionGraph(client)
        result = decider.decide("ゆのでも", [], [graph.GraphCandidate("ゆの", "由乃")])
        self.assertEqual(result.actions[0].action, "drop")

    def test_three_candidates_within_budget(self):
        client = FakeClient(base_answers())
        decider = graph.NameDecisionGraph(client)
        spans = [graph.GraphCandidate("ゆの", "由乃"),
                 graph.GraphCandidate("あられ", "阿拉蕾"),
                 graph.GraphCandidate("りつ", "律")]
        decider.decide("ゆのとあられとりつ", [], spans)
        state, questions = client.calls[0]
        self.assertLessEqual(len(questions), 16)
        self.assertNotIn("U8_context", questions)

    def test_dual_evidence_is_asked(self):
        client = FakeClient(base_answers(
            U7_dual={"choice": "secondary", "confidence": 0.9}))
        decider = graph.NameDecisionGraph(client)
        decider.decide("ゆのちゃん", [], [graph.GraphCandidate("ゆの", "由乃")],
                       secondary_text="ゆのちゃん")
        _, questions = client.calls[0]
        self.assertIn("U7_dual", questions)

    def test_empty_candidates_no_call(self):
        client = FakeClient({})
        decider = graph.NameDecisionGraph(client)
        result = decider.decide("今日は晴れ", [], [])
        self.assertEqual(result.actions, [])
        self.assertEqual(client.calls, [])


if __name__ == "__main__":
    unittest.main()
