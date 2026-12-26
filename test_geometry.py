import unittest

from live_interpreter import widen_overlay_geometry


class WidenGeometryTests(unittest.TestCase):
    def test_widens_20_percent_and_keeps_center(self):
        width, height, x, y = widen_overlay_geometry(980, 280, 409, 435,
                                                     scale=1.2, screen_width=1920)
        self.assertEqual(width, 1176)
        self.assertEqual(height, 280)
        self.assertEqual(x, 311)
        self.assertEqual(y, 435)

    def test_clamps_to_screen(self):
        width, _, x, _ = widen_overlay_geometry(980, 280, 900, 0,
                                               scale=1.2, screen_width=1920)
        self.assertEqual(width, 1176)
        self.assertGreaterEqual(x, 0)
        self.assertLessEqual(x + width, 1920)

    def test_negative_virtual_desktop_keeps_left_monitor_position(self):
        width, _, x, _ = widen_overlay_geometry(
            980, 280, -1500, 0, scale=1.2, screen_width=3840, screen_x=-1920)
        self.assertEqual(width, 1176)
        self.assertGreaterEqual(x, -1920)
        self.assertLessEqual(x + width, 1920)

    def test_widens_25_percent_and_caps_to_monitor_width(self):
        width, height, x, y = widen_overlay_geometry(
            1080, 260, 180, 620, scale=1.25, screen_width=1920)
        self.assertEqual((width, height, x, y), (1350, 260, 45, 620))
        # Narrow laptop display must not overflow monitor bounds.
        clamped_w, _, clamped_x, _ = widen_overlay_geometry(
            1200, 260, 80, 620, scale=1.25, screen_width=1366)
        self.assertEqual(clamped_w, 1326)
        self.assertGreaterEqual(clamped_x, 0)
        self.assertLessEqual(clamped_x + clamped_w, 1366)


if __name__ == "__main__":
    unittest.main()
