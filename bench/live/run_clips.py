"""Fast per-clip harness: run each bench sentence clip through a worker.

Reason for existing: the 37-minute stream takes ~37 min per config, which is too
slow for hotword iteration. Every bench sample already has a sentence clip, so a
variant can be scored on the clips it matters for (e.g. only the pos samples and
the neg samples that used to over-trigger) in a couple of minutes.

Each clip gets a fresh worker session: 0.3 s leading silence, the clip, 1 s
trailing silence, fed at 1x in 100 ms frames. Final sentences inside one clip are
concatenated, exactly like the stream harness reconstructs an utterance.

Usage:
  python run_clips.py --configs qwen_mt_canon --out runs/clips_qwen --workers 10
  python run_clips.py --configs bench_v01 --only p_yuno,b_mygo --workers 6
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_headless import CONFIGS, PYTHON, SETTINGS, unprotect_api_key, worker_command  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
FFMPEG = Path(os.environ.get("LIVE_INTERPRETER_FFMPEG",
                             shutil.which("ffmpeg") or "ffmpeg"))
SAMPLES = Path(os.environ.get("LIVE_INTERPRETER_BENCH_SAMPLES",
                              str(ROOT / "bench" / "data" / "test_base.jsonl")))
AUDIO = Path(os.environ.get("LIVE_INTERPRETER_BENCH_AUDIO",
                            str(ROOT / "bench" / "data" / "audio")))
FRAME = 3200
LEAD_S = 0.3
TAIL_S = 1.0


def decode(path: Path) -> bytes:
    proc = subprocess.run(
        [str(FFMPEG), "-v", "error", "-i", str(path), "-f", "s16le", "-ac", "1", "-ar", "16000", "pipe:1"],
        capture_output=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed on {path.name}: {proc.stderr[:200]!r}")
    return proc.stdout


def run_clip(config: str, sample: dict, pcm: bytes, out_dir: Path, api_key: str) -> dict:
    log_path = out_dir / "logs" / f"{sample['sample_id']}.jsonl"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        log_path.unlink()
    except OSError:
        pass
    env = dict(__import__("os").environ)
    env["DASHSCOPE_API_KEY"] = api_key
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["NO_PROXY"] = "127.0.0.1,localhost"
    env["no_proxy"] = "127.0.0.1,localhost"
    cmd = worker_command(config, log_path)
    started = time.monotonic()
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, cwd=None, env=env)
    events = []
    import threading

    ready = threading.Event()

    def reader() -> None:
        for raw in proc.stdout:  # type: ignore[union-attr]
            try:
                payload = json.loads(raw.decode("utf-8", "replace"))
            except json.JSONDecodeError:
                continue
            events.append(payload)
            if payload.get("event") == "ready":
                ready.set()

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    # Do not start the 100 ms clock until the worker has its cloud session:
    # otherwise a slow start (8 parallel interpreters) makes short clips finish
    # before the first audio append and the clip is silently empty.
    if not ready.wait(timeout=30):
        try:
            proc.kill()
        except Exception:
            pass
        return {"sample_id": sample["sample_id"], "group": sample.get("group"),
                "label": sample.get("label"), "asr": "", "zh": "", "finals": 0,
                "error": "worker never signalled ready"}
    frames = [b"\x00\x00" * 1600] * int(LEAD_S * 10) + \
             [pcm[i:i + FRAME] for i in range(0, len(pcm) - FRAME + 1, FRAME)] + \
             [b"\x00\x00" * 1600] * int(TAIL_S * 10)
    t0 = time.monotonic()
    try:
        for index, frame in enumerate(frames):
            due = t0 + index * 0.1
            now = time.monotonic()
            if due > now:
                time.sleep(due - now)
            if proc.poll() is not None:
                break
            proc.stdin.write(frame)  # type: ignore[union-attr]
            proc.stdin.flush()  # type: ignore[union-attr]
    except (BrokenPipeError, OSError):
        pass
    finally:
        try:
            proc.stdin.close()  # type: ignore[union-attr]
        except Exception:
            pass
    try:
        proc.wait(timeout=90)
    except subprocess.TimeoutExpired:
        proc.kill()
    thread.join(timeout=10)

    finals = [e for e in events if e.get("event") == "result" and e.get("source_final") and e.get("source")]
    finals.sort(key=lambda e: float(e.get("begin_time") or 0))
    translations = {str(e.get("sentence_id")): e.get("translation") for e in events
                    if e.get("event") == "result" and e.get("translation_final")}
    asr_text = "".join(str(e.get("source") or "") for e in finals).strip()
    zh_text = "".join(str(translations.get(str(e.get("sentence_id"))) or "") for e in finals).strip()
    usage = next((e for e in events if e.get("event") == "usage_summary"), {})
    return {
        "sample_id": sample["sample_id"],
        "group": sample.get("group"),
        "label": sample.get("label"),
        "asr": asr_text,
        "zh": zh_text,
        "finals": len(finals),
        "wall_s": round(time.monotonic() - started, 2),
        "usage": {k: usage.get(k) for k in ("translation_requests", "input_tokens", "output_tokens")},
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--configs", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--workers", type=int, default=10)
    ap.add_argument("--only", default="", help="comma list of sample_ids, group ids, or pos/neg")
    ap.add_argument("--samples", default=str(SAMPLES))
    ap.add_argument("--audio", default=str(AUDIO))
    args = ap.parse_args()

    samples = [json.loads(line) for line in Path(args.samples).read_text(encoding="utf-8").splitlines() if line.strip()]
    if args.only:
        tokens = {t.strip() for t in args.only.split(",") if t.strip()}
        samples = [s for s in samples
                   if s["sample_id"] in tokens or s.get("group") in tokens or s.get("label") in tokens]
    api_key = unprotect_api_key(json.loads(SETTINGS.read_text(encoding="utf-8-sig"))["api_key_dpapi"])
    print(f"samples={len(samples)} workers={args.workers}", flush=True)

    decoded = {}
    for sample in samples:
        path = Path(args.audio) / f"{sample['sample_id']}.m4a"
        decoded[sample["sample_id"]] = path

    for config in [c.strip() for c in args.configs.split(",") if c.strip()]:
        if config not in CONFIGS:
            raise SystemExit(f"unknown config {config}")
        out_dir = Path(args.out) / config
        out_dir.mkdir(parents=True, exist_ok=True)
        started = time.monotonic()
        rows = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = {pool.submit(_worker, config, sample, Path(args.audio), out_dir, api_key): sample
                       for sample in samples}
            for index, future in enumerate(concurrent.futures.as_completed(futures), 1):
                sample = futures[future]
                try:
                    rows.append(future.result())
                except Exception as exc:  # noqa: BLE001
                    rows.append({"sample_id": sample["sample_id"], "group": sample.get("group"),
                                 "label": sample.get("label"), "asr": "", "zh": "",
                                 "error": str(exc)[:300]})
                if index % 25 == 0:
                    print(f"[{config}] {index}/{len(futures)} clips, {time.monotonic() - started:.0f}s", flush=True)
        rows.sort(key=lambda r: r["sample_id"])
        (out_dir / "clips.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
        (out_dir / "submission_asr.jsonl").write_text(
            "\n".join(json.dumps({"sample_id": r["sample_id"], "text": r["asr"]}, ensure_ascii=False) for r in rows) + "\n",
            encoding="utf-8")
        (out_dir / "submission_zh.jsonl").write_text(
            "\n".join(json.dumps({"sample_id": r["sample_id"], "text": r["zh"]}, ensure_ascii=False) for r in rows) + "\n",
            encoding="utf-8")
        print(f"[{config}] done {len(rows)} clips in {time.monotonic() - started:.0f}s", flush=True)
    return 0


def _worker(config: str, sample: dict, audio_root: Path, out_dir: Path, api_key: str) -> dict:
    path = audio_root / f"{sample['sample_id']}.m4a"
    pcm = decode(path)
    return run_clip(config, sample, pcm, out_dir, api_key)


if __name__ == "__main__":
    raise SystemExit(main())
