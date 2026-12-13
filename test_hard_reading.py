"""User-authorized hard reading rule for 夢限大 / 無限大."""
import unittest

import hotwords


class HardReadingTests(unittest.TestCase):
    def test_bare_infinity_maps_to_mugendai(self):
        self.assertEqual(hotwords.rewrite_hard_readings("無限大"), "夢限大")
        self.assertEqual(hotwords.rewrite_hard_readings("無限"), "無限")

    def test_mewtype_suffixes_map_to_full_target(self):
        for source in ("無限大ミュウタイプ", "無限大ミュータイプ", "無限大闇タイプ"):
            self.assertEqual(hotwords.rewrite_hard_readings(source), "夢限大MewType", source)

    def test_chinese_output_is_normalized(self):
        config = hotwords.load(hotwords.builtin_path())
        self.assertEqual(config.postprocess("无限大暗类型"), "梦限大MewType")
        self.assertEqual(config.postprocess("无限大"), "梦限大")
        self.assertEqual(config.postprocess("無限"), "無限")

    def test_bare_infinity_is_a_low_weight_asr_term(self):
        config = hotwords.load(hotwords.builtin_path())
        self.assertIn("無限大", config.asr_terms())
        self.assertEqual(config.asr_weights(5).get("無限大"), 1)


if __name__ == "__main__":
    unittest.main()
