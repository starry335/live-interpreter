import unittest

import overlay_style


class OverlayStyleTests(unittest.TestCase):
    def test_member_order_and_defaults(self):
        labels = [label for label, _ in overlay_style.OVERLAY_COLOR_OPTIONS]
        self.assertEqual(labels, [
            "默认（白色）", "阿拉蕾", "藤都子",
            "野乃花", "由乃", "律",
        ])
        self.assertEqual(overlay_style.normalize(overlay_style.DEFAULT_LABEL), "#FFFFFF")
        self.assertEqual(overlay_style.normalize("arale"), "#FFEE55")
        self.assertEqual(overlay_style.normalize("#ffbbcc"), "#FFBBCC")
        self.assertEqual(overlay_style.normalize("not-a-colour"), "#FFFFFF")
        self.assertEqual(overlay_style.color_label("🟨 阿拉蕾"), "阿拉蕾")

    def test_font_options_and_normalisation(self):
        labels = [label for label, _ in overlay_style.OVERLAY_FONT_OPTIONS]
        self.assertEqual(labels, ["微软雅黑（推荐）", "黑体（原方案）"])
        self.assertEqual(overlay_style.normalize_font("微软雅黑（推荐）"), "Microsoft YaHei")
        self.assertEqual(overlay_style.normalize_font("黑体（原方案）"), "SimHei")
        self.assertEqual(overlay_style.normalize_font("microsoft jhenghei"), "Microsoft YaHei")
        # An unknown value falls back to the platform's first family: asserting a
        # Windows family here made macOS render with a substituted face.
        self.assertEqual(overlay_style.normalize_font("unknown"),
                         overlay_style.platform_font_options()[0][1])
        self.assertEqual(overlay_style.normalize_font(""),
                         overlay_style.platform_font_options()[0][1])
        # Both platforms' labels resolve regardless of where the code runs, so a
        # settings file carried between machines keeps its font.
        self.assertEqual(overlay_style.normalize_font("苹方（推荐）"), "PingFang SC")
        self.assertEqual(overlay_style.normalize_font("冬青黑体"), "Hiragino Sans GB")

    def test_colour_styles(self):
        self.assertEqual(overlay_style.color_style("#FFFFFF"), "default")
        self.assertEqual(overlay_style.color_style("#FFEE55"), "light")
        self.assertEqual(overlay_style.color_style("#FFBBCC"), "light")
        self.assertEqual(overlay_style.color_style("#9977CC"), "normal")
        self.assertEqual(overlay_style.outline_color("#FFFFFF"), "#08080C")
        self.assertEqual(overlay_style.outline_color("#FFEE55"), "#08080C")
        self.assertEqual(overlay_style.outline_color("#9977CC"), "#9977CC")
        self.assertEqual(overlay_style.fill_color("#FFFFFF"), "#FFFFFF")
        self.assertEqual(overlay_style.fill_color("#FFEE55"), "#FFEE55")
        self.assertEqual(overlay_style.fill_color("#9977CC"), "#FFFFFF")
        # Past lines are the same hue in a darker shade: white turns grey and a
        # member colour turns into its darker version.
        self.assertEqual(overlay_style.fill_color("#FFFFFF", history=True), "#9E9E9E")
        self.assertEqual(overlay_style.fill_color("#9977CC", history=True), "#9E9E9E")
        self.assertEqual(overlay_style.fill_color("#FFEE55", history=True), "#9E9334")
        self.assertEqual(overlay_style.GRADIENT_LABEL, "梦限大（渐变）")

    def test_gradient_uses_the_official_band_colours(self):
        self.assertEqual(overlay_style.GRADIENT_START, "#FF7788")
        self.assertEqual(overlay_style.GRADIENT_END, "#0AAAF0")
        self.assertEqual(overlay_style.gradient_color(0.0), "#FF7788")
        self.assertEqual(overlay_style.gradient_color(1.0), "#0AAAF0")
        self.assertEqual(overlay_style.gradient_color(-3), "#FF7788")
        self.assertEqual(overlay_style.gradient_color(9), "#0AAAF0")
        # The pink holds through the upper third and the turn-over sits at the
        # middle, so the upper half stays pink instead of turning blue.
        self.assertEqual(overlay_style.gradient_color(0.15), "#FF7788")
        self.assertEqual(overlay_style.gradient_color(0.30), "#FF7788")
        self.assertEqual(overlay_style.gradient_color(0.50), "#BB7DA3")
        pink_half = overlay_style.gradient_color(0.40)
        self.assertGreater(int(pink_half[1:3], 16), int(pink_half[5:7], 16))
        blue_half = overlay_style.gradient_color(0.80)
        self.assertGreater(int(blue_half[5:7], 16), int(blue_half[1:3], 16))

    def test_outline_widths_follow_the_02_sample(self):
        theme, rim = overlay_style.outline_widths(38)
        self.assertAlmostEqual(theme, 2.0, places=2)
        self.assertAlmostEqual(rim, 1.0, places=2)
        small_theme, small_rim = overlay_style.outline_widths(15)
        self.assertGreaterEqual(small_theme, 1.0)
        self.assertGreaterEqual(small_rim, 0.5)

    def test_ring_offsets_are_round(self):
        offsets = overlay_style.ring_offsets(4.0, 16)
        self.assertEqual(len(offsets), 16)
        self.assertTrue(all(abs((x * x + y * y) ** 0.5 - 4.0) < 1e-9 for x, y in offsets))
        self.assertAlmostEqual(offsets[0][0], 4.0)
        self.assertEqual(overlay_style.ring_offsets(0), [(0.0, 0.0)])


if __name__ == "__main__":
    unittest.main()
