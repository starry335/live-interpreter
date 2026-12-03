import unittest

import hotword_candidates as hc


def index():
    return hc.HotwordCandidateIndex([
        hc.HotwordEntry("由乃", aliases=("ゆの", "ユノ", "千石ユノ"),
                        readings=("ゆの",), lang="ja"),
        hc.HotwordEntry("由乃酱", aliases=("ゆのちゃん",), readings=("ゆのちゃん",),
                        lang="ja"),
        hc.HotwordEntry("阿拉蕾", aliases=("あられ", "アラレ", "仲町あられ", "Arale"),
                        readings=("あられ",), lang="ja"),
        hc.HotwordEntry("梦限大", aliases=("MewType", "梦限大MewType"), lang="ja"),
    ])


class CandidateTests(unittest.TestCase):
    def test_reading_route_finds_short_kana(self):
        found = index().find("ゆのでもでも恥ずかしい。")
        self.assertTrue(found)
        self.assertEqual(found[0].canonical, "由乃")
        self.assertEqual((found[0].start, found[0].end), (0, 2))
        self.assertIn(found[0].route, {"exact", "reading"})

    def test_katakana_normalised_to_hiragana(self):
        found = index().find("ユノが来た。")
        self.assertTrue(any(item.canonical == "由乃" for item in found))

    def test_long_vowel_and_small_kana_are_normalised(self):
        found = index().find("ゆーの")
        self.assertTrue(any(item.canonical == "由乃" for item in found))

    def test_ordinary_word_still_recalled(self):
        # The module recalls; the LLM decision layer must decide あられ=米果.
        found = index().find("そこにあるあられとって")
        self.assertTrue(any(item.canonical == "阿拉蕾" for item in found))

    def test_ascii_token_route(self):
        found = index().find("MewTypeのライブ")
        self.assertTrue(any(item.canonical == "梦限大" for item in found))

    def test_exact_full_name(self):
        found = index().find("仲町あられオリジン")
        self.assertTrue(any(item.canonical == "阿拉蕾" and item.route == "exact"
                            for item in found))

    def test_no_duplicate_span_same_canonical(self):
        found = index().find("ゆの")
        spans = [(item.start, item.end, item.canonical) for item in found]
        self.assertEqual(len(spans), len(set(spans)))

    def test_nested_short_surface_is_dropped(self):
        found = index().find("ゆのちゃん")
        surfaces = [item.surface for item in found]
        self.assertIn("ゆのちゃん", surfaces)
        self.assertNotIn("ゆの", surfaces)

    def test_config_grouping(self):
        class Term:
            def __init__(self, source, target):
                self.source = source
                self.target = target

        class Config:
            pairs = [Term("ゆの", "由乃"), Term("むつみちゃん", "睦子米酱")]
            aliases = [Term("ユノ", "由乃")]

        entries = hc.entries_from_hotword_config(Config())
        by_canonical = {entry.canonical: entry for entry in entries}
        self.assertIn("ゆの", by_canonical["由乃"].aliases)
        self.assertIn("ユノ", by_canonical["由乃"].aliases)


if __name__ == "__main__":
    unittest.main()
