"""Tests for the text-only pronunciation evidence used by the core Decision call."""
import unittest

import hotword_candidates as candidates
import hotwords
import pronunciation_evidence as pe


class StubEntry:
    def __init__(self, canonical, readings):
        self.canonical = canonical
        self.readings = tuple(readings)


class ReadingTableTests(unittest.TestCase):
    def test_normalises_katakana_and_dedupes(self):
        table = pe.build_reading_table([
            StubEntry("由乃", ("ユノ", "ゆの", "ゆの")),
            StubEntry("阿拉蕾", ("あられ",)),
            StubEntry("无读音", ("",)),
        ])
        self.assertEqual(table["由乃"], ("ゆの",))
        self.assertEqual(table["阿拉蕾"], ("あられ",))
        self.assertNotIn("无读音", table)

    def test_best_second_and_margin(self):
        table = {"由乃": ("ゆの",), "由乃亲": ("ゆのち",), "阿拉蕾": ("あられ",)}
        evidence = pe.evidence_for("ゆの", table)
        self.assertEqual(evidence.best_name, "由乃")
        self.assertEqual(evidence.best_distance, 0)
        self.assertEqual(evidence.second_name, "由乃亲")
        self.assertEqual(evidence.margin, 1)
        self.assertTrue(evidence.in_own_readings)
        self.assertIn("读音", evidence.as_state_line())

    def test_unknown_surface_has_no_match(self):
        evidence = pe.evidence_for("ぜんぜんちがう", {"由乃": ("ゆの",)})
        self.assertIsNone(evidence.best_name)
        self.assertIn("无匹配", evidence.as_state_line())


class ShortcutTests(unittest.TestCase):
    def test_exact_long_unambiguous_surface_shortcuts(self):
        table = {"仲町阿拉蕾": ("仲町あられ",), "阿拉蕾": ("あられ",)}
        evidence = pe.evidence_for("仲町あられ", table)
        self.assertTrue(pe.shortcut_keep(evidence, "exact", min_chars=4, min_margin=2))

    def test_bare_short_kana_never_shortcuts(self):
        table = {"由乃": ("ゆの",), "由乃亲": ("ゆのち",)}
        evidence = pe.evidence_for("ゆの", table)
        self.assertFalse(pe.shortcut_keep(evidence, "exact", min_chars=4, min_margin=2))

    def test_reading_route_never_shortcuts(self):
        table = {"由乃": ("ゆの",)}
        evidence = pe.evidence_for("ゆの", table)
        self.assertFalse(pe.shortcut_keep(evidence, "reading", min_chars=2, min_margin=1))

    def test_ambiguous_second_name_blocks_shortcut(self):
        table = {"由乃": ("ゆのち",), "由乃亲": ("ゆのち", "ゆのつ")}
        evidence = pe.evidence_for("ゆのち", table)
        self.assertLess(evidence.margin, 2)
        self.assertFalse(pe.shortcut_keep(evidence, "exact", min_chars=4, min_margin=2))

    def test_real_glossary_is_conservative(self):
        import core_name_decision as core
        config = hotwords.load(hotwords.builtin_path())
        table = pe.build_reading_table(candidates.entries_from_hotword_config(config),
                                       entities=core.CORE_ENTITIES)
        self.assertTrue(pe.shortcut_keep(pe.evidence_for("仲町あられ", table), "exact"))
        # 11-char katakana group name normalises onto its own entity reading.
        self.assertTrue(pe.shortcut_keep(pe.evidence_for("ムゲンダイミュータイプ", table), "exact"))
        # A one-edit mishearing (無限大 vs 夢限大) must still go to the judge.
        self.assertFalse(pe.shortcut_keep(pe.evidence_for("無限大ミュータイプ", table), "reading"))
        self.assertFalse(pe.shortcut_keep(pe.evidence_for("ゆの", table), "exact"))
        self.assertFalse(pe.shortcut_keep(pe.evidence_for("あられ", table), "exact"))


if __name__ == "__main__":
    unittest.main()
