import unittest
from argparse import Namespace
from unittest import mock

import hotwords
import name_decision
import qwen_asr_stream_worker as qwen


class DecisionClientTests(unittest.TestCase):
    def profiles(self):
        return [name_decision.NameProfile("由乃", ("ゆの", "ユノ")),
                name_decision.NameProfile("律", ("りつ", "峰月律"))]

    def test_decide_returns_allowed_and_forbidden(self):
        calls = []

        def transport(body):
            calls.append(body)
            return {"answers": {"由乃": {"noul": 0.95}, "律": {"noul": 0.02}},
                    "latency_ms": 80.0}

        client = name_decision.NameDecisionClient(
            "k", "https://example.invalid", transport=transport)
        decision = client.decide("梗概", [{"source": "前の文", "translation": "前一句"}],
                                 "ゆのちゃんが来た。", self.profiles())
        self.assertEqual(decision.allowed, ["由乃"])
        self.assertEqual(decision.forbidden, ["律"])
        self.assertEqual(len(calls), 1)
        self.assertIn("节目梗概：梗概", calls[0]["state"])
        self.assertIn("当前句日文：ゆのちゃんが来た。", calls[0]["state"])

    def test_cache_avoids_second_request(self):
        calls = []

        def transport(body):
            calls.append(body)
            return {"answers": {"由乃": {"noul": 0.9}, "律": {"noul": 0.1}}}

        client = name_decision.NameDecisionClient(
            "k", "https://example.invalid", transport=transport)
        args = ("梗概", [], "ゆのちゃん", self.profiles())
        client.decide(*args)
        client.decide(*args)
        self.assertEqual(len(calls), 1)

    def test_different_context_is_not_reused(self):
        calls = []

        def transport(body):
            calls.append(body)
            return {"answers": {"由乃": {"noul": 0.9}, "律": {"noul": 0.1}}}

        client = name_decision.NameDecisionClient(
            "k", "https://example.invalid", transport=transport)
        client.decide("梗概", [], "ゆのちゃん", self.profiles())
        client.decide("梗概", [{"source": "前の文", "translation": "前一句"}],
                      "ゆのちゃん", self.profiles())
        self.assertEqual(len(calls), 2)

    def test_transport_error_is_fallback(self):
        def transport(body):
            raise TimeoutError("boom")
        client = name_decision.NameDecisionClient(
            "k", "https://example.invalid", transport=transport)
        decision = client.decide("梗概", [], "ゆのちゃん", self.profiles())
        self.assertTrue(decision.error)
        self.assertEqual(decision.allowed, [])


class WorkerNameDecisionTests(unittest.TestCase):
    def _conn(self):
        conn = object.__new__(qwen.QwenASRStreamConnection)
        conn.args = Namespace(decision_context="ja")
        conn.hotword_config = mock.Mock(
            pairs=[hotwords.Term(source="ゆの", target="由乃"),
                   hotwords.Term(source="りつ", target="律")],
            aliases=[],
        )
        conn.translation_context = []
        conn.synopsis = "梦限大直播"
        conn.decision_calls = 0
        conn.decision_allowed = 0
        conn.decision_forbidden = 0
        conn.decision_fallbacks = 0
        conn.decision_latency_ms = 0.0
        return conn

    def test_forbidden_name_is_removed_from_terms(self):
        conn = self._conn()
        conn.decision_client = mock.Mock()
        conn.decision_client.decide.return_value = name_decision.Decision(
            allowed=[], forbidden=["律"], probabilities={"律": 0.05}, latency_ms=90.0)
        terms = [hotwords.Term(source="ゆの", target="由乃"),
                 hotwords.Term(source="りつ", target="律")]
        with mock.patch.object(qwen, "emit"):
            out_terms, note = conn._apply_name_decision("りつの食事。", terms)
        self.assertEqual([t.target for t in out_terms], ["由乃"])
        self.assertIn("律", note)
        self.assertEqual(conn.decision_calls, 1)

    def test_no_candidate_skips_decision(self):
        conn = self._conn()
        conn.decision_client = mock.Mock()
        with mock.patch.object(qwen, "emit"):
            terms, note = conn._apply_name_decision("今日は晴れ。", [])
        conn.decision_client.decide.assert_not_called()
        self.assertEqual(note, "")


if __name__ == "__main__":
    unittest.main()
