import argparse
import json
import threading
import tempfile
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from pathlib import Path

import overlay_style
import subtitle_appearance
from live_interpreter import BrowserAudioInput, BrowserVisualInput, State, make_handler


class EdgeAudioInputTest(unittest.TestCase):
    def setUp(self) -> None:
        self.audio = BrowserAudioInput()
        self.temporary = tempfile.TemporaryDirectory()
        self.visual = BrowserVisualInput(Path(self.temporary.name) / "frame.jpg", True)
        self.state = State()
        self.stop_event = threading.Event()
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            make_handler(self.state, self.audio, self.stop_event, self.visual),
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.temporary.cleanup()

    def post(self, path: str, body: bytes = b"", authorized: bool = True) -> int:
        headers = {"X-Live-Interpreter": "edge-extension"} if authorized else {}
        request = urllib.request.Request(self.base_url + path, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request) as response:
                return response.status
        except urllib.error.HTTPError as error:
            return error.code

    def test_authorized_pcm_lifecycle(self) -> None:
        self.state.upsert_event("old", source="old", translated="旧字幕", final=True)
        self.assertEqual(self.post("/audio/start"), 204)
        self.assertEqual(self.state.snapshot()["events"], [])
        frame = b"\x01\x00\x02\x00"
        self.assertEqual(self.post("/audio", frame), 204)
        self.assertEqual(self.audio.read(0.01), frame)
        self.assertEqual(self.post("/audio/stop"), 204)
        self.assertEqual(self.post("/audio", frame), 409)

    def test_rejects_web_page_posts(self) -> None:
        self.assertEqual(self.post("/audio/start", authorized=False), 403)

    def test_shutdown_signals_backend(self) -> None:
        self.assertEqual(self.post("/shutdown"), 204)
        self.assertTrue(self.stop_event.is_set())

    def test_transparent_source_shares_subtitles_without_debug_or_audio(self) -> None:
        self.state.upsert_event("sentence", source="こんにちは", translated="你好", final=True)
        with urllib.request.urlopen(self.base_url + "/overlay") as response:
            page = response.read().decode("utf-8")
        self.assertIn("background:transparent", page)
        self.assertNotIn("<header>", page)
        self.assertNotIn("等待识别结果", page)
        self.assertIn("translation.textContent", page)
        # Regression: /overlay must render the 3-layer outline stack (outer dark rim +
        # 2*theme member accent + un-stroked fill) and never clobber caption background.
        self.assertIn("rim-layer", page)
        self.assertIn("accent-layer", page)
        self.assertIn("fill-layer", page)
        self.assertIn("line-bg-layer", page)
        self.assertIn("line-ink-stack", page)
        self.assertIn("--li-history-opacity", page)
        self.assertIn("data.units", page)
        self.assertIn("2 * (themeW + rimW)", page)
        self.assertIn("2 * themeW", page)
        self.assertNotIn("translation.style.background=''", page)
        with urllib.request.urlopen(self.base_url + "/overlay-state") as response:
            data = json.load(response)
        self.assertEqual(data["text"], "你好")
        self.assertEqual(data["units"], ["你好"])
        self.assertEqual(data["history_transparency"], 0)
        self.assertEqual(data["source"], "こんにちは")
        self.assertEqual(data["font_size"], 32)
        self.assertEqual(data["color"], "#FFFFFF")
        self.assertEqual(data["stroke"], "#08080C")
        self.assertEqual(data["style"], "default")
        self.assertFalse(data["gradient"])
        self.assertIn("appearance", data)
        self.assertIn("caption_background", data["appearance"])
        self.state.clear_events()
        with urllib.request.urlopen(self.base_url + "/overlay-state") as response:
            self.assertEqual(json.load(response)["text"], "")

    def test_overlay_state_and_events_track_live_member_color_changes(self) -> None:
        """Regression: 律/藤都子/由乃 live switches must update /overlay-state and /events."""
        with tempfile.TemporaryDirectory() as tmp:
            app_path = Path(tmp) / subtitle_appearance.FILENAME
            overlay_args = argparse.Namespace(
                work_dir=Path(tmp),
                appearance_file=str(app_path),
                overlay_color="#FFFFFF",
                overlay_style="solid",
                overlay_font="PingFang SC",
                overlay_font_size=32,
                overlay_hold_seconds=8,
                overlay_show_source=False,
                overlay_live_events=3,
                overlay_live_max_events=6,
                overlay_live_max_chars=360,
                audio_device="",
            )
            state = State()
            state.upsert_event("s1", source="テスト", translated="测试字幕", final=True)
            server = ThreadingHTTPServer(
                ("127.0.0.1", 0),
                make_handler(state, BrowserAudioInput(), threading.Event(), None, overlay_args),
            )
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_port}"
            try:
                for label, hex_color in (("律", "#4477CC"), ("藤都子", "#9977CC"), ("由乃", "#EE5577")):
                    with self.subTest(member=label):
                        subtitle_appearance.save(app_path, {
                            "overlay_color": hex_color,
                            "overlay_style": "solid",
                            "overlay_font_size": 38,
                            "outline_percent": 100,
                            "caption_opacity": 0,
                        })
                        with urllib.request.urlopen(base + "/overlay-state") as resp:
                            ov = json.load(resp)
                        with urllib.request.urlopen(base + "/events") as resp:
                            ev = json.load(resp)
                        theme_w, rim_w = overlay_style.outline_widths(38)
                        for payload in (ov, ev["appearance"]):
                            self.assertEqual(payload["style"], "normal")
                            self.assertEqual(payload["color"], "#FFFFFF")
                            self.assertEqual(payload["stroke"], hex_color)
                            self.assertEqual(payload["outer_rim"], "#08080C")
                            self.assertTrue(payload["has_accent"])
                            self.assertFalse(payload["gradient"])
                            self.assertEqual(payload["font_size"], 38)
                            self.assertAlmostEqual(payload["accent_stroke_width"], round(2 * theme_w, 2), places=2)
                            self.assertAlmostEqual(payload["outer_stroke_width"], round(2 * (theme_w + rim_w), 2), places=2)

                # Switch live to gradient with custom history_ink and history_transparency.
                subtitle_appearance.save(app_path, {
                    "overlay_color": "#EE5577",
                    "overlay_style": "gradient",
                    "overlay_font_size": 42,
                    "history_ink": "#88CCFF",
                    "history_transparency": 65,
                    "caption_opacity": 0,
                })
                with urllib.request.urlopen(base + "/overlay-state") as resp:
                    ov_grad = json.load(resp)
                self.assertTrue(ov_grad["gradient"])
                self.assertFalse(ov_grad["history_gradient"])
                self.assertEqual(ov_grad["history_color"], "#88CCFF")
                self.assertEqual(ov_grad["history_transparency"], 65)
                self.assertFalse(ov_grad["has_accent"])
                self.assertEqual(ov_grad["stroke"], "#08080C")
                self.assertEqual(ov_grad["accent_stroke_width"], 0.0)
                self.assertEqual(ov_grad["font_size"], 42)
            finally:
                server.shutdown()
                server.server_close()

    def test_visual_frame_is_written_after_capture_starts(self) -> None:
        frame = b"\xff\xd8visual-jpeg\xff\xd9"
        self.assertEqual(self.post("/audio/start"), 204)
        self.assertEqual(self.post("/visual", frame), 204)
        self.assertEqual(self.visual.path.read_bytes(), frame)
        self.assertEqual(self.post("/visual", b"not-jpeg"), 415)


if __name__ == "__main__":
    unittest.main()
