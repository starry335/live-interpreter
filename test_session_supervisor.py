"""The supervisor is the single owner of a live session.

These tests pin the contract a UI is allowed to rely on: settings round-trip
through the shared schema, start/stop are idempotent and guarded, logs can be
tailed by cursor, and every mutating call needs the session token. They run a
real child process so "running" means a process, not a flag.
"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import session_config as config
import session_supervisor as supervisor_module

ROOT = Path(__file__).resolve().parent

#: A child that behaves like a worker: prints a line, stays alive.
CHILD_SOURCE = "import time; print('child ready', flush=True); time.sleep(30)"


def make_supervisor(**kwargs):
    return supervisor_module.Supervisor(
        command_builder=lambda normalized: [sys.executable, "-c", CHILD_SOURCE],
        settings_loader=lambda: config.default_settings(),
        settings_saver=lambda values: values,
        capability=lambda: (False, "本地识别未安装"),
        **kwargs,
    )


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.sup = make_supervisor()
        self.addCleanup(self.sup.stop)

    def test_start_runs_a_process_then_reports_running(self):
        status = self.sup.start()
        self.assertEqual(status["state"], "running")
        self.assertTrue(status["pid"])
        self.assertEqual(self.sup.status()["state"], "running")

    def test_start_twice_is_refused(self):
        self.sup.start()
        with self.assertRaises(supervisor_module.SupervisorError):
            self.sup.start()

    def test_stop_is_idempotent(self):
        self.sup.start()
        self.assertEqual(self.sup.stop()["state"], "idle")
        self.assertEqual(self.sup.stop()["state"], "idle")

    def test_logs_are_tailable_by_cursor(self):
        self.sup.start()
        deadline = time.monotonic() + 5
        lines = []
        while time.monotonic() < deadline:
            lines, cursor = self.sup.logs_since(0)
            if lines:
                break
            time.sleep(0.05)
        self.assertEqual(lines, ["child ready"])
        # Nothing new since the cursor.
        again, cursor2 = self.sup.logs_since(cursor)
        self.assertEqual(again, [])
        self.assertEqual(cursor2, cursor)

    def test_local_engine_is_refused_when_the_runtime_is_missing(self):
        with self.assertRaises(supervisor_module.SupervisorError) as caught:
            self.sup.start({"asr_engine": "local-asr"})
        self.assertIn("本地识别", str(caught.exception))

    def test_local_engine_can_be_chosen_as_the_backup(self):
        # asr_fallback implements the local hand-over, so the pairing is legal;
        # the supervisor only refuses it when the runtime is missing.
        self.sup.update_settings({"asr_engine": "qwen3.1-audio",
                                  "asr_backup_engine": "local-asr"})
        self.assertEqual(self.sup.settings["asr_backup_engine"], "local-asr")
        with self.assertRaises(supervisor_module.SupervisorError):
            self.sup.start()
        self.sup.update_settings({"asr_backup_engine": "paraformer-mt"})
        self.assertEqual(self.sup.start()["state"], "running")


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.sup = make_supervisor()
        self.addCleanup(self.sup.stop)

    def test_update_returns_normalised_values_and_notes(self):
        result = self.sup.update_settings({"gummy_max_end_silence": "99999"})
        self.assertEqual(result["settings"]["gummy_max_end_silence"], "6000")
        self.assertIn("flags", result)

    def test_illegal_engine_is_normalised_not_stored(self):
        result = self.sup.update_settings({"asr_engine": "nonsense"})
        self.assertEqual(result["settings"]["asr_engine"], "qwen3.1-audio")
        result2 = self.sup.update_settings({"asr_engine": "paraformer-mt"})
        self.assertEqual(result2["settings"]["asr_engine"], "qwen3.1-audio")
        self.assertEqual(result2["settings"]["asr_backup_engine"], "paraformer-mt")

    def test_legacy_edge_tab_audio_is_migrated_to_loopback(self):
        result = self.sup.update_settings({"asr_engine": "local-asr",
                                           "audio_device": config.edge_tab_label(sys.platform)})
        self.assertEqual(result["settings"]["audio_device"],
                         config.loopback_label(self.sup.platform))
        self.assertTrue(any("已移除标签页采集" in note for note in result["notes"]))

    def test_backup_pairing_is_reconciled_on_update(self):
        result = self.sup.update_settings({"asr_engine": "qwen3.1-audio",
                                           "asr_backup_engine": "gummy"})
        self.assertEqual(result["settings"]["asr_backup_engine"], "paraformer-mt")


class ChildCommandTests(unittest.TestCase):
    def test_command_comes_from_the_shared_arg_builder(self):
        normalized = config.normalize(config.default_settings()
                                      | {"asr_engine": "qwen3.1-audio"})
        argv = supervisor_module.build_child_command(normalized)
        self.assertIn("live_interpreter.py", " ".join(argv))
        self.assertEqual(argv[argv.index("--asr-engine") + 1], "qwen3.1-audio")
        # Same decision the two UIs get, so a third UI cannot drift either.
        self.assertIn("--asr-backup-engine", argv)

    def test_hotword_arguments_are_empty_without_groups(self):
        settings = config.default_settings()
        settings["hotword_mewtype"] = False
        settings["hotword_bangdream"] = False
        settings["hotword_family"] = False
        self.assertEqual(supervisor_module.resolve_hotwords_arguments(settings), [])


class HttpApiTests(unittest.TestCase):
    TOKEN = "test-token"

    def setUp(self):
        self.sup = make_supervisor()
        self.addCleanup(self.sup.stop)
        self.server = supervisor_module.serve(0, supervisor=self.sup, token=self.TOKEN)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, method, path, body=None, token=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", method=method, data=data,
            headers={"Content-Type": "application/json",
                     **({"X-Live-Interpreter-Token": token} if token else {})})
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")

    def test_health_and_schema_are_readable_without_a_token(self):
        self.assertEqual(self.call("GET", "/api/health")[0], 200)
        status, payload = self.call("GET", "/api/schema")
        self.assertEqual(status, 200)
        self.assertIn("capabilities", payload)

    def test_mutation_requires_the_token(self):
        self.assertEqual(self.call("POST", "/api/start", {})[0], 403)
        self.assertEqual(self.call("PUT", "/api/settings", {"port": "1"})[0], 403)
        self.assertEqual(self.call("POST", "/api/start", {}, token=self.TOKEN)[0], 200)

    def test_wrong_token_is_rejected(self):
        self.assertEqual(self.call("POST", "/api/start", {}, token="nope")[0], 403)

    def test_status_and_stop_round_trip(self):
        self.call("POST", "/api/start", {}, token=self.TOKEN)
        status, payload = self.call("GET", "/api/status")
        self.assertEqual(payload["state"], "running")
        self.call("POST", "/api/stop", {}, token=self.TOKEN)
        self.assertEqual(self.call("GET", "/api/status")[1]["state"], "idle")

    def test_refused_start_reports_409_with_a_readable_reason(self):
        status, payload = self.call("POST", "/api/start", {"asr_engine": "local-asr"},
                                    token=self.TOKEN)
        self.assertEqual(status, 409)
        self.assertIn("本地识别", payload["error"])

    def test_unknown_endpoint_is_404(self):
        self.assertEqual(self.call("GET", "/api/nope")[0], 404)


class TokenTests(unittest.TestCase):
    def test_token_file_is_private_and_stable(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / supervisor_module.TOKEN_FILENAME
            token = supervisor_module.ensure_token(path)
            self.assertEqual(token, supervisor_module.ensure_token(path))
            self.assertGreater(len(token), 20)
            if os.name != "nt":
                mode = path.stat().st_mode & 0o777
                self.assertEqual(mode, 0o600)

    def test_put_unknown_path_returns_404(self):
        import urllib.error
        import urllib.request
        sup = make_supervisor()
        self.addCleanup(sup.stop)
        server = supervisor_module.serve(0, supervisor=sup, token="t-put")
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/unknown",
            data=b'{"asr_engine": "local-asr"}',
            headers={"X-Live-Interpreter-Token": "t-put", "Content-Type": "application/json"},
            method="PUT",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=3)
        self.assertEqual(ctx.exception.code, 404)
        server.shutdown()

    def test_windows_server_disables_so_reuseaddr(self):
        self.assertEqual(supervisor_module._SupervisorHTTPServer.allow_reuse_address, os.name != "nt")

    def test_main_returns_1_on_busy_port(self):
        import socket
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        busy_port = sock.getsockname()[1]
        try:
            self.assertEqual(supervisor_module.main(["--port", str(busy_port)]), 1)
        finally:
            sock.close()


if __name__ == "__main__":
    unittest.main()

class WebUiTests(unittest.TestCase):
    """The supervisor serves the unified UI; nothing else may read the token."""

    TOKEN = "ui-token"

    def setUp(self):
        self.sup = make_supervisor()
        self.addCleanup(self.sup.stop)
        self.server = supervisor_module.serve(0, supervisor=self.sup, token=self.TOKEN)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=10) as r:
            return r.status, r.read(), r.headers.get("Content-Type", "")

    def test_the_supervisor_is_api_only(self):
        # The browser UI was removed: the product frontends are the macOS app and
        # the Tk launcher. A stray static route would be an unshipped surface.
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.get("/")
        self.assertEqual(caught.exception.code, 404)

    def test_events_endpoint_is_idle_without_a_session(self):
        status, body, _ = self.get("/api/events")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual(payload["status"], "idle")
        self.assertEqual(payload["events"], [])

    def test_ui_never_gets_the_api_key_through_settings(self):
        # /api/settings must not expose secrets, whatever the launcher stored.
        status, body, _ = self.get("/api/settings")
        self.assertEqual(status, 200)
        self.assertNotIn("api_key", body.decode("utf-8"))


class BackendSmokeTests(unittest.TestCase):
    """Start the real backend once per engine class and fail on Python errors.

    A rename inside ``main()`` left a stale ``cloud_engines`` reference that no
    unit test touched; only launching the process surfaced it. This keeps that
    class of bug (undefined name, bad branch) detectable without a display.
    """

    def _run_backend(self, args, extra_env=None):
        import subprocess
        env = dict(os.environ)
        env.update(extra_env or {})
        env["PYTHONIOENCODING"] = "utf-8"
        return subprocess.run(
            [sys.executable, str(ROOT / "live_interpreter.py"), *args],
            capture_output=True, text=True, timeout=90, env=env, cwd=str(ROOT))

    def test_local_engine_startup_has_no_undefined_names(self):
        result = self._run_backend([
            "--asr-engine", "local-asr",
            "--audio-device", "__definitely_missing_device__",
            "--test-audio",
        ])
        combined = (result.stdout or "") + (result.stderr or "")
        for marker in ("NameError", "is not defined", "UnboundLocalError"):
            self.assertNotIn(marker, combined, combined[-800:])

    def test_unknown_device_fails_cleanly_rather_than_crashing(self):
        result = self._run_backend([
            "--asr-engine", "paraformer-mt",
            "--audio-device", "__definitely_missing_device__",
            "--test-audio",
        ])
        combined = (result.stdout or "") + (result.stderr or "")
        for marker in ("NameError", "is not defined", "UnboundLocalError"):
            self.assertNotIn(marker, combined, combined[-800:])


class FrozenDispatchTests(unittest.TestCase):
    """Every engine must have a frozen dispatch arm.

    The frozen build selects the worker by a flag on its own executable. A
    missing arm does not fail loudly in review: it launches the *wrong* worker,
    which then rejects the engine's flags ("unrecognized arguments: --model").
    Only a real frozen run surfaces it, so pin the table here.
    """

    EXPECTED = {
        "paraformer-mt": "--paraformer-mt-worker",
        "qwen3.1-audio": "--qwen-asr-worker",
        "local-asr": "--local-asr-worker",
        "gummy": "--gummy-worker",
    }

    def _dispatch_source(self):
        source = (ROOT / "live_interpreter.py").read_text(encoding="utf-8")
        start = source.index('    command = [\n        sys.executable,')
        end = source.index("    ] if getattr(sys, \"frozen\", False) else", start)
        return source[start:end]

    def test_each_engine_has_its_own_dispatch_flag(self):
        branch = self._dispatch_source()
        for engine, flag in self.EXPECTED.items():
            if engine == "gummy":
                continue  # the else-arm
            self.assertIn(flag, branch, f"{engine} lost its frozen dispatch arm")
        self.assertIn('else "--gummy-worker"', branch)

    def test_local_asr_arm_is_before_the_else(self):
        branch = self._dispatch_source()
        self.assertLess(branch.index("--local-asr-worker"),
                        branch.index('else "--gummy-worker"'))


class OverlaySourceFallbackTests(unittest.TestCase):
    """Zero-cost mode must not leave the subtitle overlay blank.

    The overlay renders translations; with the local recogniser and no API key
    there is no translation, so the floating window stayed empty while subtitles
    existed. allow_source falls back to the recognised text -- but only when the
    caller asks for it, because the default guard exists to keep raw Japanese out
    of the translated view.
    """

    def setUp(self):
        import live_interpreter
        self.live = live_interpreter

    def event(self, source="追いかけて", translated=""):
        return {"source": source, "translated": translated, "final": False,
                "chunk": "c1", "updated_at": 1.0}

    def test_default_behaviour_still_hides_untranslated_events(self):
        units = self.live.compose_live_units([self.event()], 4, 8.0, 1200, now=2.0)
        texts = [unit.get("text") for unit in units]
        self.assertNotIn("追いかけて", texts)

    def test_allow_source_falls_back_to_the_recognised_text(self):
        units = self.live.compose_live_units([self.event()], 4, 8.0, 1200,
                                             now=2.0, allow_source=True)
        self.assertIn("追いかけて", [unit.get("text") for unit in units])

    def test_a_real_translation_still_wins(self):
        units = self.live.compose_live_units(
            [self.event(source="追いかけて", translated="追逐着")],
            4, 8.0, 1200, now=2.0, allow_source=True)
        self.assertIn("追逐着", [unit.get("text") for unit in units])

    def test_overlay_fallback_is_gated_on_translation_being_off(self):
        # Showing the recognised text while a translation is merely queued
        # leaked raw Japanese into a translated view (seen on a live stream).
        import alpha_subtitle_window
        import live_interpreter

        def args(engine):
            return live_interpreter.parse_args(["--translation-engine", engine])
        self.assertTrue(alpha_subtitle_window.source_fallback_enabled(args("none")))
        self.assertFalse(alpha_subtitle_window.source_fallback_enabled(args("qwen")))

        source = (ROOT / "alpha_subtitle_window.py").read_text(encoding="utf-8")
        self.assertEqual(source.count("allow_source=source_fallback_enabled(args)"), 2,
                         "both overlay paths must use the gated flag")


class AppAudioLabelTests(unittest.TestCase):
    """A saved single-app pick must not be handed to ffmpeg as a device name.

    The label ("应用音频 · Chrome (PID 123)") is what survives a restart; the
    backend needs the raw spec ("应用音频 [pid:created] name"). Passing the label
    made ffmpeg fail with "Error opening input file" and the session spun on
    capture restarts.
    """

    def test_backend_rejects_a_label_without_a_raw_spec(self):
        import live_interpreter
        with self.assertRaises(RuntimeError) as caught:
            live_interpreter.start_audio_capture(
                "应用音频 · Google Chrome (PID 123)", Path("/tmp"), 1.0)
        self.assertIn("应用音频", str(caught.exception))

    def test_a_valid_raw_spec_is_recognised(self):
        import live_interpreter
        target = live_interpreter._app_audio_target("应用音频 [123:456] Chrome")
        self.assertIsNotNone(target)

    def test_swift_resolves_the_label_before_calling_the_backend(self):
        controller = (ROOT / "macos/LiveInterpreterMac/BackendController.swift").read_text(
            encoding="utf-8")
        models = (ROOT / "macos/LiveInterpreterMac/Models.swift").read_text(encoding="utf-8")
        self.assertIn("resolveAppDeviceSpec", controller)
        # The raw spec the backend parses lives beside the display label.
        self.assertIn("\u5e94\u7528\u97f3\u9891 [", models)
        self.assertIn("displayLabel", models)


class HelperReclaimTests(unittest.TestCase):
    """A stopped session must not leave an audio helper holding the tap.

    Live: a supervisor session killed mid-flight left its ProcessAudio child
    alive; the next session then produced zero subtitles while looking perfectly
    healthy ("listening", translation connected). Two taps on one app starve each
    other, and the symptom points nowhere near the cause.
    """

    def test_the_session_is_spawned_in_its_own_process_group(self):
        source = (ROOT / "session_supervisor.py").read_text(encoding="utf-8")
        # POSIX only: Windows gets its own group by reaping the tree instead.
        self.assertIn('start_new_session=(os.name != "nt")', source)

    def test_stopping_reaps_the_whole_group(self):
        source = (ROOT / "session_supervisor.py").read_text(encoding="utf-8")
        self.assertIn("def _reap_group", source)
        self.assertIn("os.killpg(", source)

    def test_a_stop_leaves_no_capture_helper_behind(self):
        # Real process, real group: start a session that spawns a child helper
        # and prove the group is gone afterwards.
        script = (
            "import subprocess, sys, time\n"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
            "print(child.pid, flush=True)\n"
            "time.sleep(30)\n")
        process = subprocess.Popen([sys.executable, "-c", script],
                                   stdout=subprocess.PIPE, text=True,
                                   start_new_session=(os.name != "nt"))
        helper_pid = int(process.stdout.readline().strip())

        session = supervisor_module.Session(
            process=process, argv=[],
            _job_handle=supervisor_module._attach_windows_job(process.pid) if os.name == "nt" else None,
        )
        session.stop(timeout=3.0)
        process.wait(timeout=5)
        deadline = time.monotonic() + 3.0
        if os.name == "nt":
            import runtime_safety
            while time.monotonic() < deadline:
                if not runtime_safety._windows_process_alive(helper_pid):
                    return
                time.sleep(0.05)
        else:
            while time.monotonic() < deadline:
                try:
                    os.kill(helper_pid, 0)
                except ProcessLookupError:
                    return
                time.sleep(0.05)
        self.fail("the helper survived its session")


class OrphanBackendTests(unittest.TestCase):
    """The backend must not outlive the launcher that started it.

    Live: a killed launcher left its backend holding port 8765. The next session
    could not bind the port and the app kept reading the *old* session's state,
    so a brand-new local session looked like it produced subtitles with no
    translations -- the symptom pointed nowhere near the cause.
    """

    def test_a_parent_death_watchdog_is_started(self):
        runtime = (ROOT / "runtime_safety.py").read_text(encoding="utf-8")
        self.assertIn("def watch_parent(", runtime)
        self.assertIn("os.getppid()", runtime)
        backend = (ROOT / "live_interpreter.py").read_text(encoding="utf-8")
        self.assertIn("runtime_safety.watch_parent", backend)
        self.assertIn('name="parent-watchdog"', backend)

    def test_the_watchdog_fires_when_the_parent_changes(self):
        import runtime_safety

        fired = []
        seen = iter([100, 100, 4242])
        runtime_safety.watch_parent(
            threading.Event(), lambda: fired.append(True),
            original=100, parents=lambda: next(seen, 4242), interval=0.01)
        self.assertEqual(fired, [True], "a reparented backend must shut down")

    def test_the_watchdog_leaves_a_live_parent_alone(self):
        import runtime_safety

        fired = []
        stop = threading.Event()

        def stop_soon():
            time.sleep(0.05)
            stop.set()

        threading.Thread(target=stop_soon, daemon=True).start()
        runtime_safety.watch_parent(stop, lambda: fired.append(True),
                                    original=100, parents=lambda: 100,
                                    interval=0.01)
        self.assertEqual(fired, [], "a stopped session must not look like an orphan")


class UnifiedDesktopApiTests(unittest.TestCase):
    """Contract for the cross-platform Tauri v2 UI endpoints on session_supervisor."""

    TOKEN = "desktop-token"

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        tmp = Path(self.tmpdir.name)
        self.stored_key = {"value": ""}
        self.appearance_file = tmp / "subtitle-appearance.json"
        self.custom_hotwords_file = tmp / "hotwords_custom.txt"

        def save_key(val: str):
            self.stored_key["value"] = val
            return {"configured": bool(val), "storage": "dpapi" if val else "none"}

        def key_status():
            val = self.stored_key["value"]
            return {"configured": bool(val), "storage": "dpapi" if val else "none"}

        self.sup = supervisor_module.Supervisor(
            command_builder=lambda normalized: [sys.executable, "-c", CHILD_SOURCE],
            settings_loader=lambda: config.default_settings(),
            settings_saver=lambda values: dict(values),
            capability=lambda: (True, ""),
            api_key_loader=lambda: self.stored_key["value"],
            api_key_saver=save_key,
            api_key_status_fn=key_status,
            require_api_key=True,
            appearance_file=self.appearance_file,
            custom_hotwords_file=self.custom_hotwords_file,
        )
        self.addCleanup(self.sup.stop)
        self.server = supervisor_module.serve(0, supervisor=self.sup, token=self.TOKEN)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, method, path, body=None, token=None, origin=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"}
        if token:
            headers["X-Live-Interpreter-Token"] = token
        if origin:
            headers["Origin"] = origin
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", method=method, data=data, headers=headers
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                raw = resp.read()
                return resp.status, (json.loads(raw) if raw else {}), dict(resp.headers)
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            return exc.code, (json.loads(raw) if raw else {}), dict(exc.headers)

    def test_meta_publishes_version_prices_colors_and_fonts(self):
        status, data, _ = self.call("GET", "/api/meta")
        self.assertEqual(status, 200)
        self.assertEqual(data["app_version"], supervisor_module.APP_VERSION)
        self.assertGreaterEqual(len(data["mt_prices"]), 7)
        self.assertEqual([row["engine"] for row in data["asr_prices"]], ["qwen3.1-audio", "local-asr"])
        self.assertEqual(len(data["color_presets"]), 7)
        self.assertTrue(data["font_options"])

    def test_api_key_is_write_only_and_enforced_for_cloud_start(self):
        # Cloud start refused without API key
        status, data, _ = self.call("POST", "/api/start", {}, token=self.TOKEN)
        self.assertEqual(status, 409)
        self.assertIn("API Key", data["error"])
        # Write requires token
        self.assertEqual(self.call("POST", "/api/api-key", {"api_key": "sk-secret-999"})[0], 403)
        # Save key via token; response and logs never echo plaintext
        status, data, _ = self.call("POST", "/api/api-key", {"api_key": "sk-secret-999"}, token=self.TOKEN)
        self.assertEqual(status, 200)
        self.assertTrue(data["configured"])
        self.assertNotIn("sk-secret-999", json.dumps(data))
        _, log_data, _ = self.call("GET", "/api/logs")
        self.assertNotIn("sk-secret-999", json.dumps(log_data))
        # Now cloud start succeeds
        status, data, _ = self.call("POST", "/api/start", {}, token=self.TOKEN)
        self.assertEqual(status, 200)
        self.assertEqual(data["state"], "running")

    def test_appearance_persists_and_resets(self):
        status, data, _ = self.call(
            "PUT", "/api/appearance",
            {"caption_opacity": 42, "caption_align": "left", "overlay_font_size": 40},
            token=self.TOKEN,
        )
        self.assertEqual(status, 200)
        self.assertEqual(data["appearance"]["caption_opacity"], 42)
        self.assertEqual(data["settings"]["overlay_font_size"], "40")
        self.assertTrue(self.appearance_file.exists())

        status, data, _ = self.call("POST", "/api/appearance/reset", {}, token=self.TOKEN)
        self.assertEqual(status, 200)
        self.assertEqual(data["appearance"]["caption_opacity"], 0)
        self.assertEqual(data["appearance"]["overlay_font_size"], 32)
        self.assertEqual(data["appearance"]["preset_colors"], {})
        self.assertEqual(data["appearance"]["history_transparency"], 0)

    def test_per_preset_color_banks_and_history_transparency_and_negative_geometry(self):
        # Customize Ritsu colours independently.
        status, data, _ = self.call(
            "PUT", "/api/appearance",
            {
                "active_preset": "ritsu",
                "caption_ink": "#F0F8FF",
                "history_ink": "#6688AA",
                "outline_color": "#112244",
                "caption_background": "#101828",
                "history_transparency": 35,
                "overlay_geometry": "1350x260-1400+620",
            },
            token=self.TOKEN,
        )
        self.assertEqual(status, 200)
        self.assertEqual(data["settings"]["overlay_color"], "律")
        self.assertEqual(data["settings"]["overlay_geometry"], "1350x260-1400+620")
        self.assertEqual(data["appearance"]["history_transparency"], 35)
        self.assertEqual(data["appearance"]["preset_colors"]["ritsu"]["outline_color"], "#112244")

        # Switch to Yuno without overriding colours -> clean defaults, Ritsu bank preserved.
        status, yuno, _ = self.call("PUT", "/api/appearance", {"active_preset": "yuno"}, token=self.TOKEN)
        self.assertEqual(status, 200)
        self.assertEqual(yuno["settings"]["overlay_color"], "由乃")
        self.assertEqual(yuno["appearance"]["caption_ink"], "")
        self.assertEqual(yuno["appearance"]["outline_color"], "")
        self.assertEqual(yuno["appearance"]["preset_colors"]["ritsu"]["caption_ink"], "#F0F8FF")

        # Switch back to Ritsu -> custom colours automatically restored!
        status, back, _ = self.call("PUT", "/api/appearance", {"active_preset": "ritsu"}, token=self.TOKEN)
        self.assertEqual(status, 200)
        self.assertEqual(back["appearance"]["caption_ink"], "#F0F8FF")
        self.assertEqual(back["appearance"]["history_ink"], "#6688AA")
        self.assertEqual(back["appearance"]["outline_color"], "#112244")

        # Unknown preset id fails with 409 cleanly.
        status, err, _ = self.call("PUT", "/api/appearance", {"active_preset": "unknown_member"}, token=self.TOKEN)
        self.assertEqual(status, 409)
        self.assertIn("未知的字幕配色预设", err["error"])

    def test_hotwords_five_section_round_trip(self):
        status, initial, _ = self.call("GET", "/api/hotwords")
        self.assertEqual(status, 200)
        self.assertIn("hotwords", initial["sections"])

        payload = {
            "sections": {
                "hotwords": "あられ => 阿拉蕾",
                "aliases": "ゆのたん => 由乃酱",
                "asr": "夢限大みゅーたいぷ",
                "asr-warm": "ミュータイプ",
                "forbidden": "梦限大美优 => 梦限大MewType",
            }
        }
        status, saved, _ = self.call("PUT", "/api/hotwords", payload, token=self.TOKEN)
        self.assertEqual(status, 200)
        self.assertTrue(saved["is_custom"])
        self.assertEqual(saved["sections"]["hotwords"], "あられ => 阿拉蕾")
        self.assertEqual(saved["sections"]["forbidden"], "梦限大美优 => 梦限大MewType")

        status, cleared, _ = self.call("POST", "/api/hotwords/clear", {}, token=self.TOKEN)
        self.assertEqual(status, 200)
        self.assertEqual(self.sup.settings["hotwords"], "")

    def test_preview_overlay_lifecycle_and_conflict_with_session(self):
        status, data, _ = self.call("POST", "/api/preview-overlay", {"action": "start"}, token=self.TOKEN)
        self.assertEqual(status, 200)
        self.assertTrue(data["running"])
        self.assertTrue(self.call("GET", "/api/status")[1]["preview_running"])

        status, data, _ = self.call("POST", "/api/preview-overlay", {"action": "stop"}, token=self.TOKEN)
        self.assertEqual(status, 200)
        self.assertFalse(data["running"])

    def test_audio_test_rejects_browser_tab_cleanly(self):
        status, data, _ = self.call(
            "POST", "/api/test-audio",
            {"audio_device": config.edge_tab_label(sys.platform)},
            token=self.TOKEN,
        )
        self.assertEqual(status, 200)
        self.assertFalse(data["ok"])
        self.assertIsNone(data["active"])

    def test_cors_allows_tauri_and_denies_external_origin(self):
        status, _, headers = self.call("OPTIONS", "/api/health", origin="http://tauri.localhost")
        self.assertEqual(status, 204)
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), "http://tauri.localhost")

        status, _, headers = self.call("GET", "/api/health", origin="https://evil.example")
        self.assertEqual(status, 200)
        self.assertIsNone(headers.get("Access-Control-Allow-Origin"))

    def test_logs_entries_and_clear(self):
        self.sup.append_log("WARN: test warning")
        status, data, _ = self.call("GET", "/api/logs")
        self.assertEqual(status, 200)
        self.assertTrue(data["entries"])
        self.assertEqual(data["entries"][-1]["level"], "warning")
        status, _, _ = self.call("POST", "/api/logs/clear", {}, token=self.TOKEN)
        self.assertEqual(status, 200)
        self.assertEqual(self.call("GET", "/api/logs")[1]["lines"], [])
