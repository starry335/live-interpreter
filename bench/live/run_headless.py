"""Headless parallel driver for Live Interpreter's Paraformer + MT worker.

Replicates the production backend path exactly: it spawns
``LiveInterpreterBackend.exe --paraformer-mt-worker`` (the same worker the
launcher starts) and feeds 16 kHz mono PCM into stdin instead of WASAPI
loopback audio. No overlay, no HTTP server, no Edge extension.

Unlike the GUI it keeps a supervisor around the worker: the realtime WebSocket
can drop mid-stream ("Connection to remote host was lost"); the GUI reconnects
and keeps translating, so the headless driver respawns the worker at the current
audio position and shifts later timestamps by that offset.

Usage:
  python run_headless.py --configs live_default --out D:/livetran/bench/runs/full_20261118
"""
from __future__ import annotations

import argparse
import base64
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
from ctypes import wintypes as W
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = Path(os.environ.get("LIVE_INTERPRETER_BACKEND",
    str(ROOT / "dist" / "LiveInterpreterBackend" / "LiveInterpreterBackend.exe")))
SETTINGS = Path(os.environ.get("LOCALAPPDATA", "")) / "LiveInterpreter" / "settings.json"
DEFAULT_PCM = Path(os.environ.get("LIVE_INTERPRETER_BENCH_PCM", ""))
DEFAULT_OUT = ROOT / "bench" / "runs"

LIVE_REPO = ROOT
PYTHON = Path(sys.executable)
BENCH_LISTS = ROOT / "bench" / "data" / "hotwords_lists"
BENCH_REF = ROOT / "bench" / "data" / "hotwords_ref"

CONTEXT_TEXT = "この配信は『夢限大みゅーたいぷ』のメンバー（仲町あられ/あられ、宮永ののか/ののちゃん、峰月律/りつ、藤都子/みやこ、千石ユノ/ゆの・ゆのち）の配信です。話題のバンド名: Poppin'Party、Afterglow、Pastel*Palettes、Roselia、Hello Happy World!、Morfonica、RAISE A SUILEN、MyGO!!!!!、Ave Mujica、夢限大みゅーたいぷ。人名・バンド名は日本語の固有名詞として正確に書き起こしてください。"

CONFIGS = {
    "live_default": {
        "kind": "backend",
        "hotwords": ROOT / "hotwords" / "yumemita_bangdream.txt",
    },
    "none": {"kind": "backend", "hotwords": None},
    "bench_v01": {"kind": "backend", "hotwords": BENCH_LISTS / "ymmt_bench_v0_1.txt"},
    # Not shipped by Live Interpreter: Bailian qwen-audio-3.0-asr-flash-streaming
    # (instant vocabulary hotwords) + deepseek-v4.1-flash translation.
    "qwen_stream_v01": {
        "kind": "python",
        "script": LIVE_REPO / "qwen_asr_stream_worker.py",
        "hotwords": BENCH_LISTS / "ymmt_bench_v0_1.txt",
        "vocabulary": BENCH_REF / "export" / "qwen_vocabulary.json",
        "mt_model": "deepseek-v4.1-flash-1017",
    },
    # Tuning variants: same ASR surfaces, different translation-term policy.
    "qwen_asr_only": {
        "kind": "python",
        "script": LIVE_REPO / "qwen_asr_stream_worker.py",
        "hotwords": BENCH_LISTS / "ymmt_v01_asr_only.txt",
        "vocabulary": BENCH_REF / "export" / "qwen_vocabulary.json",
        "mt_model": "deepseek-v4.1-flash-1017",
    },
    "qwen_mt_canon": {
        "kind": "python",
        "script": LIVE_REPO / "qwen_asr_stream_worker.py",
        "hotwords": BENCH_LISTS / "ymmt_v01_mt_canon.txt",
        "vocabulary": BENCH_REF / "export" / "qwen_vocabulary.json",
        "mt_model": "deepseek-v4.1-flash-1017",
    },
    # Injection-policy variants (same v0.1 list, different prompt/term policy).
    "qwen_ref": {
        "kind": "python",
        "script": LIVE_REPO / "qwen_asr_stream_worker.py",
        "hotwords": BENCH_LISTS / "ymmt_bench_v0_1.txt",
        "vocabulary": BENCH_REF / "export" / "qwen_vocabulary.json",
        "mt_model": "deepseek-v4.1-flash-1017",
        "extra_args": ["--mt-mode", "reference"],
    },
    "qwen_ref_min4": {
        "kind": "python",
        "script": LIVE_REPO / "qwen_asr_stream_worker.py",
        "hotwords": BENCH_LISTS / "ymmt_bench_v0_1.txt",
        "vocabulary": BENCH_REF / "export" / "qwen_vocabulary.json",
        "mt_model": "deepseek-v4.1-flash-1017",
        "extra_args": ["--mt-mode", "reference", "--mt-min-chars", "4"],
    },
    "qwen_ref_noalias": {
        "kind": "python",
        "script": LIVE_REPO / "qwen_asr_stream_worker.py",
        "hotwords": BENCH_LISTS / "ymmt_bench_v0_1.txt",
        "vocabulary": BENCH_REF / "export" / "qwen_vocabulary.json",
        "mt_model": "deepseek-v4.1-flash-1017",
        "extra_args": ["--mt-mode", "reference", "--mt-drop-aliases"],
    },
    # Ablations: no hotwords at all, and translation glossary without ASR vocabulary.
    "qwen_base": {
        "kind": "python",
        "script": LIVE_REPO / "qwen_asr_stream_worker.py",
        "hotwords": None,
        "mt_model": "deepseek-v4.1-flash-1017",
    },
    "qwen_mt_only": {
        "kind": "python",
        "script": LIVE_REPO / "qwen_asr_stream_worker.py",
        "hotwords": BENCH_LISTS / "ymmt_v01_mt_only.txt",
        "mt_model": "deepseek-v4.1-flash-1017",
    },
    "qwen_max": {
        "kind": "python",
        "script": LIVE_REPO / "qwen_asr_stream_worker.py",
        "hotwords": BENCH_LISTS / "ymmt_bench_v0_1.txt",
        "vocabulary": BENCH_REF / "export" / "qwen_vocabulary.json",
        "mt_model": "qwen3.8-max",
    },
    # Vocabulary-weight experiments with the no-alias / reference policy.
    "qwen_canon50": {
        "kind": "python",
        "script": LIVE_REPO / "qwen_asr_stream_worker.py",
        "hotwords": BENCH_LISTS / "ymmt_v01_noalias.txt",
        "vocabulary": BENCH_REF / "export" / "qwen_vocab_canon50.json",
        "mt_model": "deepseek-v4.1-flash-1017",
        "extra_args": ["--mt-mode", "reference"],
    },
    "qwen_w5": {
        "kind": "python",
        "script": LIVE_REPO / "qwen_asr_stream_worker.py",
        "hotwords": BENCH_LISTS / "ymmt_v01_noalias.txt",
        "mt_model": "deepseek-v4.1-flash-1017",
        "extra_args": ["--mt-mode", "reference"],
    },
    "qwen_c50v2": {
        "kind": "python",
        "script": LIVE_REPO / "qwen_asr_stream_worker.py",
        "hotwords": BENCH_LISTS / "ymmt_v01_noalias.txt",
        "vocabulary": BENCH_REF / "export" / "qwen_vocab_canon50_v2.json",
        "mt_model": "deepseek-v4.1-flash-1017",
        "extra_args": ["--mt-mode", "reference"],
    },
    "qwen_hon": {
        "kind": "python",
        "script": LIVE_REPO / "qwen_asr_stream_worker.py",
        "hotwords": BENCH_LISTS / "ymmt_v01_noalias.txt",
        "vocabulary": BENCH_REF / "export" / "qwen_vocabulary.json",
        "mt_model": "deepseek-v4.1-flash-1017",
        "extra_args": ["--mt-mode", "reference", "--mt-honorific", "--mt-kana-min", "4"],
    },
    "qwen_hon3": {
        "kind": "python",
        "script": LIVE_REPO / "qwen_asr_stream_worker.py",
        "hotwords": BENCH_LISTS / "ymmt_v01_noalias.txt",
        "vocabulary": BENCH_REF / "export" / "qwen_vocabulary.json",
        "mt_model": "deepseek-v4.1-flash-1017",
        "extra_args": ["--mt-mode", "reference", "--mt-honorific", "--mt-kana-min", "3"],
    },
    # Qwen LiveTranslate: audio -> Chinese directly (translation.corpus.phrases hotwords).
    "qwen38live_v01": {
        "kind": "livetranslate",
        "script": LIVE_REPO / "qwen_livetranslate_worker.py",
        "model": "qwen3.8-livetranslate-flash-realtime",
        "hotwords": BENCH_LISTS / "ymmt_bench_v0_1.txt",
    },
    "qwen38live_canon": {
        "kind": "livetranslate",
        "script": LIVE_REPO / "qwen_livetranslate_worker.py",
        "model": "qwen3.8-livetranslate-flash-realtime",
        "hotwords": BENCH_LISTS / "ymmt_v01_mt_canon.txt",
    },
    "qwen38live_none": {
        "kind": "livetranslate",
        "script": LIVE_REPO / "qwen_livetranslate_worker.py",
        "model": "qwen3.8-livetranslate-flash-realtime",
        "hotwords": None,
    },
    # Paraformer worker run from the repo (not the installed exe) so the same
    # translation-policy flags can be applied to the baseline ASR.
    "para_ref": {
        "kind": "python",
        "script": LIVE_REPO / "paraformer_mt_worker.py",
        "hotwords": BENCH_LISTS / "ymmt_bench_v0_1.txt",
        "mt_model": "qwen3.8-max",
        "extra_args": ["--mt-mode", "reference"],
    },
    "para_ref_noalias": {
        "kind": "python",
        "script": LIVE_REPO / "paraformer_mt_worker.py",
        "hotwords": BENCH_LISTS / "ymmt_v01_noalias.txt",
        "mt_model": "qwen3.8-max",
        "extra_args": ["--mt-mode", "reference"],
    },
    "para_hon": {
        "kind": "python",
        "script": LIVE_REPO / "paraformer_mt_worker.py",
        "hotwords": BENCH_LISTS / "ymmt_v01_noalias.txt",
        "mt_model": "qwen3.8-max",
        "extra_args": ["--mt-mode", "reference", "--mt-honorific", "--mt-kana-min", "4"],
    },
    "para_base": {
        "kind": "python",
        "script": LIVE_REPO / "paraformer_mt_worker.py",
        "hotwords": None,
        "mt_model": "qwen3.8-max",
    },
    "para_ref_noalias": {
        "kind": "python",
        "script": LIVE_REPO / "paraformer_mt_worker.py",
        "hotwords": BENCH_LISTS / "ymmt_v01_noalias.txt",
        "mt_model": "qwen3.8-max",
        "extra_args": ["--mt-mode", "reference"],
    },
    "para_canon50": {
        "kind": "python",
        "script": LIVE_REPO / "paraformer_mt_worker.py",
        "hotwords": BENCH_LISTS / "ymmt_v01_noalias.txt",
        "vocabulary": BENCH_REF / "export" / "qwen_vocab_canon50.json",
        "mt_model": "qwen3.8-max",
        "extra_args": ["--mt-mode", "reference"],
    },
    "para_fix": {
        "kind": "python",
        "script": LIVE_REPO / "paraformer_mt_worker.py",
        "hotwords": BENCH_LISTS / "ymmt_v01_noalias.txt",
        "mt_model": "qwen3.8-max",
        "extra_args": ["--mt-mode", "reference", "--correct-names"],
    },
    "qwen_fix": {
        "kind": "python",
        "script": LIVE_REPO / "qwen_asr_stream_worker.py",
        "hotwords": BENCH_LISTS / "ymmt_v01_noalias.txt",
        "vocabulary": BENCH_REF / "export" / "qwen_vocab_canon50.json",
        "mt_model": "deepseek-v4.1-flash-1017",
        "extra_args": ["--mt-mode", "reference", "--correct-names"],
    },
    "para_bg": {
        "kind": "python",
        "script": LIVE_REPO / "paraformer_mt_worker.py",
        "hotwords": BENCH_LISTS / "ymmt_v01_noalias.txt",
        "mt_model": "qwen3.8-max",
        "extra_args": ["--mt-mode", "background"],
    },
    "qwen_bg": {
        "kind": "python",
        "script": LIVE_REPO / "qwen_asr_stream_worker.py",
        "hotwords": BENCH_LISTS / "ymmt_v01_noalias.txt",
        "vocabulary": BENCH_REF / "export" / "qwen_vocab_canon50.json",
        "mt_model": "deepseek-v4.1-flash-1017",
        "extra_args": ["--mt-mode", "background"],
    },
    "para_selfcheck": {
        "kind": "python",
        "script": LIVE_REPO / "paraformer_mt_worker.py",
        "hotwords": BENCH_LISTS / "ymmt_v01_noalias.txt",
        "mt_model": "qwen3.8-max",
        "extra_args": ["--mt-mode", "selfcheck"],
    },
    "para_icl": {
        "kind": "python",
        "script": LIVE_REPO / "paraformer_mt_worker.py",
        "hotwords": BENCH_LISTS / "ymmt_v01_noalias.txt",
        "mt_model": "qwen3.8-max",
        "extra_args": ["--mt-mode", "icl", "--hotword-cards", str(BENCH_REF / "export" / "icl_cards.json")],
    },
    "qwen31_vocab": {
        "kind": "python",
        "script": LIVE_REPO / "qwen_asr_stream_worker.py",
        "hotwords": BENCH_LISTS / "ymmt_v01_noalias.txt",
        "vocabulary": BENCH_REF / "export" / "qwen_vocabulary.json",
        "mt_model": "deepseek-v4.1-flash-1017",
        "extra_args": ["--model", "qwen-audio-3.1-asr-flash-streaming", "--mt-mode", "reference"],
    },
    "qwen31_ctx": {
        "kind": "python",
        "script": LIVE_REPO / "qwen_asr_stream_worker.py",
        "hotwords": BENCH_LISTS / "ymmt_v01_noalias.txt",
        "vocabulary": BENCH_REF / "export" / "qwen_vocabulary.json",
        "mt_model": "deepseek-v4.1-flash-1017",
        "extra_args": ["--model", "qwen-audio-3.1-asr-flash-streaming", "--mt-mode", "reference",
                       "--context-text", CONTEXT_TEXT],
    },
    "para_icl_fix": {
        "kind": "python",
        "script": LIVE_REPO / "paraformer_mt_worker.py",
        "hotwords": BENCH_LISTS / "ymmt_v01_noalias.txt",
        "mt_model": "qwen3.8-max",
        "extra_args": ["--mt-mode", "icl", "--correct-names",
                       "--hotword-cards", str(BENCH_REF / "export" / "icl_cards.json")],
    },
    "qwen31_icl": {
        "kind": "python",
        "script": LIVE_REPO / "qwen_asr_stream_worker.py",
        "hotwords": BENCH_LISTS / "ymmt_v01_noalias.txt",
        "vocabulary": BENCH_REF / "export" / "qwen_vocabulary.json",
        "mt_model": "qwen3.8-max",
        "extra_args": ["--model", "qwen-audio-3.1-asr-flash-streaming", "--mt-mode", "icl",
                       "--hotword-cards", str(BENCH_REF / "export" / "icl_cards.json")],
    },
    "qwen_kana": {
        "kind": "python",
        "script": LIVE_REPO / "qwen_asr_stream_worker.py",
        "hotwords": BENCH_LISTS / "ymmt_v01_kana.txt",
        "vocabulary": BENCH_REF / "export" / "qwen_vocabulary.json",
        "mt_model": "deepseek-v4.1-flash-1017",
        "extra_args": ["--mt-mode", "reference"],
    },
}
FRAME = 3200  # 100 ms of 16 kHz mono s16le


def unprotect_api_key(blob: str) -> str:
    if not blob.startswith("dpapi:"):
        raise SystemExit("settings.json api_key_dpapi is not a dpapi: value")
    data = base64.b64decode(blob[6:], validate=True)

    class Blob(ctypes.Structure):
        _fields_ = [("size", W.DWORD), ("data", ctypes.c_void_p)]

    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    ptr = ctypes.POINTER(Blob)
    crypt.CryptUnprotectData.argtypes = [ptr, ctypes.c_void_p, ptr, ctypes.c_void_p, ctypes.c_void_p, W.DWORD, ptr]
    crypt.CryptUnprotectData.restype = W.BOOL
    kernel.LocalFree.argtypes, kernel.LocalFree.restype = [ctypes.c_void_p], ctypes.c_void_p
    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buffer, ctypes.c_void_p))
    result = Blob()
    if not crypt.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise SystemExit(f"CryptUnprotectData failed: {ctypes.WinError(ctypes.get_last_error())}")
    try:
        return ctypes.string_at(result.data, result.size).decode("utf-8")
    finally:
        kernel.LocalFree(result.data)


def worker_command(name: str, log_path: Path) -> list[str]:
    config = CONFIGS[name]
    hotwords = config.get("hotwords")
    if config["kind"] == "livetranslate":
        cmd = [
            str(PYTHON), str(config["script"]),
            "--model", config["model"],
            "--source-language", "ja",
            "--target-language", "zh",
            "--silence-duration-ms", "500",
            "--region", "beijing",
            "--public-endpoint",
        ]
        if hotwords:
            cmd += ["--hotwords", str(hotwords)]
        cmd += list(config.get("extra_args") or [])
        return cmd
    if config["kind"] == "python":
        cmd = [
            str(PYTHON), str(config["script"]),
            "--source-language", "ja",
            "--target-language", "Chinese",
            "--mt-model", config["mt_model"],
            "--max-end-silence", "500",
            "--region", "beijing",
            "--workspace-id", "",
            "--log-file", str(log_path),
        ]
        if hotwords:
            cmd += ["--hotwords", str(hotwords)]
        if config.get("vocabulary"):
            cmd += ["--vocabulary-file", str(config["vocabulary"])]
        cmd += list(config.get("extra_args") or [])
        return cmd
    cmd = [
        str(BACKEND),
        "--paraformer-mt-worker",
        "--source-language", "ja",
        "--target-language", "Chinese",
        "--mt-model", "qwen3.8-max",
        "--max-end-silence", "500",
        "--region", "beijing",
        "--workspace-id", "",
        "--log-file", str(log_path),
    ]
    if hotwords:
        cmd += ["--hotwords", str(hotwords)]
    return cmd


def run_one(name: str, pcm: bytes, out_root: Path, api_key: str, speed: float,
            limit_s: float, max_retries: int) -> dict:
    run_dir = out_root / name
    run_dir.mkdir(parents=True, exist_ok=True)
    for pattern in ("session_*.jsonl", "stderr_*.log", "merged.jsonl", "summary.json", "sessions.json"):
        for stale in run_dir.glob(pattern):
            try:
                stale.unlink()
            except OSError as exc:
                print(f"[{name}] cannot remove stale {stale.name}: {exc}", flush=True)

    env = os.environ.copy()
    env["DASHSCOPE_API_KEY"] = api_key
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["NO_PROXY"] = "127.0.0.1,localhost"
    env["no_proxy"] = "127.0.0.1,localhost"

    if limit_s > 0:
        pcm = pcm[: int(limit_s * 32000)]
    total_frames = len(pcm) // FRAME
    interval = 0.1 / max(0.1, speed)
    started = time.monotonic()
    events: list[dict] = []
    sessions: list[dict] = []
    counts: dict[str, int] = {}
    frames = 0
    attempt = 0
    t0 = time.monotonic()

    while frames < total_frames and attempt <= max_retries:
        offset_s = frames / 10.0
        attempt += 1
        session_path = run_dir / f"session_{attempt:02d}.jsonl"
        stderr_path = run_dir / f"stderr_{attempt:02d}.log"
        cmd = worker_command(name, session_path)
        stderr_handle = open(stderr_path, "wb")
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=stderr_handle, cwd=str(BACKEND.parent), env=env)
        session_events: list[dict] = []

        def reader(proc=proc, offset_s=offset_s, session_no=attempt) -> None:
            for raw in proc.stdout:  # type: ignore[union-attr]
                try:
                    payload = json.loads(raw.decode("utf-8", "replace"))
                except json.JSONDecodeError:
                    continue
                payload["_session"] = session_no
                if payload.get("event") == "result":
                    for key in ("begin_time", "end_time"):
                        if payload.get(key) is not None:
                            payload[key] = float(payload[key]) + offset_s * 1000
                    sid = str(payload.get("sentence_id") or "")
                    if sid.isdigit() and offset_s:
                        payload["sentence_id"] = str(int(sid) + int(offset_s * 1000))
                session_events.append(payload)
                key = str(payload.get("event"))
                counts[key] = counts.get(key, 0) + 1
                if key in {"fatal_error", "error"}:
                    print(f"[{name}] {key}: {payload.get('message')}", flush=True)

        thread = threading.Thread(target=reader, daemon=True)
        thread.start()
        print(f"[{name}] session {attempt} from {offset_s:.1f}s", flush=True)

        died = False
        try:
            while frames < total_frames:
                due = t0 + frames * interval
                now = time.monotonic()
                if due > now:
                    time.sleep(min(due - now, 0.5))
                if proc.poll() is not None:
                    died = True
                    break
                try:
                    proc.stdin.write(pcm[frames * FRAME:(frames + 1) * FRAME])  # type: ignore[union-attr]
                    proc.stdin.flush()  # type: ignore[union-attr]
                except (BrokenPipeError, OSError):
                    died = True
                    break
                frames += 1
                if frames % 300 == 0:
                    print(f"[{name}] fed {frames/10:.0f}s / {total_frames/10:.0f}s "
                          f"(session {attempt}, evt={counts.get('result', 0)})", flush=True)
            if not died:
                for _ in range(40):
                    if proc.poll() is not None:
                        break
                    try:
                        proc.stdin.write(b"\x00\x00" * 1600)  # type: ignore[union-attr]
                        proc.stdin.flush()  # type: ignore[union-attr]
                    except (BrokenPipeError, OSError):
                        break
                    time.sleep(interval)
        finally:
            try:
                proc.stdin.close()  # type: ignore[union-attr]
            except Exception:
                pass

        try:
            code = proc.wait(timeout=180)
        except subprocess.TimeoutExpired:
            proc.kill()
            code = proc.wait(timeout=30)
        thread.join(timeout=20)
        stderr_handle.close()
        events.extend(session_events)
        sessions.append({"session": attempt, "offset_s": round(offset_s, 2),
                         "end_audio_s": round(frames / 10, 2), "exit_code": code,
                         "events": len(session_events)})
        if frames >= total_frames:
            break
        print(f"[{name}] worker exited at {frames/10:.0f}s (code {code}); retry in 3s", flush=True)
        time.sleep(3)

    merged = run_dir / "merged.jsonl"
    with merged.open("w", encoding="utf-8") as handle:
        for event in events:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")

    finals = [e for e in events if e.get("event") == "result" and e.get("source_final")]
    translations = [e for e in events if e.get("event") == "result" and e.get("translation_final")]
    usage_totals = {"translation_requests": 0, "translation_failures": 0,
                    "input_tokens": 0, "output_tokens": 0, "asr_billed_seconds": 0.0}
    for event in events:
        if event.get("event") == "usage_summary":
            for key in usage_totals:
                usage_totals[key] += event.get(key) or 0
    summary = {
        "config": name,
        "hotwords": str(CONFIGS[name].get("hotwords") or ""),
        "kind": CONFIGS[name]["kind"],
        "pcm_seconds_fed": round(frames / 10, 2),
        "wall_seconds": round(time.monotonic() - started, 1),
        "sessions": sessions,
        "event_counts": counts,
        "final_sentences": len(finals),
        "final_translations": len(translations),
        "usage_totals": usage_totals,
        "warnings": [e.get("message") for e in events
                     if e.get("event") == "warning" and e.get("message")][:20],
    }
    (run_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    (run_dir / "sessions.json").write_text(json.dumps(sessions, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[{name}] done: sessions={len(sessions)} sentences={len(finals)} "
          f"translations={len(translations)} wall={summary['wall_seconds']}s", flush=True)
    return summary


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--configs", default="live_default,none,bench_v01")
    ap.add_argument("--pcm", default=str(DEFAULT_PCM))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--speed", type=float, default=1.0)
    ap.add_argument("--limit-seconds", type=float, default=0.0)
    ap.add_argument("--stagger", type=float, default=3.0)
    ap.add_argument("--max-retries", type=int, default=8)
    args = ap.parse_args()

    names = [n.strip() for n in args.configs.split(",") if n.strip()]
    unknown = [n for n in names if n not in CONFIGS]
    if unknown:
        raise SystemExit(f"unknown configs: {unknown}")
    settings = json.loads(SETTINGS.read_text(encoding="utf-8-sig"))
    api_key = unprotect_api_key(settings["api_key_dpapi"])
    pcm = Path(args.pcm).read_bytes()
    out_root = Path(args.out)
    out_root.mkdir(parents=True, exist_ok=True)
    print(f"pcm={len(pcm)/32000:.1f}s configs={names} speed={args.speed}", flush=True)

    results: dict[str, dict] = {}
    threads = []
    for index, name in enumerate(names):
        def target(cfg: str = name, delay: float = index * args.stagger) -> None:
            if delay:
                time.sleep(delay)
            results[cfg] = run_one(cfg, pcm, out_root, api_key, args.speed,
                                   args.limit_seconds, args.max_retries)
        thread = threading.Thread(target=target, daemon=False)
        thread.start()
        threads.append(thread)
    for thread in threads:
        thread.join()
    (out_root / "all_summaries.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    print("all done", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
