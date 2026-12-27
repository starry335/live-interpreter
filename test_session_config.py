"""One definition of a session: schema, normalization and argv.

These tests are the guard against the drift this module exists to remove.  The
Windows launcher and the macOS app each used to own a copy of the settings list,
the engine rules and the flag grid; the cases below fail if any of that is
re-derived somewhere else.
"""
import json
import pathlib
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

import engine_pairing
import session_config as config

ROOT = Path(__file__).resolve().parent


class SchemaTests(unittest.TestCase):
    def test_every_persisted_setting_is_declared_once(self):
        names = [spec.name for spec in config._SETTINGS]
        self.assertEqual(len(names), len(set(names)), "duplicate setting name")

    def test_string_and_bool_key_lists_cover_the_schema(self):
        self.assertEqual(set(config.STRING_KEYS) | set(config.BOOL_KEYS),
                         {spec.name for spec in config._SETTINGS})

    def test_schema_publishes_defaults_engine_tables_and_labels(self):
        schema = config.schema("darwin")
        self.assertEqual(schema["version"], config.SCHEMA_VERSION)
        self.assertEqual(schema["defaults"]["audio_device"], config.LOOPBACK_LABEL_MACOS)
        self.assertIn(engine_pairing.LOCAL_ENGINE, schema["engines"]["main"])
        self.assertEqual(schema["labels"]["overlay_modes"][0]["value"], "alpha")

    def test_main_choices_only_expose_qwen31_and_local_while_paraformer_stays_backup(self):
        engines = config.schema()["engines"]
        self.assertEqual(engines["main"], ["qwen3.1-audio", "local-asr"])
        self.assertNotIn("paraformer-mt", engines["main"])
        self.assertNotIn("gummy", engines["main"])
        self.assertIn("paraformer-mt", engines["backup_options"]["qwen3.1-audio"])


class CoercionTests(unittest.TestCase):
    def test_unknown_keys_are_ignored_and_missing_ones_default(self):
        settings = config.coerce_settings({"asr_engine": "qwen3.1-audio", "bogus": 1})
        self.assertEqual(settings["asr_engine"], "qwen3.1-audio")
        self.assertNotIn("bogus", settings)
        self.assertEqual(settings["mt_model"], "qwen3.8-max")

    def test_wrong_types_fall_back_to_defaults(self):
        settings = config.coerce_settings({"gummy_max_end_silence": 500,
                                           "overlay_enabled": "yes"})
        self.assertEqual(settings["gummy_max_end_silence"], "500")  # not a str: default
        self.assertTrue(settings["overlay_enabled"])

    def test_a_file_from_another_platform_still_loads(self):
        settings = config.coerce_settings({"audio_device": config.LOOPBACK_LABEL_WINDOWS},
                                         "darwin")
        self.assertEqual(settings["audio_device"], config.LOOPBACK_LABEL_WINDOWS)


class NormalizeTests(unittest.TestCase):
    def test_ranges_are_clamped(self):
        normalized = config.normalize({"gummy_max_end_silence": "99999",
                                       "overlay_hold_seconds": "0.1"})
        self.assertEqual(normalized.settings["gummy_max_end_silence"], "6000")
        self.assertEqual(normalized.settings["overlay_hold_seconds"], "2")

    def test_unknown_and_retired_main_engines_fall_back_to_default_with_a_note(self):
        for retired in ("nope", "paraformer-mt", "gummy", "sensevoice", "streaming"):
            normalized = config.normalize({"asr_engine": retired})
            self.assertEqual(normalized.settings["asr_engine"], "qwen3.1-audio", retired)
            self.assertEqual(normalized.settings["asr_backup_engine"], "paraformer-mt", retired)
            self.assertTrue(any("回退" in note for note in normalized.notes), (retired, normalized.notes))

    def test_version_upgrade_falls_back_outdated_local_settings(self):
        raw = {
            "settings_version": 6,
            "asr_engine": "paraformer-mt",
            "overlay_geometry": "1080x260+180+620",
            "mt_model": "deepseek-v4.1-flash-1017",
        }
        migrated_settings, notes, migrated = config.migrate_settings(raw)
        self.assertTrue(migrated)
        self.assertEqual(migrated_settings["asr_engine"], "qwen3.1-audio")
        self.assertEqual(migrated_settings["asr_backup_engine"], "paraformer-mt")
        self.assertTrue(migrated_settings["asr_backup"])
        self.assertEqual(migrated_settings["overlay_geometry"], "1350x260+45+620")
        self.assertEqual(migrated_settings["mt_model"], "deepseek-v4.1-flash-1214")
        self.assertGreaterEqual(len(notes), 3)

        # Already on current settings_version: valid local-asr choice is preserved
        current_raw = {
            "settings_version": config.SETTINGS_VERSION,
            "asr_engine": "local-asr",
            "overlay_geometry": "1400x260+100+500",
        }
        kept, notes2, migrated2 = config.migrate_settings(current_raw)
        self.assertFalse(migrated2)
        self.assertEqual(kept["asr_engine"], "local-asr")
        self.assertEqual(kept["overlay_geometry"], "1400x260+100+500")
        self.assertEqual(notes2, [])

    def test_legacy_edge_tab_audio_migrates_to_loopback_and_desktop_mode_coerces_to_alpha(self):
        normalized = config.normalize({
            "asr_engine": "local-asr",
            "audio_device": config.edge_tab_label(sys.platform),
            "overlay_mode": "桌面透明悬浮窗",
            "overlay_enabled": False,
        })
        self.assertTrue(normalized.ok)
        self.assertEqual(normalized.settings["audio_device"], config.loopback_label(sys.platform))
        self.assertTrue(any("已移除标签页采集" in note for note in normalized.notes))
        self.assertEqual(normalized.settings["overlay_mode"], "直播透明窗口（免抠像）")
        self.assertTrue(normalized.settings["overlay_enabled"])
        argv = config.build_backend_argv(normalized, audio_arg=config.LOOPBACK_DEVICE)
        self.assertEqual(argv[argv.index("--overlay-window-mode") + 1], "alpha")
        self.assertNotIn("--no-overlay", argv)

    def test_workspace_id_is_normalised(self):
        normalized = config.normalize({
            "aliyun_workspace_id": "https://ws-abc.cn-beijing.maas.aliyuncs.com/api/v1"})
        self.assertEqual(normalized.settings["aliyun_workspace_id"], "ws-abc")


class BackupPairingTests(unittest.TestCase):
    """The rule that used to be maintained by hand in two languages."""

    def test_qwen_pairs_with_paraformer(self):
        normalized = config.normalize({"asr_engine": "qwen3.1-audio"})
        self.assertEqual(normalized.settings["asr_backup_engine"], "paraformer-mt")
        self.assertTrue(normalized.settings["asr_backup"])

    def test_paraformer_and_gummy_main_fall_back_to_qwen_with_paraformer_backup(self):
        for retired in ("paraformer-mt", "gummy"):
            normalized = config.normalize({"asr_engine": retired})
            self.assertEqual(normalized.settings["asr_engine"], "qwen3.1-audio", retired)
            self.assertEqual(normalized.settings["asr_backup_engine"], "paraformer-mt", retired)
            self.assertTrue(normalized.settings["asr_backup"], retired)
            argv = config.build_backend_argv(normalized, audio_arg="dev")
            self.assertIn("--asr-backup", argv)

    def test_local_main_has_no_backup_and_says_so(self):
        normalized = config.normalize({"asr_engine": "local-asr"})
        self.assertEqual(normalized.settings["asr_backup_engine"], "")
        self.assertFalse(normalized.settings["asr_backup"])
        self.assertFalse(config.flag_eligibility(normalized.settings)["backup_available"])

    def test_switching_away_from_local_restores_paraformer(self):
        # A stored "" (saved while the local engine was main) must not stick.
        normalized = config.normalize({"asr_engine": "qwen3.1-audio",
                                       "asr_backup_engine": ""})
        self.assertEqual(normalized.settings["asr_backup_engine"], "paraformer-mt")

    def test_illegal_stored_backup_is_reconciled(self):
        normalized = config.normalize({"asr_engine": "qwen3.1-audio",
                                       "asr_backup_engine": "gummy"})
        self.assertEqual(normalized.settings["asr_backup_engine"], "paraformer-mt")


class ArgvTests(unittest.TestCase):
    def test_local_engine_disables_only_asr_biasing_not_the_glossary(self):
        # The glossary still feeds the MT terms and the Decision layer; only the
        # ASR vocabulary is meaningless for a recogniser with no biasing input.
        normalized = config.normalize({"asr_engine": "local-asr"})
        argv = config.build_backend_argv(normalized, audio_arg="dev",
                                         hotwords_argv=["--hotwords", "x.txt"])
        self.assertIn("--hotwords-injection", argv)
        self.assertEqual(argv[argv.index("--hotwords-injection") + 1], "off")
        self.assertIn("--hotwords", argv)
        self.assertEqual(argv[argv.index("--hotwords") + 1], "x.txt")

    def test_cloud_engine_keeps_the_glossary(self):
        normalized = config.normalize({"asr_engine": "qwen3.1-audio"})
        argv = config.build_backend_argv(normalized, audio_arg="dev",
                                         hotwords_argv=["--hotwords", "x.txt"])
        self.assertIn("--hotwords", argv)
        self.assertNotIn("--hotwords-injection", argv)

    def test_chunk_flags_only_for_the_streaming_engine(self):
        qwen = config.build_backend_argv(
            config.normalize({"asr_engine": "qwen3.1-audio"}), audio_arg="dev")
        self.assertTrue({"--core-name-decision", "--chunk-commit",
                         "--precision-hotwords"} <= set(qwen))
        local = config.build_backend_argv(
            config.normalize({"asr_engine": "local-asr"}), audio_arg="dev")
        self.assertIn("--core-name-decision", local)
        self.assertFalse({"--chunk-commit", "--precision-hotwords"} & set(local))
        self.assertTrue({"--no-chunk-commit", "--no-precision-hotwords"} <= set(local))

    def test_translation_engine_none_when_translation_is_off(self):
        argv = config.build_backend_argv(
            config.normalize({"translate_enabled": False}), audio_arg="dev")
        self.assertEqual(argv[argv.index("--translation-engine") + 1], "none")

    def test_gradient_colour_becomes_a_style_flag(self):
        import overlay_style
        argv = config.build_backend_argv(
            config.normalize({"overlay_color": overlay_style.GRADIENT_LABEL}),
            audio_arg="dev")
        self.assertEqual(argv[argv.index("--overlay-style") + 1], "gradient")
        self.assertEqual(argv[argv.index("--overlay-color") + 1], "#FFFFFF")

    def test_loopback_and_legacy_edge_labels_map_to_loopback_on_both_platforms(self):
        for label in (config.LOOPBACK_LABEL_WINDOWS, config.LOOPBACK_LABEL_MACOS,
                      config.EDGE_TAB_LABEL_WINDOWS, config.EDGE_TAB_LABEL_MACOS):
            self.assertEqual(config.audio_device_argument(label), config.LOOPBACK_DEVICE)

    def test_application_device_wins_over_the_label(self):
        arg = config.audio_device_argument(
            "某应用", application_device=("某应用", "tap:123"))
        self.assertEqual(arg, "tap:123")


class ParityTests(unittest.TestCase):
    """The macOS app and the launcher must not be able to disagree."""

    def _bridge(self, *args) -> dict:
        proc = subprocess.run(
            [sys.executable, str(ROOT / "live_interpreter_backend.py"),
             "--session-api", *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=120, cwd=str(ROOT))
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_backend_bridge_returns_the_same_argv_as_the_module(self):
        raw = {"asr_engine": "qwen3.1-audio", "gummy_max_end_silence": "777"}
        payload = self._bridge("argv", json.dumps(raw))
        expected = config.build_backend_argv(
            config.normalize(raw),
            audio_arg=config.audio_device_argument(
                str(config.normalize(raw).settings["audio_device"])))
        self.assertEqual(payload["argv"], expected)

    def test_backend_bridge_migrates_legacy_edge_tab_device(self):
        payload = self._bridge("argv", json.dumps({
            "asr_engine": "local-asr",
            "audio_device": config.edge_tab_label(sys.platform)}))
        self.assertTrue(payload["ok"])
        self.assertTrue(any("已移除标签页采集" in note for note in payload["notes"]))
        self.assertEqual(payload["argv"][payload["argv"].index("--audio-device") + 1],
                         config.LOOPBACK_DEVICE)

    def test_backend_bridge_publishes_the_schema(self):
        payload = self._bridge("schema")
        self.assertEqual(payload["version"], config.SCHEMA_VERSION)
        self.assertIn("defaults", payload)


class LauncherDelegationTests(unittest.TestCase):
    """The Tk launcher must delegate, not re-derive."""

    def test_launcher_command_matches_the_shared_argv(self):
        import live_interpreter_launcher as launcher
        with mock.patch.object(launcher, "runtime_script_path",
                               return_value=Path(sys.executable)), \
                mock.patch.object(launcher, "ENV_PYTHON", Path(sys.executable)), \
                mock.patch.object(sys, "frozen", False, create=True):
            app = launcher.Launcher.__new__(launcher.Launcher)
            app.asr_engine = mock.Mock()
            app.asr_engine.get.return_value = "qwen3.1-audio"
            app.hotwords = mock.Mock()
            app.hotwords.get.return_value = ""
            app._application_device = None
            app.add_log = lambda *unused: None
            for name in config.STRING_KEYS:
                if name in {"asr_engine", "hotwords"}:
                    continue
                setattr(app, name, mock.Mock())
                getattr(app, name).get.return_value = config.default_settings()[name]
            for name in config.BOOL_KEYS:
                setattr(app, name, mock.Mock())
                getattr(app, name).get.return_value = config.default_settings()[name]
            app.hotwords_path = Path("/nonexistent/hotwords.json")
            app.hotwords_arguments = lambda engine: []
            argv = app.command()
        expected = config.build_backend_argv(
            config.normalize(config.default_settings() | {"asr_engine": "qwen3.1-audio"}),
            audio_arg=config.audio_device_argument(config.default_settings()["audio_device"]))
        self.assertEqual(argv[2:], expected)


if __name__ == "__main__":
    unittest.main()

class CapabilityTests(unittest.TestCase):
    """A build that cannot run the local engine must say so, not pretend."""

    def test_missing_runtime_is_reported_before_anything_is_downloaded(self):
        import local_runtime
        with mock.patch.object(local_runtime, "installed", return_value=False):
            available, reason = config.local_engine_available()
        self.assertFalse(available)
        # The message points at the one-click install, not at a module name.
        self.assertIn("安装", reason)

    def test_incomplete_runtime_names_the_missing_modules(self):
        import local_runtime
        with mock.patch.object(local_runtime, "installed", return_value=True), \
                mock.patch.object(local_runtime, "missing_modules",
                                  return_value=["torch", "soundfile"]):
            available, reason = config.local_engine_available()
        self.assertFalse(available)
        self.assertIn("torch", reason)
        self.assertIn("soundfile", reason)

    def test_missing_weights_are_reported_after_a_good_runtime(self):
        import local_runtime
        with mock.patch.object(local_runtime, "installed", return_value=True), \
                mock.patch.object(local_runtime, "missing_modules", return_value=[]), \
                mock.patch("local_asr_download.looks_complete", return_value=False):
            available, reason = config.local_engine_available()
        self.assertFalse(available)
        self.assertIn("模型", reason)
        self.assertIn("权重", reason)

    def test_ready_when_runtime_and_weights_are_present(self):
        import local_runtime
        with mock.patch.object(local_runtime, "installed", return_value=True), \
                mock.patch.object(local_runtime, "missing_modules", return_value=[]), \
                mock.patch("local_asr_download.looks_complete", return_value=True):
            available, reason = config.local_engine_available()
        self.assertTrue(available)
        self.assertEqual(reason, "")

    def test_schema_bridge_publishes_the_capability(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "live_interpreter_backend.py"),
             "--session-api", "schema"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=120, cwd=str(ROOT))
        payload = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertIn("capabilities", payload)
        self.assertIn("local_engine", payload["capabilities"])


class CapabilityMatrixTests(unittest.TestCase):
    """One table answers "does this engine implement X" for every surface.

    Before it, each UI decided on its own (or not at all), so ticking 专名判定层
    with Paraformer silently disabled the low-false-alarm guard.
    """

    def test_the_matrix_covers_every_engine(self):
        equipped = {engine for engines, _ in config.FEATURES.values() for engine in engines}
        for engine in engine_pairing.ENGINE_LABELS:
            self.assertIn(engine, equipped, f"{engine} implements nothing")

    def test_every_translating_engine_can_judge(self):
        # decision_gate.py gives the non-Qwen workers the same policy, so the
        # matrix must not claim otherwise (it did, and warned about a perfectly
        # working feature).
        for engine in ("qwen3.1-audio", "paraformer-mt", "local-asr"):
            self.assertTrue(config.engine_supports(engine, "decision"), engine)

    def test_chunk_and_precision_stay_qwen_only(self):
        self.assertFalse(config.engine_supports("paraformer-mt", "chunk_commit"))
        self.assertFalse(config.engine_supports("local-asr", "precision_hotwords"))

    def test_ticked_but_unsupported_features_are_reported(self):
        warnings = config.unsupported_warnings({
            "asr_engine": "paraformer-mt", "core_name_decision": False,
            "chunk_commit": True, "precision_hotwords": False})
        self.assertEqual(len(warnings), 1)
        self.assertIn("分块即时上屏", warnings[0])
        self.assertIn("paraformer-mt", warnings[0])

    def test_nothing_is_reported_when_the_engine_supports_it(self):
        self.assertEqual(config.unsupported_warnings({
            "asr_engine": "qwen3.1-audio", "core_name_decision": True,
            "chunk_commit": True, "precision_hotwords": True}), [])

    def test_eligibility_reflects_the_matrix(self):
        flags = config.flag_eligibility({"asr_engine": "local-asr"})
        # The local engine judges, but does not chunk-commit or precision-filter.
        self.assertTrue(flags["decision"])
        self.assertFalse(flags["chunk_commit"])
        self.assertFalse(flags["precision_hotwords"])
        flags = config.flag_eligibility({"asr_engine": "qwen3.1-audio"})
        self.assertTrue(flags["decision"])

    def test_schema_publishes_the_matrix_for_the_uis(self):
        schema = config.schema()
        self.assertIn("decision", schema["features"])
        self.assertEqual(set(schema["features"]["decision"]["engines"]),
                         {"qwen3.1-audio", "paraformer-mt", "local-asr"})

    def test_the_backend_announces_unsupported_toggles(self):
        # A script that starts the backend directly must see the same warning
        # the GUI shows, and it must not depend on the cloud loop being reached.
        result = subprocess.run(
            [sys.executable, str(ROOT / "live_interpreter.py"),
             "--asr-engine", "paraformer-mt", "--audio-device", "__missing__",
             "--chunk-commit", "--test-audio"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=90, cwd=str(ROOT))
        self.assertIn("分块即时上屏", (result.stdout or "") + (result.stderr or ""))

    def test_decision_can_be_disabled_via_argv(self):
        normalized = config.normalize({"asr_engine": "qwen3.1-audio", "core_name_decision": False})
        argv = config.build_backend_argv(normalized, audio_arg=config.LOOPBACK_DEVICE)
        self.assertIn("--no-core-name-decision", argv)
        self.assertNotIn("--core-name-decision", argv)

    def test_non_qwen_engines_emit_no_spurious_chunk_or_precision_flags(self):
        normalized = config.normalize({"asr_engine": "local-asr"})
        argv = config.build_backend_argv(normalized, audio_arg=config.LOOPBACK_DEVICE)
        self.assertIn("--no-chunk-commit", argv)
        self.assertIn("--no-precision-hotwords", argv)
        self.assertIn("--mt-model", argv)

    def test_legacy_deepseek_1017_migrates_to_1214(self):
        normalized = config.normalize({"mt_model": "deepseek-v4.1-flash-1017"})
        self.assertEqual(normalized.settings["mt_model"], "deepseek-v4.1-flash-1214")
        self.assertTrue(any("1214" in note for note in normalized.notes))


class BackupChoiceTests(unittest.TestCase):
    """The local recogniser is a legal backup, and Paraformer stays the default."""

    def test_local_engine_is_offered_as_a_backup_for_a_cloud_main(self):
        options = engine_pairing.backup_options("qwen3.1-audio", engine_pairing.ENGINE_LABELS)
        self.assertIn("local-asr", options)

    def test_paraformer_is_still_the_default(self):
        for main in ("qwen3.1-audio", "paraformer-mt"):
            self.assertEqual(config.resolve_backup_engine(main, ""), "paraformer-mt", main)

    def test_an_explicit_local_choice_is_respected(self):
        self.assertEqual(config.resolve_backup_engine("qwen3.1-audio", "local-asr"), "local-asr")
        self.assertEqual(config.resolve_backup_engine("paraformer-mt", "local-asr"), "local-asr")

    def test_an_engine_never_backs_up_itself(self):
        for main in engine_pairing.ENGINE_LABELS:
            self.assertNotIn(main, engine_pairing.backup_options(
                main, engine_pairing.ENGINE_LABELS))

    def test_the_macos_app_renders_the_published_backup_list(self):
        # The list lives in engine_pairing and reaches the app through
        # /api/schema; the shell no longer keeps a copy of it.
        controller = (ROOT / "macos/LiveInterpreterMac/BackendController.swift").read_text(
            encoding="utf-8")
        self.assertIn('backupChoices = options', controller)
        self.assertIn("backupChoices[main] ?? []", controller)


class ShellStaysThinTests(unittest.TestCase):
    """The three frontends must render one contract, not carry their own rules.

    Each shell used to keep its own engine list, its own order, its own backup
    rule and its own labels; they disagreed (Gummy first on macOS, Qwen first in
    Tk) and each new engine had to be added three times.
    """

    def test_the_contract_publishes_every_choice_a_shell_renders(self):
        engines = config.schema()["engines"]
        for key in ("main", "main_all", "backup_options", "default_backup", "labels"):
            self.assertIn(key, engines)
        self.assertEqual(list(engines["main"]), list(engine_pairing.main_choices()))
        self.assertEqual(sorted(engines["labels"]), sorted(engine_pairing.ENGINE_LABELS))

    def test_backup_options_are_published_per_main_engine(self):
        engines = config.schema()["engines"]
        for engine in engine_pairing.ENGINE_LABELS:
            self.assertIn(engine, engines["backup_options"])
            self.assertNotIn(engine, engines["backup_options"][engine])

    def test_the_tk_launcher_carries_no_engine_list_of_its_own(self):
        source = (ROOT / "live_interpreter_launcher.py").read_text(encoding="utf-8")
        self.assertIn("MAIN_ENGINE_CHOICES = engine_pairing.main_choices()", source)
        self.assertIn("CLOUD_ENGINES = set(engine_pairing.CLOUD_ENGINES)", source)
        # A hardcoded product list would silently stop matching the contract.
        self.assertNotIn('("gummy", "paraformer-mt"', source)

    def test_the_macos_app_carries_no_engine_list_of_its_own(self):
        models = (ROOT / "macos/LiveInterpreterMac/Models.swift").read_text(encoding="utf-8")
        controller = (ROOT / "macos/LiveInterpreterMac/BackendController.swift").read_text(
            encoding="utf-8")
        self.assertIn("engines[\"main\"]", controller)
        self.assertIn("backup_options", controller)
        self.assertIn("default_backup", controller)
        # The enum keeps only the runtime id it cannot function without.
        self.assertIn('static let localEngine = "local-asr"', models)
        for stale in ("static let backupCapable", "static let mainChoices",
                      "static let defaultBackup", "static let asrHotwordEngines"):
            self.assertNotIn(stale, models, stale)


class ProductDefaultTests(unittest.TestCase):
    """The shipping defaults, pinned in one place.

    Product decision: Qwen3.1 as the main recogniser, Paraformer armed as the
    automatic backup, qwen3.8-max as the translation model. Everything else
    keeps its previous default.
    """

    def test_a_fresh_install_comes_up_on_the_product_defaults(self):
        settings = config.normalize({}).settings
        self.assertEqual(settings["asr_engine"], "qwen3.1-audio")
        self.assertEqual(settings["asr_backup_engine"], "paraformer-mt")
        self.assertTrue(settings["asr_backup"], "the backup ships armed")
        self.assertEqual(settings["mt_model"], "qwen3.8-max")

    def test_the_three_entry_points_start_from_the_same_engine(self):
        import importlib
        import live_interpreter
        launcher = importlib.import_module("live_interpreter_launcher")

        self.assertEqual(live_interpreter.parse_args(
            ["--audio-device", "x"]).asr_engine, config.DEFAULT_ENGINE)
        self.assertEqual(launcher.MAIN_ENGINE_CHOICES[0:1] != (), True)
        # The Tk shell reads DEFAULT_ENGINE rather than spelling its own value.
        source = (ROOT / "live_interpreter_launcher.py").read_text(encoding="utf-8")
        self.assertIn("session_config.DEFAULT_ENGINE", source)

    def test_the_macos_defaults_match(self):
        models = (ROOT / "macos/LiveInterpreterMac/Models.swift").read_text(encoding="utf-8")
        self.assertIn('var asr_engine: String = "qwen3.1-audio"', models)
        self.assertIn('var mt_model: String = "qwen3.8-max"', models)
        self.assertIn("var asr_backup: Bool = true", models)

    def test_other_defaults_are_unchanged(self):
        settings = config.normalize({}).settings
        # Japanese->Chinese product: both shells defaulted to "ja" while the
        # contract said "auto", so a headless start lost the ASR language hint.
        self.assertEqual(settings["source_language"], "ja")
        self.assertEqual(settings["target_language"], "Chinese")
        self.assertEqual(settings["aliyun_region"], "beijing")
        self.assertEqual(settings["gummy_max_end_silence"], "500")
        self.assertTrue(settings["translate_enabled"])
        self.assertTrue(settings["overlay_enabled"])


class DefaultWiringTests(unittest.TestCase):
    """Startup must never require a secret.

    Every rebuild changes the bundle signature, which invalidates the Keychain
    ACL; reading the key at launch therefore raised a login-password prompt
    before the window existed, and the app looked hung. The secret is read when a
    session needs it.
    """

    def test_the_macos_app_does_not_read_the_key_at_launch(self):
        controller = (ROOT / "macos/LiveInterpreterMac/BackendController.swift").read_text(
            encoding="utf-8")
        load = controller[controller.index("func loadAllSettings()"):
                          controller.index("func loadAllSettings()") + 2200]
        self.assertNotIn("KeychainStore.load", load)
        self.assertIn("storedKeyToken = loaded.api_key_dpapi", load)

    def test_the_key_is_read_when_a_session_starts(self):
        controller = (ROOT / "macos/LiveInterpreterMac/BackendController.swift").read_text(
            encoding="utf-8")
        start = controller[controller.index("func startBackend()"):
                           controller.index("func startBackend()") + 2200]
        self.assertIn("ensureApiKey()", start)


class DeveloperKeyTests(unittest.TestCase):
    """A dev build reads its key from a 0600 file, and saving never wipes it.

    Rebuilding changes the ad-hoc signature, which invalidates the Keychain ACL,
    so a development bundle cannot rely on the Keychain at all. The file path is
    only consulted when the bundle carries the LIDevBuild marker.
    """

    def setUp(self):
        self.keychain = (ROOT / "macos/LiveInterpreterMac/KeychainStore.swift").read_text(
            encoding="utf-8")
        self.controller = (ROOT / "macos/LiveInterpreterMac/BackendController.swift").read_text(
            encoding="utf-8")

    def test_the_marker_gates_the_file_path(self):
        self.assertIn('object(forInfoDictionaryKey: "LIDevBuild")', self.keychain)
        self.assertIn("guard isDevelopmentBuild else { return \"\" }",
                      self.keychain)

    def test_a_world_readable_file_is_refused(self):
        self.assertIn("mode.intValue & 0o077 == 0", self.keychain)

    def test_saving_settings_never_erases_the_secret(self):
        # startBackend() persists settings before it loads the key; clearing the
        # file there erased it on every launch.
        save = self.controller[self.controller.index("func saveSettingsNow()"):
                               self.controller.index("func saveSettingsNow()") + 1600]
        self.assertNotIn('KeychainStore.saveDeveloperKey("")', save)
        self.assertIn("if !trimmedKey.isEmpty, !KeychainStore.saveDeveloperKey(trimmedKey)", save)

    def test_the_build_script_marks_dev_bundles_only(self):
        script = (ROOT / "build_mac.sh").read_text(encoding="utf-8")
        self.assertIn("LIDevBuild", script)
        self.assertIn("LIVE_INTERPRETER_RELEASE", script)


class FrontendDefaultParityTests(unittest.TestCase):
    """Every frontend must start from the contract's defaults.

    Four values had drifted (source language, chunk length, overlay geometry and
    font size): the macOS app drew a large subtitle bar while the contract still
    carried the old Windows numbers. Drift is not visible until someone compares,
    so compare automatically -- including the macOS defaults, which are parsed
    from the Swift source.
    """

    #: Values that are legitimately platform-specific. An empty contract value
    #: means "let the platform choose": the font name (苹方 on macOS, Microsoft
    #: YaHei on Windows) and the colour preset are per-OS labels, and the audio
    #: device is enumerated at runtime.
    ALLOWED_DIFFERENCES = {"audio_device", "work_dir", "hotwords", "aliyun_api_key_dpapi",
                           "overlay_font", "overlay_color"}

    @classmethod
    def setUpClass(cls):
        import re
        contract = config.normalize({}).settings
        swift = (ROOT / "macos/LiveInterpreterMac/Models.swift").read_text(encoding="utf-8")
        block = swift[swift.index("struct AppSettings"):swift.index("extension AppSettings")]
        parsed = {}
        for name, value in re.findall(r'var (\w+): (?:String|Int|Bool) = "?([^"\n]+)"?', block):
            parsed[name] = value.strip()
        cls.contract = contract
        cls.swift = parsed

    def test_the_macos_defaults_match_the_contract(self):
        for key, expected in self.contract.items():
            if key in self.ALLOWED_DIFFERENCES or key not in self.swift:
                continue
            actual = self.swift[key]
            if isinstance(expected, bool):
                self.assertEqual(actual.lower(), str(expected).lower(), key)
            elif isinstance(expected, float):
                self.assertEqual(float(actual), expected, key)
            else:
                self.assertEqual(str(actual), str(expected), key)

    def test_the_tk_defaults_match_the_contract(self):
        import tkinter  # noqa: F401
        import launcher_settings
        import live_interpreter_launcher as launcher
        import tempfile
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(launcher_settings, "app_data_dir",
                                   lambda: pathlib.Path(tmp)):
                app = launcher.Launcher()
        try:
            app.root.withdraw()
            self.assertEqual(app.asr_engine.get(), self.contract["asr_engine"])
            self.assertEqual(app.mt_model.get(), self.contract["mt_model"])
            self.assertEqual(app.source_language.get(), self.contract["source_language"])
            self.assertEqual(app.overlay_font_size.get(), self.contract["overlay_font_size"])
            self.assertEqual(app.overlay_geometry.get(), self.contract["overlay_geometry"])
        finally:
            app.root.destroy()


class EngineSelectionRuleTests(unittest.TestCase):
    """The "which engine" rules live in the contract, not in a shell.

    The Tk launcher used to spell them out: an unavailable engine fell back to
    Paraformer (silently undoing the Qwen3.1 default) and the workspace rule was
    duplicated in two migrations.
    """

    def test_an_illegal_stored_engine_falls_back_to_the_product_default(self):
        self.assertEqual(config.fallback_engine(["qwen3.1-audio", "paraformer-mt"]),
                         "qwen3.1-audio")
        # ...and to something legal when the default itself is unavailable.
        self.assertEqual(config.fallback_engine(["paraformer-mt"]), "paraformer-mt")

    def test_recommended_engine_defaults_to_qwen31(self):
        self.assertEqual(config.recommended_engine("ws-123"), "qwen3.1-audio")
        self.assertEqual(config.recommended_engine(""), "qwen3.1-audio")

    def test_the_recommendation_degrades_gracefully(self):
        self.assertEqual(config.recommended_engine("ws-123", ["paraformer-mt"]),
                         "paraformer-mt")

    def test_the_tk_shell_reads_the_rules_from_the_contract(self):
        source = (ROOT / "live_interpreter_launcher.py").read_text(encoding="utf-8")
        self.assertIn("session_config.recommended_engine(", source)
        self.assertIn("session_config.fallback_engine(", source)
        # The workspace rule used to be spelled out inline; a second copy is how
        # the two migrations drifted apart.
        self.assertTrue('"qwen3.1-audio" if self.aliyun_workspace_id' not in source,
                        "the workspace->engine rule is duplicated in the shell")


class LocalEngineKeyTests(unittest.TestCase):
    """A local main engine still needs the cloud key for translation.

    The lazy-key change read the secret only when the engine was not local, so a
    local session silently produced source-only subtitles: the recogniser is
    offline, the translator is not.
    """

    def test_the_app_loads_the_key_for_every_engine(self):
        controller = (ROOT / "macos/LiveInterpreterMac/BackendController.swift").read_text(
            encoding="utf-8")
        start = controller[controller.index("func startBackend()"):
                           controller.index("func startBackend()") + 2400]
        self.assertIn("_ = ensureApiKey()", start)
        self.assertNotIn("if !usesLocalEngineOnly {\n            _ = ensureApiKey()", start)

    def test_the_local_worker_receives_mt_settings(self):
        import live_interpreter
        argv = live_interpreter.parse_args(["--audio-device", "x",
                                            "--asr-engine", "local-asr"])
        self.assertTrue(argv.translation_enabled)
        self.assertEqual(argv.mt_model, "qwen3.8-max")
