"""Run a full gold-v0.3 profile (or the laundry clip) and aggregate the scores.

Usage:
  python bench/eval/run_profile.py --profile bench/eval/profiles/baseline_v032.json \
      --out bench/runs/gold03_full/baseline_v032

The profile JSON:
  {
    "name": "baseline_v032",
    "worker": "D:/livetran/bench/baseline/li-v0.3.2/paraformer_mt_worker.py",
    "python": "C:/.../python.exe",            # optional, default sys.executable
    "args": ["--source-language", "ja", ...],
    "clips": "all" | ["clip_id", ...],       # optional
    "parallel": 4,
    "startup_wait": 60
  }

The API key is read from DASHSCOPE_API_KEY or decrypted from the local
LiveInterpreter settings (same Windows user).  It is only placed in the child
environment and never printed or written to the run directory.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LIVE = ROOT
SKILL = ROOT / "bench" / "dataset" / "skill"
REPLAY = LIVE / "tools" / "replay_stream.py"
EVAL = SKILL / "scripts" / "eval_stream.py"
GOLD_JSONL = SKILL / "data" / "gold_v03.jsonl"
DEFAULT_AUDIO = ROOT / "bench" / "data" / "gold-v0.3" / "audio"
DEFAULT_SRT = ROOT / "bench" / "data" / "gold-v0.3" / "srt"
DEFAULT_PYTHON = Path(sys.executable)


def load_api_key() -> str:
    key = os.environ.get("DASHSCOPE_API_KEY", "").strip()
    if key:
        return key
    sys.path.insert(0, str(LIVE))
    import launcher_settings  # noqa: WPS433 - local runtime helper

    settings = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "LiveInterpreter" / "settings.json"
    document = json.loads(settings.read_text(encoding="utf-8-sig"))
    return launcher_settings.unprotect_api_key(document.get("api_key_dpi", document.get("api_key_dpapi", ""))).strip()


def load_gold() -> list[dict]:
    return [json.loads(line) for line in GOLD_JSONL.read_text(encoding="utf-8").splitlines() if line.strip()]


def run_clip(profile: dict, clip: dict, out: Path, workspace_id: str = "") -> dict:
    clip_id = clip["clip_id"]
    audio = Path(clip["audio"])
    if not audio.is_absolute():
        audio = DEFAULT_AUDIO / audio.name
    srt = Path(clip["srt"])
    if not srt.is_absolute():
        srt = DEFAULT_SRT / srt.name
    duration = float(clip["duration_s"])
    run_dir = out / clip_id
    run_dir.mkdir(parents=True, exist_ok=True)

    python = str(profile.get("python") or DEFAULT_PYTHON)
    worker = str(profile.get("worker") or (LIVE / "qwen_asr_stream_worker.py"))
    worker_args = [str(item) for item in profile.get("args", [])]
    if workspace_id:
        for index, item in enumerate(worker_args[:-1]):
            if item == "--workspace-id":
                worker_args[index + 1] = workspace_id
    cmd = [
        python, str(REPLAY),
        "--wav", str(audio),
        "--out", str(run_dir),
        "--worker", worker,
        "--startup-wait", str(profile.get("startup_wait", 60)),
        "--reconnect", str(profile.get("reconnect", 0)),
        "--",
        *worker_args,
    ]
    started = time.monotonic()
    proc = subprocess.run(
        cmd,
        cwd=str(LIVE),
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=duration + 240,
    )
    (run_dir / "replay.stdout.log").write_text(proc.stdout, encoding="utf-8")
    (run_dir / "replay.stderr.log").write_text(proc.stderr, encoding="utf-8")

    report_dir = run_dir / "report"
    eval_cmd = [
        str(profile.get("eval_python") or DEFAULT_PYTHON),
        str(EVAL),
        "--run", str(run_dir / "events.jsonl"),
        "--srt", str(srt),
        "--out", str(report_dir),
        "--offset", "0",
        "--audio-hours", f"{duration / 3600.0:.6f}",
        "--label", f"{profile.get('name', 'profile')} / {clip_id}",
    ]
    eval_proc = subprocess.run(
        eval_cmd,
        cwd=str(SKILL / "scripts"),
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=300,
    )
    (run_dir / "eval.stdout.log").write_text(eval_proc.stdout, encoding="utf-8")
    (run_dir / "eval.stderr.log").write_text(eval_proc.stderr, encoding="utf-8")
    return {
        "clip_id": clip_id,
        "duration_s": duration,
        "replay_returncode": proc.returncode,
        "eval_returncode": eval_proc.returncode,
        "elapsed_s": round(time.monotonic() - started, 1),
        "report_dir": str(report_dir),
    }


def load_clip_metrics(out: Path, clips: list[dict]) -> list[dict]:
    rows = []
    for clip in clips:
        path = out / clip["clip_id"] / "report" / "metrics.json"
        if not path.exists():
            rows.append({"clip_id": clip["clip_id"], "missing_report": True})
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        data["clip_id"] = clip["clip_id"]
        data["duration_s"] = clip["duration_s"]
        meta_path = out / clip["clip_id"] / "meta.json"
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                data["worker_returncode"] = meta.get("proc_returncode")
                data["worker_reconnects"] = meta.get("reconnects", 0)
                data["worker_sessions"] = len(meta.get("returncodes") or [])
            except (OSError, ValueError):
                pass
        rows.append(data)
    return rows


def aggregate(rows: list[dict]) -> dict:
    total_hours = sum(float(row.get("duration_s") or 0) for row in rows) / 3600.0
    total_cues = sum(int(row.get("cues") or 0) for row in rows)
    covered = sum(int(row.get("covered") or 0) for row in rows)
    char_f1: list[float] = []
    first_zh: list[float] = []
    progress: list[float] = []
    tp = fn = extra = fa = wrong = 0
    finals = translated = missing = fallbacks = errors = reconnects = 0
    worker_reconnects = worker_bad_exits = 0
    for row in rows:
        if row.get("missing_report"):
            continue
        for cue_row in row.get("rows") or []:
            if cue_row.get("matched"):
                char_f1.append(float(cue_row.get("char_f1") or 0.0))
        names = row.get("names_v2") or {}
        if "tp" in names:
            tp += int(names.get("tp") or 0)
            fn += int(names.get("fn") or 0)
            extra += int(names.get("supported_extra") or 0)
            fa += int(names.get("false_alarms") or 0)
            wrong += int(names.get("wrong_forms") or 0)
        health = row.get("health") or {}
        finals += int(health.get("source_finals") or 0)
        translated += int(health.get("translation_finals") or 0)
        missing += int(health.get("missing_translations") or 0)
        fallbacks += int(health.get("fallbacks") or 0)
        errors += int(health.get("errors") or 0)
        reconnects += int(health.get("reconnects") or 0)
        worker_reconnects += int(row.get("worker_reconnects") or 0)
        if row.get("worker_returncode") not in (None, 0):
            worker_bad_exits += 1
        first_zh.append(float((row.get("first_zh") or {}).get("p50") or 0.0))
        progress.append(float((row.get("fragmentation") or {}).get("short_src_ratio") or 0.0))
    justified = tp + extra
    precision = justified / (justified + fa) if justified + fa else 1.0
    strict_precision = tp / (tp + extra + fa) if tp + extra + fa else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    return {
        "profiles_clips": len(rows),
        "audio_hours": round(total_hours, 4),
        "cues": total_cues,
        "coverage": round(covered / total_cues, 4) if total_cues else 0.0,
        "char_f1_mean": round(sum(char_f1) / len(char_f1), 4) if char_f1 else 0.0,
        "first_zh_p50_macro": round(sum(first_zh) / len(first_zh), 3) if first_zh else 0.0,
        "short_src_ratio_macro": round(sum(progress) / len(progress), 4) if progress else 0.0,
        "names": {
            "tp": tp, "fn": fn, "supported_extra": extra, "false_alarms": fa,
            "wrong_forms": wrong,
            "recall": round(recall, 4),
            "precision": round(precision, 4),
            "strict_precision": round(strict_precision, 4),
            "fa_per_hour": round(fa / total_hours, 2) if total_hours else 0.0,
        },
        "health": {
            "source_finals": finals, "translation_finals": translated,
            "missing_translations": missing, "fallbacks": fallbacks,
            "errors": errors, "reconnects": reconnects,
            "worker_reconnects": worker_reconnects, "worker_bad_exits": worker_bad_exits,
        },
    }


def write_report(out: Path, profile: dict, rows: list[dict], summary: dict) -> None:
    lines = [
        f"# {profile.get('name', 'profile')} · gold-v0.3 full",
        "",
        f"- worker: `{profile.get('worker', '')}`",
        f"- args: `{' '.join(str(x) for x in profile.get('args', []))}`",
        f"- clips: {summary['profiles_clips']}, audio {summary['audio_hours']:.2f} h, cues {summary['cues']}",
        f"- coverage: {summary['coverage']:.1%}, charF1 mean {summary['char_f1_mean']:.3f}",
        f"- first-zh p50 macro {summary['first_zh_p50_macro']:.2f}s, short_src_ratio {summary['short_src_ratio_macro']:.1%}",
        "",
        "## Names",
        "",
        f"- recall {summary['names']['recall']:.1%} / precision {summary['names']['precision']:.1%} "
        f"/ strict precision {summary['names']['strict_precision']:.1%} / FA {summary['names']['fa_per_hour']:.2f}/h",
        f"- TP {summary['names']['tp']} / FN {summary['names']['fn']} / "
        f"supported extra {summary['names']['supported_extra']} / FP {summary['names']['false_alarms']} "
        f"/ wrong forms {summary['names']['wrong_forms']}",
        "",
        "## Stability",
        "",
        f"- finals {summary['health']['source_finals']} / translated {summary['health']['translation_finals']} "
        f"/ missing {summary['health']['missing_translations']} / fallback {summary['health']['fallbacks']} "
        f"/ errors {summary['health']['errors']} / reconnects {summary['health']['reconnects']}",
        "",
        "## Per clip",
        "",
        "| clip | dur | cov | charF1 | first-zh p50 | short | recall | precision | FA/h | TP/FN/FP/wrong | missing |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|",
    ]
    for row in rows:
        if row.get("missing_report"):
            lines.append(f"| {row['clip_id']} | - | - | - | - | - | - | - | - | missing report | - |")
            continue
        names = row.get("names_v2") or {}
        health = row.get("health") or {}
        lines.append(
            f"| {row['clip_id']} | {float(row.get('duration_s') or 0):.0f}s | "
            f"{float(row.get('coverage') or 0):.1%} | {float((row.get('char_f1') or {}).get('mean') or 0):.3f} | "
            f"{float((row.get('first_zh') or {}).get('p50') or 0):.2f}s | "
            f"{float((row.get('fragmentation') or {}).get('short_src_ratio') or 0):.1%} | "
            f"{float(names.get('recall') or 0):.1%} | {float(names.get('precision') or 0):.1%} | "
            f"{float(names.get('fa_per_hour') or 0):.2f} | "
            f"{names.get('tp', 0)}/{names.get('fn', 0)}/{names.get('false_alarms', 0)}/{names.get('wrong_forms', 0)} | "
            f"{(health.get('missing_translations') or 0)} |"
        )
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--workspace-id", default=os.environ.get("DASHSCOPE_WORKSPACE_ID", ""),
                        help="Override the workspace ID in the profile (or set DASHSCOPE_WORKSPACE_ID).")
    parser.add_argument("--limit", type=int, default=0, help="Only the first N clips (debug).")
    parser.add_argument("--clips", nargs="*", default=None, help="Explicit clip ids.")
    args = parser.parse_args()

    profile = json.loads(Path(args.profile).read_text(encoding="utf-8"))
    clips = load_gold()
    wanted = args.clips or profile.get("clips")
    if wanted and wanted != "all":
        wanted_set = set(wanted)
        clips = [clip for clip in clips if clip["clip_id"] in wanted_set]
    if args.limit:
        clips = clips[:args.limit]
    key = load_api_key()
    if not key:
        print("DASHSCOPE_API_KEY is missing and could not be decrypted from the local settings.", file=sys.stderr)
        return 2
    os.environ["DASHSCOPE_API_KEY"] = key
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    print(f"profile {profile.get('name')}: {len(clips)} clips -> {out}", flush=True)
    started = time.monotonic()
    results = []
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = {pool.submit(run_clip, profile, clip, out, args.workspace_id): clip
                   for clip in clips}
        for future in as_completed(futures):
            clip = futures[future]
            try:
                result = future.result()
            except Exception as exc:
                result = {"clip_id": clip["clip_id"], "duration_s": clip["duration_s"],
                          "error": f"{type(exc).__name__}: {exc}"}
            results.append(result)
            print(f"[{len(results)}/{len(clips)}] {result['clip_id']} "
                  f"replay={result.get('replay_returncode')} eval={result.get('eval_returncode')} "
                  f"{result.get('elapsed_s', 0)}s", flush=True)
    metrics = load_clip_metrics(out, clips)
    summary = aggregate(metrics)
    summary["elapsed_s"] = round(time.monotonic() - started, 1)
    summary["profile"] = profile.get("name")
    write_report(out, profile, metrics, summary)
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
