#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Compare several offline-ASR transcript sets on the 11 core names.

Inputs are the ``transcripts.jsonl`` files written by
``bench/analysis/offline_asr_eval.py`` (one per engine).  The report answers the
question this change was made to answer: **does the local recogniser hear the
characters' names as often as the cloud engines?**

Method
------
gold-v0.3 has no Japanese reference, so agreement is measured against
**Paraformer**, the engine the product ships as its stable baseline: for every
clip, the set of names either engine heard is compared on the raw Japanese
surfaces the lexicon already knows (``name_lexicon.json`` -> ``ja`` aliases,
katakana folded to hiragana).  A name is "heard" when any alias appears in the
transcript.  This is deliberately surface-level: it says whether the sound was
recognised, not whether it was translated.

Known limit: Paraformer is not a golden truth.  When an engine hears a name
Paraformer misses, the report lists it separately so a missed-by-baseline case
cannot silently count as a false alarm.

Usage::

    python bench/analysis/compare_offline_asr.py \
        --run paraformer=bench/runs/asr_eval/paraformer \
        --run qwen3.1=bench/runs/asr_eval/qwen31_fast \
        --run haas=bench/runs/asr_eval/haas \
        --out bench/reports/offline_asr_names_2026-12-20.md
"""
from __future__ import annotations

import argparse
import json
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, List, Set

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "bench" / "dataset" / "skill"
DEFAULT_LEXICON = SKILL / "data" / "name_lexicon.json"


def kata_to_hira(text: str) -> str:
    out = []
    for char in text:
        code = ord(char)
        if 0x30A1 <= code <= 0x30F6:
            out.append(chr(code - 0x60))
        else:
            out.append(char)
    return "".join(out)


def load_lexicon(path: Path) -> Dict[str, List[str]]:
    document = json.loads(path.read_text(encoding="utf-8"))
    names: Dict[str, List[str]] = {}
    for name, entry in document["names"].items():
        surfaces = [str(item).strip() for item in entry.get("ja") or []]
        # Keep only surfaces that can be heard: drop short romanised codes and
        # two-word names whose kana form is ambiguous at this level.
        cleaned = [surface for surface in surfaces if surface and len(surface) >= 2]
        names[name] = cleaned
    return names


def heard(text: str, surfaces: List[str]) -> bool:
    folded = kata_to_hira(unicodedata.normalize("NFKC", text)).casefold()
    for surface in surfaces:
        if kata_to_hira(surface).casefold() in folded:
            return True
    return False


def name_hits(text: str, lexicon: Dict[str, List[str]]) -> Set[str]:
    return {name for name, surfaces in lexicon.items() if heard(text, surfaces)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--run", action="append", required=True,
                        help="label=directory containing transcripts.jsonl")
    parser.add_argument("--lexicon", default=str(DEFAULT_LEXICON))
    parser.add_argument("--baseline", default="paraformer",
                        help="Engine label used as the agreement reference")
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    lexicon = load_lexicon(Path(args.lexicon))
    runs: Dict[str, Dict[str, dict]] = {}
    for spec in args.run:
        label, _, directory = spec.partition("=")
        path = Path(directory) / "transcripts.jsonl"
        if not path.is_file():
            print(f"missing {path}", file=sys.stderr)
            return 2
        rows = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                rows[row["clip_id"]] = row
        runs[label] = rows

    labels = list(runs)
    clips = sorted({clip for rows in runs.values() for clip in rows})
    names = list(lexicon)

    # Per-engine: which clips mention which name.
    mentions: Dict[str, Dict[str, Set[str]]] = {}
    for label in labels:
        table: Dict[str, Set[str]] = defaultdict(set)
        for clip, row in runs[label].items():
            table[clip] = name_hits(row["text"], lexicon)
        mentions[label] = table

    summary = {}
    for label in labels:
        total_chars = sum(row.get("normalized_chars", 0) for row in runs[label].values())
        total_audio = sum(row.get("duration_s", 0.0) for row in runs[label].values())
        summary[label] = {
            "clips": len(runs[label]),
            "audio_seconds": round(total_audio, 1),
            "chars": total_chars,
            "chars_per_minute": round(total_chars / (total_audio / 60.0), 1) if total_audio else 0.0,
            "name_clips": {name: sorted(clip for clip, found in mentions[label].items() if name in found)
                           for name in names if any(name in found for found in mentions[label].values())},
        }

    lines = ["# 本地识别 vs Paraformer vs Qwen3.1：关键名词听写对照", "",
             f"对照基准（agreement reference）：**{args.baseline}**。",
             "gold-v0.3 没有日文侧参考，因此这里衡量的是「这个名字的声音有没有被听出来」，"
             "而不是翻译是否正确。", ""]
    lines.append("## 1. 语料与输出量")
    lines.append("")
    lines.append("| 引擎 | 条数 | 音频 | 归一化字符 | 字符/分钟 |")
    lines.append("|---|---:|---:|---:|---:|")
    for label in labels:
        item = summary[label]
        lines.append(f"| {label} | {item['clips']} | {item['audio_seconds']}s | "
                     f"{item['chars']} | {item['chars_per_minute']} |")

    lines.append("")
    lines.append("## 2. 名词提级（clip 数）")
    lines.append("")
    lines.append("“听到”＝该名字的任一已知日文写法出现在该 clip 的转写里。")
    lines.append("")
    header = "| 名词 | " + " | ".join(labels) + " |"
    lines.append(header)
    lines.append("|---|" + "---:|" * len(labels))
    for name in names:
        counts = [len(summary[label]["name_clips"].get(name, [])) for label in labels]
        if not any(counts):
            continue
        cells = []
        for count, label in zip(counts, labels):
            hits = summary[label]["name_clips"].get(name, [])
            cells.append(f"{count}" + (f" ({', '.join(h.split('_')[0] for h in hits[:2])}…)" if len(hits) > 2 else ""))
        lines.append(f"| {name} | " + " | ".join(cells) + " |")

    lines.append("")
    lines.append("## 3. 与基准的一致性")
    lines.append("")
    lines.append("| 引擎 | 与基准一致的名词-clip 对 | 仅本引擎听到 | 仅基准听到 |")
    lines.append("|---|---:|---:|---:|")
    base = mentions[args.baseline]
    for label in labels:
        if label == args.baseline:
            continue
        agree = only_here = only_base = 0
        for clip in clips:
            if clip not in runs.get(label, {}) or clip not in base:
                continue
            mine, theirs = mentions[label].get(clip, set()), base.get(clip, set())
            agree += len(mine & theirs)
            only_here += len(mine - theirs)
            only_base += len(theirs - mine)
        lines.append(f"| {label} | {agree} | {only_here} | {only_base} |")

    # Engine-vs-engine drift on known-name clips: list the concrete cases so the
    # reader can judge a "miss" by eye instead of trusting an agreement score.
    lines.append("")
    lines.append("## 4. 差异实例（基准确认过的名字）")
    lines.append("")
    for label in labels:
        if label == args.baseline:
            continue
        for clip in clips:
            if clip not in runs.get(label, {}) or clip not in base:
                continue
            missed = base.get(clip, set()) - mentions[label].get(clip, set())
            if missed:
                lines.append(f"- {clip}: {label} 未听到 {sorted(missed)}；基准转写 "
                             f"`{runs[args.baseline][clip]['text'][:60]}`")
    extra = []
    for label in labels:
        if label == args.baseline:
            continue
        for clip in clips:
            if clip not in runs.get(label, {}) or clip not in base:
                continue
            found = mentions[label].get(clip, set()) - base.get(clip, set())
            if found:
                extra.append(f"- {clip}: {label} 听到 {sorted(found)}；"
                             f"转写 `{runs[label][clip]['text'][:60]}`")
    if extra:
        lines.append("")
        lines.append("### 基准没听到、其他引擎听到的（基准并非金标）")
        lines.append("")
        lines.extend(extra)

    report = "\n".join(lines) + "\n"
    if args.out:
        Path(args.out).write_text(report, encoding="utf-8")
        print(f"wrote {args.out}")
    else:
        print(report)
    print(json.dumps({label: {key: value for key, value in summary[label].items()
                              if key != "name_clips"} for label in labels},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())