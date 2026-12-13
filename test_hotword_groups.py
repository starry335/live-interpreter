import tempfile
import unittest
from pathlib import Path

import hotword_groups
import hotwords


class HotwordGroupTests(unittest.TestCase):
    def load(self, selected):
        return hotword_groups.filter_config(hotwords.load(hotwords.builtin_path()), selected)

    def test_base_group_contains_core_and_moved_terms(self):
        config = self.load({"mewtype"})
        sources = {term.source for term in config.pairs}
        self.assertIn("仲町あられ", sources)
        self.assertIn("BanG Dream!", sources)
        self.assertIn("ヴィオラ", sources)
        self.assertNotIn("高松燈", sources)
        self.assertNotIn("Poppin'Party", sources)
        self.assertNotIn("ママまち", sources)
        asr = set(config.asr_terms())
        self.assertNotIn("高松燈", asr)
        self.assertNotIn("Poppin'Party", asr)
        self.assertNotIn("ママまち", asr)

    def test_bangdream_other_group_contains_members_and_band_names(self):
        config = self.load({"bangdream"})
        sources = {term.source for term in config.pairs}
        for term in ("高松燈", "祐天寺にゃむ", "MyGO", "Ave Mujica",
                     "Poppin'Party", "Roselia", "Hello, Happy World!",
                     "RAISE A SUILEN", "一家Dumb Rock!", "millsage",
                     "武士道", "ブシロード", "Bushiroad", "木谷高明"):
            self.assertIn(term, sources)
        self.assertNotIn("仲町あられ", sources)
        self.assertNotIn("BanG Dream!", sources)
        self.assertIn("きたにこうめい", config.asr_only)

    def test_family_group_has_warm_terms_and_aliases(self):
        config = self.load({"family"})
        self.assertEqual(set(config.asr_warm), {
            "ママまち", "パパまち", "弟まち",
            "パパの", "ママの", "パパノ", "ママノ",
        })
        aliases = {term.source: term.target for term in config.aliases}
        self.assertEqual(aliases["パパノ"], "爸爸永")
        self.assertEqual(aliases["ママノ"], "妈妈永")
        self.assertFalse(config.pairs)

    def test_written_file_round_trips(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "selected.txt"
            written = hotword_groups.write_selected(path, {"mewtype", "bangdream", "family"})
            loaded = hotwords.load(path)
            self.assertEqual(len(loaded.pairs), len(written.pairs))
            self.assertEqual(set(loaded.asr_warm), set(written.asr_warm))
            sources = {term.source for term in loaded.pairs}
            self.assertIn("仲町あられ", sources)
            self.assertIn("Poppin'Party", sources)
            self.assertIn("武士道", sources)

    def test_aliases_and_forbidden_follow_groups(self):
        base = self.load({"mewtype"})
        base_aliases = {term.source for term in base.aliases}
        base_forbidden = {term.source for term in base.forbidden}
        self.assertIn("戦国ユーノ", base_aliases)
        self.assertIn("峰附率", base_forbidden)
        self.assertNotIn("MyGO!!!!!", base_aliases)
        self.assertNotIn("小夜酱", base_forbidden)

        bangdream = self.load({"bangdream"})
        bd_aliases = {term.source for term in bangdream.aliases}
        bd_pairs = {term.source for term in bangdream.pairs}
        bd_forbidden = {term.source for term in bangdream.forbidden}
        self.assertIn("MyGO!!!!!", bd_aliases)
        self.assertIn("たきちゃん", bd_pairs)
        self.assertIn("小夜酱", bd_forbidden)
        self.assertIn("小泷酱", bd_forbidden)
        self.assertNotIn("戦国ユーノ", bd_aliases)
        self.assertNotIn("峰附率", bd_forbidden)

        family = self.load({"family"})
        family_aliases = {term.source for term in family.aliases}
        self.assertIn("パパノ", family_aliases)
        self.assertIn("ママノ", family_aliases)

    def test_labels_are_exact(self):
        # The three checkboxes mirror the three relationship tiers.
        self.assertEqual([label for _, label, _ in hotword_groups.GROUPS], [
            "梦限大通用", "邦多利其他", "更远关系（家人/梗）",
        ])
        self.assertEqual(hotword_groups.DEFAULT_GROUPS, {"mewtype"})

    def test_group_ids_follow_the_taxonomy_tiers(self):
        import hotword_taxonomy as taxonomy
        self.assertEqual(hotword_groups.GROUP_LABELS.keys(), set(taxonomy.GROUP_BY_TIER.values()))

    def test_new_terms_are_listed_in_the_bangdream_group(self):
        config = self.load({"bangdream"})
        sources = {term.source for term in config.pairs}
        self.assertIn("ガルパ", sources)
        self.assertIn("アワーノーツ", sources)
        self.assertIn("アフターグロー", sources)
        asr = set(config.asr_terms())
        self.assertIn("ガルパ", asr)
        self.assertIn("アワーノーツ", asr)

    def test_candidates_follow_the_selected_group_and_round_trip(self):
        base = self.load({"mewtype"})
        self.assertFalse(any(term.target == "汐见萤" for term in base.candidates))
        other = self.load({"bangdream"})
        self.assertTrue(any(term.source == "ほたる" for term in other.candidates))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "selected.txt"
            written = hotword_groups.write_selected(path, {"bangdream"})
            loaded = hotwords.load(path)
            self.assertEqual({(term.source, term.target) for term in loaded.candidates},
                             {(term.source, term.target) for term in written.candidates})
            self.assertTrue(any(term.source == "ほたる" for term in loaded.candidates))


if __name__ == "__main__":
    unittest.main()
