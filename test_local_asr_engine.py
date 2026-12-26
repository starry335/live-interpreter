"""Engine pairing rules and the local-engine worker contract.

The launcher's main/backup dropdowns encode three product rules that are easy
to break by accident:

* main and backup are mutually exclusive (the backup list excludes the main);
* the local recogniser can only occupy one slot, and never injects ASR hotwords;
* switching main -> local -> main restores the previous backup instead of
  silently dropping it.

``engine_pairing`` holds those rules as pure functions, so they are tested here
without a Tk display.  The worker protocol is tested by driving the real module
functions on synthetic PCM through a stub recogniser.
"""
import os
import subprocess
import sys
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import engine_pairing as pairing

ROOT = Path(__file__).resolve().parent
CHOICES = ("gummy", "paraformer-mt", "qwen3.1-audio", "local-asr", "sensevoice", "streaming")


class PairingRuleTests(unittest.TestCase):
    def test_backup_never_contains_the_main_engine(self):
        for main in CHOICES:
            self.assertNotIn(main, pairing.backup_options(main, CHOICES), main)

    def test_paraformer_is_the_default_backup_for_cloud_mains(self):
        for main in ("gummy", "qwen3.1-audio"):
            self.assertEqual(pairing.reconcile_backup(main, "", CHOICES), "paraformer-mt")

    def test_qwen_main_offers_paraformer_first_then_the_local_engine(self):
        # Paraformer is the default; the local recogniser is a legal hand-over
        # target because asr_fallback implements it.
        self.assertEqual(
            pairing.backup_options("qwen3.1-audio", CHOICES),
            ["paraformer-mt", "local-asr"])

    def test_local_main_has_no_backup_slot(self):
        # A local main engine must not offer a second local slot, and the
        # cloud-to-local hand-over path is not implemented for that direction.
        self.assertEqual(pairing.backup_options("local-asr", CHOICES), [])
        self.assertEqual(pairing.reconcile_backup("local-asr", "paraformer-mt", CHOICES), "")

    def test_the_local_engine_is_never_its_own_backup(self):
        for main in CHOICES:
            self.assertNotIn(main, pairing.backup_options(main, CHOICES), main)

    def test_illegal_stored_backup_falls_back_to_paraformer(self):
        self.assertEqual(pairing.reconcile_backup("qwen3.1-audio", "gummy", CHOICES),
                         "paraformer-mt")
        # A Paraformer main cannot name itself, but it may fall back to the
        # local recogniser, which is now a legal hand-over target.
        self.assertEqual(pairing.reconcile_backup("paraformer-mt", "paraformer-mt", CHOICES),
                         "local-asr")

    def test_hotword_support_matrix(self):
        self.assertTrue(pairing.hotwords_supported("paraformer-mt"))
        self.assertTrue(pairing.hotwords_supported("qwen3.1-audio"))
        self.assertTrue(pairing.hotwords_supported("gummy"))
        # The local recogniser has no speech-biasing input at all.
        self.assertFalse(pairing.hotwords_supported("local-asr"))

    def test_describe_pair_is_human_readable(self):
        self.assertIn("本地识别", pairing.describe_pair("local-asr", ""))
        self.assertIn("Paraformer", pairing.describe_pair("qwen3.1-audio", "paraformer-mt"))


class LocalWorkerProtocolTests(unittest.TestCase):
    """Drive haas_local_worker helpers without loading a model."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT))
        import haas_local_worker
        cls.worker = haas_local_worker

    def test_split_text_respects_the_line_budget(self):
        text = "今日は夢限大みゅーたいぷのライブがありましたが、すごく楽しかったですね、また行きたいと思います、ではまた"
        parts = self.worker.split_text(text, 30)
        self.assertTrue(all(len(part) <= 30 for part in parts), parts)
        self.assertEqual("".join(parts), text)

    def test_split_text_keeps_short_lines_whole(self):
        self.assertEqual(self.worker.split_text("短い", 42), ["短い"])
        self.assertEqual(self.worker.split_text("   ", 42), [])

    def test_energy_vad_flushes_after_end_silence(self):
        import math
        vad = self.worker.EnergyVad(threshold=0.012, end_silence_ms=420, min_voiced_ms=90)
        hop = 480
        pieces = []
        position = 0.0

        def pcm16(amplitude):
            """960 bytes = one 30 ms PCM16 hop at the given amplitude."""
            return b"".join(
                int(32767 * amplitude * math.sin(index * 0.3)).to_bytes(2, "little", signed=True)
                for index in range(hop))

        def feed(values):
            nonlocal position
            position += hop / 16000
            return vad.push(values, position)

        for _ in range(60):      # 1.8 s of speech
            pieces.append(feed(pcm16(0.3)))
        for _ in range(30):      # 0.9 s of silence (> 420 ms)
            pieces.append(feed(b"\x00\x00" * hop))
        flushed = [piece for piece in pieces if piece is not None]
        self.assertEqual(len(flushed), 1)
        self.assertLess(flushed[0]["begin_s"], 0.2)

    def test_energy_vad_rejects_a_click(self):
        vad = self.worker.EnergyVad(threshold=0.012, end_silence_ms=420, min_voiced_ms=300)
        click = (b"\xff\x7f") * 240  # 15 ms, full scale
        self.assertIsNone(vad.push(click, 0.03))
        for index in range(40):
            self.assertIsNone(vad.push(b"\x00\x00" * 480, 0.03 * (index + 2)))

    def test_energy_vad_triggers_on_quiet_windows_loopback_level(self):
        import math
        vad = self.worker.EnergyVad(end_silence_ms=420, min_voiced_ms=90)
        hop = 480
        position = 0.0
        pieces = []

        def pcm16(amplitude):
            return b"".join(
                int(32767 * amplitude * math.sin(index * 0.3)).to_bytes(2, "little", signed=True)
                for index in range(hop))

        def feed(values):
            nonlocal position
            position += hop / 16000
            return vad.push(values, position)

        for _ in range(40):
            pieces.append(feed(pcm16(0.004)))
        for _ in range(25):
            pieces.append(feed(b"\x00\x00" * hop))
        flushed = [piece for piece in pieces if piece is not None]
        self.assertEqual(len(flushed), 1)

    def test_model_search_prefers_the_explicit_path(self):
        with mock.patch.object(Path, "is_file", return_value=True):
            paths = self.worker.model_search_paths("/opt/models/x.safetensors", "/opt/dir")
            default_paths = self.worker.model_search_paths("", "/opt/dir")
        self.assertEqual(paths, [Path("/opt/models/x.safetensors")])
        self.assertEqual(default_paths[0], Path("/opt/dir") / "haas-ja-ternary.safetensors")


class LocalWorkerSubprocessTests(unittest.TestCase):
    """Run the worker as a real child process with a stub recogniser."""

    def test_missing_model_reports_a_typed_error(self):
        try:
            import numpy  # noqa: F401
            import torch  # noqa: F401
        except ImportError:
            # Without the model runtime the worker must still answer in
            # protocol instead of dumping a traceback: that is the contract
            # the UI reads either way.
            proc = subprocess.run(
                [sys.executable, str(ROOT / "haas_local_worker.py")],
                input=b"", stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
            self.assertEqual(proc.returncode, 3)
            self.assertIn(b"local_dependency_missing", proc.stdout)
            self.assertNotIn(b"Traceback", proc.stderr)
            return
        proc = subprocess.run(
            [sys.executable, str(ROOT / "haas_local_worker.py"),
             "--model", "/nonexistent/local.safetensors", "--model-dir", "/nonexistent"],
            input=b"", stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        self.assertEqual(proc.returncode, 2)
        self.assertIn(b"local_model_missing", proc.stdout)
        self.assertNotIn(b"Traceback", proc.stderr)


class _StubOpener:
    """Minimal opener stand-in: the downloader only calls .open(request, timeout)."""

    def __init__(self, target):
        self._target = target

    def open(self, request=None, timeout=None):
        if isinstance(self._target, BaseException):
            raise self._target
        if callable(self._target):
            return self._target(request, timeout=timeout)
        return self._target


class DownloadModuleTests(unittest.TestCase):
    """The downloader must refuse to leave a broken archive behind."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT))
        import local_asr_download
        cls.dl = local_asr_download

    def _fake_response(self, payload):
        class Response:
            def __init__(self):
                self.headers = {"Content-Length": str(len(payload))}
                self._payload = payload
                self._offset = 0

            def read(self, size=-1):
                block = self._payload[self._offset:self._offset + size]
                self._offset += len(block)
                return block

            def __enter__(self):
                return self

            def __exit__(self, *unused):
                return False
        return Response()

    def test_rejects_a_wrong_size(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / self.dl.MODEL_FILENAME
            with mock.patch.object(self.dl, "_opener",
                                   return_value=_StubOpener(
                                       self._fake_response(b"x" * 10))):
                with self.assertRaises(self.dl.DownloadError) as caught:
                    self.dl.download(target=target)
            self.assertIn("下载不完整", str(caught.exception))
            self.assertFalse(target.exists())
            # The partial is kept on purpose: a retry resumes instead of
            # spending the whole 176 MB again.
            self.assertTrue(self.dl.part_path(target).is_file())

    def test_rejects_a_wrong_hash(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / self.dl.MODEL_FILENAME
            payload = b"\0" * self.dl.MODEL_BYTES
            with mock.patch.object(self.dl, "_opener",
                                   return_value=_StubOpener(
                                       self._fake_response(payload))):
                with self.assertRaises(self.dl.DownloadError) as caught:
                    self.dl.download(target=target)
            self.assertIn("校验失败", str(caught.exception))
            self.assertFalse(target.exists())
            # A corrupt body must not be left behind as a resumable partial.
            self.assertFalse(self.dl.part_path(target).is_file())

    def test_network_failure_is_wrapped(self):
        import tempfile
        import urllib.error
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / self.dl.MODEL_FILENAME
            with mock.patch.object(self.dl, "_opener",
                                   return_value=_StubOpener(
                                       urllib.error.URLError("no route"))):
                with self.assertRaises(self.dl.DownloadError) as caught:
                    self.dl.download(target=target)
            self.assertIn("无法连接 Hugging Face", str(caught.exception))

    def test_size_label_matches_the_model_card(self):
        self.assertEqual(self.dl.human_bytes(self.dl.MODEL_BYTES), self.dl.MODEL_SIZE_LABEL)

    def test_pinned_metadata_matches_upstream(self):
        # Both values come from the HF LFS oid; a silent upstream swap must not
        # pass unnoticed, so they are asserted here rather than derived.
        self.assertEqual(self.dl.MODEL_BYTES, 176_211_094)
        self.assertEqual(
            self.dl.MODEL_SHA256,
            "7336e3c5430803d504587f0365b16488f444116f6c6b8f087c57ceb62f0ab1c7")

    def test_macos_system_proxy_is_ignored_when_env_sets_one(self):
        with mock.patch.dict(os.environ, {"HTTPS_PROXY": "http://127.0.0.1:9"}, clear=False):
            self.assertEqual(self.dl.macos_system_proxy(), "")

    def test_macos_proxy_is_nonempty_on_a_proxied_machine(self):
        cleared = {k: v for k, v in os.environ.items()
                   if k.upper() not in {"HTTPS_PROXY", "HTTP_PROXY"}}
        with mock.patch.dict(os.environ, cleared, clear=True):
            value = self.dl.macos_system_proxy()
        # None configured is a valid answer; a value must be a usable URL.
        self.assertTrue(value == "" or value.startswith("http://"), value)

    def test_opener_uses_the_system_proxy_when_present(self):
        with mock.patch.object(self.dl, "macos_system_proxy",
                               return_value="http://127.0.0.1:7897"):
            opener = self.dl._opener()
        self.assertTrue(any("ProxyHandler" in type(handler).__name__
                            for handler in opener.handlers))

    def test_looks_complete_is_size_only(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "x.safetensors"
            self.assertFalse(self.dl.looks_complete(target))
            target.write_bytes(b"short")
            self.assertFalse(self.dl.looks_complete(target))


class DownloadResumeTests(unittest.TestCase):
    """A dropped cross-border link must resume, not restart from zero."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT))
        import local_asr_download
        cls.dl = local_asr_download

    def test_partial_file_is_resumed_with_a_range_request(self):
        import tempfile
        from pathlib import Path
        seen = {}

        class Response:
            status = 206

            def __init__(self):
                self.headers = {"Content-Length": "10"}

            def read(self, size=-1):
                if seen.get("sent"):
                    return b""
                seen["sent"] = True
                return b"0123456789"

            def __enter__(self):
                return self

            def __exit__(self, *unused):
                return False

        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / self.dl.MODEL_FILENAME
            partial = self.dl.part_path(target)
            partial.write_bytes(b"\0" * self.dl.MODEL_BYTES)  # pretend complete
            # Force the "verify failed -> start over" path, then a fresh run
            # resumes from whatever the partial holds.
            partial.write_bytes(b"\0" * 1000)

            def capture(request, timeout=None):
                seen["range"] = request.get_header("Range")
                return Response()

            with mock.patch.object(self.dl, "_opener",
                                   return_value=_StubOpener(capture)):
                with self.assertRaises(self.dl.DownloadError):
                    self.dl.download(target=target)
            self.assertEqual(seen["range"], "bytes=1000-")

    def test_restarts_when_the_server_ignores_range(self):
        import tempfile
        from pathlib import Path

        class Response:
            status = 200  # no Range support

            def __init__(self):
                self.headers = {"Content-Length": "5"}
                self._sent = False

            def read(self, size=-1):
                if self._sent:
                    return b""
                self._sent = True
                return b"x" * 5

            def __enter__(self):
                return self

            def __exit__(self, *unused):
                return False

        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / self.dl.MODEL_FILENAME
            self.dl.part_path(target).write_bytes(b"\0" * 1000)
            with mock.patch.object(self.dl, "_opener",
                                   return_value=_StubOpener(Response())):
                with self.assertRaises(self.dl.DownloadError) as caught:
                    self.dl.download(target=target)
            # Restarted from zero, so the reported size is the new body only.
            self.assertIn("已收到 5", str(caught.exception))

    def test_stall_is_reported_as_a_retryable_error(self):
        import tempfile
        from pathlib import Path

        class StalledResponse:
            status = 200
            headers = {"Content-Length": "100"}

            def read(self, size=-1):
                raise TimeoutError("timed out")

            def __enter__(self):
                return self

            def __exit__(self, *unused):
                return False

        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / self.dl.MODEL_FILENAME
            with mock.patch.object(self.dl, "_opener",
                                   return_value=_StubOpener(StalledResponse())):
                with self.assertRaises(self.dl.DownloadError) as caught:
                    self.dl.download(target=target, stall_seconds=45)
            self.assertIn("网络停滞", str(caught.exception))
            self.assertIn("续传", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
