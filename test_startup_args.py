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
        # The decision layer is not Qwen-only any more: Paraformer carries the
        # same flags (the capability matrix decides whether the UI offers it).
        # The chunk-commit/precision switches remain Qwen-only.
        self.assertIn("--core-name-decision", command, command)
        self.assertIn("--term-decision-tier", command, command)
        for flag in ("--chunk-commit", "--precision-hotwords"):
            self.assertNotIn(flag, command, command)
        parsed = paraformer_mt_worker.parse_args(command[2:])
        self.assertEqual(parsed.source_language, "auto")
        self.assertTrue(parsed.core_name_decision)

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


class LocalEngineStartupTests(unittest.TestCase):
    """The local recogniser rides the worker channel but needs no cloud key."""

    def _capture(self, extra):
        with tempfile.TemporaryDirectory() as directory:
            args = parse_args(["--work-dir", directory, *extra])
            stop = threading.Event()
            with mock.patch.dict(os.environ, {"DASHSCOPE_API_KEY": "test"}), mock.patch(
                "live_interpreter.run_cloud_session", side_effect=lambda *unused: stop.set()
            ) as session:
                cloud_stream_loop(args, State(), stop, {"proc": None}, {"proc": None},
                                  BrowserAudioInput())
            return session.call_args.args[7]

    def test_local_engine_uses_its_own_worker_and_keeps_the_pipeline(self):
        command = self._capture([
            "--asr-engine", "local-asr",
            "--audio-device", "__edge_tab_audio__",
            "--hotwords", "hotwords/yumemita_bangdream_strict.txt",
        ])
        self.assertTrue(any("haas_local_worker.py" in str(part) for part in command), command)
        # Localising the recogniser must not localise the pipeline: the glossary
        # still drives the MT terms, and translation stays on.
        self.assertIn("--hotwords", command, command)
        self.assertNotIn("--no-translation", command)
        self.assertEqual(command[command.index("--hotwords-injection") + 1], "off")
        self.assertIn("--mt-model", command)
        self.assertNotIn("--asr-backup", command)

    def test_local_engine_needs_no_api_key(self):
        with tempfile.TemporaryDirectory() as directory:
            args = parse_args(["--asr-engine", "local-asr", "--work-dir", directory,
                               "--audio-device", "__edge_tab_audio__"])
            stop = threading.Event()
            with mock.patch.dict(os.environ, {}, clear=False), mock.patch(
                "live_interpreter.run_cloud_session", side_effect=lambda *unused: stop.set()
            ) as session:
                os.environ.pop("DASHSCOPE_API_KEY", None)
                cloud_stream_loop(args, State(), stop, {"proc": None}, {"proc": None},
                                  BrowserAudioInput())
            self.assertTrue(session.called)

    def test_backup_engine_is_forwarded_and_never_self_paired(self):
        command = self._capture([
            "--asr-engine", "qwen3.1-audio",
            "--asr-backup-engine", "paraformer-mt",
        ])
        self.assertIn("--asr-backup", command)
        self.assertEqual(command[command.index("--asr-backup-engine") + 1], "paraformer-mt")

        same = parse_args(["--asr-engine", "paraformer-mt",
                           "--asr-backup-engine", "paraformer-mt"])
        self.assertEqual(same.asr_engine, same.asr_backup_engine)

    def test_local_backup_engine_switches_the_fallback_command(self):
        import asr_fallback
        import argparse
        args = argparse.Namespace(asr_backup_engine="local-asr", asr_backup_max_end_silence=500,
                                  gummy_max_end_silence=300)
        self.assertEqual(asr_fallback.backup_engine_of(args), "local-asr")
        command = asr_fallback.build_backup_command(args, None)
        self.assertTrue(any("haas_local_worker.py" in str(part) for part in command), command)
        self.assertIn("500", command)


class LocalBackupCommandTests(unittest.TestCase):
    """A hand-over must keep the pipeline, not just the recogniser.

    The local backup used to start with --no-translation, so a stall silently
    flipped the subtitles from Chinese to raw Japanese mid-stream. The pipeline
    already falls back to the source text when translation fails, so the backup
    can simply try.
    """

    def _backup(self, argv):
        import asr_fallback
        import haas_local_worker
        import live_interpreter
        args = live_interpreter.parse_args(["--audio-device", "x"] + argv)
        command = asr_fallback.build_backup_command(args, None)
        return command, haas_local_worker.parse_args([str(part) for part in command[2:]])

    def test_the_local_backup_translates_and_carries_the_glossary(self):
        command, parsed = self._backup([
            "--asr-engine", "qwen3.1-audio", "--asr-backup-engine", "local-asr",
            "--hotwords", "hotwords/yumemita_bangdream_strict.txt",
            "--aliyun-workspace-id", "ws-test"])
        self.assertTrue(parsed.translation_enabled)
        self.assertEqual(parsed.mt_model, "qwen3.8-max")
        self.assertEqual(parsed.workspace_id, "ws-test")
        self.assertTrue(parsed.hotwords)

    def test_translation_off_still_wins(self):
        _, parsed = self._backup([
            "--asr-engine", "qwen3.1-audio", "--asr-backup-engine", "local-asr",
            "--translation-engine", "none"])
        self.assertFalse(parsed.translation_enabled)
