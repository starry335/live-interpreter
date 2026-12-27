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
        # Past lines keep the same hue in a darker shade: Arale uses the tuned
        # warm gold #B8AA2E, Nonoka dims gently at 0.82, white dims at 0.62.
        self.assertEqual(overlay_style.fill_color("#FFFFFF", history=True), "#9E9E9E")
        self.assertEqual(overlay_style.fill_color("#9977CC", history=True), "#9E9E9E")
        self.assertEqual(overlay_style.fill_color("#FFEE55", history=True), "#B8AA2E")
        self.assertEqual(overlay_style.fill_color("#FFBBCC", history=True), "#D199A7")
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

    def test_resolve_overlay_appearance_for_all_presets(self):
        # Normal-mode members (律 / 藤都子 / 由乃) carry member colour in the 2*theme accent stroke.
        for label, expected_hex in (("律", "#4477CC"), ("藤都子", "#9977CC"), ("由乃", "#EE5577")):
            with self.subTest(member=label):
                resolved = overlay_style.resolve_overlay_appearance(
                    {"overlay_color": expected_hex, "overlay_style": "solid",
                     "overlay_font_size": 38, "outline_percent": 100},
                )
                self.assertEqual(resolved["theme"], expected_hex)
                self.assertEqual(resolved["style"], "normal")
                self.assertFalse(resolved["gradient"])
                self.assertTrue(resolved["has_accent"])
                self.assertEqual(resolved["color"], "#FFFFFF")
                self.assertEqual(resolved["stroke"], expected_hex)
                self.assertEqual(resolved["outer_rim"], "#08080C")
                theme_w, rim_w = overlay_style.outline_widths(38)
                self.assertAlmostEqual(resolved["accent_stroke_width"], round(2 * theme_w, 2), places=2)
                self.assertAlmostEqual(resolved["outer_stroke_width"], round(2 * (theme_w + rim_w), 2), places=2)
                self.assertGreater(resolved["outer_stroke_width"], resolved["accent_stroke_width"])

        # Light-mode members (阿拉蕾 / 野乃花) carry member colour in fill with dark rim only.
        for label, expected_hex in (("阿拉蕾", "#FFEE55"), ("野乃花", "#FFBBCC")):
            with self.subTest(member=label):
                resolved = overlay_style.resolve_overlay_appearance(
                    {"overlay_color": expected_hex, "overlay_style": "solid", "overlay_font_size": 38},
                )
                self.assertEqual(resolved["style"], "light")
                self.assertFalse(resolved["has_accent"])
                self.assertEqual(resolved["color"], expected_hex)
                self.assertEqual(resolved["stroke"], "#08080C")
                self.assertEqual(resolved["accent_stroke_width"], 0.0)

        # Gradient suppresses member accent even if overlay_color holds a stale normal hex.
        grad = overlay_style.resolve_overlay_appearance(
            {"overlay_color": "#EE5577", "overlay_style": "gradient", "overlay_font_size": 38},
        )
        self.assertTrue(grad["gradient"])
        self.assertFalse(grad["has_accent"])
        self.assertEqual(grad["stroke"], "#08080C")
        self.assertEqual(grad["accent_stroke_width"], 0.0)

        # outline_percent scales both strokes; 0 disables them cleanly.
        thick = overlay_style.resolve_overlay_appearance(
            {"overlay_color": "#4477CC", "overlay_font_size": 38, "outline_percent": 200},
        )
        self.assertAlmostEqual(thick["accent_stroke_width"], 8.0, places=1)
        self.assertAlmostEqual(thick["outer_stroke_width"], 12.0, places=1)
        off = overlay_style.resolve_overlay_appearance(
            {"overlay_color": "#4477CC", "overlay_font_size": 38, "outline_percent": 0},
        )
        self.assertEqual(off["accent_stroke_width"], 0.0)
        self.assertEqual(off["outer_stroke_width"], 0.0)

        # Custom outline_color replaces dark rim and disables member accent; partial explicit_keys keep fallbacks.
        custom = overlay_style.resolve_overlay_appearance(
            {"overlay_color": "#EE5577", "outline_color": "#112233", "caption_ink": "#F0F0F0",
             "overlay_font_size": 15},
            explicit_keys=frozenset({"overlay_color", "outline_color", "caption_ink"}),
            fallback_font_size=40,
            default_opacity=0,
        )
        self.assertTrue(custom["custom_outline"])
        self.assertFalse(custom["has_accent"])
        self.assertEqual(custom["outer_rim"], "#112233")
        self.assertEqual(custom["stroke"], "#112233")
        self.assertEqual(custom["color"], "#F0F0F0")
        self.assertEqual(custom["font_size"], 40)
        self.assertEqual(custom["caption_opacity"], 0)

        # Independent history_ink and history_transparency work with gradient & solid modes.
        grad_custom = overlay_style.resolve_overlay_appearance(
            {"overlay_color": "#FFFFFF", "overlay_style": "gradient",
             "caption_ink": "#12AB34", "history_ink": "", "history_transparency": 45},
        )
        self.assertFalse(grad_custom["gradient"])
        self.assertTrue(grad_custom["history_gradient"])
        self.assertEqual(grad_custom["color"], "#12AB34")
        self.assertEqual(grad_custom["history_transparency"], 45)

        hist_override = overlay_style.resolve_overlay_appearance(
            {"overlay_color": "#FFEE55", "overlay_style": "solid",
             "history_ink": "#AA8800", "history_transparency": 180},
        )
        self.assertEqual(hist_override["history_color"], "#AA8800")
        self.assertEqual(hist_override["history_transparency"], 100)


if __name__ == "__main__":
    unittest.main()
