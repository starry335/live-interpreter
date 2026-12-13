"""Worker-level tests for the reading-evidence gate and its shortcut.

The shortcut is deliberately conservative: it only skips the Decision call when
every candidate is an exact, long, phonetically unambiguous glossary surface.
Bare short kana names (ゆの, あられ, みやこ) always go to the judge, because they
are exactly the homophone cases the judge exists for.
"""
import unittest

import core_name_decision as core
import hotword_candidates
import hotwords
import pronunciation_evidence
import qwen_asr_stream_worker as qwen


class FakeDecider:
    def __init__(self):
        self.calls = []

    def decide(self, source, context, spans, **kwargs):
        self.calls.append({"source": source, "spans": list(spans), **kwargs})
        return core.CoreDecision(actions=[
            {"surface": span.surface, "canonical": span.canonical,
             "action": "keep", "reason": "fake"} for span in spans])


def make_connection(argv=()):
    args = qwen.parse_args(["--no-asr-backup", *argv])
    connection = qwen.QwenASRStreamConnection(args, "test-key")
    config = hotwords.load(hotwords.builtin_path())
    connection.hotword_config = config
    connection.core_candidate_index = hotword_candidates.build_index(config)
    connection.core_reading_table = pronunciation_evidence.build_reading_table(
        hotword_candidates.entries_from_hotword_config(config),
        entities=core.CORE_ENTITIES)
    connection.core_decider = FakeDecider()
    connection.source_history = []
    connection.core_decision_cache = {}
    return connection


class ReadingShortcutTests(unittest.TestCase):
    def test_long_exact_group_name_skips_the_judge(self):
        connection = make_connection()
        text, info = connection._apply_core_decision("ムゲンダイミュータイプでーす", "s1")
        self.assertEqual(text, "ムゲンダイミュータイプでーす")
        self.assertTrue(info.get("shortcut"))
        self.assertEqual(connection.core_decider.calls, [])
        self.assertEqual(connection.core_decision_shortcuts, 1)
        self.assertEqual(connection.core_decision_calls, 0)

    def test_bare_short_name_still_asks_the_judge(self):
        connection = make_connection()
        text, info = connection._apply_core_decision("ゆのが来た", "s2")
        self.assertEqual(len(connection.core_decider.calls), 1)
        self.assertFalse(info.get("shortcut"))
        call = connection.core_decider.calls[0]
        self.assertEqual(len(call["reading_evidence"]), 1)
        self.assertTrue(call["reading_evidence"][0].in_own_readings)
        self.assertEqual(connection.core_decision_shortcuts, 0)

    def test_switch_disables_the_shortcut(self):
        connection = make_connection(["--no-core-reading-shortcut"])
        connection._apply_core_decision("ムゲンダイミュータイプでーす", "s3")
        self.assertEqual(len(connection.core_decider.calls), 1)
        self.assertEqual(connection.core_decision_shortcuts, 0)

    def test_intra_utterance_cues_reach_the_judge(self):
        connection = make_connection()
        connection._apply_core_decision("ゆのが来た", "s5")
        self.assertTrue(connection.core_decider.calls[0]["intra_cues"])
        connection = make_connection(["--no-core-intra-utterance-cues"])
        connection._apply_core_decision("ゆのが来た", "s6")
        self.assertFalse(connection.core_decider.calls[0]["intra_cues"])

    def test_switch_disables_the_evidence(self):
        connection = make_connection(["--no-core-reading-evidence"])
        connection._apply_core_decision("ゆのが来た", "s4")
        call = connection.core_decider.calls[0]
        self.assertIsNone(call["reading_evidence"])
        self.assertEqual(connection.core_reading_evidence_hits, 0)


if __name__ == "__main__":
    unittest.main()
