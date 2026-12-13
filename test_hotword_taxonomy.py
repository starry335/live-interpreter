"""Taxonomy (relationship tier + entity kind) must cover the shipped lists.

The glossary is the single source of truth for *which* terms exist; the
taxonomy is the single source of truth for *what a term is* (person / band /
work / game / song / mascot / company / gag) and *how far* it is from the
stream owner (tier 1/2/3).  These tests stop the two from drifting apart and
pin the behaviour the Decision layer relies on.
"""
import unittest

import hotword_groups
import hotword_taxonomy as taxonomy
import hotwords


class TaxonomyCoverageTests(unittest.TestCase):
    def shipped_targets(self, path):
        config = hotwords.load(path)
        return sorted({term.target for term in list(config.pairs) + list(config.aliases)})

    def test_strict_list_is_fully_classified(self):
        targets = self.shipped_targets(hotwords.builtin_path())
        self.assertEqual(taxonomy.unclassified(targets), [])
        unknown = [target for target in targets
                   if taxonomy.kind_of(target) == taxonomy.KIND_UNKNOWN]
        self.assertEqual(unknown, [], "every shipped term needs an entity kind")

    def test_expanded_list_is_fully_classified(self):
        targets = self.shipped_targets(hotwords.expanded_path())
        self.assertEqual(taxonomy.unclassified(targets), [])
        self.assertEqual([t for t in targets
                          if taxonomy.kind_of(t) == taxonomy.KIND_UNKNOWN], [])

    def test_asr_only_sources_are_classified(self):
        config = hotwords.load(hotwords.builtin_path())
        for source in list(config.asr_only) + list(config.asr_warm):
            self.assertIsNotNone(taxonomy.profile_for_source(source),
                                 f"{source} has no taxonomy entry")

    def test_unknown_target_stays_in_the_base_group(self):
        profile = taxonomy.profile_for("未登记的新词")
        self.assertEqual(profile.group, taxonomy.DEFAULT_GROUP)
        self.assertEqual(profile.kind, taxonomy.KIND_UNKNOWN)


class TierTests(unittest.TestCase):
    def test_core_members_are_tier_one_people(self):
        for name in ("阿拉蕾", "野乃花", "律", "都子", "由乃"):
            profile = taxonomy.profile_for(name)
            self.assertEqual(profile.tier, taxonomy.TIER_CORE, name)
            self.assertEqual(profile.kind, taxonomy.KIND_PERSON, name)

    def test_mewtype_is_a_tier_one_band(self):
        for name in ("梦限大", "梦限大MewType", "MewType"):
            profile = taxonomy.profile_for(name)
            self.assertEqual(profile.tier, taxonomy.TIER_CORE, name)
            self.assertEqual(profile.kind, taxonomy.KIND_BAND, name)

    def test_other_bands_and_cast_are_tier_two(self):
        for name in ("MyGO", "Ave Mujica", "Afterglow", "爱音", "立希"):
            self.assertEqual(taxonomy.tier_of(name), taxonomy.TIER_FIRST_DEGREE, name)

    def test_games_are_tier_two_with_kind_game(self):
        for name in ("少女乐团派对", "Our Notes"):
            profile = taxonomy.profile_for(name)
            self.assertEqual(profile.tier, taxonomy.TIER_FIRST_DEGREE, name)
            self.assertEqual(profile.kind, taxonomy.KIND_GAME, name)

    def test_family_and_member_gags_are_tier_three(self):
        for name in ("妈妈永", "爸爸永", "野乃花王国", "废柴吃货太阳神律"):
            self.assertEqual(taxonomy.tier_of(name), taxonomy.TIER_DISTANT, name)

    def test_food_attribute_and_body_gags_were_pruned(self):
        # 2026-12: the user asked to keep only game/work collabs in the expanded
        # list, so these 整活 terms must not come back silently.
        for name in ("八桥", "月饼", "蜜瓜包", "马卡龙", "羊羹寿司",
                     "幽灵属性", "幽灵系", "恶属性", "肩宽210", "永远16岁"):
            self.assertEqual(taxonomy.kind_of(name), taxonomy.KIND_UNKNOWN, name)
        import hotwords
        expanded = hotwords.load(hotwords.expanded_path())
        sources = {term.source for term in expanded.pairs}
        for source in ("月餅", "メロンパン", "マカロン", "八橋", "闇属性", "永遠16岁"):
            self.assertNotIn(source, sources)

    def test_umbrella_work_is_always_on_but_first_degree(self):
        profile = taxonomy.profile_for("BanG Dream!")
        self.assertEqual(profile.kind, taxonomy.KIND_WORK)
        self.assertEqual(profile.tier, taxonomy.TIER_FIRST_DEGREE)
        self.assertEqual(profile.group, "mewtype")

    def test_within_tier(self):
        self.assertTrue(taxonomy.within_tier("阿拉蕾", 1))
        self.assertFalse(taxonomy.within_tier("爱音", 1))
        self.assertTrue(taxonomy.within_tier("爱音", 2))
        self.assertFalse(taxonomy.within_tier("妈妈永", 2))
        self.assertTrue(taxonomy.within_tier("妈妈永", 3))

    def test_core_bare_name_exception_is_only_the_five(self):
        self.assertEqual(set(taxonomy.core_person_targets()),
                         {"阿拉蕾", "野乃花", "律", "都子", "由乃"})


class GroupDerivationTests(unittest.TestCase):
    def test_every_tier_maps_to_a_launcher_group(self):
        for tier in taxonomy.TIERS:
            self.assertIn(taxonomy.GROUP_BY_TIER[tier],
                          {key for key, _, _ in hotword_groups.GROUPS})

    def test_group_membership_matches_the_taxonomy(self):
        config = hotwords.load(hotwords.builtin_path())
        for term in list(config.pairs) + list(config.aliases):
            self.assertEqual(hotword_groups.group_for_term(term.source, term.target),
                             taxonomy.group_for_target(term.target), term.source)

    def test_new_terms_land_in_bangdream_group(self):
        cases = {"ガルパ": "少女乐团派对", "アワーノーツ": "Our Notes",
                 "アフターグロー": "Afterglow", "レイズ": "RAISE A SUILEN",
                 "アワーのーつ": "Our Notes"}
        for source, target in cases.items():
            self.assertEqual(hotword_groups.group_for_term(source, target), "bangdream",
                             source)

    def test_describe_is_human_readable(self):
        text = taxonomy.describe("少女乐团派对")
        self.assertIn("少女乐团派对", text)
        self.assertIn("游戏", text)


if __name__ == "__main__":
    unittest.main()