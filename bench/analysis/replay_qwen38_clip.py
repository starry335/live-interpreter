"""Replay one golden clip through qwen3.8-livetranslate and record timed events."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(r"D:\livetran")
LIVE = ROOT / "live-interpreter"
GOLD = ROOT / "bench/gold-20261121"
FFMPEG = Path(r"C:\Users\one\AppData\Local\agent-ear\ffmpeg\bin\ffmpeg.exe")
FRAME = 3200
os.environ.setdefault("PYTHONUTF8", "1")
os.environ.setdefault("PYTHONIOENCODING", "utf-8")


def api_key() -> str:
    sys.path.insert(0, str(ROOT / "bench/tools"))
    from run_headless import SETTINGS, unprotect_api_key
    return unprotect_api_key(json.loads(SETTINGS.read_text(encoding="utf-8-sig"))["api_key_dpapi"])


def manifest() -> dict:
    doc = json.loads((GOLD / "manifest.json").read_text(encoding="utf-8"))
    return {Path(item["audio"]).stem: item for item in doc["items"]}


def pcm(audio: Path) -> bytes:
    proc = subprocess.run([str(FFMPEG), "-v", "error", "-i", str(audio),
                           "-f", "s16le", "-ac", "1", "-ar", "16000", "pipe:1"],
                          capture_output=True)
    if proc.returncode:
        raise RuntimeError(proc.stderr.decode("utf-8", "replace")[:300])
    return proc.stdout


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--clip", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--hotwords", default=str(ROOT / "live-interpreter/hotwords/yumemita_bangdream_strict.txt"))
    args = ap.parse_args()
    item = next(it for key, it in manifest().items() if key.startswith(args.clip))
    audio = GOLD / item["audio"]
    srt = GOLD / item["srt"]
    data = pcm(audio)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, DASHSCOPE_API_KEY=api_key())
    cmd = [sys.executable, str(LIVE / "qwen_livetranslate_worker.py"),
           "--model", "qwen3.8-livetranslate-flash-realtime",
           "--source-language", "ja", "--target-language", "zh",
           "--silence-duration-ms", "500", "--region", "beijing", "--public-endpoint",
           "--hotwords", args.hotwords]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env=env)
    events = []
    ready = threading.Event()
    origin = [None]

    def read() -> None:
        for raw in proc.stdout:
            try:
                payload = json.loads(raw.decode("utf-8", "replace"))
            except json.JSONDecodeError:
                continue
            now = time.monotonic()
            if payload.get("event") == "ready" and origin[0] is None:
                origin[0] = now
            payload["_recv_mono"] = now - (origin[0] if origin[0] is not None else now)
            events.append(payload)
            if payload.get("event") == "ready":
                ready.set()
            if payload.get("event") in {"finished", "error", "fatal_error"}:
                break

    thread = threading.Thread(target=read, daemon=True)
    thread.start()
    if not ready.wait(30):
        proc.kill()
        raise SystemExit("worker never ready")
    frames = [data[i:i + FRAME] for i in range(0, len(data) - FRAME + 1, FRAME)]
    t0 = time.monotonic()
    for index, frame in enumerate(frames):
        due = t0 + index * 0.1
        if due > time.monotonic():
            time.sleep(due - time.monotonic())
        try:
            proc.stdin.write(frame)
            proc.stdin.flush()
        except (BrokenPipeError, OSError):
            break
    for _ in range(30):
        try:
            proc.stdin.write(b"\x00\x00" * 1600)
            proc.stdin.flush()
        except (BrokenPipeError, OSError):
            break
        time.sleep(0.1)
    try:
        proc.stdin.close()
    except OSError:
        pass
    try:
        proc.wait(timeout=60)
    except subprocess.TimeoutExpired:
        proc.kill()
    thread.join(timeout=10)
    stderr_text = ""
    try:
        stderr_text = proc.stderr.read().decode("utf-8", "replace")
    except Exception:
        pass
    (out / "stderr.log").write_text(stderr_text, encoding="utf-8")
    merged = out / "events.jsonl"
    merged.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in events) + "\n",
                      encoding="utf-8")
    report = out / "report"
    report.mkdir(exist_ok=True)
    cmd_eval = [sys.executable, str(ROOT / "bangdream-hotword-bench/skill/scripts/eval_stream.py"),
                "--run", str(merged), "--srt", str(srt),
                "--offset", "0",
                "--time-unit", "s", "--audio-hours", str(float(item["duration_s"]) / 3600.0),
                "--out", str(report), "--label", args.clip]
    subprocess.run(cmd_eval, check=True)
    usage = next((e for e in events if e.get("event") == "usage_summary"), {})
    (out / "summary.json").write_text(json.dumps({
        "clip": args.clip, "duration_s": item["duration_s"],
        "clip_media_start": item["clip_media_start"], "usage": usage,
        "events": len(events),
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    print(args.clip, "events", len(events), "usage", usage)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
