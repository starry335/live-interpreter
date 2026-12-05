"""Build drop-policy variants from the cached core Decision log."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, r"D:\livetran\live-interpreter")
import core_name_decision
import hotword_candidates
import hotwords

PRIMARY = Path(r"D:\livetran\bench\runs\gold03_full\full_B6_guard_only")
LOG = Path(r"D:\livetran\bench\runs\mtlab\b6_core_decision_log.jsonl")
OUT = Path(r"D:\livetran\bench\runs\mtlab")
CFG = hotwords.load(r"D:\livetran\live-interpreter\hotwords\yumemita_bangdream_strict.txt")
INDEX = hotword_candidates.build_index(CFG)
CORE = set(core_name_decision.CORE_NAMES)
KANA_ONLY = re.compile(r"^[\u3040-\u309f\u30a0-\u30ffー]+$")


def is_short_kana(surface: str) -> bool:
    value = (surface or "").strip()
    return bool(KANA_ONLY.fullmatch(value)) and len(value) <= 2


def load_rows():
    rows = {}
    for line in LOG.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        key = (row["clip"], row["sentence_id"], row["span"], row["canonical"])
        rows[key] = row
    return rows


def strip_candidates(source: str, candidates) -> str:
    spans = sorted({(c.start, c.end) for c in candidates}, reverse=True)
    for start, end in spans:
        if 0 <= start < end <= len(source):
            source = source[:start] + source[end:]
    return " ".join(source.split()).strip()


def drop_decision(policy: str, row) -> bool:
    if row.get("action") != "drop" or not is_short_kana(row.get("span")):
        return False
    error = float(row.get("error_prob") or 0.0)
    dual = str(row.get("dual") or "")
    if policy == "policy_dual_only":
        return dual == "secondary"
    if policy == "policy_dual_high":
        return dual == "secondary" and error >= 0.7
    if policy == "policy_error_high":
        return error >= 0.8
    if policy == "policy_dual_or_high":
        return dual == "secondary" or error >= 0.8
    return False


def main() -> int:
    rows = load_rows()
    policies = ["policy_dual_only", "policy_dual_high", "policy_error_high",
                "policy_dual_or_high"]
    variants = {name: [] for name in policies}
    counts = {name: 0 for name in policies}
    for primary_path in sorted(PRIMARY.glob("*/events.jsonl")):
        clip = primary_path.parent.name
        for line in primary_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            event = json.loads(line)
            if event.get("event") != "result" or not event.get("source_final"):
                continue
            source = str(event.get("source") or "")
            sid = str(event.get("sentence_id"))
            candidates = [c for c in INDEX.find(source) if c.canonical in CORE]
            base = {
                "event": "result", "sentence_id": sid, "source": source,
                "source_final": True, "begin_time": event.get("begin_time"),
                "end_time": event.get("end_time"), "_recv_mono": 0.0,
            }
            for policy in policies:
                drops = []
                for candidate in candidates:
                    row = rows.get((clip, sid, candidate.surface, candidate.canonical))
                    if row and drop_decision(policy, row):
                        drops.append(candidate)
                chosen = strip_candidates(source, drops) if drops else source
                if drops:
                    counts[policy] += len(drops)
                variants[policy].append({**base, "source": chosen})
    for policy, events in variants.items():
        for event in events:
            pass  # placeholder to keep structure clear
    # group events by clip
    for policy in policies:
        by_clip = {}
        for event in variants[policy]:
            # find clip by sentence_id prefix is not available; re-read below
            pass
    # Rebuild with clip grouping in a second pass (simple and explicit).
    for policy in policies:
        (OUT / policy).mkdir(parents=True, exist_ok=True)
    for primary_path in sorted(PRIMARY.glob("*/events.jsonl")):
        clip = primary_path.parent.name
        per_clip = {policy: [] for policy in policies}
        for line in primary_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            event = json.loads(line)
            if event.get("event") != "result" or not event.get("source_final"):
                continue
            source = str(event.get("source") or "")
            sid = str(event.get("sentence_id"))
            candidates = [c for c in INDEX.find(source) if c.canonical in CORE]
            base = {
                "event": "result", "sentence_id": sid, "source": source,
                "source_final": True, "begin_time": event.get("begin_time"),
                "end_time": event.get("end_time"), "_recv_mono": 0.0,
            }
            for policy in policies:
                drops = [candidate for candidate in candidates
                         if (row := rows.get((clip, sid, candidate.surface,
                                              candidate.canonical)))
                         and drop_decision(policy, row)]
                per_clip[policy].append({**base, "source": strip_candidates(source, drops)
                                         if drops else source})
        for policy in policies:
            clip_dir = OUT / policy / clip
            clip_dir.mkdir(parents=True, exist_ok=True)
            (clip_dir / "events.jsonl").write_text(
                "\n".join(json.dumps(row, ensure_ascii=False)
                          for row in per_clip[policy]) + "\n", encoding="utf-8")
    print("wrote", {name: counts[name] for name in policies})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
