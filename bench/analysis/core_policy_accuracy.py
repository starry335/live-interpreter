"""Offline accuracy of core Decision drop policies by video group (no API)."""
from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, r"D:\livetran\live-interpreter")
sys.path.insert(0, r"D:\livetran\bangdream-hotword-bench\skill\scripts")

import name_score

ROOT = Path(r"D:\livetran")
LOG = ROOT / "bench/runs/mtlab/b6_core_decision_log.jsonl"
MANIFEST = ROOT / "bench/gold-20261121/manifest.json"
B6 = ROOT / "bench/runs/gold03_full/full_B6_guard_only"
LEX = name_score.NameLexicon.load(
    ROOT / "bangdream-hotword-bench/skill/data/name_lexicon.json")
KANA_ONLY = re.compile(r"^[\u3040-\u309f\u30a0-\u30ffー]+$")
HOLDOUT = {"7hDnyRaVfSU", "C5C_RwOhfC8", "Fd47-ZE1GVs", "wpbPnxo4a2o"}


def is_short_kana(surface: str) -> bool:
    value = (surface or "").strip()
    return bool(KANA_ONLY.fullmatch(value)) and len(value) <= 2


def video_map() -> dict:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    result = {}
    for item in manifest["items"]:
        clip = Path(item["audio"]).name.split("_")[0] + "_" + \
               Path(item["audio"]).name.split("_")[1]
        result[clip] = item["video_id"]
    return result


def gold_map() -> dict:
    result = {}
    for path in B6.glob("*/report/metrics.json"):
        doc = json.loads(path.read_text(encoding="utf-8"))
        for row in doc.get("rows") or []:
            if row.get("matched"):
                result[str(row.get("source_text") or "")] = \
                    str((row.get("cue") or {}).get("text") or "")
    return result


def policy_drop(policy: str, row: dict) -> bool:
    action = row.get("action")
    short = is_short_kana(row.get("span"))
    error = float(row.get("error_prob") or 0.0)
    dual = str(row.get("dual") or "")
    if policy == "all_action":
        return action == "drop"
    if not (action == "drop" and short):
        return False
    if policy == "worker_guard":
        return True
    if policy == "dual_only":
        return dual == "secondary"
    if policy == "dual_high":
        return dual == "secondary" and error >= 0.7
    if policy == "error_high":
        return error >= 0.8
    if policy == "dual_or_high":
        return dual == "secondary" or error >= 0.8
    return False


POLICIES = ("all_action", "worker_guard", "dual_only", "dual_high",
            "error_high", "dual_or_high")


def main() -> int:
    clips = video_map()
    golds = gold_map()
    rows = []
    for line in LOG.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        gold = golds.get(row.get("source", ""))
        if not gold:
            continue
        gold_names = {m.name for m in LEX.find_mentions(gold)}
        row["_truth"] = row.get("canonical") in gold_names
        row["_video"] = clips.get(row.get("clip"), "?")
        rows.append(row)
    print(f"rows={len(rows)} videos={len({r['_video'] for r in rows})}")
    for policy in POLICIES:
        agg = {"dev": Counter(), "holdout": Counter()}
        for row in rows:
            split = "holdout" if row["_video"] in HOLDOUT else "dev"
            predicted_drop = policy_drop(policy, row)
            truth = row["_truth"]
            if predicted_drop and truth:
                agg[split]["fn_true_dropped"] += 1
            elif predicted_drop and not truth:
                agg[split]["tn_false_dropped"] += 1
            elif not predicted_drop and truth:
                agg[split]["tp_true_kept"] += 1
            else:
                agg[split]["fp_false_kept"] += 1
        print(f"\n== {policy} ==")
        for split in ("dev", "holdout"):
            c = agg[split]
            dropped_false = c["tn_false_dropped"]
            dropped_true = c["fn_true_dropped"]
            kept_true = c["tp_true_kept"]
            kept_false = c["fp_false_kept"]
            precision = dropped_false / max(1, dropped_false + dropped_true)
            recall = dropped_false / max(1, dropped_false + kept_false)
            print(f"  {split}: keep_true={kept_true} drop_false={dropped_false} "
                  f"drop_true={dropped_true} keep_false={kept_false} "
                  f"drop_precision={precision:.3f} drop_recall={recall:.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
