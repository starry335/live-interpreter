import unittest

import asr_consensus as consensus


def hyp(text, begin, end, engine="primary"):
    return consensus.Hypothesis(text=text, begin=begin, end=end, engine=engine)


class ConsensusTests(unittest.TestCase):
    def test_both_engines_agree_keeps_primary(self):
        result = consensus.consensus_for(
            hyp("ゆのちゃんが来た。", 0, 2000),
            [hyp("ゆのちゃんが来た。", 0, 2000, engine="secondary")],
            ["ゆの"],
        )
        self.assertEqual(result.source, "ゆのちゃんが来た。")
        self.assertEqual(result.evidence["ゆの"], "agreed")
        self.assertEqual(result.reason, "primary")

    def test_primary_only_surface_is_evidence_by_default(self):
        result = consensus.consensus_for(
            hyp("ゆのでもでも恥ずかしい。", 0, 2000),
            [hyp("でもでも恥ずかしい。", 0, 2000, engine="secondary")],
            ["ゆの"],
        )
        self.assertEqual(result.source, "ゆのでもでも恥ずかしい。")
        self.assertEqual(result.evidence["ゆの"], "unverified")
        self.assertTrue(result.has_conflict)

    def test_primary_only_surface_uses_secondary_when_requested(self):
        result = consensus.consensus_for(
            hyp("ゆのでもでも恥ずかしい。", 0, 2000),
            [hyp("でもでも恥ずかしい。", 0, 2000, engine="secondary")],
            ["ゆの"],
            prefer_secondary_on_conflict=True,
        )
        self.assertEqual(result.source, "でもでも恥ずかしい。")
        self.assertEqual(result.evidence["ゆの"], "unverified")
        self.assertEqual(result.reason, "secondary_on_conflict")

    def test_prefer_secondary_can_be_disabled(self):
        result = consensus.consensus_for(
            hyp("ゆのでもでも恥ずかしい。", 0, 2000),
            [hyp("でもでも恥ずかしい。", 0, 2000, engine="secondary")],
            ["ゆの"],
            prefer_secondary_on_conflict=False,
        )
        self.assertEqual(result.source, "ゆのでもでも恥ずかしい。")
        self.assertEqual(result.reason, "primary")

    def test_secondary_only_surface_is_reported(self):
        result = consensus.consensus_for(
            hyp("あの子が来た。", 0, 2000),
            [hyp("あのルイズたんが来た。", 0, 2000, engine="secondary")],
            ["ルイズ"],
        )
        self.assertEqual(result.source, "あの子が来た。")
        self.assertEqual(result.evidence["ルイズ"], "secondary_only")

    def test_no_secondary_keeps_primary(self):
        result = consensus.consensus_for(
            hyp("今日は晴れ。", 0, 2000), [], ["ゆの"])
        self.assertEqual(result.source, "今日は晴れ。")
        self.assertEqual(result.reason, "no_secondary")
        self.assertFalse(result.has_conflict)

    def test_multiple_secondary_fragments_are_joined(self):
        result = consensus.consensus_for(
            hyp("ゆのちゃんと食べに行きたい。", 0, 2000),
            [hyp("ルイズ", 0, 1000, engine="secondary"),
             hyp("ちゃんと食べに行きたい。", 1000, 2000, engine="secondary")],
            ["ゆの", "ルイズ"],
            prefer_secondary_on_conflict=True,
        )
        self.assertEqual(result.secondary_text, "ルイズちゃんと食べに行きたい。")
        self.assertEqual(result.source, "ルイズちゃんと食べに行きたい。")
        self.assertEqual(result.evidence["ゆの"], "unverified")
        self.assertEqual(result.evidence["ルイズ"], "secondary_only")

    def test_overlap_threshold_skips_tiny_overlap(self):
        result = consensus.consensus_for(
            hyp("長い文が続きます。", 0, 5000),
            [hyp("別の文。", 4800, 5200, engine="secondary")],
            ["ゆの"],
        )
        self.assertEqual(result.reason, "no_secondary")

    def test_surface_scan_is_case_insensitive(self):
        result = consensus.consensus_for(
            hyp("Yuno came.", 0, 1000),
            [hyp("Yuno came.", 0, 1000, engine="secondary")],
            ["yuno"],
        )
        self.assertEqual(result.evidence["yuno"], "agreed")

    def test_consensus_many_handles_ordering_and_segmentation(self):
        primaries = [hyp("Bです。", 1000, 2000), hyp("Aです。", 0, 1000)]
        secondaries = [hyp("Aです。", 0, 1000, engine="secondary"),
                       hyp("Bです。", 1000, 2000, engine="secondary")]
        results = consensus.consensus_many(primaries, secondaries, ["A", "B"])
        self.assertEqual([item.primary.text for item in results], ["Aです。", "Bです。"])


if __name__ == "__main__":
    unittest.main()
