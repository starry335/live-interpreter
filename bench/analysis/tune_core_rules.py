"""Tune core-name drop rules offline from cached worker Decision events."""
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
RUN = ROOT / "bench/runs/gold03_full/full_core_decision_guard"
B6 = ROOT / "bench/runs/gold03_full/full_B6_guard_only"
MANIFEST = ROOT / "bench/gold-20261121/manifest.json"
LEX = name_score.NameLexicon.load(
    ROOT / "bangdream-hotword-bench/skill/data/name_lexicon.json")
KANA_ONLY = re.compile(r"^[\u3040-\u309f\u30a0-\u30ffー]+$")
HOLDOUT = {"7hDnyRaVfSU", "C5C_RwOhfC8", "Fd47-ZE1GVs", "wpbPnxo4a2o"}


def is_short(surface):
    s = (surface or "").strip()
    return bool(KANA_ONLY.fullmatch(s)) and len(s) <= 2


def video_map():
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    files = {}
    for item in manifest["items"]:
        base = Path(item["audio"]).name
        files[base] = item["video_id"]
    result = {}
    for path in B6.glob("*/report/metrics.json"):
        clip = path.parent.parent.name
        for base, video in files.items():
            if base.startswith(clip + "_"):
                result[clip] = video
                break
    return result


def gold_map():
    result = {}
    for path in B6.glob("*/report/metrics.json"):
        doc = json.loads(path.read_text(encoding="utf-8"))
        for row in doc.get("rows") or []:
            if row.get("matched"):
                result[str(row.get("source_text") or "")] = \
                    str((row.get("cue") or {}).get("text") or "")
    return result


def build():
    clips = video_map()
    golds = gold_map()
    examples = []
    for path in RUN.glob("*/events.jsonl"):
        clip = path.parent.name
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            event = json.loads(line)
            if event.get("event") != "core_name_decision":
                continue
            source = str(event.get("source") or "")
            gold = golds.get(source)
            if not gold:
                continue
            gold_names = {m.name for m in LEX.find_mentions(gold)}
            for action in event.get("actions") or []:
                canonical = str(action.get("canonical") or "")
                if not canonical:
                    continue
                examples.append({
                    "clip": clip, "video": clips.get(clip, "?"),
                    "split": "holdout" if clips.get(clip) in HOLDOUT else "dev",
                    "truth": canonical in gold_names,
                    "canonical": canonical,
                    "span": str(action.get("surface") or ""),
                    "action": str(action.get("action") or ""),
                    "identity": str(action.get("identity") or ""),
                    "conf": float(action.get("identity_confidence") or 0.0),
                    "role": str(action.get("role") or ""),
                    "context": float(action.get("context_support") or 0.0),
                    "quote": float(action.get("quote") or 0.0),
                    "error": float(action.get("error_prob") or 0.0),
                    "dual": str(action.get("dual") or ""),
                })
    return examples


def rule(policy, row):
    short = is_short(row["span"])
    err = row["error"]
    dual = row["dual"]
    if policy == "current":
        return row["action"] == "drop"
    if not short:
        return False
    if policy == "guard":
        return row["action"] == "drop"
    if policy == "err60":
        return err >= 0.60
    if policy == "err70":
        return err >= 0.70
    if policy == "err80":
        return err >= 0.80
    if policy == "dual_err60":
        return dual == "secondary" and err >= 0.60
    if policy == "dual_err70":
        return dual == "secondary" and err >= 0.70
    if policy == "err60_lowctx":
        return err >= 0.60 and row["context"] < 0.5
    if policy == "err60_ordinary":
        return err >= 0.60 and row["identity"] == "ordinary_word_or_asr_error"
    return False


POLICIES = ["current", "guard", "err60", "err70", "err80", "dual_err60",
            "dual_err70", "err60_lowctx", "err60_ordinary"]


def main():
    rows = build()
    print("rows", len(rows), Counter((r["split"], r["truth"]) for r in rows))
    for policy in POLICIES:
        for split in ("dev", "holdout"):
            subset = [r for r in rows if r["split"] == split]
            true_drop = sum(1 for r in subset if r["truth"] and rule(policy, r))
            false_drop = sum(1 for r in subset if not r["truth"] and rule(policy, r))
            false_keep = sum(1 for r in subset if not r["truth"] and not rule(policy, r))
            true_keep = sum(1 for r in subset if r["truth"] and not rule(policy, r))
            precision = false_drop / max(1, false_drop + true_drop)
            recall = false_drop / max(1, false_drop + false_keep)
            print(f"{policy:16s} {split:7s} true_keep={true_keep} "
                  f"true_drop={true_drop} false_drop={false_drop} "
                  f"false_keep={false_keep} precision={precision:.3f} recall={recall:.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
