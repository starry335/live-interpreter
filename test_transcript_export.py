"""Tests for transcript log UTC persistence, privacy-redacted MD/TXT export, and supervisor API."""
from __future__ import annotations

import datetime as dt
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import haas_local_worker
import runtime_safety
import session_supervisor
import transcript_export


class TranscriptExportTests(unittest.TestCase):
    def test_write_daily_event_injects_utc_timestamp(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work_dir = Path(tmp) / "runtime"
            old_dir = runtime_safety._LOG_DIR
            try:
                runtime_safety._LOG_DIR = None
                with mock.patch.dict(os.environ, {"LIVE_INTERPRETER_WORK_DIR": str(work_dir)}):
                    payload = {"event": "result", "sentence_id": "10", "source": "こんにちは", "source_final": True}
                    runtime_safety.write_daily_event(payload)
                    # Caller dict must not be mutated
                    self.assertNotIn("ts_utc", payload)

                today = dt.date.today()
                event_file = work_dir / "logs" / today.isoformat() / f"events_{today.strftime('%Y%m%d')}.jsonl"
                self.assertTrue(event_file.is_file())
                rows = [json.loads(line) for line in event_file.read_text(encoding="utf-8").splitlines() if line.strip()]
                self.assertEqual(len(rows), 1)
                self.assertTrue(rows[0]["ts_utc"].endswith("Z"))
                self.assertIn("T", rows[0]["ts_utc"])
                self.assertEqual(rows[0]["source"], "こんにちは")
            finally:
                runtime_safety._LOG_DIR = old_dir

    def test_frozen_default_work_dir_avoids_portable_bundle_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_local = Path(tmp) / "LocalAppData"
            with mock.patch.object(runtime_safety.sys, "frozen", True, create=True), \
                 mock.patch.object(runtime_safety.sys, "platform", "win32"), \
                 mock.patch.dict(os.environ, {"LOCALAPPDATA": str(fake_local)}):
                resolved = runtime_safety._default_work_dir()
                self.assertEqual(resolved, fake_local / "LiveInterpreter" / "runtime")

    def test_haas_local_worker_emit_persists_daily_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work_dir = Path(tmp) / "runtime"
            old_dir = runtime_safety._LOG_DIR
            try:
                runtime_safety._LOG_DIR = None
                with mock.patch.dict(os.environ, {"LIVE_INTERPRETER_WORK_DIR": str(work_dir)}), \
                     mock.patch("builtins.print"):
                    haas_local_worker.emit({
                        "event": "result",
                        "sentence_id": "local-1",
                        "source": "あめちです",
                        "translation": "我是阿拉蕾",
                        "source_final": True,
                        "translation_final": True,
                    })
                today = dt.date.today()
                event_file = work_dir / "logs" / today.isoformat() / f"events_{today.strftime('%Y%m%d')}.jsonl"
                self.assertTrue(event_file.is_file())
                row = json.loads(event_file.read_text(encoding="utf-8").splitlines()[0])
                self.assertEqual(row["sentence_id"], "local-1")
                self.assertTrue(row["ts_utc"].endswith("Z"))
            finally:
                runtime_safety._LOG_DIR = old_dir

    def test_export_markdown_and_txt_with_decision_hotwords_and_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work_dir = Path(tmp) / "runtime"
            day_dir = work_dir / "logs" / "2027-01-01"
            day_dir.mkdir(parents=True)
            events_file = day_dir / "events_20270101.jsonl"
            events = [
                {
                    "event": "session_config",
                    "ts_utc": "2027-01-01T10:00:00.000Z",
                    "model": "qwen-audio-3.1-asr-flash-streaming",
                    "source_language": "ja",
                },
                {
                    "event": "asr_config",
                    "ts_utc": "2027-01-01T10:00:00.500Z",
                    "model": "qwen-audio-3.1-asr-flash-streaming",
                    "mt_model": "deepseek-v4.1-flash-1214",
                    "core_name_decision": True,
                    "term_decision_tier": 2,
                },
                # Partial onset fragment that should be dropped (no final, no translation, no decision)
                {
                    "event": "result",
                    "ts_utc": "2027-01-01T10:00:01.000Z",
                    "sentence_id": "100",
                    "source": "あめ",
                    "source_final": False,
                },
                {
                    "event": "result",
                    "ts_utc": "2027-01-01T10:00:05.123Z",
                    "sentence_id": "120",
                    "source": r"あめち C:\Users\alice\secret ws-abc123456 sk-secretkey987654",
                    "source_final": True,
                    "begin_time": 120,
                    "end_time": 3400,
                },
                {
                    "event": "core_name_decision",
                    "ts_utc": "2027-01-01T10:00:05.300Z",
                    "sentence_id": "120",
                    "source": "あめち",
                    "actions": [
                        {
                            "surface": "あめち",
                            "action": "keep",
                            "identity": "阿拉蕾",
                            "error_prob": 0.04,
                            "identity_confidence": 0.97,
                        }
                    ],
                    "drops": [],
                    "term_confirmed": ["阿拉蕾"],
                    "term_blocked": [],
                    "latency_ms": 142.4,
                },
                {
                    "event": "hotword_hit",
                    "ts_utc": "2027-01-01T10:00:05.350Z",
                    "sentence_id": "120",
                    "terms": [{"source": "あめち", "target": "阿拉蕾"}],
                },
                {
                    "event": "sentence_state",
                    "ts_utc": "2027-01-01T10:00:05.900Z",
                    "sentence_id": "120",
                    "committed": "阿拉蕾在路径 C:\\Users\\alice\\docs 里。",
                    "live": "",
                    "sentence_final": True,
                    "begin_time": 120,
                    "end_time": 3400,
                },
                # Shortcut decision example
                {
                    "event": "result",
                    "ts_utc": "2027-01-01T10:00:12.000Z",
                    "sentence_id": "500",
                    "source": "仲町あられ最高",
                    "source_final": True,
                },
                {
                    "event": "core_name_decision",
                    "ts_utc": "2027-01-01T10:00:12.010Z",
                    "sentence_id": "500",
                    "shortcut": True,
                    "reading": [{"surface": "仲町あられ", "best_name": "阿拉蕾", "distance": 0}],
                    "term_confirmed": ["阿拉蕾"],
                    "latency_ms": 0.0,
                },
                {
                    "event": "chunk_result",
                    "ts_utc": "2027-01-01T10:00:12.400Z",
                    "sentence_id": "500",
                    "chunk_index": 0,
                    "source": "仲町あられ最高",
                    "translation": "仲町阿拉蕾最棒了",
                    "chunk_final": True,
                },
            ]
            events_file.write_text(
                "\n".join(json.dumps(e, ensure_ascii=True) for e in events) + "\n",
                encoding="utf-8",
            )

            out_md = Path(tmp) / "out.md"
            res_md = transcript_export.export_transcripts(work_dir, fmt="md", out_path=out_md)
            self.assertTrue(res_md["ok"])
            self.assertEqual(res_md["sessions"], 1)
            self.assertEqual(res_md["utterances"], 2)  # partial #100 filtered out
            self.assertEqual(res_md["decisions"], 2)

            md_text = out_md.read_text(encoding="utf-8-sig")
            self.assertIn("2027-01-01T10:00:05.123Z", md_text)
            self.assertIn("`あめち` -> keep (identity=阿拉蕾, err=0.04, conf=0.97)", md_text)
            self.assertIn("confirmed=[阿拉蕾]", md_text)
            self.assertIn("shortcut(读音直通: 仲町あられ->阿拉蕾(d=0))", md_text)
            self.assertIn("あめち => 阿拉蕾", md_text)
            # Privacy scrubbing
            self.assertNotIn("alice", md_text)
            self.assertNotIn("ws-abc123456", md_text)
            self.assertNotIn("sk-secretkey987654", md_text)
            self.assertIn(r"C:\Users\<USER>", md_text)
            self.assertIn("<REDACTED_WORKSPACE_ID>", md_text)
            self.assertIn("<REDACTED_API_KEY>", md_text)
            # Partial fragment removed
            self.assertNotIn("#100", md_text)

            out_txt = Path(tmp) / "out.txt"
            res_txt = transcript_export.export_transcripts(work_dir, fmt="txt", out_path=out_txt)
            self.assertEqual(res_txt["format"], "txt")
            txt_text = out_txt.read_text(encoding="utf-8-sig")
            self.assertIn("JA:", txt_text)
            self.assertIn("ZH: 仲町阿拉蕾最棒了", txt_text)
            self.assertIn("DECISION:", txt_text)

    def test_legacy_events_reconstruct_utc_from_worker_log_and_heartbeat(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work_dir = Path(tmp) / "runtime"
            day_dir = work_dir / "logs" / "2026-12-27"
            day_dir.mkdir(parents=True)

            # Worker log with local timestamp (ISO with explicit offset so test is TZ-independent)
            (work_dir / "qwen_asr.jsonl").write_text(
                json.dumps({
                    "time": "2026-12-27T23:22:21.321+08:00",
                    "event": "result",
                    "sentence_id": "3940",
                    "source": "知っていますか？",
                    "source_final": True,
                }) + "\n",
                encoding="utf-8",
            )
            # Legacy events file without ts_utc, plus heartbeat anchor for second sentence
            (day_dir / "events_20261227.jsonl").write_text(
                "\n".join([
                    json.dumps({"event": "session_config", "model": "qwen-audio-3.1-asr-flash-streaming"}),
                    json.dumps({"event": "heartbeat", "at": 1798384940.0}),
                    json.dumps({
                        "event": "result",
                        "sentence_id": "3940",
                        "source": "知っていますか？",
                        "source_final": True,
                        "begin_time": 3940,
                        "end_time": 5000,
                    }),
                    json.dumps({
                        "event": "sentence_state",
                        "sentence_id": "3940",
                        "committed": "你知道吗？",
                        "live": "",
                        "sentence_final": True,
                    }),
                    json.dumps({
                        "event": "result",
                        "sentence_id": "9000",
                        "source": "ありがとう",
                        "source_final": True,
                        "begin_time": 9000,
                        "end_time": 10000,
                    }),
                    json.dumps({
                        "event": "sentence_state",
                        "sentence_id": "9000",
                        "committed": "谢谢",
                        "live": "",
                        "sentence_final": True,
                    }),
                ]) + "\n",
                encoding="utf-8",
            )
            out_md = Path(tmp) / "legacy.md"
            res = transcript_export.export_transcripts(work_dir, fmt="md", out_path=out_md)
            self.assertEqual(res["utterances"], 2)
            text = out_md.read_text(encoding="utf-8-sig")
            # Matched from worker log -> exact UTC
            self.assertIn("[2026-12-27T15:22:21.321Z] #3940", text)
            # Reconstructed from heartbeat anchor -> approximate UTC (~...Z)
            self.assertIn("[~2026-12-27T", text)

    def test_open_file_path_allowlist_blocks_arbitrary_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work_dir = Path(tmp) / "runtime"
            work_dir.mkdir(parents=True)
            allowed = work_dir / "exports" / "sample.md"
            allowed.parent.mkdir(parents=True)
            allowed.write_text("# ok", encoding="utf-8")

            disallowed_ext = work_dir / "evil.exe"
            disallowed_ext.write_text("nope", encoding="utf-8")

            outside = Path(tmp) / "other.md"
            outside.write_text("# outside", encoding="utf-8")

            self.assertTrue(transcript_export.is_allowed_export_file(allowed, work_dir))
            self.assertFalse(transcript_export.is_allowed_export_file(disallowed_ext, work_dir))
            self.assertFalse(transcript_export.is_allowed_export_file(outside, work_dir))

    def test_supervisor_export_and_open_methods(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work_dir = root / "runtime"
            day_dir = work_dir / "logs" / "2027-01-01"
            day_dir.mkdir(parents=True)
            (day_dir / "events_20270101.jsonl").write_text(
                "\n".join([
                    json.dumps({"event": "session_config", "ts_utc": "2027-01-01T11:00:00.000Z", "model": "qwen3.1"}),
                    json.dumps({
                        "event": "result",
                        "ts_utc": "2027-01-01T11:00:05.000Z",
                        "sentence_id": "1",
                        "source": "おはよう",
                        "translation": "早上好",
                        "source_final": True,
                        "translation_final": True,
                    }),
                ]) + "\n",
                encoding="utf-8",
            )
            sup = session_supervisor.Supervisor(
                settings_loader=lambda: {"work_dir": str(work_dir)},
                settings_saver=lambda data: dict(data),
                appearance_file=root / "appearance.json",
                custom_hotwords_file=root / "hotwords_custom.txt",
            )
            sup.settings["work_dir"] = str(work_dir)
            dates_info = sup.transcript_dates()
            self.assertTrue(dates_info["has_logs"])
            self.assertEqual(dates_info["dates"], ["2027-01-01"])

            with mock.patch("transcript_export.default_export_dir", return_value=work_dir / "exports"):
                exported = sup.export_transcript_logs(fmt="md", scope="all")
            self.assertTrue(exported["ok"])
            self.assertEqual(exported["utterances"], 1)
            self.assertTrue(Path(exported["path"]).is_file())

            with mock.patch("transcript_export.open_exported_file", return_value={"ok": True}) as m_open:
                sup.open_exported_transcript(exported["path"], action="editor")
                m_open.assert_called_once()

            with self.assertRaises(ValueError):
                sup.open_exported_transcript(str(root / "settings.json"), action="editor")


if __name__ == "__main__":
    unittest.main()
