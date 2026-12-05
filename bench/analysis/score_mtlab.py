"""Score mtlab replay runs with the official eval_stream.py and aggregate names."""
from __future__ import annotations

import glob
import json
import os
import subprocess
import sys
from pathlib import Path

GOLD = Path(r"D:\livetran\bangdream-hotword-bench\skill\data\gold_v03.jsonl")
SRT_DIR = Path(r"D:\livetran\bench\gold-20261121\srt")
EVAL = Path(r"D:\livetran\bangdream-hotword-bench\skill\scripts\eval_stream.py")
PY = sys.executable

clips = {c["clip_id"]: c for c in (json.loads(line) for line in GOLD.read_text(encoding="utf-8").splitlines() if line.strip())}


def srt_for(clip: str) -> Path:
    hits = list(SRT_DIR.glob(clip + "*"))
    if not hits:
        raise FileNotFoundError(clip)
    return hits[0]


def main(run_dir: str) -> int:
    root = Path(run_dir).resolve()
    totals = {"matched": 0, "char_f1": [], "names": {"tp": 0, "fn": 0, "supported_extra": 0,
                                                     "false_alarms": 0, "wrong_forms": 0, "recall": []},
              "usage": {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0}}
    for clip_dir in sorted(p for p in root.iterdir() if (p / "events.jsonl").exists()):
        clip = clip_dir.name
        meta = clips.get(clip)
        if not meta:
            continue
        report = clip_dir / "report"
        report.mkdir(parents=True, exist_ok=True)
        cmd = [PY, str(EVAL), "--run", str(clip_dir / "events.jsonl"),
               "--srt", str(srt_for(clip)), "--out", str(report), "--offset", "0",
               "--audio-hours", f"{float(meta['duration_s']) / 3600.0:.6f}",
               "--label", f"{root.name} / {clip}"]
        proc = subprocess.run(cmd, cwd=str(EVAL.parent), capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=300)
        if proc.returncode != 0:
            print("EVAL FAIL", clip, proc.stderr[-500:], flush=True)
            continue
        metrics = json.loads((report / "metrics.json").read_text(encoding="utf-8"))
        nv = metrics.get("names_v2") or {}
        for key in ("tp", "fn", "supported_extra", "false_alarms", "wrong_forms"):
            totals["names"][key] += int(nv.get(key) or 0)
        totals["names"]["recall"].append(float(nv.get("recall") or 0))
        for row in metrics.get("rows") or []:
            if row.get("matched"):
                totals["matched"] += 1
                totals["char_f1"].append(float(row.get("char_f1") or 0))
        usage = metrics.get("usage") or {}
        totals["usage"]["calls"] += int(usage.get("calls") or 0)
        totals["usage"]["prompt_tokens"] += int(usage.get("prompt_tokens") or 0)
        totals["usage"]["completion_tokens"] += int(usage.get("completion_tokens") or 0)
    n = totals["matched"]
    names = totals["names"]
    justified = names["tp"] + names["supported_extra"]
    summary = {
        "run": str(root),
        "matched": n,
        "char_f1_mean": round(sum(totals["char_f1"]) / len(totals["char_f1"]), 4) if totals["char_f1"] else 0.0,
        "names_tp": names["tp"], "names_fn": names["fn"],
        "names_supported_extra": names["supported_extra"], "names_false_alarms": names["false_alarms"],
        "names_wrong_forms": names["wrong_forms"],
        "names_recall": round(names["tp"] / (names["tp"] + names["fn"]), 4) if names["tp"] + names["fn"] else 1.0,
        "names_precision": round(justified / (justified + names["false_alarms"]), 4) if justified + names["false_alarms"] else 1.0,
        "names_strict_precision": round(names["tp"] / (names["tp"] + names["supported_extra"] + names["false_alarms"]), 4)
        if (names["tp"] + names["supported_extra"] + names["false_alarms"]) else 1.0,
        "usage": totals["usage"],
    }
    (root / "lab_metrics.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
