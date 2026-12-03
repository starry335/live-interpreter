import threading
import unittest
from argparse import Namespace
from unittest import mock

import asr_consensus
import qwen_asr_stream_worker as qwen


class FakeSecondary:
    def __init__(self, hypotheses=None):
        self._hyps = hypotheses or []
        self.calls = 0
        self.failed = threading.Event()

    def wait_for_hypotheses(self, primary, timeout_ms=800):
        self.calls += 1
        return list(self._hyps)

    def hypotheses(self):
        return list(self._hyps)

    def close(self):
        pass


def worker():
    conn = object.__new__(qwen.QwenASRStreamConnection)
    conn.args = Namespace(dual_asr_wait_ms=10.0, dual_asr_prefer_secondary=True)
    conn.hotword_config = mock.Mock()
    conn.hotword_config.asr_terms.return_value = ["ゆの", "ルイズ", "峰月律"]
    conn.dual_asr_checks = 0
    conn.dual_asr_corrections = 0
    conn.dual_asr_failures = 0
    conn.secondary_asr = None
    return conn


class DualAsrWorkerTests(unittest.TestCase):
    def test_hotword_conflict_uses_secondary_source(self):
        conn = worker()
        conn.secondary_asr = FakeSecondary([
            asr_consensus.Hypothesis("でもでも恥ずかしい。", 0, 2000, engine="secondary")])
        with mock.patch.object(qwen, "emit"):
            text, info = conn._apply_dual_asr("ゆのでもでも恥ずかしい。", 0, 2000)
        self.assertEqual(text, "でもでも恥ずかしい。")
        self.assertEqual(info["dual_asr"], "secondary_on_conflict")
        self.assertEqual(conn.dual_asr_checks, 1)
        self.assertEqual(conn.dual_asr_corrections, 1)

    def test_no_hotword_surface_skips_secondary(self):
        conn = worker()
        secondary = FakeSecondary()
        conn.secondary_asr = secondary
        with mock.patch.object(qwen, "emit"):
            text, info = conn._apply_dual_asr("今日は晴れ。", 0, 2000)
        self.assertEqual(text, "今日は晴れ。")
        self.assertEqual(info, {})
        self.assertEqual(secondary.calls, 0)

    def test_strong_name_conflict_keeps_primary(self):
        conn = worker()
        conn.secondary_asr = FakeSecondary([
            asr_consensus.Hypothesis("ルイズたんが来た。", 0, 2000, engine="secondary")])
        with mock.patch.object(qwen, "emit"):
            text, info = conn._apply_dual_asr("あのゆのたんが来た。", 0, 2000)
        # primary_only=['ゆの'] is weak, so this one is corrected; ensure a
        # kanji/katakana conflict is not blindly replaced.
        conn2 = worker()
        conn2.secondary_asr = FakeSecondary([
            asr_consensus.Hypothesis("別の話です。", 0, 2000, engine="secondary")])
        with mock.patch.object(qwen, "emit"):
            text2, info2 = conn2._apply_dual_asr("峰月律が来た。", 0, 2000)
        self.assertEqual(text, "ルイズたんが来た。")
        self.assertEqual(text2, "峰月律が来た。")
        self.assertEqual(info2.get("dual_asr"), "strong_conflict_kept_primary")

    def test_missing_secondary_keeps_primary(self):
        conn = worker()
        conn.secondary_asr = FakeSecondary([])
        with mock.patch.object(qwen, "emit"):
            text, info = conn._apply_dual_asr("ゆのちゃんが来た。", 0, 2000)
        self.assertEqual(text, "ゆのちゃんが来た。")
        self.assertEqual(info["dual_asr"], "no_secondary")
        self.assertEqual(conn.dual_asr_corrections, 0)


class DualAsrFailoverTests(unittest.TestCase):
    def worker(self):
        conn = object.__new__(qwen.QwenASRStreamConnection)
        conn.args = Namespace(dual_asr_stall_seconds=6.0, translation_enabled=True)
        conn.secondary_asr = FakeSecondary([
            asr_consensus.Hypothesis("無偏の文です。", 10000, 12000, engine="secondary")])
        conn.last_audio_monotonic = 99.8
        conn.last_result_monotonic = 90.0
        conn.last_result_end_ms = 0.0
        conn.failed = mock.Mock()
        conn.failed.is_set.return_value = False
        conn.finished = mock.Mock()
        conn.finished.is_set.return_value = False
        conn.primary_stalled = False
        conn.dual_asr_failovers = 0
        conn._dual_failover_emitted = set()
        conn.source_history = []
        conn.pending = __import__("queue").Queue(maxsize=8)
        conn.translation_queued = 0
        return conn

    def test_stalled_primary_emits_secondary_final(self):
        conn = self.worker()
        events = []
        with mock.patch.object(qwen, "emit", side_effect=lambda event: events.append(event)):
            conn._dual_failover_tick(100.0)
        self.assertTrue(conn.primary_stalled)
        self.assertEqual(conn.dual_asr_failovers, 1)
        self.assertEqual(conn.pending.qsize(), 1)
        self.assertTrue(any(event.get("event") == "dual_asr_failover" for event in events))
        self.assertTrue(any(event.get("dual_failover") for event in events))

    def test_recent_primary_result_does_not_failover(self):
        conn = self.worker()
        conn.last_result_monotonic = 99.5
        with mock.patch.object(qwen, "emit"):
            conn._dual_failover_tick(100.0)
        self.assertFalse(conn.primary_stalled)
        self.assertEqual(conn.dual_asr_failovers, 0)
        self.assertEqual(conn.pending.qsize(), 0)

    def test_same_secondary_final_is_not_emitted_twice(self):
        conn = self.worker()
        with mock.patch.object(qwen, "emit"):
            conn._dual_failover_tick(100.0)
            conn._dual_failover_tick(100.3)
        self.assertEqual(conn.dual_asr_failovers, 1)
        self.assertEqual(conn.pending.qsize(), 1)


if __name__ == "__main__":
    unittest.main()
