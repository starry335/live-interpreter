import io
import json
import re
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import hotwords


SAMPLE = """
# leading comment
[hotwords]
あられ => 阿拉蕾
ユノ
~戦国ユーノ => 由乃
!战国由乃 => 由乃

[forbidden]
拉卡马奇奥尔雷 => 阿拉蕾
"""


class HotwordFileTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)

    def write(self, name, text):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_text_format_routes_terms_to_the_right_stage(self):
        config = hotwords.load(self.write("terms.txt", SAMPLE))
        self.assertEqual([(t.source, t.target) for t in config.pairs], [("あられ", "阿拉蕾")])
        self.assertEqual(config.asr_only, ["ユノ"])
        self.assertEqual([(t.source, t.target) for t in config.aliases], [("戦国ユーノ", "由乃")])
        self.assertEqual(
            [(t.source, t.target) for t in config.forbidden],
            [("战国由乃", "由乃"), ("拉卡马奇奥尔雷", "阿拉蕾")],
        )
        self.assertEqual(config.asr_terms(), ["あられ", "ユノ", "戦国ユーノ"])
        self.assertIn("戦国ユーノ", [term.source for term in config.mt_terms()])
        self.assertIn("戦国ユーノ", config.asr_terms())
        self.assertEqual(config.postprocess("战国由乃和拉卡马奇奥尔雷"), "由乃和阿拉蕾")
        self.assertEqual(config.postprocess("正常文本"), "正常文本")
        self.assertEqual(config.postprocess("都酱来了"), "都子酱来了")
        self.assertEqual(config.postprocess("みやこ酱来了"), "都子酱来了")

    def test_sections_and_derived_forbidden_target(self):
        path = self.write(
            "sections.txt",
            "[hotwords]\n千石ユノ => 由乃\n[asr]\nユノ\n"
            "[aliases]\n戦国ユーノ => 由乃\n[forbidden]\n战国由乃\n",
        )
        config = hotwords.load(path)
        self.assertEqual(config.asr_terms(), ["千石ユノ", "ユノ", "戦国ユーノ"])
        self.assertEqual([(t.source, t.target) for t in config.forbidden], [("战国由乃", "由乃")])

    def test_asr_replace_uses_only_listed_surfaces(self):
        path = self.write(
            "asr_replace.txt",
            "[hotwords]\nあられ => 阿拉蕾\n峰月律 => 律\n[asr-replace]\nアラレ\n峰月律\n",
        )
        config = hotwords.load(path)
        self.assertTrue(config.asr_replace)
        self.assertEqual(config.asr_terms(), ["アラレ", "峰月律"])
        self.assertEqual([t.source for t in config.mt_terms()], ["あられ", "峰月律"])

    def test_context_section_is_kept_for_asr(self):
        path = self.write(
            "context.txt",
            "[hotwords]\nヒロ => 希罗\n[context]\n作品『X』の登場人物: ヒロ(ヒロちゃん)。\n",
        )
        config = hotwords.load(path)
        self.assertIn("ヒロ(ヒロちゃん)", config.context)
        self.assertEqual(config.summary()["context_chars"], len(config.context))

    def test_asr_warm_terms_get_weight_one(self):
        path = self.write(
            "warm.txt",
            "[hotwords]\nあられ => 阿拉蕾\n[asr-warm]\nひろ\n",
        )
        config = hotwords.load(path)
        weights = config.asr_weights(5)
        self.assertEqual(weights["あられ"], 5)
        self.assertEqual(weights["ひろ"], 1)

    def test_duplicate_source_keeps_first_and_warns(self):
        path = self.write("dup.txt", "あられ => 阿拉蕾\nあられ => 亚蕾\n")
        config = hotwords.load(path)
        self.assertEqual([(t.source, t.target) for t in config.pairs], [("あられ", "阿拉蕾")])
        self.assertTrue(any("duplicate" in warning for warning in config.warnings))

    def test_asr_length_and_hash_filter(self):
        long_term = "あ" * 16
        path = self.write("limits.txt", f"あられ => 阿拉蕾\n{long_term} => 长词\nタグ# => 标签\n")
        config = hotwords.load(path)
        self.assertEqual(config.asr_terms(), ["あられ"])
        self.assertNotIn("タグ#", config.asr_terms())
        self.assertIn(long_term, [term.source for term in config.mt_terms()])

    def test_kb_terms_json_is_accepted(self):
        path = self.root / "kb_terms.json"
        path.write_text(json.dumps({
            "schema": "kb-terms/v1",
            "person": {"あられ": "阿拉蕾", "戦国ユーノ": "由乃"},
            "honorific": {"ゆのち": "由乃亲"},
            "forbidden": ["战国由乃", "拉卡马奇奥尔雷"],
        }, ensure_ascii=False), encoding="utf-8")
        config = hotwords.load(path)
        self.assertEqual(
            [(t.source, t.target) for t in config.pairs],
            [("あられ", "阿拉蕾"), ("戦国ユーノ", "由乃"), ("ゆのち", "由乃亲")],
        )
        self.assertEqual([(t.source, t.target) for t in config.forbidden], [("战国由乃", "由乃")])
        self.assertTrue(any("拉卡马奇奥尔雷" in warning for warning in config.warnings))

    def test_select_mt_terms_uses_only_sentence_terms_longest_first(self):
        path = self.write(
            "select.txt",
            "ゆの => 由乃\nゆのち => 由乃亲\nあられ => 阿拉蕾\n戦国ユーノ => 由乃\n",
        )
        config = hotwords.load(path)
        self.assertEqual(
            [(t.source, t.target) for t in config.select_mt_terms("ゆのちと一緒に")],
            [("ゆのち", "由乃亲")],
        )
        self.assertEqual(
            [t.source for t in config.select_mt_terms("はい戦国ユーノです")],
            ["戦国ユーノ"],
        )
        self.assertEqual(config.select_mt_terms("今日は晴れ"), [])

    def test_single_character_surface_is_not_applied(self):
        config = hotwords.load(self.write("single.txt", "律 => 律\nりつ => 律\n"))
        self.assertEqual(config.select_mt_terms("旋律が好き"), [])
        # Core cast bare names stay eligible (product headline hotwords); the
        # context-only gate cost 16pt recall for <1pt charF1 in the A/B.
        self.assertEqual([t.source for t in config.select_mt_terms("りつが好き")], ["りつ"])

    def test_normalize_workspace_id_accepts_url_or_bare(self):
        url = "https://ws-5iw1srfwubsjj8t9.cn-beijing.maas.aliyuncs.com/api/v1"
        self.assertEqual(hotwords.normalize_workspace_id(url), "ws-5iw1srfwubsjj8t9")
        self.assertEqual(
            hotwords.normalize_workspace_id("ws-abc.cn-beijing.maas.aliyuncs.com/api/v1"),
            "ws-abc",
        )
        self.assertEqual(hotwords.normalize_workspace_id("ws-abc"), "ws-abc")
        self.assertEqual(hotwords.normalize_workspace_id(""), "")
        self.assertEqual(hotwords.normalize_workspace_id("https://example.com/api"), "")

    def test_bare_core_name_must_be_a_standalone_word(self):
        config = hotwords.load(self.write(
            "names.txt", "ゆの => 由乃\nりつ => 律\nののか => 野乃花\n"))
        # Particles/honorifics/end/punctuation after the name are fine.
        self.assertEqual([t.source for t in config.select_mt_terms("ゆのから行きます")], ["ゆの"])
        self.assertEqual([t.source for t in config.select_mt_terms("ゆの。")], ["ゆの"])
        self.assertEqual([t.source for t in config.select_mt_terms("ののか")], ["ののか"])
        # ASR has no spaces: a name often follows a particle.  Do not reject
        # でもりつも / ちょっとりつは just because the previous char is kana.
        self.assertEqual([t.source for t in config.select_mt_terms("でもりつも言ってないよ")], ["りつ"])
        self.assertEqual([t.source for t in config.select_mt_terms("ちょっとりつは")], ["りつ"])
        self.assertEqual([t.source for t in config.select_mt_terms("りつって笑う")], ["りつ"])
        self.assertEqual([t.source for t in config.select_mt_terms("りつばっかり")], ["りつ"])
        self.assertEqual(config.select_mt_terms("きりつ"), [])
        self.assertEqual(config.select_mt_terms("こりつ"), [])
        # Substrings of ordinary verbs are not names: 振りつけ, ありつ,
        # ふりつけ, みやこののか.
        self.assertEqual(config.select_mt_terms("振りつけ？"), [])
        self.assertEqual(config.select_mt_terms("ふりつけ"), [])
        self.assertEqual(config.select_mt_terms("ありつ"), [])
        self.assertEqual(config.select_mt_terms("みやこののか"), [])

    def test_prompt_block_is_bounded(self):
        lines = "\n".join(f"語{i} => 词{i}" for i in range(300))
        config = hotwords.load(self.write("many.txt", lines))
        block = config.prompt_block(max_chars=400)
        self.assertLessEqual(len(block), 420)
        self.assertTrue(block.startswith("Terminology"))

    def test_repository_example_keeps_short_names_and_skips_asr_miswrites(self):
        path = hotwords.builtin_path()
        config = hotwords.load(path)
        self.assertEqual(config.warnings, [])
        self.assertIn("あられ", config.asr_terms())
        self.assertIn("ゆのち", config.asr_terms())
        self.assertTrue(config.aliases)
        self.assertTrue(config.forbidden)
        self.assertLessEqual(len(config.mt_terms()), 200)
        self.assertLessEqual(len(config.asr_terms()), 500)
        self.assertIn("野乃酱", config.translation_phrases().values())
        # Precision-first default: no bare そよ/たき/ともり injection.
        self.assertNotIn("そよ", [term.source for term in config.mt_terms()])
        self.assertNotIn("たき", [term.source for term in config.mt_terms()])
        # A Chinese target must not leave Japanese kana in the subtitle. This
        # caught the offline kb_terms typo "のの酱".
        kana = re.compile(r"[ぁ-ゖァ-ヺ]")
        for term in config.mt_terms():
            self.assertFalse(kana.search(term.target), term)

    def test_default_list_includes_requested_band_terms(self):
        config = hotwords.load(hotwords.builtin_path())
        asr = config.asr_terms()
        for term in ("MyGO", "Mujica", "Ave Mujica", "AveMujica", "MewType",
                     "ミュータイプ", "みゅーたいぷ", "夢限大", "夢限大みゅーたいぷ",
                     "むげんだいみゅーたいぷ", "ヴィオラ", "ビオラ", "Viola"):
            self.assertIn(term, asr, term)
        # The bare common word 無限大 must not be forced to the band name.
        self.assertIn("無限大", asr)
        self.assertEqual(config.translation_phrases()["MyGO"], "MyGO")
        self.assertEqual(config.translation_phrases()["Mujica"], "Mujica")
        self.assertEqual(config.translation_phrases()["MewType"], "MewType")
        self.assertEqual(config.translation_phrases()["ヴィオラ"], "薇欧拉")
        # Decorative official spellings never reach the subtitle.
        self.assertNotIn("MyGO!!!!!", asr)
        self.assertFalse(any("∞" in term.target for term in config.mt_terms()))
        self.assertEqual(config.postprocess("MyGO!!!!! 和 梦限大∞"), "MyGO 和 梦限大")
        self.assertLessEqual(len(config.mt_terms()), 200)

    def test_invalid_files_fail_fast(self):
        with self.assertRaises(hotwords.HotwordError):
            hotwords.load(self.root / "missing.txt")
        with self.assertRaises(hotwords.HotwordError):
            hotwords.load(self.root)
        bad = self.root / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        with self.assertRaises(hotwords.HotwordError):
            hotwords.load(bad)

    def test_saved_memory_and_equals_text_are_compatible(self):
        path = self.write("memory.json", json.dumps({"enabled": True, "terms": {"山田リョウ": "山田凉"}}))
        self.assertEqual(hotwords.load(path).translation_phrases()["山田リョウ"], "山田凉")
        self.assertEqual(hotwords.load(path).translation_phrases()["あられ"], "阿拉蕾")
        path.write_text(json.dumps({"enabled": False, "terms": {"山田リョウ": "山田凉"}}), encoding="utf-8")
        self.assertEqual(hotwords.load(path).asr_terms(), [])
        self.assertEqual(hotwords.load(path).translation_phrases(), {})
        config = hotwords.load(self.write("equals.txt", "山田リョウ = 山田凉\n"))
        self.assertEqual(config.translation_phrases(), {"山田リョウ": "山田凉"})

    def test_builtin_terms_merge_with_custom_overrides_without_losing_aliases(self):
        path = self.write("memory.json", json.dumps({
            "enabled": True, "terms": {"あられ": "自定义阿拉蕾", "山田リョウ": "山田凉"},
        }))
        config = hotwords.load(path)
        self.assertEqual(config.translation_phrases()["あられ"], "自定义阿拉蕾")
        self.assertEqual(config.translation_phrases()["山田リョウ"], "山田凉")
        self.assertIn("ゆのち", config.translation_phrases())
        self.assertNotIn("戦国ユーノ", config.asr_terms())

    def test_builtin_can_be_disabled_without_losing_custom_terms(self):
        path = self.write("memory.json", json.dumps({
            "enabled": True, "use_builtin": False, "terms": {"山田リョウ": "山田凉"},
        }))
        self.assertEqual(hotwords.load(path).translation_phrases(), {"山田リョウ": "山田凉"})

    def test_ascii_asr_limit_is_word_count_not_character_count(self):
        config = hotwords.load(self.write("ascii.txt", "Live Interpreter Translation Project\none two three four five six seven eight\n"))
        self.assertEqual(config.asr_terms(), ["Live Interpreter Translation Project"])


class VocabularyTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.cache = Path(self.directory.name) / "cache.json"

    def test_creates_then_reuses_cache(self):
        calls = []

        def post(url, api_key, payload, timeout, ssl_context=None):
            calls.append(payload["input"]["action"])
            if payload["input"]["action"] == "list_vocabulary":
                return {"output": {"vocabulary_list": []}}
            return {"output": {"vocabulary_id": "vocab-test-1"}, "usage": {"count": 1}}

        with mock.patch.object(hotwords, "_post_json", side_effect=post):
            first = hotwords.ensure_vocabulary("key", "ws", ["あられ", "ゆのち"], cache_path=self.cache)
            second = hotwords.ensure_vocabulary("key", "ws", ["あられ", "ゆのち"], cache_path=self.cache)
        self.assertEqual(first, "vocab-test-1")
        self.assertEqual(second, "vocab-test-1")
        self.assertEqual(calls, ["list_vocabulary", "create_vocabulary"])

    def test_lost_cache_reuses_existing_list(self):
        calls = []

        def post(url, api_key, payload, timeout, ssl_context=None):
            calls.append(payload["input"]["action"])
            return {"output": {"vocabulary_list": [
                {"vocabulary_id": "vocab-existing", "status": "OK"},
            ]}}

        with mock.patch.object(hotwords, "_post_json", side_effect=post):
            vocabulary_id = hotwords.ensure_vocabulary("key", "ws", ["あられ"], cache_path=self.cache)
        self.assertEqual(vocabulary_id, "vocab-existing")
        self.assertEqual(calls, ["list_vocabulary"])
        entries = json.loads(self.cache.read_text())["entries"]
        self.assertEqual(len(entries), 1)
        self.assertEqual(next(iter(entries.values()))["vocabulary_id"], "vocab-existing")

    def test_creation_error_is_a_hotword_error(self):
        error = urllib.error.HTTPError(
            "https://example.invalid", 400, "Bad Request", {}, io.BytesIO(b"bad vocabulary")
        )

        def post(url, api_key, payload, timeout, ssl_context=None):
            if payload["input"]["action"] == "list_vocabulary":
                return {"output": {}}
            raise error

        with mock.patch.object(hotwords, "_post_json", side_effect=post):
            with self.assertRaisesRegex(hotwords.HotwordError, "create_vocabulary failed"):
                hotwords.ensure_vocabulary("key", "ws", ["あられ"], cache_path=self.cache)

    def test_empty_terms_fail_before_network(self):
        with self.assertRaises(hotwords.HotwordError):
            hotwords.ensure_vocabulary("key", "ws", [], cache_path=self.cache)

    def test_cache_is_order_independent_but_separated_by_key(self):
        with mock.patch.object(hotwords, "_post_json", return_value={"output": {"vocabulary_id": "vocab-A"}}) as post:
            hotwords.ensure_vocabulary("account-A", "ws", ["ゆのち", "あられ", "あられ"], cache_path=self.cache)
            calls = post.call_count
            hotwords.ensure_vocabulary("account-A", "ws", ["あられ", "ゆのち"], cache_path=self.cache)
            self.assertEqual(post.call_count, calls)
        with mock.patch.object(hotwords, "_post_json", return_value={"output": {"vocabulary_id": "vocab-B"}}) as post:
            result = hotwords.ensure_vocabulary("account-B", "ws", ["あられ", "ゆのち"], cache_path=self.cache)
            self.assertTrue(post.called)
            self.assertEqual(result, "vocab-B")
        content = self.cache.read_text(encoding="utf-8")
        self.assertNotIn("account-A", content)
        self.assertNotIn("account-B", content)

    def test_corrupt_cache_does_not_disable_hotwords(self):
        self.cache.write_bytes(b"\xff\xfeinvalid-utf8")
        with mock.patch.object(hotwords, "_post_json", return_value={"output": {"vocabulary_id": "vocab-recovered"}}):
            self.assertEqual(hotwords.ensure_vocabulary("key", "ws", ["あられ"], cache_path=self.cache), "vocab-recovered")


class HomophoneNameGateTests(unittest.TestCase):
    """の→由乃 fix: bare kana names need a name-like context or history."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        path = Path(self.directory.name) / "strict.txt"
        path.write_text(
            "ゆの => 由乃\nゆのちゃん => 由乃酱\nユノ => 由乃\n千石ユノ => 千石由乃\n",
            encoding="utf-8",
        )
        self.config = hotwords.load(path)

    def sources(self, text, **kwargs):
        return [term.source for term in self.config.select_mt_terms(text, **kwargs)]

    def test_bare_name_before_kanji_or_verb_is_not_injected(self):
        # ASR homophones: ゆの+隙間, ゆの+りしろ, 殿様 (との→ゆの), のりしろ.
        self.assertEqual(self.sources("ゆの隙間が空いてる"), [])
        self.assertEqual(self.sources("ゆのりしろに使いやすかったのに。"), [])
        self.assertEqual(self.sources("殿様の事件で"), [])
        self.assertEqual(self.sources("のりしろに使いやすかった"), [])

    def test_name_like_contexts_are_injected(self):
        self.assertEqual(self.sources("ゆの。"), ["ゆの"])
        self.assertEqual(self.sources("あのゆの"), ["ゆの"])
        self.assertEqual(self.sources("ゆのちゃん"), ["ゆのちゃん"])
        self.assertEqual(self.sources("ゆのから行きます"), ["ゆの"])
        self.assertEqual(self.sources("ゆのが来た"), ["ゆの"])

    def test_history_strong_evidence_re_admits_bare_name(self):
        history = ["千石ユノが来た", "ゆのちゃん、おはよう"]
        self.assertEqual(self.sources("ゆの隙間が空いてる", history=history), ["ゆの"])
        # Only the last four lines count.
        old = ["千石ユノが来た", "a", "b", "c", "d"]
        self.assertEqual(self.sources("ゆの隙間が空いてる", history=old), [])

    def test_honorific_switch_restores_legacy_behaviour(self):
        self.assertEqual(
            self.sources("ゆの隙間が空いてる", honorific=False), ["ゆの"])

    def test_bare_surface_helpers(self):
        self.assertTrue(self.config.is_bare_kana_surface("ゆの"))
        self.assertTrue(self.config.is_bare_kana_surface("ユノ"))
        self.assertFalse(self.config.is_bare_kana_surface("ののか"))
        self.assertFalse(self.config.is_bare_kana_surface("千石ユノ"))
        term = next(t for t in self.config.mt_terms() if t.source == "ゆの")
        self.assertTrue(self.config.is_bare_kana_name_term(term))
        honorific_term = next(t for t in self.config.mt_terms() if t.source == "ゆのちゃん")
        self.assertFalse(self.config.is_bare_kana_name_term(honorific_term))


if __name__ == "__main__":
    unittest.main()
