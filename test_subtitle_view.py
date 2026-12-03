"""Unit tests for the pure sentence-unit layout used by the alpha subtitle."""
import unittest

import subtitle_view


def unit(key: str, text: str, final: bool = True) -> dict:
    return {"key": key, "text": text, "final": final}


MEASURE = lambda value: len(value) * 10.0  # noqa: E731 - one character = 10 px


class SubtitleViewTests(unittest.TestCase):
    def pack(self, units, rows=4, width=100.0):
        return subtitle_view.pack_units(units, MEASURE, width, rows)

    def test_four_short_units_fill_four_rows_oldest_first(self):
        blocks = self.pack([unit("a", "一"), unit("b", "二"), unit("c", "三"), unit("d", "四")])
        self.assertEqual([block["key"] for block in blocks], ["a", "b", "c", "d"])
        self.assertEqual([block["lines"] for block in blocks], [["一"], ["二"], ["三"], ["四"]])
        self.assertEqual(subtitle_view.visible_rows(blocks), 4)

    def test_newest_long_unit_keeps_whole_lines(self):
        blocks = self.pack([unit("new", "汉字" * 12)])  # 24 chars -> 3 lines of <=10
        self.assertEqual(len(blocks), 1)
        self.assertEqual(len(blocks[0]["lines"]), 3)
        self.assertFalse(blocks[0]["truncated"])

    def test_older_unit_dropped_whole_instead_of_half(self):
        blocks = self.pack([
            unit("old", "一二三四五六七八九十一二三四五六七八九十"),  # 20 chars -> 2 lines
            unit("mid", "中" * 12),  # 2 lines
            unit("new", "新" * 8),   # 1 line
        ])
        self.assertEqual([block["key"] for block in blocks], ["mid", "new"])
        self.assertNotIn("old", [block["key"] for block in blocks])

    def test_five_units_evict_oldest_whole_unit(self):
        blocks = self.pack([unit(f"u{index}", chr(0x4E00 + index) * 12) for index in range(5)])
        self.assertEqual([block["key"] for block in blocks], ["u3", "u4"])
        self.assertEqual(subtitle_view.visible_rows(blocks), 4)

    def test_single_unit_longer_than_window_keeps_last_rows(self):
        text = "".join(chr(0x4E00 + index) for index in range(65))  # 65 chars -> 7 lines
        blocks = self.pack([unit("solo", text)], rows=4)
        wrapped = subtitle_view.wrap_text(text, MEASURE, 100.0)
        self.assertEqual(len(blocks[0]["lines"]), 4)
        self.assertTrue(blocks[0]["truncated"])
        self.assertEqual(blocks[0]["lines"], wrapped[-4:])

    def test_no_unit_is_split_between_blocks(self):
        units = [unit("a", "甲" * 22), unit("b", "乙" * 22), unit("c", "丙" * 8)]
        blocks = self.pack(units)
        self.assertEqual([block["key"] for block in blocks], ["b", "c"])
        for block in blocks:
            self.assertEqual("".join(block["lines"]), block["text"])

    def test_revision_updates_text_in_place(self):
        before = subtitle_view.unit_signature(self.pack([unit("a", "旧翻译"), unit("b", "新翻译")]))
        units = [unit("a", "旧翻译"), unit("b", "新译文")]  # same sentence_id, later revision
        blocks = self.pack(units)
        self.assertEqual([block["key"] for block in blocks], ["a", "b"])
        self.assertEqual([block["lines"] for block in blocks], [["旧翻译"], ["新译文"]])
        after = subtitle_view.unit_signature(units)
        self.assertNotEqual(before, after)
        self.assertEqual(after[1][0], "b")

    def test_lone_tail_character_is_folded_into_previous_row(self):
        self.assertEqual(subtitle_view.wrap_text("一二三四五六七八九十一", MEASURE, 100.0),
                         ["一二三四五六", "七八九十一"])
        self.assertEqual(subtitle_view.wrap_text("一二三四五六七八九十", MEASURE, 100.0),
                         ["一二三四五六七八九十"])

    def test_short_tail_line_borrows_from_previous_line(self):
        lines = subtitle_view.wrap_text("字" * 11, lambda text: len(text), 9)
        self.assertEqual("".join(lines), "字" * 11)
        self.assertGreaterEqual(len(lines[-1]), 5)
        self.assertLessEqual(len(lines[-2]), 9)
        self.assertGreaterEqual(len(lines[-2]), 5)

    def test_empty_units_are_skipped(self):
        self.assertEqual(self.pack([unit("a", "  "), unit("b", "")]), [])
        self.assertEqual(subtitle_view.visible_rows([]), 0)


class LineScrollTests(unittest.TestCase):
    def _measure(self, text):
        return len(text)

    def test_long_live_growth_evicts_one_old_line_not_one_whole_unit(self):
        units = [
            unit("old", "甲" * 18),   # 2 lines at width 9
            unit("new", "乙" * 18),   # 2 lines
        ]
        blocks = subtitle_view.pack_lines(units, self._measure, 9, 3)
        self.assertEqual(blocks[-1]["key"], "new")
        # 2 old + 2 new lines, rows=3: oldest old line is evicted, one old
        # line and both new lines remain.
        self.assertEqual([block["key"] for block in blocks], ["old", "new"])
        self.assertEqual(len(blocks[0]["lines"]), 1)
        self.assertEqual(len(blocks[1]["lines"]), 2)

    def test_longer_new_block_keeps_only_its_last_lines(self):
        blocks = subtitle_view.pack_lines([unit("new", "丙" * 45)],
                                          self._measure, 9, 3)
        self.assertEqual(len(blocks), 1)
        self.assertEqual(len(blocks[0]["lines"]), 3)
        self.assertTrue(blocks[0]["truncated"])
        self.assertEqual("".join(blocks[0]["lines"]), "丙" * 27)

    def test_empty_units_produce_no_rows(self):
        self.assertEqual(subtitle_view.pack_lines(
            [unit("a", "  "), unit("b", "")], self._measure, 9, 4), [])


class FontFitTests(unittest.TestCase):
    def test_long_unit_shrinks_until_newest_unit_fits(self):
        units = [unit("a", "字" * 20)]
        def measure_for_size(size):
            return lambda text: len(text) * size * 0.6
        size, blocks = subtitle_view.fit_font_size(
            units, 4, 100, measure_for_size, base_size=40, min_size=24, step=2)
        self.assertLess(size, 40)
        self.assertGreaterEqual(size, 24)
        self.assertFalse(blocks[-1]["truncated"])
        self.assertLessEqual(subtitle_view.visible_rows(blocks), 4)

    def test_short_unit_keeps_base_size(self):
        units = [unit("a", "短句")]
        size, _ = subtitle_view.fit_font_size(
            units, 4, 400, lambda value: (lambda text: len(text) * value * 0.6),
            base_size=40, min_size=24)
        self.assertEqual(size, 40)


if __name__ == "__main__":
    unittest.main()
