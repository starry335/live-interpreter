import json
import queue
import re
import tempfile
import threading
import unittest
from argparse import Namespace
from pathlib import Path
from unittest import mock

import hotwords
import qwen_asr_stream_worker as qwen
import subtitle_units


def _write(directory, name, text):
    path = Path(directory.name) / name
    path.write_text(text, encoding="utf-8")
    return path


def _connection(translations=None, joint_result="pair"):
    """Bare worker object with just the attributes the pure helpers touch."""
    conn = object.__new__(qwen.QwenASRStreamConnection)
    conn.args = Namespace(
        mt_style="natural", mt_mode="reference", joint_refine=True,
        joint_max_gap_ms=1200, joint_max_chars=80, mt_honorific=True,
        mt_kana_min=4, source_language="ja", target_language="Chinese",
        mt_model="qwen3.8-max", draft_strict_names=True,
    )
    conn.api_key = "test-key"
    conn.hotword_config = None
    conn.final_lock = threading.Lock()
    conn.finalized = set()
    conn.last_finalized = None
    conn.joint_requests = 0
    conn.joint_ok = 0
    conn.joint_fallback = 0
    conn.kana_retries = 0
    conn.kana_leaks = 0
    conn.draft_cache = {}
    conn.translation_context = []
    conn.mt_requests = 0
    conn.input_tokens = 0
    conn.output_tokens = 0
    conn.mt_failures = 0
    conn.translation_fallbacks = 0
    if translations is not None:
        conn.translate = translations
    if joint_result is not None:
        conn.translate_joint = joint_result
    return conn


class CandidateTests(unittest.TestCase):
    def test_pause_split_continuation_is_a_candidate(self):
        conn = _connection(joint_result=lambda *a, **k: ("我……", "本来没打算这样的。"))
        conn.last_finalized = {"sentence_id": "a", "source": "私は",
                               "translation": "我……", "end_time": 1000}
        conn.finalized.add("a")
        result = {"sentence_id": "b", "source": "つもりじゃ。",
                  "begin_time": 2000, "end_time": 2500}
        with mock.patch.object(qwen, "emit"):
            pair = conn._joint_pair(result, ["私は"])
        self.assertIsNotNone(pair)
        previous, left, right = pair
        self.assertEqual(previous["sentence_id"], "a")
        self.assertEqual((left, right), ("我……", "本来没打算这样的。"))
        self.assertEqual(conn.joint_requests, 1)
        self.assertEqual(conn.joint_ok, 1)
        self.assertEqual(conn.joint_fallback, 0)

    def test_full_sentence_or_long_gap_is_not_a_candidate(self):
        conn = _connection(joint_result=lambda *a, **k: ("x", "y"))
        conn.last_finalized = {"sentence_id": "a", "source": "明日は晴れ。",
                               "translation": "明天是晴天。", "end_time": 1000}
        conn.finalized.add("a")
        self.assertIsNone(conn._joint_pair(
            {"sentence_id": "b", "source": "行こう。", "begin_time": 1200}, []))
        conn.last_finalized = {"sentence_id": "a", "source": "私は",
                               "translation": "我……", "end_time": 1000}
        self.assertIsNone(conn._joint_pair(
            {"sentence_id": "b", "source": "つもりじゃ。", "begin_time": 9000}, []))
        self.assertEqual(conn.joint_requests, 0)

    def test_joint_failure_falls_back_without_revision(self):
        conn = _connection(joint_result=lambda *a, **k: None)
        conn.last_finalized = {"sentence_id": "a", "source": "私は",
                               "translation": "我……", "end_time": 1000}
        conn.finalized.add("a")
        with mock.patch.object(qwen, "emit"):
            self.assertIsNone(conn._joint_pair(
                {"sentence_id": "b", "source": "つもりじゃ。", "begin_time": 1500}, []))
        self.assertEqual(conn.joint_requests, 1)
        self.assertEqual(conn.joint_fallback, 1)

    def test_kana_in_joint_output_is_rejected(self):
        conn = _connection(joint_result=lambda *a, **k: ("我……", "つもりじゃ。"))
        conn.last_finalized = {"sentence_id": "a", "source": "私は",
                               "translation": "我……", "end_time": 1000}
        conn.finalized.add("a")
        with mock.patch.object(qwen, "emit"):
            self.assertIsNone(conn._joint_pair(
                {"sentence_id": "b", "source": "つもりじゃ。", "begin_time": 1500}, []))
        self.assertEqual(conn.joint_fallback, 1)


class RevisionOrderTests(unittest.TestCase):
    def test_previous_revision_reuses_id_and_is_final(self):
        conn = _connection()
        previous = {"sentence_id": "a", "source": "私は", "translation": "我……"}
        events = []
        with mock.patch.object(qwen, "emit", side_effect=events.append):
            conn._emit_previous_revision(previous, "我……本来没打算这样的。")
        self.assertEqual(events[0]["event"], "result")
        self.assertEqual(events[0]["sentence_id"], "a")
        self.assertTrue(events[0]["translation_final"])
        self.assertTrue(events[0]["revision"])
        self.assertEqual(previous["translation"], "我……本来没打算这样的。")

    def test_translate_loop_emits_revision_after_original_final(self):
        conn = _connection(joint_result=lambda *a, **k: ("我……", "本来没打算这样的。"))
        conn.pending = queue.Queue()
        conn.mt_stop = threading.Event()
        conn.mt_stop.set()
        conn.finalizing = set()
        conn.last_finalized = {"sentence_id": "a", "source": "私は",
                               "translation": "我……", "end_time": 1000}
        conn.finalized.add("a")
        conn.pending.put({"sentence_id": "b", "source": "つもりじゃ。",
                          "begin_time": 2000, "end_time": 2500, "_history": ["私は"]})
        events = []
        with mock.patch.object(qwen, "emit", side_effect=events.append):
            conn._translate_loop()
        result_ids = [e.get("sentence_id") for e in events
                      if e.get("event") == "result" and e.get("translation_final")]
        self.assertEqual(result_ids, ["a", "b"])
        self.assertTrue(events[-1]["translation_final"])
        self.assertEqual(events[-1]["translation"], "本来没打算这样的。")
        self.assertEqual(conn.joint_ok, 1)
        self.assertEqual(conn.last_finalized["sentence_id"], "b")


class KanaGuardTests(unittest.TestCase):
    def test_retry_success_is_used(self):
        conn = _connection(translations=lambda *a, **k: "我明白了。")
        text = conn._apply_kana_guard("ゆのの話", "sid", "ゆの的话")
        self.assertEqual(text, "我明白了。")
        self.assertEqual(conn.kana_retries, 1)
        self.assertEqual(conn.kana_leaks, 0)

    def test_draft_then_placeholder(self):
        conn = _connection(translations=lambda *a, **k: "まだゆのです")
        conn.draft_cache["sid"] = "我在说由乃的事。"
        self.assertEqual(conn._apply_kana_guard("ゆの", "sid", "ゆのの話"), "我在说由乃的事。")
        self.assertEqual(conn.kana_leaks, 1)
        conn2 = _connection(translations=lambda *a, **k: "まだゆのです")
        conn2.draft_cache["sid"] = "ゆの"
        self.assertEqual(conn2._apply_kana_guard("ゆの", "sid", "ゆのの話"),
                         qwen.TRANSLATION_PLACEHOLDER)


class FailureFallbackTests(unittest.TestCase):
    def test_mt_failure_never_echoes_japanese(self):
        conn = _connection()
        events = []
        with mock.patch.object(qwen, "emit", side_effect=events.append), \
                mock.patch.object(qwen.runtime_safety, "log_mt_timeout", lambda payload: None):
            conn._translation_failed(
                {"sentence_id": "x", "source": "そこ見にくいですわね。",
                 "begin_time": 1, "end_time": 2}, "timeout")
        final = [e for e in events if e.get("event") == "result"][-1]
        self.assertEqual(final["translation"], qwen.TRANSLATION_PLACEHOLDER)
        self.assertFalse(bool(re.search(r"[\u3040-\u30ff]", final["translation"])))
        self.assertTrue(final["fallback"])
        self.assertEqual(conn.translation_fallbacks, 1)

    def test_mt_failure_prefers_draft_over_placeholder(self):
        conn = _connection()
        conn.draft_cache["x"] = "那里不太好读呢。"
        events = []
        with mock.patch.object(qwen, "emit", side_effect=events.append), \
                mock.patch.object(qwen.runtime_safety, "log_mt_timeout", lambda payload: None):
            conn._translation_failed(
                {"sentence_id": "x", "source": "そこ見にくいですわね。",
                 "begin_time": 1, "end_time": 2}, "timeout")
        final = [e for e in events if e.get("event") == "result"][-1]
        self.assertEqual(final["translation"], "那里不太好读呢。")
        self.assertFalse(final["fallback"])


class StylePromptTests(unittest.TestCase):
    def test_style_blocks(self):
        plain = hotwords.build_system_prompt("reference", [], style="plain")
        natural = hotwords.build_system_prompt("reference", [], style="natural")
        tonggan = hotwords.build_system_prompt("reference", [], style="tonggan")
        self.assertNotIn("Style:", plain)
        self.assertIn("reorder it the way a native Chinese speaker", natural)
        self.assertNotIn("通感", natural)
        self.assertIn("通感", tonggan)
        # Exactly three compact examples.
        self.assertEqual(tonggan.count("JP:"), 3)
        # Legacy call sites without style still get the new default.
        self.assertIn("reorder", hotwords.build_system_prompt("reference", []))

    def test_term_block_is_unchanged_by_style(self):
        term = hotwords.Term("ゆの", "由乃")
        plain = hotwords.build_system_prompt("reference", [term], style="plain")
        natural = hotwords.build_system_prompt("reference", [term], style="natural")
        self.assertIn("ゆの=>由乃", plain)
        self.assertIn("ゆの=>由乃", natural)
        self.assertTrue(plain.startswith("Translate live subtitles"))


class SubtitleUnitTests(unittest.TestCase):
    def test_continuation_endings(self):
        self.assertTrue(subtitle_units.is_continuation_source("確かに犯人は。"))
        self.assertTrue(subtitle_units.is_continuation_source("私は"))
        self.assertTrue(subtitle_units.is_continuation_source("エマを浮かせるためにドレスを。"))
        self.assertFalse(subtitle_units.is_continuation_source("行くよ。"))
        self.assertFalse(subtitle_units.is_continuation_source("明日は晴れ。"))

    def test_should_joint_refine_gates(self):
        self.assertTrue(subtitle_units.should_joint_refine("私は", 1000, 2000, "つもりじゃ。"))
        self.assertFalse(subtitle_units.should_joint_refine("私は", 1000, 3000, "つもりじゃ。"))
        self.assertFalse(subtitle_units.should_joint_refine("明日は晴れ。", 1000, 1200, "行こう。"))
        long_prev = "あ" * 78
        self.assertFalse(subtitle_units.should_joint_refine(long_prev + "を", 1000, 1100, "行く。"))

    def test_parse_joint_output(self):
        self.assertEqual(subtitle_units.parse_joint_output("我……||本来没打算这样的。"),
                         ("我……", "本来没打算这样的。"))
        self.assertEqual(subtitle_units.parse_joint_output("甲|乙"), ("甲", "乙"))
        self.assertIsNone(subtitle_units.parse_joint_output("没有分隔"))
        self.assertIsNone(subtitle_units.parse_joint_output("||只有右边"))
        self.assertIsNone(subtitle_units.parse_joint_output("甲||乙||丙"))
        self.assertIsNone(subtitle_units.parse_joint_output(""))

    def test_contains_kana(self):
        self.assertFalse(subtitle_units.contains_kana("由乃明白了。"))
        self.assertTrue(subtitle_units.contains_kana("ゆの明白了"))
        self.assertTrue(subtitle_units.contains_kana("这是レイヤー"))


class ContextIsolationTests(unittest.TestCase):
    def test_tagged_user_content_isolates_current(self):
        context = [{"source": "前の文。", "translation": "前一句。"},
                   {"source": "もう一つ。", "translation": "再一句。"}]
        text = subtitle_units.build_tagged_user_content(context, "今の文。")
        self.assertIn("<context>", text)
        self.assertIn("</context>", text)
        self.assertIn("<current>", text)
        self.assertIn("今の文。", text)
        self.assertIn("[2] 日文：もう一つ。", text)
        self.assertLess(text.index("</context>"), text.index("<current>"))
        self.assertIn("绝不能复述", subtitle_units.CONTEXT_TAG_INSTRUCTION)

    def test_longest_common_substring(self):
        self.assertEqual(subtitle_units.longest_common_substring("abcd", "xbcdy"), 3)
        self.assertEqual(subtitle_units.longest_common_substring("abc", "xyz"), 0)
        self.assertEqual(subtitle_units.longest_common_substring("", "abc"), 0)

    def test_context_bleed_reason_detects_copy_and_added_content(self):
        previous = ["上一句完整的中文译文内容。"]
        self.assertEqual(
            subtitle_units.context_bleed_reason("短い", "上一句完整的中文译文内容。还有当前句。", previous),
            "copied_context")
        self.assertIsNone(
            subtitle_units.context_bleed_reason("短い", "当前句的自然译文。", previous))
        long_output = "这" * 120
        self.assertEqual(
            subtitle_units.context_bleed_reason("短い", long_output, ["别的内容。"]),
            "added_content")

    def test_guard_retries_without_context(self):
        conn = _connection()
        conn.args.context_bleed_guard = True
        conn.context_bleed_retries = 0
        conn.context_bleed_fallbacks = 0
        calls = []

        def fake_translate(text, sentence_id="", history=None, **kwargs):
            calls.append(kwargs)
            return "当前句的正确译文。"

        conn.translate = fake_translate
        with mock.patch.object(qwen, "emit"):
            result = conn._guard_context_bleed(
                "今の文。", "上一句完整的中文译文内容。还有当前句。",
                [{"translation": "上一句完整的中文译文内容。"}], [], "s1")
        self.assertEqual(result, "当前句的正确译文。")
        self.assertEqual(calls, [{"no_context": True, "stream_override": False}])
        self.assertEqual(conn.context_bleed_retries, 1)
        self.assertEqual(conn.context_bleed_fallbacks, 0)

    def test_guard_keeps_clean_translation(self):
        conn = _connection()
        conn.args.context_bleed_guard = True
        conn.context_bleed_retries = 0
        conn.context_bleed_fallbacks = 0
        conn.translate = mock.Mock(side_effect=AssertionError("must not retry"))
        with mock.patch.object(qwen, "emit"):
            result = conn._guard_context_bleed(
                "今の文。", "当前句的正确译文。",
                [{"translation": "上一句完整的中文译文内容。"}], [], "s1")
        self.assertEqual(result, "当前句的正确译文。")
        self.assertEqual(conn.context_bleed_retries, 0)

    def test_worker_defaults_enable_tags_and_guard(self):
        args = qwen.parse_args([])
        self.assertEqual(args.context_format, "tags")
        self.assertTrue(args.context_bleed_guard)
        self.assertTrue(args.name_guard)
        self.assertTrue(args.name_precision_guard)
        self.assertEqual(args.context_units, 2)


class NameGuardTests(unittest.TestCase):
    def _conn(self):
        conn = _connection()
        conn.args.name_guard = True
        conn.name_guard_retries = 0
        conn.name_guard_fallbacks = 0
        return conn

    def test_missing_glossary_name_retries(self):
        conn = self._conn()
        term = hotwords.Term(source="あられ", target="阿拉蕾")
        calls = []

        def fake_translate(text, sentence_id="", history=None, **kwargs):
            calls.append(kwargs["extra_instruction"])
            return "之前画过阿拉蕾。"

        conn.translate = fake_translate
        with mock.patch.object(qwen, "emit"):
            result = conn._guard_name_consistency(
                "あられ書いた。", "之前画过阿霰。", [term], "s1", [])
        self.assertEqual(result, "之前画过阿拉蕾。")
        self.assertIn("あられ=>阿拉蕾", calls[0])
        self.assertEqual(conn.name_guard_retries, 1)
        self.assertEqual(conn.name_guard_fallbacks, 0)

    def test_present_name_does_not_retry(self):
        conn = self._conn()
        term = hotwords.Term(source="あられ", target="阿拉蕾")
        conn.translate = mock.Mock(side_effect=AssertionError("must not retry"))
        with mock.patch.object(qwen, "emit"):
            result = conn._guard_name_consistency(
                "あられ書いた。", "之前画过阿拉蕾。", [term], "s1", [])
        self.assertEqual(result, "之前画过阿拉蕾。")
        self.assertEqual(conn.name_guard_retries, 0)

    def test_retry_without_target_falls_back(self):
        conn = self._conn()
        term = hotwords.Term(source="あられ", target="阿拉蕾")
        conn.translate = lambda *a, **k: "还是没写对。"
        with mock.patch.object(qwen, "emit"):
            result = conn._guard_name_consistency(
                "あられ書いた。", "之前画过阿霰。", [term], "s1", [])
        self.assertEqual(result, "之前画过阿霰。")
        self.assertEqual(conn.name_guard_fallbacks, 1)


class NamePrecisionGuardTests(unittest.TestCase):
    def _conn(self):
        conn = _connection()
        conn.args.name_precision_guard = True
        conn.name_precision_retries = 0
        conn.name_precision_fallbacks = 0
        conn.hotword_config = mock.Mock(
            pairs=[hotwords.Term(source="あられ", target="阿拉蕾"),
                   hotwords.Term(source="ゆの", target="由乃"),
                   hotwords.Term(source="峰月律", target="律")],
            aliases=[],
        )
        return conn

    def test_context_induced_name_triggers_retry(self):
        conn = self._conn()
        calls = []

        def fake_translate(text, sentence_id="", history=None, **kwargs):
            calls.append(kwargs["extra_instruction"])
            return "今天天气不错。"

        conn.translate = fake_translate
        with mock.patch.object(qwen, "emit"):
            result = conn._guard_name_precision(
                "之前画过阿拉蕾。", "今日は晴れ。",
                [{"translation": "上一句提到了阿拉蕾。"}], "s1", [])
        self.assertEqual(result, "今天天气不错。")
        self.assertIn("阿拉蕾", calls[0])
        self.assertEqual(conn.name_precision_retries, 1)
        self.assertEqual(conn.name_precision_fallbacks, 0)

    def test_source_supported_name_does_not_retry(self):
        conn = self._conn()
        conn.translate = mock.Mock(side_effect=AssertionError("must not retry"))
        with mock.patch.object(qwen, "emit"):
            result = conn._guard_name_precision(
                "阿拉蕾来了。", "あられが来た。",
                [{"translation": "上一句提到了阿拉蕾。"}], "s1", [])
        self.assertEqual(result, "阿拉蕾来了。")
        self.assertEqual(conn.name_precision_retries, 0)

    def test_retry_still_has_name_falls_back(self):
        conn = self._conn()
        conn.translate = lambda *a, **k: "阿拉蕾还是来了。"
        with mock.patch.object(qwen, "emit"):
            result = conn._guard_name_precision(
                "之前画过阿拉蕾。", "今日は晴れ。",
                [{"translation": "上一句提到了阿拉蕾。"}], "s1", [])
        self.assertEqual(result, "之前画过阿拉蕾。")
        self.assertEqual(conn.name_precision_fallbacks, 1)

    def test_single_char_name_inside_common_word_is_ignored(self):
        conn = self._conn()
        conn.translate = mock.Mock(side_effect=AssertionError("must not retry"))
        with mock.patch.object(qwen, "emit"):
            result = conn._guard_name_precision(
                "这首旋律很好听，法律也很重要。", "今日は晴れ。", [], "s1", [])
        self.assertEqual(result, "这首旋律很好听，法律也很重要。")
        self.assertEqual(conn.name_precision_retries, 0)

    def test_standalone_single_char_name_triggers(self):
        conn = self._conn()
        conn.translate = lambda *a, **k: "今天天气不错。"
        with mock.patch.object(qwen, "emit"):
            result = conn._guard_name_precision(
                "刚才和律一起吃了饭。", "今日は晴れ。", [], "s1", [])
        self.assertEqual(result, "今天天气不错。")
        self.assertEqual(conn.name_precision_retries, 1)


if __name__ == "__main__":
    unittest.main()

