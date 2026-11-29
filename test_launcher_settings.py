import gc
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from tkinter import Tk
import unittest
from unittest import mock

import launcher_settings as settings
import live_interpreter_launcher as launcher
import overlay_style


@unittest.skipUnless(os.name == "nt", "Windows DPAPI settings")
class LauncherSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)

    def make_app(self, devices=None):
        root = Tk()
        root.withdraw()
        with mock.patch.object(launcher, "Tk", return_value=root), \
                mock.patch.object(launcher, "hotword_memory_path", return_value=self.directory / "hotwords.json"), \
                mock.patch.object(launcher, "list_audio_devices", return_value=devices or [launcher.EDGE_TAB_LABEL, launcher.LOOPBACK_LABEL]):
            app = launcher.Launcher()
        self.addCleanup(self.dispose, root)
        return app

    @staticmethod
    def dispose(root):
        try:
            for callback in root.tk.call("after", "info"):
                root.after_cancel(callback)
            root.destroy()
        except Exception:
            pass
        gc.collect()

    def test_dpapi_round_trip_and_plaintext_never_written(self):
        secret = "test-api-key-仅用于测试"
        encrypted = settings.protect_api_key(secret)
        self.assertNotIn(secret, encrypted)
        self.assertEqual(settings.unprotect_api_key(encrypted), secret)
        with self.assertRaises(ValueError):
            settings.save(self.directory / "unsafe.json", {"aliyun_api_key": secret})

    def test_all_configurations_survive_closing_and_reopening(self):
        first = self.make_app()
        strings = {name: getattr(first, name).get() for name in launcher.STRING_SETTINGS}
        strings.update(audio_device=launcher.LOOPBACK_LABEL, source_language="en", target_language="Chinese",
                       asr_engine="qwen3.1-audio", mt_model="qwen-mt-flash", aliyun_workspace_id="ws-test",
                       aliyun_region="singapore", gummy_max_end_silence="900", chunk_seconds="2",
                       overlay_geometry="1000x300+30+40", overlay_font_size="29", overlay_hold_seconds="12",
                       port="8877", overlay_mode="直播透明窗口（免抠像）", work_dir=str(self.directory / "runtime"))
        for name, value in strings.items():
            getattr(first, name).set(value)
        booleans = {name: bool(getattr(first, name).get()) for name in launcher.BOOL_SETTINGS}
        booleans.update(overlay_enabled=False, overlay_show_source=True, translate_enabled=False, visual_enabled=False)
        for name, value in booleans.items():
            getattr(first, name).set(value)
        secret = "test-key-never-call-a-model"
        first.aliyun_api_key.set(secret)
        first.on_close()  # Flush pending edits even before the debounce timer fires.
        raw = (self.directory / "settings.json").read_text(encoding="utf-8")
        self.assertNotIn(secret, raw)
        second = self.make_app()
        self.assertEqual(second.aliyun_api_key.get(), secret)
        for name, value in {**strings, **booleans}.items():
            self.assertEqual(getattr(second, name).get(), value, name)
        self.assertIsNone(second.process)

    def test_idle_autosave_and_clearing_key_are_persistent(self):
        app = self.make_app()
        app.aliyun_api_key.set("temporary-test-key")
        app.overlay_font_size.set("33")
        deadline = time.monotonic() + 2
        while not app.settings_path.exists() and time.monotonic() < deadline:
            app.root.update()
            time.sleep(0.01)
        self.assertTrue(app.settings_path.exists())
        self.assertEqual(settings.load(app.settings_path)["overlay_font_size"], "33")
        app.aliyun_api_key.set("")
        self.assertTrue(app.save_settings())
        reopened = self.make_app()
        self.assertEqual(reopened.aliyun_api_key.get(), "")

    def test_default_overlay_mode_is_alpha(self):
        app = self.make_app()
        self.assertEqual(app.overlay_mode.get(), "直播透明窗口（免抠像）")
        settings.save(self.directory / "settings.json", {
            "settings_version": 4,
            "overlay_mode": "桌面透明悬浮窗",
        })
        migrated = self.make_app()
        self.assertEqual(migrated.overlay_mode.get(), "直播透明窗口（免抠像）")

    def test_subtitle_colour_options_and_gradient(self):
        app = self.make_app()
        labels = tuple(app.color_combo["values"])
        self.assertEqual(labels[-1], "梦限大（渐变）")
        self.assertTrue(hasattr(app, "color_swatch"))

        app.overlay_color.set("阿拉蕾")
        with mock.patch.object(launcher, "ENV_PYTHON", Path(sys.executable)):
            command = app.command()
        self.assertEqual(command[command.index("--overlay-color") + 1], "#FFEE55")
        self.assertEqual(command[command.index("--overlay-style") + 1], "solid")

        app.overlay_color.set("梦限大（渐变）")
        with mock.patch.object(launcher, "ENV_PYTHON", Path(sys.executable)):
            command = app.command()
        self.assertEqual(command[command.index("--overlay-color") + 1], "#FFFFFF")
        self.assertEqual(command[command.index("--overlay-style") + 1], "gradient")

    def test_overlay_font_default_and_round_trip(self):
        app = self.make_app()
        self.assertEqual(app.overlay_font.get(), overlay_style.DEFAULT_FONT_LABEL)
        app.overlay_font.set("黑体（原方案）")
        self.assertTrue(app.save_settings())
        reopened = self.make_app()
        self.assertEqual(reopened.overlay_font.get(), "黑体（原方案）")
        with mock.patch.object(launcher, "ENV_PYTHON", Path(sys.executable)):
            command = reopened.command()
        self.assertEqual(command[command.index("--overlay-font") + 1], "SimHei")

    def test_hotword_group_defaults_and_command(self):
        app = self.make_app()
        labels = [check.cget("text") for check in app.hotword_group_checks]
        self.assertEqual(labels, ["梦限大通用", "邦多利其他", "家庭成员（如妈妈町）"])
        self.assertTrue(app.hotword_mewtype.get())
        self.assertFalse(app.hotword_bangdream.get())
        self.assertFalse(app.hotword_family.get())
        self.assertEqual(str(app.hotword_check_button.cget("state")), "disabled")

        app.hotword_bangdream.set(True)
        with mock.patch.object(launcher, "ENV_PYTHON", Path(sys.executable)):
            command = app.command()
        path = Path(command[command.index("--hotwords") + 1])
        text = path.read_text(encoding="utf-8")
        self.assertIn("仲町あられ", text)
        self.assertIn("高松燈", text)
        self.assertIn("Poppin'Party", text)
        self.assertIn("武士道", text)
        self.assertNotIn("ママまち", text)

        app.hotword_mewtype.set(False)
        app.hotword_bangdream.set(False)
        app.hotword_family.set(True)
        with mock.patch.object(launcher, "ENV_PYTHON", Path(sys.executable)):
            command = app.command()
        family_path = Path(command[command.index("--hotwords") + 1])
        family_text = family_path.read_text(encoding="utf-8")
        self.assertIn("ママまち", family_text)
        self.assertNotIn("仲町あられ", family_text)

        app.hotword_family.set(False)
        with mock.patch.object(launcher, "ENV_PYTHON", Path(sys.executable)):
            command = app.command()
        empty_path = Path(command[command.index("--hotwords") + 1])
        empty_text = empty_path.read_text(encoding="utf-8")
        self.assertNotIn("仲町あられ", empty_text)
        self.assertNotIn("ママまち", empty_text)

        app.hotwords.set(str(self.directory / "external.txt"))
        app.update_hotword_group_state()
        self.assertTrue(all(str(check.cget("state")) == "disabled"
                            for check in app.hotword_group_checks))
        self.assertIn("外部热词表", app.hotword_group_note.cget("text"))
        self.assertEqual(str(app.hotword_check_button.cget("state")), "normal")
        app.hotwords.set("")
        app.update_hotword_group_state()
        self.assertTrue(all(str(check.cget("state")) == "normal"
                            for check in app.hotword_group_checks))

    def test_unreadable_key_preserved_when_other_fields_change(self):
        path = self.directory / "settings.json"
        settings.save(path, {"overlay_font_size": "28", "api_key_dpapi": "dpapi:bad-ciphertext"})
        app = self.make_app()
        self.assertEqual(app.overlay_font_size.get(), "28")
        self.assertEqual(app.aliyun_api_key.get(), "")
        app.overlay_hold_seconds.set("15")
        self.assertTrue(app.save_settings())
        self.assertEqual(settings.load(path)["api_key_dpapi"], "dpapi:bad-ciphertext")
        app.aliyun_api_key.set("")  # Explicitly clearing it must also clear the old encrypted blob.
        self.assertTrue(app.save_settings())
        self.assertEqual(settings.load(path)["api_key_dpapi"], "")

    def test_failed_write_preserves_previous_file_and_missing_device_falls_back(self):
        path = self.directory / "settings.json"
        settings.save(path, {"audio_device": "removed microphone", "overlay_font_size": "26"})
        previous = path.read_bytes()
        app = self.make_app()
        self.assertEqual(app.audio_device.get(), launcher.LOOPBACK_LABEL)
        app.overlay_font_size.set("30")
        with mock.patch.object(settings.os, "replace", side_effect=OSError("simulated write failure")):
            self.assertFalse(app.save_settings())
        self.assertEqual(path.read_bytes(), previous)
        self.assertTrue(app.save_settings())


if __name__ == "__main__":
    unittest.main()
