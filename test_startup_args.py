"""Startup-argument contract: default Qwen path and Paraformer legacy path."""
import os
import tempfile
import threading
import unittest
from unittest import mock

import live_interpreter as live
import paraformer_mt_worker
import qwen_asr_stream_worker
from live_interpreter import BrowserAudioInput, State, cloud_stream_loop, parse_args


def captured_worker_command(engine: str) -> list:
    with tempfile.TemporaryDirectory() as directory:
        args = parse_args([
            "--asr-engine", engine,
            "--audio-device", "__edge_tab_audio__",
            "--work-dir", directory,
            "--aliyun-workspace-id", "test",
        ])
        stop = threading.Event()
        with mock.patch.dict(os.environ, {"DASHSCOPE_API_KEY": "test"}), mock.patch(
            "live_interpreter.run_cloud_session", side_effect=lambda *unused: stop.set()
        ) as session:
            cloud_stream_loop(args, State(), stop, {"proc": None}, {"proc": None},
                              BrowserAudioInput())
        return session.call_args.args[7]


class StartupArgumentTests(unittest.TestCase):
    def test_qwen_default_command_contains_latest_flags_and_worker_parses_it(self):
        command = captured_worker_command("qwen3.1-audio")
        for flag in ("--core-name-decision", "--chunk-commit",
                     "--precision-hotwords", "--term-decision-tier"):
            self.assertIn(flag, command, command)
        self.assertEqual(command[command.index("--term-decision-tier") + 1], "2")
        # Skip interpreter/script prefix and parse the exact worker args.
        parsed = qwen_asr_stream_worker.parse_args(command[2:])
        self.assertTrue(parsed.core_name_decision)
        self.assertTrue(parsed.chunk_commit)
        self.assertTrue(parsed.precision_hotwords)
        self.assertEqual(parsed.term_decision_tier, 2)

    def test_paraformer_default_command_keeps_legacy_args_and_worker_parses_it(self):
        command = captured_worker_command("paraformer-mt")
        for flag in ("--core-name-decision", "--chunk-commit",
                     "--precision-hotwords", "--term-decision-tier"):
            self.assertNotIn(flag, command, command)
        parsed = paraformer_mt_worker.parse_args(command[2:])
        self.assertEqual(parsed.source_language, "auto")

    def test_backend_accepts_launcher_experimental_defaults(self):
        args = parse_args([
            "--asr-engine", "qwen3.1-audio",
            "--audio-device", "__edge_tab_audio__",
            "--work-dir", tempfile.gettempdir(),
            "--aliyun-workspace-id", "test",
            "--core-name-decision", "--chunk-commit", "--precision-hotwords",
            "--term-decision-tier", "2",
        ])
        self.assertTrue(args.core_name_decision)
        self.assertTrue(args.chunk_commit)
        self.assertTrue(args.precision_hotwords)
        self.assertEqual(args.term_decision_tier, 2)

    def test_backend_defaults_are_latest_without_explicit_flags(self):
        args = parse_args(["--work-dir", tempfile.gettempdir()])
        self.assertTrue(args.core_name_decision)
        self.assertTrue(args.chunk_commit)
        self.assertTrue(args.precision_hotwords)
        self.assertEqual(args.term_decision_tier, 2)


if __name__ == "__main__":
    unittest.main()
