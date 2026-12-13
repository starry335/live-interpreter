"""Long proper nouns get a low ASR bias weight; short names stay normal."""
import unittest

import hotword_groups
import hotwords


class LongAsrWeightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = hotwords.load(hotwords.builtin_path())
        cls.weights = cls.config.asr_weights(5)

    def test_long_terms_are_weight_one(self):
        for term in ("アワーノーツ", "一家Dumb Rock", "ミルサージュ",
                     "しおみほたる", "いざわなつめ"):
            self.assertIn(term, self.weights)
            self.assertEqual(self.weights[term], 1, term)

    def test_short_terms_keep_normal_weight(self):
        for term in ("ゆのち", "高松燈", "菅さん"):
            if term in self.weights:
                self.assertEqual(self.weights[term], 5, term)

    def test_every_long_asr_term_is_low_weight(self):
        for term, weight in self.weights.items():
            if len(term) >= hotwords.LONG_ASR_MIN_CHARS:
                self.assertEqual(weight, hotwords.LONG_ASR_WEIGHT, term)

    def test_chinese_only_long_alias_is_not_an_asr_bias(self):
        # Chinese translation aliases must not be fed to Japanese ASR.
        self.assertNotIn("拉卡町奥露蕾", self.weights)
        self.assertNotIn("战争由乃", self.weights)

    def test_frontend_selection_limits_long_terms_to_checked_groups(self):
        mew = hotword_groups.filter_config(self.config, {"mewtype"})
        mew_weights = mew.asr_weights(5)
        self.assertIn("夢限大みゅーたいぷ", mew_weights)
        self.assertNotIn("一家Dumb Rock", mew_weights)
        self.assertNotIn("ミルサージュ", mew_weights)

        bangdream = hotword_groups.filter_config(self.config, {"bangdream"})
        bangdream_weights = bangdream.asr_weights(5)
        self.assertIn("一家Dumb Rock", bangdream_weights)
        self.assertIn("ミルサージュ", bangdream_weights)
        self.assertNotIn("夢限大みゅーたいぷ", bangdream_weights)
        self.assertNotIn("仲町あられ", bangdream_weights)


if __name__ == "__main__":
    unittest.main()
