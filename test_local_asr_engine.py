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

    def test_qwen_main_can_pair_with_paraformer(self):
        self.assertEqual(
            pairing.backup_options("qwen3.1-audio", CHOICES), ["paraformer-mt"])

    def test_local_main_has_no_backup_slot(self):
        # A local main engine must not offer a second local slot, and the
        # cloud-to-local hand-over path is not implemented for that direction.
        self.assertEqual(pairing.backup_options("local-asr", CHOICES), [])
        self.assertEqual(pairing.reconcile_backup("local-asr", "paraformer-mt", CHOICES), "")

    def test_local_engine_is_never_offered_as_backup(self):
        for main in CHOICES:
            self.assertNotIn("local-asr", pairing.backup_options(main, CHOICES))

    def test_illegal_stored_backup_falls_back_to_paraformer(self):
        self.assertEqual(pairing.reconcile_backup("qwen3.1-audio", "gummy", CHOICES),
                         "paraformer-mt")
        self.assertEqual(pairing.reconcile_backup("paraformer-mt", "paraformer-mt", CHOICES),
                         "")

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

    def test_model_search_prefers_the_explicit_path(self):
        with mock.patch.object(Path, "is_file", return_value=True):
            paths = self.worker.model_search_paths("/opt/models/x.safetensors", "/opt/dir")
        self.assertEqual(paths[0], Path("/opt/models/x.safetensors"))
        self.assertEqual(paths[1].name, "haas-ja-ternary.safetensors")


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
            with mock.patch("urllib.request.urlopen",
                            return_value=self._fake_response(b"x" * 10)):
                with self.assertRaises(self.dl.DownloadError) as caught:
                    self.dl.download(target=target)
            self.assertIn("大小不符", str(caught.exception))
            self.assertFalse(target.exists())
            self.assertEqual(list(Path(directory).glob("*.part")), [])

    def test_rejects_a_wrong_hash(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / self.dl.MODEL_FILENAME
            payload = b"\0" * self.dl.MODEL_BYTES
            with mock.patch("urllib.request.urlopen",
                            return_value=self._fake_response(payload)):
                with self.assertRaises(self.dl.DownloadError) as caught:
                    self.dl.download(target=target)
            self.assertIn("校验失败", str(caught.exception))
            self.assertFalse(target.exists())
            self.assertEqual(list(Path(directory).glob("*.part")), [])

    def test_network_failure_is_wrapped(self):
        import tempfile
        import urllib.error
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / self.dl.MODEL_FILENAME
            with mock.patch("urllib.request.urlopen",
                            side_effect=urllib.error.URLError("no route")):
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

    def test_looks_complete_is_size_only(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "x.safetensors"
            self.assertFalse(self.dl.looks_complete(target))
            target.write_bytes(b"short")
            self.assertFalse(self.dl.looks_complete(target))


if __name__ == "__main__":
    unittest.main()
