import json
import tempfile
import unittest
from pathlib import Path

import subtitle_appearance


class SubtitleAppearanceTests(unittest.TestCase):
    def test_normalize_defaults_and_clamps(self):
        data = subtitle_appearance.normalize({
            "caption_background": "#123abc",
            "caption_align": "right",
            "caption_presentation": "lines",
            "caption_corners": "square",
            "caption_opacity": 999,
            "caption_spacing": -99,
            "caption_width": 999,
            "caption_ink": "#abcdef",
            "overlay_font_size": 2,
            "overlay_hold_seconds": 99,
        })
        self.assertEqual(data["caption_background"], "#123ABC")
        self.assertEqual(data["caption_align"], "right")
        self.assertEqual(data["caption_presentation"], "lines")
        self.assertEqual(data["caption_corners"], "square")
        self.assertEqual(data["caption_opacity"], 100)
        self.assertEqual(data["caption_spacing"], -4)
        self.assertEqual(data["caption_width"], 180)
        self.assertEqual(data["caption_ink"], "#ABCDEF")
        self.assertEqual(data["overlay_font_size"], 15)
        self.assertEqual(data["overlay_hold_seconds"], 30)

    def test_invalid_values_fall_back(self):
        data = subtitle_appearance.normalize({
            "caption_background": "red",
            "caption_align": "diagonal",
            "caption_presentation": "x",
            "caption_corners": "x",
            "caption_opacity": "nan",
        })
        self.assertEqual(data["caption_background"], "#1A1A1E")
        self.assertEqual(data["caption_align"], "center")
        self.assertEqual(data["caption_presentation"], "card")
        self.assertEqual(data["caption_corners"], "round")
        self.assertEqual(data["caption_opacity"], 78)

    def test_save_load_and_live_revision(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "subtitle-appearance.json"
            subtitle_appearance.save(path, {"caption_align": "left",
                                            "caption_opacity": 30})
            loaded = subtitle_appearance.load(path)
            self.assertEqual(loaded["caption_align"], "left")
            self.assertEqual(loaded["caption_opacity"], 30)
            live = subtitle_appearance.LiveAppearance(path)
            first = live.refresh()
            self.assertEqual(first["caption_align"], "left")
            revision = live.revision
            subtitle_appearance.save(path, {"caption_align": "right"})
            second = live.refresh()
            self.assertEqual(second["caption_align"], "right")
            self.assertGreater(live.revision, revision)

    def test_missing_file_is_defaults(self):
        defaults = subtitle_appearance.load(Path(r"C:\definitely\not\there.json"))
        self.assertEqual(defaults, subtitle_appearance.DEFAULTS)


if __name__ == "__main__":
    unittest.main()
