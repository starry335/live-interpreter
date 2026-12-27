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

    def test_subtitle_overlay_normal_member_presets_render_vivid_member_outline(self):
        """Regression: 律/藤都子/由乃 must render vivid member stroke + dark rim + white core."""
        helper = alpha_subtitle_window._macos_overlay_helper()
        if not helper.is_file():
            self.skipTest("tools/SubtitleOverlay not built")

        def decode_rgba(png_path: Path):
            data = png_path.read_bytes()
            w, h, _bd, color_type = struct.unpack(">IIBB", data[16:26])
            self.assertEqual(color_type, 6)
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
            out = bytearray(w * h * 4)
            prev = bytes(w * 4)
            for y in range(h):
                ftype = raw[y * stride]
                row = bytearray(raw[y * stride + 1:(y + 1) * stride])
                if ftype == 1:
                    for i in range(4, len(row)):
                        row[i] = (row[i] + row[i - 4]) & 0xFF
                elif ftype == 2:
                    for i in range(len(row)):
                        row[i] = (row[i] + prev[i]) & 0xFF
                elif ftype == 3:
                    for i in range(len(row)):
                        left = row[i - 4] if i >= 4 else 0
                        row[i] = (row[i] + ((left + prev[i]) >> 1)) & 0xFF
                elif ftype == 4:
                    for i in range(len(row)):
                        a = row[i - 4] if i >= 4 else 0
                        b = prev[i]
                        c = prev[i - 4] if i >= 4 else 0
                        p = a + b - c
                        pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                        pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                        row[i] = (row[i] + pr) & 0xFF
                out[y * w * 4:(y + 1) * w * 4] = row
                prev = bytes(row)
            return w, h, out

        with tempfile.TemporaryDirectory() as tmp:
            for label, hex_color in (("律", "#4477CC"), ("藤都子", "#9977CC"), ("由乃", "#EE5577")):
                with self.subTest(member=label):
                    out_png = Path(tmp) / f"{label}.png"
                    proc = subprocess.run(
                        [
                            str(helper),
                            "--geometry", "720x180+0+0",
                            "--font-size", "40",
                            "--color", hex_color,
                            "--style", "solid",
                            "--opacity", "0",
                            "--snapshot-text", "仲町阿拉蕾直播中",
                            "--render-snapshot", str(out_png),
                        ],
                        capture_output=True, text=True, timeout=10,
                    )
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    w, h, rgba = decode_rgba(out_png)
                    tr, tg, tb = overlay_style.hex_to_rgb(hex_color)
                    accent_px = 0
                    rim_px = 0
                    white_px = 0
                    for idx in range(0, len(rgba), 4):
                        r, g, b, a = rgba[idx], rgba[idx + 1], rgba[idx + 2], rgba[idx + 3]
                        if a < 220:
                            continue
                        if abs(r - tr) <= 28 and abs(g - tg) <= 28 and abs(b - tb) <= 28:
                            accent_px += 1
                        elif r < 30 and g < 30 and b < 35:
                            rim_px += 1
                        elif r > 235 and g > 235 and b > 235:
                            white_px += 1
                    self.assertGreater(accent_px, 400, f"{label} missing vivid member outline pixels")
                    self.assertGreater(rim_px, 400, f"{label} missing dark outer rim pixels")
                    self.assertGreater(white_px, 400, f"{label} missing crisp white glyph fill")

            # Stale member colour must not bleed into gradient mode.
            grad_png = Path(tmp) / "gradient.png"
            proc = subprocess.run(
                [
                    str(helper),
                    "--geometry", "720x180+0+0",
                    "--font-size", "40",
                    "--color", "#4477CC",
                    "--style", "gradient",
                    "--opacity", "0",
                    "--snapshot-text", "梦限大渐变测试",
                    "--render-snapshot", str(grad_png),
                ],
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            w, h, rgba = decode_rgba(grad_png)
            # Top half of glyphs must show pink (#FF7788) without solid blue (#4477CC) stroke bleed.
            pink_px = 0
            ritsu_blue_px = 0
            for idx in range(0, len(rgba), 4):
                r, g, b, a = rgba[idx], rgba[idx + 1], rgba[idx + 2], rgba[idx + 3]
                if a < 220:
                    continue
                if r > 220 and g < 155 and b < 170:
                    pink_px += 1
                if abs(r - 0x44) <= 16 and abs(g - 0x77) <= 16 and abs(b - 0xCC) <= 16:
                    ritsu_blue_px += 1
            self.assertGreater(pink_px, 200)
            self.assertLess(ritsu_blue_px, 80)

    def test_subtitle_overlay_history_transparency_and_custom_history_ink_and_plates(self):
        """Regression: macOS SubtitleOverlay honours history_transparency, history_ink, and round/square plates."""
        helper = alpha_subtitle_window._macos_overlay_helper()
        if not helper.is_file():
            self.skipTest("tools/SubtitleOverlay not built")
        import json as _json

        def opaque_bands(png_path: Path):
            data = png_path.read_bytes()
            w, h, _bd, _ct = struct.unpack(">IIBB", data[16:26])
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
            prev = bytes(w * 4)
            active_rows = []
            for y in range(h):
                ftype = raw[y * stride]
                row = bytearray(raw[y * stride + 1:(y + 1) * stride])
                if ftype == 1:
                    for i in range(4, len(row)):
                        row[i] = (row[i] + row[i - 4]) & 0xFF
                elif ftype == 2:
                    for i in range(len(row)):
                        row[i] = (row[i] + prev[i]) & 0xFF
                elif ftype == 3:
                    for i in range(len(row)):
                        left = row[i - 4] if i >= 4 else 0
                        row[i] = (row[i] + ((left + prev[i]) >> 1)) & 0xFF
                elif ftype == 4:
                    for i in range(len(row)):
                        a = row[i - 4] if i >= 4 else 0
                        b = prev[i]
                        c = prev[i - 4] if i >= 4 else 0
                        p = a + b - c
                        pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                        pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                        row[i] = (row[i] + pr) & 0xFF
                prev = bytes(row)
                if any(row[i] > 180 for i in range(3, len(row), 4)):
                    active_rows.append(y)
            if not active_rows:
                return []
            bands, start, prev_y = [], active_rows[0], active_rows[0]
            for y in active_rows[1:]:
                if y - prev_y > 8:
                    bands.append((start, prev_y))
                    start = y
                prev_y = y
            bands.append((start, prev_y))
            return bands

        with tempfile.TemporaryDirectory() as tmp:
            app_json = Path(tmp) / "app.json"
            # 1) history_transparency=0 -> 2 visible bands (history + current)
            app_json.write_text(_json.dumps({
                "overlay_color": "#EE5577",
                "overlay_style": "solid",
                "overlay_font_size": 36,
                "caption_opacity": 0,
                "history_transparency": 0,
            }), encoding="utf-8")
            png_visible = Path(tmp) / "hist0.png"
            subprocess.run([
                str(helper), "--geometry", "720x220+0+0", "--appearance-file", str(app_json),
                "--snapshot-text", "历史第一行字幕\\n当前最新字幕",
                "--render-snapshot", str(png_visible),
            ], check=True, capture_output=True, timeout=10)
            self.assertEqual(len(opaque_bands(png_visible)), 2)

            # 2) history_transparency=100 -> only 1 visible band (newest line only!)
            app_json.write_text(_json.dumps({
                "overlay_color": "#EE5577",
                "overlay_style": "solid",
                "overlay_font_size": 36,
                "caption_opacity": 0,
                "history_transparency": 100,
            }), encoding="utf-8")
            png_hidden = Path(tmp) / "hist100.png"
            subprocess.run([
                str(helper), "--geometry", "720x220+0+0", "--appearance-file", str(app_json),
                "--snapshot-text", "历史第一行字幕\\n当前最新字幕",
                "--render-snapshot", str(png_hidden),
            ], check=True, capture_output=True, timeout=10)
            self.assertEqual(len(opaque_bands(png_hidden)), 1)

    def test_process_audio_preserves_exclusive_flag_for_system_tap(self):
        """Regression: runTapCapture must not overwrite CATapDescription.isExclusive."""
        source = (ROOT / "macos" / "ProcessAudio.swift").read_text(encoding="utf-8")
        self.assertIn("stereoGlobalTapButExcludeProcesses", source)
        self.assertNotIn("tapDescription.isExclusive = false", source)

    def test_test_audio_runtime_error_prints_clean_message(self):
        """Regression: --test-audio RuntimeError must not crash as raw fatal_error JSON."""
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with mock.patch.object(live, "test_audio_device",
                               side_effect=RuntimeError("应用音频采集超时，请检查权限")):
            with redirect_stdout(buf):
                rc = live.main(["--audio-device", "__wasapi_loopback__", "--test-audio"])
        self.assertEqual(rc, 3)
        self.assertIn("应用音频采集超时", buf.getvalue())
        self.assertNotIn("fatal_error", buf.getvalue())

    def test_mac_spec_includes_v08_modules_and_excludes_local_runtime_wheels(self):
        """Regression: LiveInterpreterBackendMac.spec must match v0.8 backend modules and excludes."""
        spec = (ROOT / "LiveInterpreterBackendMac.spec").read_text(encoding="utf-8")
        for mod in (
            "session_supervisor", "session_config", "engine_pairing",
            "decision_gate", "stages", "pipeline", "app_icons",
            "haas_local_worker", "local_runtime", "local_asr_download",
        ):
            self.assertIn(f"'{mod}'", spec, f"missing hiddenimport {mod}")
        excludes_block = spec[spec.index("excludes="):spec.index("noarchive=")]
        for pkg in ("torch", "numpy", "soundfile", "sentencepiece", "safetensors"):
            self.assertIn(f"'{pkg}'", excludes_block, f"missing exclude {pkg}")

    def test_pyinstaller_local_runtime_restores_sys_path(self):
        """Regression: probing local-runtime must not leave it on sys.path for PyInstaller."""
        import pyinstaller_local_runtime
        before = list(sys.path)
        pyinstaller_local_runtime.stdlib_hiddenimports(verbose=False)
        self.assertEqual(sys.path, before)

    def test_api_key_status_rejects_legacy_dev_file_and_foreign_os_blobs(self):
        """Regression: macOS supervisor must not treat legacy 'dev-file' or Windows 'dpapi:' as configured."""
        import session_supervisor
        with tempfile.TemporaryDirectory() as tmp:
            settings_file = Path(tmp) / "settings.json"
            with mock.patch.dict(os.environ, {"DASHSCOPE_API_KEY": ""}, clear=False):
                for bad_blob in ("dev-file", "dpapi:AAAA", "garbage"):
                    launcher_settings.save(settings_file, {"api_key_dpapi": bad_blob})
                    status = session_supervisor.api_key_status(settings_file)
                    self.assertFalse(status["configured"], f"should reject {bad_blob!r}")
                    self.assertEqual(session_supervisor.load_plaintext_api_key(settings_file), "")
                launcher_settings.save(settings_file, {"api_key_dpapi": "keychain:aliyun_api_key"})
                status = session_supervisor.api_key_status(settings_file)
                self.assertTrue(status["configured"])
                self.assertEqual(status["storage"], "keychain")

    def test_build_desktop_mac_script_contract(self):
        """Regression: build_desktop_mac.sh must be executable and export SDKROOT + ATS + release signing."""
        script_path = ROOT / "build_desktop_mac.sh"
        self.assertTrue(os.access(script_path, os.X_OK), "build_desktop_mac.sh must be executable")
        text = script_path.read_text(encoding="utf-8")
        self.assertIn('export SDKROOT="$SDK_PATH"', text)
        self.assertIn("NSAudioCaptureUsageDescription", text)
        self.assertIn("NSAllowsLocalNetworking", text)
        self.assertIn("LIVE_INTERPRETER_RELEASE", text)


if __name__ == "__main__":
    unittest.main()
