"""The supervisor is the single owner of a live session.

These tests pin the contract a UI is allowed to rely on: settings round-trip
through the shared schema, start/stop are idempotent and guarded, logs can be
tailed by cursor, and every mutating call needs the session token. They run a
real child process so "running" means a process, not a flag.
"""
import json
import os
import sys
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

    def test_local_engine_is_never_paired_as_a_backup(self):
        # engine_pairing only offers Paraformer in the backup slot, so a request
        # naming the local engine there is normalised away rather than accepted.
        self.sup.update_settings({"asr_engine": "qwen3.1-audio",
                                  "asr_backup_engine": "local-asr"})
        self.assertEqual(self.sup.settings["asr_backup_engine"], "paraformer-mt")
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
        self.assertEqual(result["settings"]["asr_engine"], "paraformer-mt")

    def test_edge_tab_audio_with_a_local_engine_is_rejected(self):
        with self.assertRaises(supervisor_module.SupervisorError):
            self.sup.update_settings({"asr_engine": "local-asr",
                                      "audio_device": config.edge_tab_label(sys.platform)})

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
            mode = path.stat().st_mode & 0o777
            self.assertEqual(mode, 0o600)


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

    def test_index_is_served_with_the_token_injected(self):
        status, body, content_type = self.get("/")
        self.assertEqual(status, 200)
        text = body.decode("utf-8")
        self.assertIn("<title>Live Interpreter</title>", text)
        self.assertIn("supervisor-token", text)
        self.assertIn(self.TOKEN, text)
        self.assertIn("text/html", content_type)

    def test_assets_are_served_with_their_content_types(self):
        status, body, content_type = self.get("/app.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", content_type)
        self.assertIn(b"/api/start", body)
        status, _, content_type = self.get("/styles.css")
        self.assertEqual(status, 200)
        self.assertIn("css", content_type)

    def test_path_traversal_is_refused(self):
        self.assertIsNone(supervisor_module.webui_file("/../settings.json"))
        self.assertIsNone(supervisor_module.webui_file("/../../etc/passwd"))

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
