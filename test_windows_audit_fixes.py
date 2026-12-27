import argparse
import json
import os
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import alpha_subtitle_window
import asr_fallback
import live_interpreter
import pronunciation_evidence
import session_config
import session_supervisor
import subtitle_appearance


class WindowsAuditRegressionTests(unittest.TestCase):
    def test_live_appearance_survives_transient_windows_read_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / subtitle_appearance.FILENAME
            subtitle_appearance.save(path, {"caption_opacity": 42, "overlay_font_size": 40})
            live = subtitle_appearance.LiveAppearance(path)
            first = live.refresh()
            self.assertEqual(first["caption_opacity"], 42)
            self.assertEqual(first["overlay_font_size"], 40)
            rev = live.revision

            # Simulate file change followed by transient WinError 5 sharing violation.
            subtitle_appearance.save(path, {"caption_opacity": 88, "overlay_font_size": 44})
            with mock.patch.object(Path, "read_text", side_effect=PermissionError("WinError 5")):
                kept = live.refresh()
            # Must keep previous good settings and NOT wedge at DEFAULTS or commit key.
            self.assertEqual(kept["caption_opacity"], 42)
            self.assertEqual(kept["overlay_font_size"], 40)
            self.assertEqual(live.revision, rev)

            # Next poll succeeds cleanly and picks up the new settings.
            recovered = live.refresh()
            self.assertEqual(recovered["caption_opacity"], 88)
            self.assertEqual(recovered["overlay_font_size"], 44)
            self.assertEqual(live.revision, rev + 1)

    def test_save_retries_transient_permission_error_and_cleans_tmp(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / subtitle_appearance.FILENAME
            calls = {"n": 0}
            real_replace = os.replace

            def flaky_replace(src, dst):
                calls["n"] += 1
                if calls["n"] < 3:
                    raise PermissionError("busy")
                return real_replace(src, dst)

            with mock.patch("os.replace", side_effect=flaky_replace):
                subtitle_appearance.save(path, {"caption_opacity": 55})
            self.assertEqual(calls["n"], 3)
            self.assertEqual(subtitle_appearance.load(path)["caption_opacity"], 55)
            self.assertEqual(list(Path(tmp).glob("*.tmp")), [])

    def test_empty_work_dir_resolves_to_runtime_not_cwd(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"LIVE_INTERPRETER_WORK_DIR": tmp}):
                args = live_interpreter.parse_args(["--work-dir", ""])
            self.assertEqual(args.work_dir, Path(tmp))

        norm = session_config.normalize({"work_dir": ""})
        cmd = session_supervisor.build_child_command(norm, include_hotwords=False)
        idx = cmd.index("--work-dir")
        self.assertTrue(cmd[idx + 1].strip())
        self.assertNotEqual(cmd[idx + 1], "")

    def test_session_config_normalizes_invalid_port(self):
        self.assertEqual(session_config.normalize({"port": ""}).settings["port"], "8765")
        self.assertEqual(session_config.normalize({"port": "abc"}).settings["port"], "8765")
        self.assertEqual(session_config.normalize({"port": "99999"}).settings["port"], "8765")
        self.assertEqual(session_config.normalize({"port": "9001"}).settings["port"], "9001")

    def test_classify_log_level_does_not_flag_usage_summary_as_error(self):
        usage_line = (
            'Qwen ASR 3.1 + deepseek-v4.1-flash-1214 usage: '
            '{"event": "usage_summary", "core_decision_errors": 0, "translation_failures": 0}'
        )
        self.assertEqual(session_supervisor._classify_log_level(usage_line), "info")
        self.assertEqual(
            session_supervisor._classify_log_level("Qwen ASR 3.1 final 1: 这里提到失败也没事"),
            "info",
        )
        self.assertEqual(
            session_supervisor._classify_log_level("ERROR: DashScope HTTP 401 unauthorized"),
            "error",
        )

    def test_preset_by_label_handles_legacy_emoji_and_hex(self):
        ritsu = session_supervisor._preset_by_label("🟦 律")
        self.assertEqual(ritsu["id"], "ritsu")
        yuno = session_supervisor._preset_by_label("#EE5577")
        self.assertEqual(yuno["id"], "yuno")

    def test_overlay_state_caps_units_to_overlay_rows(self):
        state = live_interpreter.State()
        for i in range(12):
            state.upsert_event(f"s{i}", source=f"テスト{i}", translated=f"字幕行{i}", final=True)
        overlay_args = argparse.Namespace(
            work_dir=Path(tempfile.gettempdir()),
            overlay_rows=4,
            overlay_hold_seconds=30,
            overlay_live_max_chars=1500,
        )
        server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            live_interpreter.make_handler(state, live_interpreter.BrowserAudioInput(), threading.Event(), None, overlay_args),
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/overlay-state") as resp:
                data = json.load(resp)
            self.assertLessEqual(len(data["units"]), 4)
            self.assertEqual(data["units"][-1], "字幕行11")
        finally:
            server.shutdown()
            server.server_close()

    def test_alpha_format_geometry_and_dpi_scaling(self):
        self.assertEqual(
            alpha_subtitle_window._format_geometry((1350, 260, 45, 620)),
            "1350x260+45+620",
        )
        self.assertEqual(
            alpha_subtitle_window._scale_geometry((1350, 260, 45, 620), 2.0),
            (2700, 520, 90, 1240),
        )

    def test_kanji_surface_returns_empty_reading_evidence(self):
        table = {"律": ("りつ",), "由乃": ("ゆの",)}
        ev = pronunciation_evidence.evidence_for("由乃", table)
        self.assertIsNone(ev.best_name)
        ev_kana = pronunciation_evidence.evidence_for("ゆの", table)
        self.assertEqual(ev_kana.best_name, "由乃")

    def test_paraformer_backup_write_catches_closed_pipe_value_error(self):
        class _ClosedStdin:
            def write(self, _data):
                raise ValueError("write to closed file")

        class _Proc:
            stdin = _ClosedStdin()
            def poll(self):
                return None

        backup = asr_fallback.ParaformerBackup(argparse.Namespace(), lambda _e: None, work_dir=Path("."))
        backup.proc = _Proc()
        backup.active = True
        self.assertFalse(backup._write(b"\x00\x01" * 160))
        self.assertFalse(backup.active)

    def test_show_source_defaults_true_and_live_toggles_overlay_state(self):
        # Default must show Japanese + Chinese together across schema & appearance.
        self.assertTrue(session_config.default_settings()["overlay_show_source"])
        self.assertTrue(subtitle_appearance.DEFAULTS["overlay_show_source"])
        self.assertTrue(subtitle_appearance.normalize({})["overlay_show_source"])
        argv_default = session_config.build_backend_argv(
            session_config.normalize({}), audio_arg="__wasapi_loopback__"
        )
        self.assertIn("--overlay-show-source", argv_default)
        argv_off = session_config.build_backend_argv(
            session_config.normalize({"overlay_show_source": False}),
            audio_arg="__wasapi_loopback__",
        )
        self.assertIn("--overlay-hide-source", argv_off)

        # Live toggling via subtitle-appearance.json immediately hides/shows source on /overlay-state.
        with tempfile.TemporaryDirectory() as tmp:
            app_file = Path(tmp) / subtitle_appearance.FILENAME
            subtitle_appearance.save(app_file, {"overlay_show_source": True})
            state = live_interpreter.State()
            state.upsert_event("s1", source="今日は配信ありがとう！", translated="今天谢谢大家来看直播！", final=True)
            overlay_args = argparse.Namespace(
                work_dir=Path(tmp),
                appearance_file=str(app_file),
                overlay_rows=4,
                overlay_hold_seconds=30,
                overlay_live_max_chars=1500,
                overlay_show_source=True,
            )
            server = ThreadingHTTPServer(
                ("127.0.0.1", 0),
                live_interpreter.make_handler(
                    state, live_interpreter.BrowserAudioInput(), threading.Event(), None, overlay_args
                ),
            )
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/overlay-state") as resp:
                    on_data = json.load(resp)
                self.assertEqual(on_data["source"], "今日は配信ありがとう！")
                self.assertTrue(on_data["appearance"]["show_source"])

                subtitle_appearance.save(app_file, {"overlay_show_source": False})
                with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/overlay-state") as resp:
                    off_data = json.load(resp)
                self.assertEqual(off_data["source"], "")
                self.assertFalse(off_data["appearance"]["show_source"])
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
