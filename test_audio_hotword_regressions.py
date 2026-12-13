"""Regression cases from a real PR7 audio session (2026-12-13)."""
import unittest

import hotwords


class AudioHotwordRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = hotwords.load(hotwords.builtin_path())

    def terms(self, text, **kwargs):
        return [(term.source, term.target)
                for term in self.config.select_mt_terms(text, **kwargs)]

    def test_mewtype_katakana_suffix_is_not_shortened(self):
        self.assertEqual(self.terms("ああ、夢限大ミュータイプ。", confirmed={"梦限大MewType"}),
                         [("夢限大ミュータイプ", "梦限大MewType")])

    def test_saki_and_soyo_honorifics(self):
        self.assertEqual(self.terms("なんか すっごい さきちゃん出たな"),
                         [("さきちゃん", "小祥")])
        self.assertEqual(self.terms("これ そよさんの可能性高いぞ。"),
                         [("そよさん", "素世桑")])

    def test_confirmed_live_nicknames(self):
        # User-confirmed gold-v0.3 variants, not generic guesses.
        self.assertEqual(self.terms("みあちゃん"), [("みあちゃん", "都子")])
        self.assertEqual(self.terms("あののか", confirmed={"野乃花"}), [("あののか", "野乃花")])

    def test_family_band_and_toyokawa_group(self):
        self.assertEqual(self.terms("一家Dumb Rockさんのファーストライブですか？"),
                         [("一家Dumb Rockさん", "一家Dumb Rock桑")])
        self.assertEqual(self.terms("豊川グループ"), [("豊川グループ", "丰川集团")])
        self.assertNotIn("一家団欒さん",
                         [term.source for term in self.config.pairs + self.config.candidates])

    def test_surname_and_full_name_with_san(self):
        self.assertEqual(self.terms("千石さん"), [("千石さん", "千石桑")])
        self.assertEqual(self.terms("千石由乃さん"), [("千石由乃さん", "千石由乃桑")])
        self.assertEqual(self.terms("由乃さん"), [("由乃さん", "由乃桑")])
        # Generic: not a hard-coded only-千石 exception.
        self.assertEqual(self.terms("高松燈さん"), [("高松燈さん", "灯桑")])

    def test_generic_chan_is_jiang_unless_explicitly_mapped(self):
        self.assertEqual(self.terms("高松燈ちゃん"), [("高松燈ちゃん", "灯酱")])
        self.assertEqual(self.terms("長崎そよちゃん"), [("長崎そよちゃん", "素世酱")])
        # Explicit glossary exceptions keep priority.
        self.assertEqual(self.terms("さきちゃん"), [("さきちゃん", "小祥")])

    def test_output_corrections_for_observed_machine_translations(self):
        cases = {
            "梦限大缪类型": "梦限大MewType",
            "阿农酱": "爱音酱",
            "Anon酱": "爱音酱",
            "小咲": "小祥",
            "Soyo": "素世",
            "千石先生": "千石桑",
            "千石由乃先生": "千石由乃桑",
            "一家团栾": "一家Dumb Rock",
        }
        for wrong, right in cases.items():
            self.assertEqual(self.config.postprocess(wrong), right, wrong)


if __name__ == "__main__":
    unittest.main()
