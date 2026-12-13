"""Filler-homophone guard (あのん) and kind-aware evidence.

User feedback: 「あのん」 is the everyday hesitation 「あの」+「ん」, so a stream
full of 「あの、ちゃんと…」 must not be translated as 爱音.  The rule layer never
injects such a surface; only the Decision judge may re-admit it.

These tests pin four guarantees:

1. a filler-homophone surface is never registered as an ASR hotword (biasing
   the recogniser towards it is what creates the error in the first place);
2. it is never injected into the MT glossary by the rule layer;
3. the judge can re-admit it via ``confirmed``;
4. band/game/song/company names get a kind-aware evidence path (3+ mora kana)
   while staying safe for short kana surfaces embedded in ordinary words
   (レイズ inside プレイズ / レイズン).
"""
import unittest

import hotwords


class FillerHomophoneTests(unittest.TestCase):
    def setUp(self):
        self.config = hotwords.load(hotwords.builtin_path())

    def test_detector(self):
        for surface in ("あのん", "アノン", "あのんちゃん", "アノンちゃん", "あのんさん"):
            self.assertTrue(hotwords.is_filler_homophone(surface), surface)
        for surface in ("千石ユノ", "ゆの", "ガルパ", "アワーノーツ", "そよちゃん", "あの"):
            self.assertFalse(hotwords.is_filler_homophone(surface), surface)

    def test_not_registered_as_an_asr_hotword(self):
        asr = set(self.config.asr_terms())
        self.assertNotIn("あのんちゃん", asr)
        self.assertNotIn("あのん", asr)

    def test_filler_text_yields_no_glossary_term(self):
        for text in ("あのんちゃんと、ちゃんと行くね",
                     "あの、ちゃんと予約した？",
                     "あのんですか、スコアも伸びる感じ"):
            self.assertEqual(self.config.select_mt_terms(text), [], text)

    def test_judge_confirmation_readmits_the_term(self):
        text = "あのんちゃんが来た！"
        self.assertEqual(self.config.select_mt_terms(text), [])
        terms = self.config.select_mt_terms(text, confirmed={"爱音"})
        self.assertEqual([(term.source, term.target) for term in terms],
                         [("あのんちゃん", "爱音酱")])

    def test_confirmation_is_target_scoped(self):
        # Confirming an unrelated target must not let あのん through.
        self.assertEqual(
            self.config.select_mt_terms("あのんちゃんが来た！", confirmed={"由乃"}), [])


class CandidateTierTests(unittest.TestCase):
    """[candidates]: recall-only terms the Decision judge must confirm."""

    def setUp(self):
        self.config = hotwords.load(hotwords.builtin_path())

    def sources(self, text, **kwargs):
        return [term.source for term in self.config.select_mt_terms(text, **kwargs)]

    def test_section_is_parsed(self):
        self.assertTrue(self.config.candidates)
        self.assertIn("ハローワールド",
                      {term.source for term in self.config.candidates})

    def test_rules_alone_never_inject_a_candidate(self):
        self.assertEqual(self.sources("ハローワールド"), [])
        self.assertEqual(self.sources("みや子が来た"), [])
        self.assertEqual(self.sources("アフターグラウ。"), [])

    def test_same_sentence_confirmation_injects(self):
        self.assertEqual(
            self.sources("みや子が来た", confirmed={"都子"}), ["みや子"])

    def test_established_entity_injects_without_a_fresh_verdict(self):
        self.assertEqual(
            self.sources("アフターグラウ。",
                         established={"Afterglow"}), ["アフターグラウ"])

    def test_unknown_entity_still_gated(self):
        self.assertEqual(self.sources("みや子", established={"由乃"}), [])

    def test_recall_index_sees_candidate_surfaces(self):
        import hotword_candidates
        index = hotword_candidates.build_index(self.config)
        found = {item.surface for item in index.find("ハローワールドとみや子")}
        self.assertIn("ハローワールド", found)
        self.assertIn("みや子", found)

    def test_metamorphosis_is_not_a_candidate(self):
        # メタモルフォーゼ is the ordinary word 「变身」; the benchmark also uses
        # it for Morfonica, so it cannot satisfy both and stays out.
        self.assertNotIn("メタモルフォーゼ",
                         {term.source for term in self.config.candidates})


class MemorySafetyTests(unittest.TestCase):
    """A wrong confirmation must not become a blank cheque.

    Cross-sentence memory only bypasses the *evidence* bar.  The occurrence
    still has to look like a name, so a mis-confirmed 由乃 cannot rewrite the
    everyday 湯の (hot water).
    """

    def setUp(self):
        self.config = hotwords.load(hotwords.builtin_path())

    def sources(self, text, **kwargs):
        return [term.source for term in self.config.select_mt_terms(text, **kwargs)]

    def test_confirmed_entity_still_needs_a_name_like_occurrence(self):
        # 湯の = hot water: confirmed or not, this must stay out.
        self.assertEqual(self.sources("湯の温度はちょうどいい", confirmed={"由乃"}), ["湯の"])
        self.assertEqual(self.sources("お風呂の湯の量", confirmed={"由乃"}), ["湯の"])

    def test_name_like_occurrence_is_admitted(self):
        self.assertEqual(self.sources("ゆのちゃんが来た", confirmed={"由乃"}),
                         ["ゆのちゃん"])

    def test_confirmation_cannot_inject_an_absent_surface(self):
        self.assertEqual(self.sources("今日はいい天気ですね", confirmed={"由乃"}), [])


class ProperKindEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.config = hotwords.load(hotwords.builtin_path())

    def sources(self, text, **kwargs):
        return [term.source for term in self.config.select_mt_terms(text, **kwargs)]

    def test_short_kana_game_name_is_injected(self):
        self.assertEqual(self.sources("ガルパのガチャ引いた"), ["ガルパ"])
        self.assertEqual(self.sources("今日はガルパやる"), ["ガルパ"])

    def test_long_kana_game_name_is_injected(self):
        self.assertEqual(self.sources("アワーノーツでのイベントが開催中"),
                         ["アワーノーツ"])

    def test_band_katakana_readings_are_injected(self):
        cases = {
            "アフターグローさん、ハロハピさん": {"アフターグロー"},
            "ロゼリアファイヤーバード": {"ロゼリア"},
            "パスパレの曲": {"パスパレ"},
            "モルフォニカのメンバー": {"モルフォニカ"},
        }
        for text, expected in cases.items():
            self.assertTrue(expected & set(self.sources(text)), text)

    def test_short_kana_band_inside_an_ordinary_word_is_rejected(self):
        # プレイズ / レイズン (raisin) contain レイズ but are not RAISE A SUILEN.
        self.assertEqual(self.sources("もうプレイズミアね"), [])
        self.assertEqual(self.sources("レイズンだけ食べる"), [])

    def test_ambiguous_rayz_is_candidate_only(self):
        # レイズ is also the game character 露易丝 in collab streams: 3 false
        # alarms in the 92-minute real stream, so the rules no longer inject it.
        self.assertEqual(self.sources("レイズとウェイレイ。"), [])
        self.assertEqual(self.sources("レイズたんのセリフ"), [])
        self.assertIn("レイズ", self.sources("レイズたんのセリフ", confirmed={"RAISE A SUILEN"}))

    def test_unambiguous_band_kana_still_injected(self):
        self.assertIn("アフターグロー", self.sources("アフターグローさん"))

    def test_person_names_keep_the_strict_gate(self):
        # 2-mora person names stay gated: 湯の (hot water) is not 由乃.
        self.assertEqual(self.sources("まず湯の力こちらですね"), [])


if __name__ == "__main__":
    unittest.main()
