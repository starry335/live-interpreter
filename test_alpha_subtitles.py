import gc
import os
from tkinter import Tk
import unittest

import overlay_style
from alpha_subtitle_window import AlphaSurface, make_capturable

THREE_LINES = "第一行旧字幕，中文 123\n第二行旧字幕，日本語テスト\n第三行新字幕，English OK?"


@unittest.skipUnless(os.name == "nt", "Native Windows alpha surface")
class AlphaSubtitleTests(unittest.TestCase):
    def tearDown(self):
        gc.collect()

    # ---------------------------------------------------------------- helpers
    @staticmethod
    def _bands(pixels, width, height):
        rows = [y for y in range(height)
                if any(pixels[(y * width + x) * 4 + 3] for x in range(width))]
        bands, start, previous = [], rows[0], rows[0]
        for y in rows[1:]:
            if y - previous > 4:
                bands.append((start, previous))
                start = y
            previous = y
        bands.append((start, previous))
        return bands

    @staticmethod
    def _band_fill(pixels, width, first_row, last_row, exclude=()):
        """Dominant fill colour of a line (the uniform glyph core).

        A plain median is pulled towards the member-coloured outline on thin
        strokes, so the most frequent quantised colour is used instead.
        """
        from collections import Counter

        counts = Counter()
        totals = {}
        for y in range(first_row, last_row + 1):
            for x in range(width):
                index = (y * width + x) * 4
                b, g, r, a = pixels[index:index + 4]
                if a < 200 or max(r, g, b) < 110:
                    continue
                if any(abs(r - e[0]) + abs(g - e[1]) + abs(b - e[2]) < 60 for e in exclude):
                    continue
                key = (r // 8, g // 8, b // 8)
                counts[key] += 1
                total = totals.get(key)
                if total is None:
                    totals[key] = [r, g, b, 1]
                else:
                    total[0] += r
                    total[1] += g
                    total[2] += b
                    total[3] += 1
        if not counts:
            return None
        key, count = counts.most_common(1)[0]
        if count < 20:
            return None
        red, green, blue, total = totals[key]
        return (round(red / total), round(green / total), round(blue / total))

    def _assert_colour(self, got, want, message):
        self.assertIsNotNone(got, message)
        for channel, (actual, expected) in enumerate(zip(got, want)):
            self.assertAlmostEqual(actual, expected, delta=18,
                                   msg=f"{message}: {got} != {want} (channel {channel})")

    # ------------------------------------------------------------------ tests
    def test_real_alpha_unicode_and_premultiplied_edges(self):
        surface = AlphaSurface(640, 240, "Microsoft YaHei UI", 32)
        try:
            surface.draw("透明字幕：中文 English 123", "日本語の原文")
            pixels = surface.pixels()
            alpha = pixels[3::4]
            self.assertGreater(alpha.count(0), 640 * 240 * 0.7)
            self.assertGreater(alpha.count(255), 100)
            self.assertGreater(sum(0 < value < 255 for value in alpha), 100)
            self.assertTrue(all(pixels[i] <= pixels[(i // 4) * 4 + 3]
                                for i in range(len(pixels)) if i % 4 != 3))
            surface.draw("")
            self.assertEqual(surface.pixels(), b"\0" * (640 * 240 * 4))
        finally:
            surface.close()

    def test_every_colour_style_renders_three_lines(self):
        """Every option must treat all three lines the same way.

        Past lines keep the fill hue in a darker shade: white turns grey, a
        member colour turns into its darker version.  The newest line gets the
        full colour.  The band gradient is checked separately: one complete
        ramp per line.
        """
        for label, colour in overlay_style.OVERLAY_COLOR_OPTIONS:
            with self.subTest(style=label):
                mode = overlay_style.color_style(colour)
                outline = overlay_style.hex_to_rgb(overlay_style.outline_color(colour))
                surface = AlphaSurface(680, 260, "Microsoft YaHei", 32, colour)
                try:
                    surface.draw(THREE_LINES, "")
                    self.assertEqual(surface.mode, mode)
                    pixels = surface.pixels()
                    width, height = surface.width, surface.height
                    bands = self._bands(pixels, width, height)
                    self.assertEqual(len(bands), 3, f"{label}: {bands}")
                    self.assertGreater(pixels[3::4].count(255), 500, label)
                    for index, (first, last) in enumerate(bands):
                        fill = self._band_fill(pixels, width, first, last, exclude=(outline,))
                        if index == 2:
                            want = colour if mode == "light" else "#FFFFFF"
                        else:
                            want = overlay_style.fill_color(colour, history=True)
                        self._assert_colour(fill, overlay_style.hex_to_rgb(want),
                                            f"{label} line {index + 1}")
                finally:
                    surface.close()

        with self.subTest(style=overlay_style.GRADIENT_LABEL):
            surface = AlphaSurface(680, 260, "Microsoft YaHei", 32, "#FFFFFF", gradient=True)
            try:
                surface.draw(THREE_LINES, "")
                self.assertTrue(surface.gradient_mode)
                self._assert_one_ramp_per_line(surface, expected_lines=3)
            finally:
                surface.close()

    def _row_tint(self, pixels, width, y):
        """Median blue-minus-red of the glyph fill on one row."""
        values = []
        for x in range(width):
            index = (y * width + x) * 4
            b, g, r, a = pixels[index:index + 4]
            if a < 200 or max(r, g, b) < 120 or max(r, g, b) - min(r, g, b) < 40:
                continue
            values.append(b - r)
        if len(values) < 5:
            return None
        values.sort()
        return values[len(values) // 2]

    def _assert_one_ramp_per_line(self, surface, expected_lines=None):
        pixels = surface.pixels()
        width, height = surface.width, surface.height
        bands = self._bands(pixels, width, height)
        if expected_lines is not None:
            self.assertEqual(len(bands), expected_lines, bands)
        for first, last in bands:
            tints = [(y, tint) for y in range(first, last + 1)
                     if (tint := self._row_tint(pixels, width, y)) is not None]
            self.assertGreater(len(tints), 10, f"line at {first} has no fill")
            head = sorted(t for _, t in tints[:3])[1]
            tail = sorted(t for _, t in tints[-3:])[1]
            self.assertLess(head, -50, f"line at {first} does not start pink: {tints[:3]}")
            self.assertGreater(tail, 60, f"line at {first} does not end azure: {tints[-3:]}")
            # One pink-to-blue ramp per line: a repeated ramp would drop the
            # tint back towards pink inside the glyph and leave a hard seam.
            # The last two rows are anti-aliased against the outline, so they
            # are exempt from the monotonic check.
            peak = -10_000
            for y, tint in tints[:-2]:
                self.assertGreaterEqual(
                    tint, peak - 100,
                    f"line at {first} repeats the ramp at y={y} ({peak} -> {tint})")
                peak = max(peak, tint)

    def test_band_gradient_restarts_on_every_line(self):
        surface = AlphaSurface(720, 320, "Microsoft YaHei", 34, "#FFFFFF", gradient=True)
        try:
            surface.draw("梦想无限大！\n夢は、限りなく大きく！\n第 3 首歌，4:32 开始，OK！", "")
            self._assert_one_ramp_per_line(surface, expected_lines=3)
        finally:
            surface.close()

    def test_wrapped_paragraph_gets_one_ramp_per_visual_line(self):
        # One long paragraph must wrap into several visual lines, each with its
        # own pink-to-azure ramp (this is what broke while a sentence refreshed).
        surface = AlphaSurface(640, 320, "Microsoft YaHei", 30, "#FFFFFF", gradient=True)
        try:
            surface.draw(
                "快快快先生、葱先生、狗神先生悠先生，诶，快伊快伊先生、"
                "葱先生、犬神先生、由乃小姐，拜托了", "")
            self._assert_one_ramp_per_line(surface)
            self.assertGreater(len(surface.wrap("快快快先生、葱先生", surface.font, 200.0)), 1)
        finally:
            surface.close()

    def test_single_character_line_is_folded_into_the_newest_line(self):
        # Three paragraphs, the middle one just a full stop: it must not take a
        # row of its own - it is carried onto the newest line.
        surface = AlphaSurface(680, 260, "Microsoft YaHei", 32, "#FFFFFF")
        try:
            surface.draw("第一行旧字幕内容\n。\n第三行新字幕", "")
            pixels = surface.pixels()
            bands = self._bands(pixels, surface.width, surface.height)
            self.assertEqual(len(bands), 2, bands)
        finally:
            surface.close()

    def test_unit_layout_shows_four_rows_with_one_ramp_per_row(self):
        # Five units, four rows: the oldest unit is dropped whole and every
        # visible row keeps its own complete pink-to-azure ramp.
        surface = AlphaSurface(980, 280, "Microsoft YaHei", 40, "#FFFFFF",
                               gradient=True, rows=4)
        units = [
            {"key": "a", "text": "第一句旧字幕", "final": True},
            {"key": "b", "text": "第二句旧字幕", "final": True},
            {"key": "c", "text": "第三句旧字幕", "final": True},
            {"key": "d", "text": "第四句旧字幕", "final": True},
            {"key": "e", "text": "最新一句新字幕", "final": False},
        ]
        try:
            surface.draw("", "", units=units)
            self._assert_one_ramp_per_line(surface, expected_lines=4)
        finally:
            surface.close()

    def test_unit_layout_solid_style_dims_history_units(self):
        colour = "#FFEE55"
        outline = overlay_style.hex_to_rgb(overlay_style.outline_color(colour))
        surface = AlphaSurface(680, 260, "Microsoft YaHei", 32, colour, rows=2)
        try:
            surface.draw("", "", units=[{"key": "a", "text": "旧的一行字幕"},
                                        {"key": "b", "text": "新的一行字幕"}])
            pixels = surface.pixels()
            bands = self._bands(pixels, surface.width, surface.height)
            self.assertEqual(len(bands), 2, bands)
            history = self._band_fill(pixels, surface.width, *bands[0], exclude=(outline,))
            newest = self._band_fill(pixels, surface.width, *bands[1], exclude=(outline,))
            self._assert_colour(history, overlay_style.hex_to_rgb(
                overlay_style.fill_color(colour, history=True)), "history unit fill")
            self._assert_colour(newest, overlay_style.hex_to_rgb(colour), "newest unit fill")
        finally:
            surface.close()

    def test_unit_revision_replaces_text_without_moving_rows(self):
        surface = AlphaSurface(720, 300, "Microsoft YaHei", 32, "#FFFFFF",
                               gradient=True, rows=3)
        before_units = [{"key": "a", "text": "第一句翻译内容"},
                        {"key": "b", "text": "第二句翻译内容"},
                        {"key": "c", "text": "第三句翻译内容"}]
        try:
            surface.draw("", "", units=before_units)
            before = self._bands(surface.pixels(), surface.width, surface.height)
            after_units = [{"key": "a", "text": "第一句翻译内容"},
                           {"key": "b", "text": "第二句翻译内容"},
                           {"key": "c", "text": "第三句翻译更新"}]
            surface.draw("", "", units=after_units)
            after = self._bands(surface.pixels(), surface.width, surface.height)
            self.assertEqual(before, after)
        finally:
            surface.close()

    def test_native_window_is_enumerable_and_accepts_per_pixel_alpha(self):
        root = Tk()
        surface = None
        try:
            root.overrideredirect(True)
            root.title("Live Interpreter Subtitles")
            root.geometry("640x240+20+20")
            hwnd = make_capturable(root)
            surface = AlphaSurface(640, 240, "Microsoft YaHei UI", 32)
            surface.draw("真正透明的字幕")
            surface.present(hwnd, 20, 20)
            root.update()
            style = surface.user.GetWindowLongPtrW(hwnd, -20)
            self.assertFalse(style & 0x80)  # Not WS_EX_TOOLWINDOW.
            self.assertTrue(style & 0x40000)  # WS_EX_APPWINDOW.
            self.assertTrue(style & 0x80000)  # WS_EX_LAYERED for actual alpha.
            self.assertFalse(surface.user.GetWindowLongPtrW(hwnd, -16) & 0x40000000)
        finally:
            root.destroy()
            if surface:
                surface.close()


if __name__ == "__main__":
    unittest.main()
