import unittest

from subtitle_lines import merge_single_character_lines


class SubtitleLinesTests(unittest.TestCase):
    def test_single_character_history_lines_join_the_newest_line(self):
        self.assertEqual(
            merge_single_character_lines(["。", "啊", "新文字"]),
            ["。啊新文字"],
        )
        self.assertEqual(
            merge_single_character_lines(["第一行正常", "。", "第二行正常"]),
            ["第一行正常", "。第二行正常"],
        )

    def test_newest_line_keeps_a_lone_character(self):
        # The bottom line is still being written: it may legitimately hold one
        # character until the next fragment arrives.
        self.assertEqual(merge_single_character_lines(["正常一句", "啊"]), ["正常一句", "啊"])
        self.assertEqual(merge_single_character_lines(["啊"]), ["啊"])

    def test_longer_history_lines_stay_independent(self):
        lines = ["第一行", "第二行", "第三行"]
        self.assertEqual(merge_single_character_lines(lines), lines)

    def test_empty_and_blank_input(self):
        self.assertEqual(merge_single_character_lines([]), [])
        self.assertEqual(merge_single_character_lines(["", "。", "文字"]), ["。文字"])
        self.assertEqual(merge_single_character_lines(["文字", ""]), ["文字"])
        self.assertEqual(merge_single_character_lines(["", "  "]), [])

    def test_carried_characters_keep_their_order(self):
        self.assertEqual(
            merge_single_character_lines(["a", "b", "c", "new"]),
            ["abcnew"],
        )
        self.assertEqual(
            merge_single_character_lines(["old", "a", "b", "new"]),
            ["old", "abnew"],
        )


if __name__ == "__main__":
    unittest.main()
