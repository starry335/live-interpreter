#!/usr/bin/env python3
"""Compare two end-to-end runs (final vs baseline) on the v0.3 gold clips.

Runs produced by ``tools/replay_stream.py`` contain ``source`` (streaming ASR)
and ``translation`` (machine Chinese).  The human gold for v0.3 is Chinese
only, so both sides are scored on the Chinese output:

* **name recall** – of the name groups the human translation mentions, how many
  the machine also renders;
* **false alarms** – machine names the human translation never uses, per audio
  hour.  A human may drop a name on purpose, so this is an upper bound; the
  point of comparing two configurations is that the bias is the same on both.

Usage::

    python bench/analysis/compare_runs.py \
        --baseline /tmp/cmp/baseline --final /tmp/cmp/final \
        --srt bench/data/gold-v0.3/srt
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Tuple

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "bench" / "analysis"))

from stream_false_alarm import ZH_FORMS, parse_srt, SRT_TIME  # noqa: E402

ENTITY_FORMS: Dict[str, Tuple[str, ...]] = ZH_FORMS


def load_run(clip_dir: Path) -> Tuple[List[dict], float]:
    path = clip_dir / "events.jsonl"
    if not path.is_file():
        return [], 0.0
    sources: Dict[str, dict] = {}
    translations: Dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        sid = str(event.get("sentence_id") or "")
        if event.get("event") == "result" and event.get("source_final"):
            begin = float(event.get("begin_time") or 0) / 1000.0
            end = float(event.get("end_time") or 0) / 1000.0
            sources[sid] = {"begin": begin, "end": end, "source": str(event.get("source") or "")}
        elif event.get("event") in {"result", "translation"} and event.get("translation_final"):
            translations[sid] = str(event.get("translation") or "")
    rows = []
    for sid, item in sources.items():
        rows.append({**item, "translation": translations.get(sid, "")})
    hours = (max((r["end"] for r in rows), default=0.0)
             - min((r["begin"] for r in rows), default=0.0)) / 3600.0
    return rows, max(hours, 0.0)


def mentions(text: str) -> Dict[str, str]:
    """entity id -> the form that appeared."""
    found: Dict[str, str] = {}
    for entity, forms in ENTITY_FORMS.items():
        for form in forms:
            if form and form in text:
                found.setdefault(entity, form)
                break
    return found


def score(root: Path, srt_root: Path) -> dict:
    clips = sorted(p for p in root.iterdir() if p.is_dir()) if root.is_dir() else []
    hours = 0.0
    gold_names = 0
    recall_hits = 0
    sentence_count = 0
    translated = 0
    machine_names = 0
    unsupported = 0
    per_entity_unsupported: Dict[str, int] = {}
    for clip in clips:
        srt = srt_root / f"{clip.name}.srt"
        cues = parse_srt(srt) if srt.is_file() else []
        rows, clip_hours = load_run(clip)
        hours += clip_hours
        gold_entities: Dict[str, str] = {}
        for cue in cues:
            for entity, form in mentions(cue["text"]).items():
                gold_entities.setdefault(entity, form)
        gold_names += len(gold_entities)
        machine_entities: Dict[str, str] = {}
        for row in rows:
            sentence_count += 1
            text = row["translation"].strip()
            if text:
                translated += 1
            for entity, form in mentions(text).items():
                machine_entities.setdefault(entity, form)
        for entity in gold_entities:
            if entity in machine_entities:
                recall_hits += 1
        for entity, form in machine_entities.items():
            machine_names += 1
            if entity not in gold_entities:
                unsupported += 1
                per_entity_unsupported[form] = per_entity_unsupported.get(form, 0) + 1
    return {
        "clips": len(clips), "audio_hours": round(hours, 3),
        "sentences": sentence_count, "translated": translated,
        "coverage": round(translated / max(1, sentence_count), 3),
        "gold_names": gold_names, "name_recall": round(recall_hits / max(1, gold_names), 3),
        "machine_names": machine_names,
        "unsupported": unsupported,
        "unsupported_per_hour": round(unsupported / max(hours, 1e-6), 2),
        "unsupported_forms": dict(sorted(per_entity_unsupported.items(),
                                         key=lambda kv: -kv[1])[:10]),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--baseline", default="/tmp/cmp/baseline")
    parser.add_argument("--final", default="/tmp/cmp/final")
    parser.add_argument("--srt", default=str(ROOT / "bench" / "data" / "gold-v0.3" / "srt"))
    parser.add_argument("--out", default="")
    args = parser.parse_args()
    srt_root = Path(args.srt)
    result = {"baseline": score(Path(args.baseline), srt_root),
              "final": score(Path(args.final), srt_root)}
    print(f"\n{'指标':<22}{'baseline':>12}{'final':>12}")
    rows = [
        ("片段 / 音频 h", f"{result['baseline']['clips']} / {result['baseline']['audio_hours']}",
         f"{result['final']['clips']} / {result['final']['audio_hours']}"),
        ("终句", result["baseline"]["sentences"], result["final"]["sentences"]),
        ("翻译覆盖", f"{result['baseline']['coverage']:.1%}", f"{result['final']['coverage']:.1%}"),
        ("金标名字组", result["baseline"]["gold_names"], result["final"]["gold_names"]),
        ("名字召回", f"{result['baseline']['name_recall']:.3f}", f"{result['final']['name_recall']:.3f}"),
        ("机器输出名字", result["baseline"]["machine_names"], result["final"]["machine_names"]),
        ("未支撑虚警/h", result["baseline"]["unsupported_per_hour"],
         result["final"]["unsupported_per_hour"]),
    ]
    for label, base, final in rows:
        print(f"{label:<22}{str(base):>12}{str(final):>12}")
    print("\nbaseline 未支撑写法:", result["baseline"]["unsupported_forms"])
    print("final    未支撑写法:", result["final"]["unsupported_forms"])
    if args.out:
        path = Path(args.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print("报告 ->", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())