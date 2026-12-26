"""Unit and integration tests for macOS native frontend/backend support."""
from __future__ import annotations

import os
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

import alpha_subtitle_window
import launcher_settings
import live_interpreter as live
import overlay_style


ROOT = Path(__file__).resolve().parent


@unittest.skipUnless(sys.platform == "darwin", "macOS-only tests")
class MacOSSupportTests(unittest.TestCase):
    def test_app_data_dir_uses_application_support(self):
        data_dir = launcher_settings.app_data_dir()
        self.assertEqual(data_dir.name, "LiveInterpreter")
        self.assertEqual(data_dir.parent.name, "Application Support")

    def test_keychain_api_key_roundtrip_and_no_plaintext(self):
        account = f"unittest_key_{os.getpid()}"
        try:
            token = launcher_settings.protect_api_key("sk-mac-unit-test-secret", account=account)
            self.assertEqual(token, f"keychain:{account}")
            self.assertEqual(launcher_settings.unprotect_api_key(token), "sk-mac-unit-test-secret")
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "settings.json"
                with self.assertRaises(ValueError):
                    launcher_settings.save(path, {"aliyun_api_key": "sk-plaintext"})
                launcher_settings.save(path, {"api_key_dpapi": token})
                loaded = launcher_settings.load(path)
                self.assertEqual(loaded["api_key_dpapi"], token)
                self.assertNotIn("sk-mac-unit-test-secret", path.read_text(encoding="utf-8"))
        finally:
            launcher_settings.protect_api_key("", account=account)

    def test_overlay_style_macos_font_resolution(self):
        self.assertEqual(overlay_style.resolve_font_for_platform("Microsoft YaHei"), "PingFang SC")
        self.assertEqual(overlay_style.resolve_font_for_platform("SimHei"), "Heiti SC")
        self.assertEqual(overlay_style.resolve_font_for_platform("苹方（推荐）"), "PingFang SC")
        self.assertEqual(overlay_style.resolve_font_for_platform("冬青黑体"), "Hiragino Sans GB")
        opts = overlay_style.platform_font_options()
        self.assertEqual(opts[0][1], "PingFang SC")

    def test_avfoundation_spec_resolution(self):
        with mock.patch.object(live, "_list_avfoundation_audio_devices",
                               return_value=[("0", "BlackHole 2ch"), ("1", "MacBook Air麦克风")]):
            self.assertEqual(live._resolve_avfoundation_audio_spec("BlackHole 2ch"), ":0")
            self.assertEqual(live._resolve_avfoundation_audio_spec("[1] MacBook Air麦克风"), ":1")
            self.assertEqual(live._resolve_avfoundation_audio_spec(":2"), ":2")
            self.assertEqual(live._resolve_avfoundation_audio_spec("1"), ":1")

    def test_loopback_uses_macos_process_audio_system_flag(self):
        with mock.patch.object(live.subprocess, "Popen") as popen:
            popen.return_value = mock.Mock()
            with mock.patch.object(live, "_process_audio_helper", return_value=Path(__file__)):
                live.start_pcm_audio_capture(live.LOOPBACK_DEVICE)
        args = popen.call_args.args[0]
        self.assertIn("--system", args)

    def test_process_audio_binary_list_contract(self):
        helper = ROOT / "tools" / "ProcessAudio"
        if not helper.is_file():
            self.skipTest("tools/ProcessAudio not built")
        proc = subprocess.run([str(helper), "--list"], capture_output=True, text=True, timeout=5)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = [line for line in proc.stdout.splitlines() if line.strip()]
        self.assertGreater(len(lines), 0)
        for line in lines[:10]:
            parts = line.split("\t")
            self.assertEqual(len(parts), 4, f"Bad TSV row: {line!r}")
            self.assertTrue(parts[0].isdigit())
            self.assertTrue(parts[1].isdigit())

    def test_subtitle_overlay_snapshot_has_true_alpha_transparency(self):
        helper = alpha_subtitle_window._macos_overlay_helper()
        if not helper.is_file():
            self.skipTest("tools/SubtitleOverlay not built")
        with tempfile.TemporaryDirectory() as tmp:
            out_png = Path(tmp) / "snap.png"
            proc = subprocess.run(
                [
                    str(helper),
                    "--preview",
                    "--geometry", "640x180+0+0",
                    "--font-size", "28",
                    "--style", "gradient",
                    "--opacity", "0",
                    "--render-snapshot", str(out_png),
                ],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue(out_png.is_file())
            data = out_png.read_bytes()
            w, h, _bd, color_type = struct.unpack(">IIBB", data[16:26])
            self.assertEqual(color_type, 6)  # RGBA
            pos = 8
            idat = bytearray()
            while pos < len(data):
                length = struct.unpack(">I", data[pos:pos + 4])[0]
                ctype = data[pos + 4:pos + 8]
                if ctype == b"IDAT":
                    idat.extend(data[pos + 8:pos + 8 + length])
                pos += 12 + length
            raw = zlib.decompress(bytes(idat))
            stride = w * 4 + 1
            # Top-left corner must be completely transparent (Alpha = 0)
            self.assertEqual(tuple(raw[1:5]), (0, 0, 0, 0))
            # Subtitle glyphs must render non-zero opaque pixels
            opaque = sum(
                1 for y in range(0, h, 4) for x in range(0, w, 4)
                if raw[y * stride + 1 + x * 4 + 3] > 200
            )
            self.assertGreater(opaque, 50)


if __name__ == "__main__":
    unittest.main()
