"""Our Notes five-band roster must be present in the one-degree glossary."""
import unittest

import hotwords


BANDS = {
    "MyGO!!!!!": "MyGO",
    "Ave Mujica": "Ave Mujica",
    "夢限大みゅーたいぷ": "梦限大MewType",
    "millsage": "millsage",
    "一家Dumb Rock!": "一家Dumb Rock",
}

MEMBERS = {
    "高松燈": "灯",
    "千早愛音": "爱音",
    "要楽奈": "乐奈",
    "長崎そよ": "素世",
    "椎名立希": "立希",
    "豊川祥子": "祥子",
    "若葉睦": "睦子米",
    "三角初華": "初华",
    "八幡海鈴": "海铃",
    "祐天寺にゃむ": "喵梦",
    "仲町あられ": "仲町阿拉蕾",
    "宮永ののか": "宫永野乃花",
    "峰月律": "峰月律",
    "藤都子": "藤都子",
    "千石ユノ": "千石由乃",
    "汐見蛍": "汐见萤",
    "伊沢なつめ": "伊泽枣",
    "琴平凪": "琴平凪",
    "浜崎まほろ": "滨崎茉幌",
    "和泉朋花": "和泉朋花",
    "須賀蕾叶": "须贺蕾叶",
    "馬橋心玖": "马桥心玖",
    "矢倉蓬咲": "矢仓蓬咲",
    "梅里ちえり": "梅里千樱梨",
    "四宮寧月": "四宫宁月",
}


class OurNotesRosterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = hotwords.load(hotwords.builtin_path())
        cls.mt = {(term.source, term.target) for term in
                  cls.config.pairs + cls.config.aliases + cls.config.candidates}

    def test_five_bands_use_english_or_fixed_names(self):
        for source, target in BANDS.items():
            self.assertIn((source, target), self.mt, source)
        self.assertNotIn("一家愚石", {term.target for term in self.config.pairs})
        self.assertEqual(self.config.postprocess("一家愚石"), "一家Dumb Rock")
        self.assertEqual(self.config.postprocess("迷途之子"), "MyGO")
        self.assertEqual(self.config.postprocess("颂乐人偶"), "Ave Mujica")
        self.assertEqual(self.config.postprocess("米尔萨吉"), "millsage")

    def test_all_twenty_five_members_are_mapped(self):
        self.assertEqual(len(MEMBERS), 25)
        for source, target in MEMBERS.items():
            self.assertIn((source, target), self.mt, source)

    def test_short_nicknames_are_recall_candidates(self):
        short = [
            ("ほたる", "萤", "汐见萤"),
            ("なつめ", "枣", "伊泽枣"),
            ("なぎ", "凪", "琴平凪"),
            ("まほろ", "茉幌", "滨崎茉幌"),
            ("ほうか", "朋花", "和泉朋花"),
            ("らいか", "蕾叶", "须贺蕾叶"),
            ("みく", "心玖", "马桥心玖"),
            ("よもぎ", "蓬咲", "矢仓蓬咲"),
            ("ちえり", "千樱梨", "梅里千樱梨"),
            ("しずく", "宁月", "四宫宁月"),
            ("菅さん", "须贺桑", "须贺桑"),
        ]
        for source, target, confirmed in short:
            terms = self.config.select_mt_terms(source, confirmed={confirmed})
            self.assertIn((source, target), {(term.source, term.target) for term in terms},
                          source)

    def test_far_fetched_memes_are_not_in_the_lexicon(self):
        all_text = "\n".join(
            f"{term.source}\t{term.target}" for term in
            self.config.pairs + self.config.aliases + self.config.candidates
            + self.config.forbidden)
        for meme in ("大祥老师", "舞台装置", "蓝色小猪", "于一", "邪恶大蓝莓",
                     "皇妹", "盒泉朋花", "丞相无糖爱音", "樱桃"):
            self.assertNotIn(meme, all_text, meme)


if __name__ == "__main__":
    unittest.main()
