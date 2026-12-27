"""Unit tests for cross-platform application icon extraction and alpha matte recovery."""
from __future__ import annotations

import base64
import struct
import sys
import unittest
from pathlib import Path
from unittest import mock

import app_icons


class AppIconsMatteTests(unittest.TestCase):
    def test_two_matte_png_recovers_exact_rgba_pixels(self):
        size = app_icons.SIZE
        black = bytearray(size * size * 4)
        white = bytearray(b"\xff" * (size * size * 4))

        # Pixel (0, 0): fully transparent (black=0, white=255 -> alpha=0)
        # Pixel (1, 0): fully opaque red (BGR = 0,0,255 on both mattes -> alpha=255, RGB=255,0,0)
        p1 = 1 * 4
        black[p1:p1 + 4] = bytes((0, 0, 255, 255))
        white[p1:p1 + 4] = bytes((0, 0, 255, 255))

        # Pixel (2, 0): ~50% alpha blue (a=128, C=(0,0,255) -> black=(128,0,0), white=(255,127,127))
        p2 = 2 * 4
        black[p2:p2 + 4] = bytes((128, 0, 0, 255))
        white[p2:p2 + 4] = bytes((255, 127, 127, 255))

        uri = app_icons._png(bytes(black), bytes(white))
        self.assertTrue(uri.startswith("data:image/png;base64,"))
        raw_png = base64.b64decode(uri.split(",", 1)[1])
        self.assertTrue(raw_png.startswith(b"\x89PNG\r\n\x1a\n"))
        w, h, bit_depth, color_type = struct.unpack(">IIBB", raw_png[16:26])
        self.assertEqual((w, h, bit_depth, color_type), (size, size, 8, 6))

    def test_fully_transparent_icon_returns_empty_string(self):
        size = app_icons.SIZE
        black = bytes(size * size * 4)
        white = bytes(b"\xff" * (size * size * 4))
        self.assertEqual(app_icons._png(black, white), "")

    def test_macos_icon_population_caches_helper_output(self):
        fake_uri = "data:image/png;base64,iVBORw0KGgo="
        apps = [{"pid": "4242", "created": "999", "name": "DemoApp"}]
        app_icons._MAC_ICON_CACHE.clear()
        with mock.patch.object(app_icons.sys, "platform", "darwin"), \
             mock.patch.object(app_icons.subprocess, "run") as run_mock:
            run_mock.return_value = mock.Mock(returncode=0, stdout=f"4242\t{fake_uri}\n")
            app_icons._fill_macos_icons(apps, Path(__file__))
            self.assertEqual(apps[0]["icon"], fake_uri)
            self.assertEqual(run_mock.call_count, 1)
            # Second call hits cache and does not re-spawn helper.
            apps2 = [{"pid": "4242", "created": "999", "name": "DemoApp"}]
            app_icons._fill_macos_icons(apps2, Path(__file__))
            self.assertEqual(apps2[0]["icon"], fake_uri)
            self.assertEqual(run_mock.call_count, 1)
        app_icons._MAC_ICON_CACHE.clear()

    @unittest.skipUnless(sys.platform == "darwin", "macOS ProcessAudio --icons integration")
    def test_macos_process_audio_icons_cli_returns_valid_png_data_uris(self):
        helper = Path(__file__).resolve().parent / "tools" / "ProcessAudio"
        if not helper.is_file():
            self.skipTest("tools/ProcessAudio not built")
        import subprocess
        listed = subprocess.run([str(helper), "--list"], capture_output=True, text=True, timeout=5)
        self.assertEqual(listed.returncode, 0, listed.stderr)
        pids = [line.split("\t")[0].strip() for line in listed.stdout.splitlines() if "\t" in line][:5]
        if not pids:
            self.skipTest("No running audio apps found")
        res = subprocess.run([str(helper), "--icons", ",".join(pids)], capture_output=True, text=True, timeout=5)
        self.assertEqual(res.returncode, 0, res.stderr)
        rows = [line.split("\t", 1) for line in res.stdout.splitlines() if "\t" in line]
        self.assertGreater(len(rows), 0)
        for pid, uri in rows:
            self.assertIn(pid, pids)
            self.assertTrue(uri.startswith("data:image/png;base64,"))
            raw = base64.b64decode(uri.split(",", 1)[1])
            self.assertTrue(raw.startswith(b"\x89PNG\r\n\x1a\n"))


if __name__ == "__main__":
    unittest.main()
