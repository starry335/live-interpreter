"""Tests for the Decision-judge summary wiring (P0 step 3).

The rolling digest and the shipped background block go to the judge only.  They
must never reach the ASR ``input.context`` (bench evidence: session-level ASR
context lowers name recall).
"""
import tempfile
import time
import unittest
from pathlib import Path

import qwen_asr_stream_worker as qwen

from test_core_reading_shortcut import make_connection


class ComposeSummaryTests(unittest.TestCase):
    def test_window_and_order(self):
        now = 1000.0
        entries = [(now - 400, "古い"), (now - 60, "ゆのが来た"), (now - 10, "あられだよ")]
        digest = qwen.compose_rolling_summary(entries, now, window_s=300, max_chars=300)
        self.assertNotIn("古い", digest)
        self.assertIn("ゆのが来た", digest)
        self.assertIn("あられだよ", digest)
        self.assertLess(digest.index("ゆの"), digest.index("あられ"))

    def test_truncates_from_the_front(self):
        digest = qwen.compose_rolling_summary([(0.0, "あ" * 500)], 0.0, 60, 120)
        self.assertEqual(len(digest), 120)

    def test_empty(self):
        self.assertEqual(qwen.compose_rolling_summary([], 0.0, 60, 100), "")


class BackgroundIsolationTests(unittest.TestCase):
    """The shipped background is for the judge; the MT prompt must not carry it.

    Measured 2026-12-13: the auto-discovered block added ~650 input tokens to
    every translation request (387 -> 1038 per request) and the translator gains
    nothing from it.
    """

    def test_auto_background_stays_out_of_the_mt_prompt(self):
        connection = make_connection()
        self.assertTrue(connection.decision_background,
                        "the shipped background should reach the judge")
        self.assertEqual(connection.background_context, "")
        self.assertNotIn(connection.decision_background,
                         connection.background_context)

    def test_explicit_background_file_is_used_for_both(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bg.md"
            path.write_text("【背景】测试用背景", encoding="utf-8")
            connection = make_connection(("--background-file", str(path)))
            self.assertEqual(connection.background_context, "【背景】测试用背景")
            self.assertEqual(connection.decision_background, "【背景】测试用背景")


class BackgroundDiscoveryTests(unittest.TestCase):
    def test_finds_hotwords_subdirectory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "hotwords").mkdir()
            target = root / "hotwords" / qwen.BACKGROUND_FILE
            target.write_text("背景", encoding="utf-8")
            self.assertEqual(qwen.discover_background_file([root]), target)

    def test_falls_back_to_root_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / qwen.BACKGROUND_FILE
            target.write_text("背景", encoding="utf-8")
            self.assertEqual(qwen.discover_background_file([root]), target)

    def test_missing(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertIsNone(qwen.discover_background_file([Path(directory)]))

    def test_worker_auto_loads_the_shipped_background(self):
        connection = make_connection()
        # Judge only: the MT prompt must stay clean (see BackgroundIsolationTests).
        self.assertIn("梦限大", connection.decision_background)
        self.assertIn("梦限大", connection.synopsis)
        self.assertEqual(connection.background_context, "")

    def test_switch_disables_auto_background(self):
        connection = make_connection(["--no-core-background-auto"])
        self.assertEqual(connection.background_context, "")


class RollingSummaryWiringTests(unittest.TestCase):
    def test_digest_reaches_the_judge(self):
        connection = make_connection()
        now = time.monotonic()
        connection.rolling_summary = [(now - 30, "ゆのが来た"), (now - 10, "あられだよ")]
        connection._apply_core_decision("ののかが来た", "s1")
        synopsis = connection.core_decider.synopsis
        self.assertIn("【最近话题】", synopsis)
        self.assertIn("ゆのが来た", synopsis)
        self.assertLessEqual(len(synopsis), 300)

    def test_switch_off_keeps_the_static_synopsis(self):
        connection = make_connection(["--no-core-rolling-summary"])
        now = time.monotonic()
        connection.rolling_summary = [(now - 30, "ゆのが来た")]
        connection._apply_core_decision("ののかが来た", "s2")
        synopsis = connection.core_decider.synopsis
        self.assertNotIn("【最近话题】", synopsis)
        self.assertEqual(synopsis, connection.decision_synopsis_base)

    def test_entries_outside_the_window_are_ignored(self):
        connection = make_connection(["--rolling-summary-minutes", "1"])
        now = time.monotonic()
        connection.rolling_summary = [(now - 300, "ゆのが来た")]
        connection._apply_core_decision("ののかが来た", "s3")
        self.assertNotIn("【最近话题】", connection.core_decider.synopsis)


if __name__ == "__main__":
    unittest.main()
