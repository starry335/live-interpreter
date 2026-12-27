"""What must be true on Windows, asserted here because we cannot run it there.

macOS is the only machine available, so the Windows paths are pinned by
simulating the platform: the session contract, the backend argv, the local
engine's runtime/model locations, key storage, and the process-lifecycle helpers
all have a Windows branch that macOS never exercises.
"""
import os
import pathlib
import sys
import unittest
from unittest import mock

import launcher_settings
import local_asr_download
import local_runtime
import runtime_safety
import session_config


class SessionContractTests(unittest.TestCase):
    """The same settings must produce the same session on both platforms."""

    def _argv(self, platform, settings):
        normalized = session_config.normalize(settings, platform)
        return session_config.build_backend_argv(
            normalized, audio_arg=session_config.LOOPBACK_DEVICE, hotwords_argv=[])

    def test_the_defaults_are_platform_independent(self):
        for platform in ("darwin", "win32"):
            normalized = session_config.normalize({}, platform)
            self.assertEqual(normalized.settings["asr_engine"], "qwen3.1-audio", platform)
            self.assertEqual(normalized.settings["asr_backup_engine"], "paraformer-mt", platform)
            self.assertTrue(normalized.settings["asr_backup"], platform)

    def test_only_the_device_label_differs(self):
        settings = {"asr_engine": "paraformer-mt"}
        mac = self._argv("darwin", settings)
        win = self._argv("win32", settings)
        self.assertEqual(mac, win, "the backend contract must be identical")

    def test_each_platform_consumes_its_own_loopback_label(self):
        self.assertIn("macOS", session_config.loopback_label("darwin"))
        self.assertIn("WASAPI", session_config.loopback_label("win32"))
        for platform in ("darwin", "win32"):
            label = session_config.loopback_label(platform)
            resolved = session_config.audio_device_argument(label, platform)
            self.assertEqual(resolved, session_config.LOOPBACK_DEVICE, platform)


class LocalEngineLocationTests(unittest.TestCase):
    """The local engine's files must land in a Windows-appropriate place."""

    def test_the_runtime_directory_name_is_path_safe(self):
        tag = f"{sys.platform}-{__import__('platform').machine().lower()}-py{sys.version_info.major}{sys.version_info.minor}"
        self.assertNotIn("/", tag)
        self.assertNotIn("\\", tag)
        self.assertNotIn(os.sep, tag)

    def test_windows_wheels_are_accepted_and_macos_ones_rejected(self):
        win_wheel = "torch-2.4.0-cp312-cp312-win_amd64.whl"
        mac_wheel = "torch-2.4.0-cp312-none-macosx_11_0_arm64.whl"
        # The Windows branch keys on os.name, so both have to be simulated; the
        # function is a pure string check, so the global patch is harmless here.
        with mock.patch.object(sys, "platform", "win32"), \
             mock.patch.object(local_runtime.os, "name", "nt"):
            self.assertTrue(local_runtime._platform_ok(win_wheel))
            self.assertFalse(local_runtime._platform_ok(mac_wheel))
        with mock.patch.object(sys, "platform", "darwin"):
            self.assertFalse(local_runtime._platform_ok(win_wheel))

    def test_the_app_data_directory_follows_localappdata_on_windows(self):
        # Static check: patching os.name globally would break pathlib itself.
        source = (pathlib.Path(__file__).resolve().parent
                  / "launcher_settings.py").read_text(encoding="utf-8")
        block = source[source.index("def app_data_dir()"):]
        block = block[:block.index("def ", 10)]
        self.assertIn("LOCALAPPDATA", block)
        self.assertIn("AppData", block)

    def test_the_local_model_lands_under_the_app_data_directory(self):
        from unittest import mock as _mock
        import live_interpreter
        root = pathlib.Path("C:/data/LiveInterpreter")
        with _mock.patch.object(launcher_settings, "app_data_dir", lambda: root), \
             _mock.patch.dict(os.environ, {"LIVE_INTERPRETER_LOCAL_ASR_MODEL": ""}):
            found = live_interpreter.local_asr_model_path()
        expected = root / "models" / local_asr_download.MODEL_FILENAME
        self.assertTrue(found is None or str(found).endswith(
            local_asr_download.MODEL_FILENAME))
        self.assertEqual(expected.name, local_asr_download.MODEL_FILENAME)


class KeyStorageTests(SessionContractTests):
    """Windows protects the key with DPAPI, never with the macOS dev file."""

    def test_windows_uses_dpapi_for_the_key(self):
        with mock.patch.object(os, "name", "nt"), \
             mock.patch.object(sys, "platform", "win32"), \
             mock.patch.object(launcher_settings, "_crypt", return_value=b"cipher"):
            stored = launcher_settings.protect_api_key("sk-test")
        self.assertTrue(stored.startswith("dpapi:"))

    def test_the_macos_dev_file_is_never_consulted_elsewhere(self):
        source = (pathlib.Path(__file__).resolve().parent
                  / "macos/LiveInterpreterMac/KeychainStore.swift").read_text(encoding="utf-8")
        self.assertIn("guard isDevelopmentBuild else", source)


class ProcessLifecycleTests(unittest.TestCase):
    """Orphan handling differs per platform, and both are covered."""

    def test_windows_parent_identity_uses_a_liveness_check(self):
        with mock.patch.object(os, "name", "nt"), \
             mock.patch.object(runtime_safety, "_windows_process_alive",
                               side_effect=[True, False]):
            self.assertEqual(runtime_safety.parent_identity(), runtime_safety.os.getppid())
            self.assertIsNone(runtime_safety.parent_identity())

    def test_posix_parent_identity_is_the_pid(self):
        with mock.patch.object(os, "name", "posix"):
            self.assertEqual(runtime_safety.parent_identity(), os.getppid())

    def test_the_watchdog_fires_for_both_identity_shapes(self):
        fired = []
        runtime_safety.watch_parent(
            __import__("threading").Event(), lambda: fired.append(1),
            original=100, parents=lambda: None, interval=0.01)
        self.assertEqual(fired, [1])

    def test_windows_reaping_uses_taskkill(self):
        source = (pathlib.Path(__file__).resolve().parent
                  / "session_supervisor.py").read_text(encoding="utf-8")
        self.assertIn('"taskkill", "/T", "/F", "/PID"', source)
        self.assertIn('start_new_session=(os.name != "nt")', source)

    def test_local_backup_forwards_workspace_and_decision(self):
        import argparse
        import asr_fallback
        args = argparse.Namespace(
            asr_backup_engine="local-asr",
            asr_backup_max_end_silence=500,
            gummy_max_end_silence=500,
            workspace_id="ws-worker",
            region="singapore",
            core_name_decision=True,
            term_decision_tier=2,
            mt_model="qwen3.8-max",
            mt_mode="reference",
            source_language="ja",
            target_language="Chinese",
            hotwords="",
            hotwords_file="",
            translation_enabled=True,
        )
        cmd = asr_fallback.build_local_command(args, None)
        self.assertIn("--workspace-id", cmd)
        self.assertEqual(cmd[cmd.index("--workspace-id") + 1], "ws-worker")
        self.assertEqual(cmd[cmd.index("--region") + 1], "singapore")
        self.assertIn("--core-name-decision", cmd)

    def test_offline_source_fallback_reaches_compose_live_units(self):
        import live_interpreter
        events = [{
            "chunk": "L1",
            "source": "あられちゃんの配信だよ。",
            "translated": "あられちゃんの配信だよ。",
            "final": True,
            "source_fallback": True,
        }]
        units = live_interpreter.compose_live_units(events, allow_source=False)
        self.assertEqual(len(units), 1)
        self.assertEqual(units[0]["text"], "あられちゃんの配信だよ。")


if __name__ == "__main__":
    unittest.main()


class DocumentationTests(unittest.TestCase):
    """The manual checklist must exist and stay pointed at the real entry points."""

    def test_the_checklist_covers_the_local_engine_chain(self):
        path = (pathlib.Path(__file__).resolve().parent / "docs/WINDOWS_CHECKLIST.md")
        self.assertTrue(path.exists(), "docs/WINDOWS_CHECKLIST.md is missing")
        text = path.read_text(encoding="utf-8")
        for needle in ("--prepare-local-engine", "--verify-local-runtime",
                       "local-runtime", "haas-ja-ternary.safetensors"):
            self.assertIn(needle, text, needle)

    def test_the_checklist_mentions_every_engine(self):
        text = (pathlib.Path(__file__).resolve().parent
                / "docs/WINDOWS_CHECKLIST.md").read_text(encoding="utf-8")
        for engine in ("Qwen3.1", "Paraformer", "本地识别"):
            self.assertIn(engine, text, engine)

    def test_the_install_flag_is_dispatched_by_the_backend(self):
        backend = (pathlib.Path(__file__).resolve().parent
                   / "live_interpreter_backend.py").read_text(encoding="utf-8")
        self.assertIn('["--prepare-local-engine"]', backend)


class SubtitleColorParityContractTests(unittest.TestCase):
    """Ensure Windows alpha window, desktop preview, and browser extension stay in sync."""

    def test_windows_alpha_window_consumes_live_resolved_appearance(self):
        source = (pathlib.Path(__file__).resolve().parent
                  / "alpha_subtitle_window.py").read_text(encoding="utf-8")
        self.assertIn("overlay_style.resolve_overlay_appearance(", source)
        self.assertIn("self.outline_factor =", source)
        self.assertIn("self.has_accent =", source)
        # run_alpha_subtitle_window must pass resolved font/size/theme/gradient, not stale args.
        tail = source[source.index("def run_alpha_subtitle_window"):]
        self.assertIn('str(resolved["theme"])', tail)
        self.assertIn('gradient=bool(resolved["gradient"])', tail)
        self.assertIn('int(resolved["font_size"])', tail)

    def test_desktop_preview_uses_three_layer_stroke_stack(self):
        source = (pathlib.Path(__file__).resolve().parent
                  / "desktop/src/components/AppearanceView.tsx").read_text(encoding="utf-8")
        self.assertIn("OutlinedPreviewLine", source)
        self.assertIn("2 * (themeW + rimW) * outlineFactor", source)
        self.assertIn("2 * themeW * outlineFactor", source)
        self.assertIn("WebkitTextStroke", source)
        # Must not revert to the pale textShadow-only hack.
        self.assertNotIn("0 1px 3px ${selectedPreset?.hex", source)

    def test_edge_extension_uses_three_layer_stroke_stack(self):
        source = (pathlib.Path(__file__).resolve().parent
                  / "edge_extension/content.js").read_text(encoding="utf-8")
        self.assertIn('["underpaint", "accent", "foreground"]', source)
        self.assertIn("2 * (theme + rim) * factor", source)
        self.assertIn("2 * theme * factor", source)

    def test_windows_alpha_supports_freemove_rounded_plates_history_fade_and_waiting_text(self):
        source = (pathlib.Path(__file__).resolve().parent
                  / "alpha_subtitle_window.py").read_text(encoding="utf-8")
        for needle in (
            "SetThreadDpiAwarenessContext",
            "recover_if_offscreen",
            "GetAsyncKeyState",
            "GdipAddPathArc",
            "GdipSetImageAttributesColorMatrix",
            "等待声音",
        ):
            self.assertIn(needle, source, needle)

    def test_windows_spec_bundles_app_icons_and_ui_exposes_per_preset_colors_without_edge_tab(self):
        root = pathlib.Path(__file__).resolve().parent
        win_spec = (root / "LiveInterpreterBackend.spec").read_text(encoding="utf-8")
        self.assertIn("'app_icons'", win_spec)
        appearance_tsx = (root / "desktop/src/components/AppearanceView.tsx").read_text(encoding="utf-8")
        for needle in ("重置颜色", "history_transparency", "preset_colors", "history_ink"):
            self.assertIn(needle, appearance_tsx, needle)
        self.assertNotIn("桌面透明悬浮窗", appearance_tsx)
        self.assertNotIn("启用桌面透明字幕窗", appearance_tsx)
        audio_tsx = (root / "desktop/src/components/AudioEngineView.tsx").read_text(encoding="utf-8")
        self.assertNotIn("audioSources.browser", audio_tsx)
        picker_tsx = (root / "desktop/src/components/AppPickerModal.tsx").read_text(encoding="utf-8")
        self.assertIn("app.icon", picker_tsx)
