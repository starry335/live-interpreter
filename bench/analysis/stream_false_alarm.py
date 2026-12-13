#!/usr/bin/env python3
"""Stream-level false-alarm measurement for the decision layer.

The earlier harness scored *sentences that contain a name* (recall) plus a
curated set of homophone negatives.  That cannot tell you the number that
matters to a viewer: over a whole stream, how often does a name get injected
where it does not belong?

This script takes real streaming ASR output (``replay_stream.py`` events) and
measures, with **every final sentence as the denominator**:

* ``injected``   – sentences where the glossary injected at least one name;
* ``supported`` – injected names that the human Chinese gold also uses in the
  overlapping cue (a *lower bound* on correctness: the translator may drop a
  name, so this over-counts false alarms);
* ``虚警/h``     – unsupported injections per audio hour.

Gold here is human Chinese (v0.3 ships no Japanese gold), so treat
``ignored`` as "needs review", not proven wrong.  ``--dump`` writes every
sentence with its ja text, gold zh and injected names so a sample can be
reviewed by hand.

Usage::

    python bench/analysis/stream_false_alarm.py \
        --runs /tmp/v03runs --srt bench/data/gold-v0.3/srt \
        --dump /tmp/fal_dump.jsonl --out bench/reports/stream_false_alarm.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "bench" / "analysis"))

import hotwords  # noqa: E402
import hotword_taxonomy  # noqa: E402
from text_name_accuracy import Pipeline, build_pipeline  # noqa: E402

# Chinese spellings that denote the same entity.  The human gold freely mixes
# them (海玲/海铃, 由乃/千石由乃), so string equality would report correct
# injections as false alarms.
ZH_FORMS: Dict[str, Tuple[str, ...]] = {
    "yuno": ("由乃", "由乃酱", "由乃亲", "千石由乃", "千石", "ユノ", "战国的由乃"),
    "arare": ("阿拉蕾", "阿拉蕾酱", "仲町阿拉蕾"),
    "nonoka": ("野乃花", "野乃酱", "のの酱", "宫永野乃花", "王国"),
    "ritsu": ("律", "律酱", "峰月律", "师傅"),
    "miyako": ("都子", "都子酱", "藤都子"),
    "mewtype": ("梦限大", "MewType", "梦限大MewType"),
    "mygo": ("MyGO", "mygo"),
    "avemujica": ("Ave Mujica", "Mujica", "AveMujica"),
    "anon": ("爱音", "爱音酱", "千早爱音"),
    "tomori": ("灯", "小灯", "灯酱"),
    "soyo": ("素世", "素世酱", "そよ"),
    "taki": ("立希", "立希酱"),
    "rana": ("乐奈", "乐奈酱", "拉娜", "兰娜"),
    "sakiko": ("祥子", "祥子酱"),
    "mutsumi": ("睦", "睦子米", "睦子米酱"),
    "uika": ("初华", "初华酱"),
    "umiri": ("海铃", "海玲", "海铃酱", "海玲酱"),
    "nyamu": ("喵梦", "喵梦酱"),
    "garupa": ("少女乐团派对", "邦邦"),
    "ournotes": ("Our Notes",),
    "ras": ("RAISE A SUILEN", "RAS"),
    "popipa": ("Poppin'Party", "Popipa"),
    "pastel": ("Pastel*Palettes", "PasuPare"),
    "roselia": ("Roselia",),
    "afterglow": ("Afterglow",),
    "harohapi": ("Hello, Happy World!", "HaroHapi", "哈罗哈皮"),
    "morfonica": ("Morfonica",),
    "millsage": ("millsage",),
    "dumbrock": ("一家Dumb Rock!",),
}

SRT_TIME = re.compile(
    r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")
SPEAKER = re.compile(r"\[speaker=[^\]]+\]")


def parse_srt(path: Path) -> List[dict]:
    cues: List[dict] = []
    blocks = re.split(r"\n\s*\n", path.read_text(encoding="utf-8-sig", errors="replace").strip())
    for block in blocks:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if not lines:
            continue
        time_line = next((line for line in lines if "-->" in line), "")
        match = SRT_TIME.search(time_line)
        if not match:
            continue
        start = (int(match.group(1)) * 3600 + int(match.group(2)) * 60
                 + int(match.group(3)) + int(match.group(4)) / 1000.0)
        end = (int(match.group(5)) * 3600 + int(match.group(6)) * 60
               + int(match.group(7)) + int(match.group(8)) / 1000.0)
        text = " ".join(SPEAKER.sub("", line) for line in lines
                        if "-->" not in line and not line.isdigit())
        cues.append({"start": start, "end": end, "text": text})
    return cues


def load_finals(run_dir: Path) -> List[dict]:
    path = run_dir / "events.jsonl"
    if not path.is_file():
        return []
    finals = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        if event.get("event") != "result" or not event.get("source_final"):
            continue
        finals.append({"source": str(event.get("source") or ""),
                       "begin": float(event.get("begin_time") or 0) / 1000.0,
                       "end": float(event.get("end_time") or 0) / 1000.0})
    return finals


def _mentioned_in_gold(target: str, gold: str) -> bool:
    """Does the human Chinese gold use any spelling of this entity?"""
    entity = hotword_taxonomy.entity_of(target)
    forms = list(ZH_FORMS.get(entity, ())) + [target]
    return any(form and form in gold for form in forms)


def gold_for(final: dict, cues: Sequence[dict]) -> str:
    hit = [cue["text"] for cue in cues
           if min(cue["end"], final["end"]) - max(cue["start"], final["begin"]) > 0.2]
    return " ".join(hit)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runs", default="/tmp/v03runs")
    parser.add_argument("--srt", default=str(ROOT / "bench" / "data" / "gold-v0.3" / "srt"))
    parser.add_argument("--memory", default="on", choices=["on", "off"])
    parser.add_argument("--max-tier", type=int, default=2)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--dump", default="")
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    pipeline = build_pipeline(None, "", "", args.max_tier, "decision-model-preview")
    pipeline.memory_mode = args.memory
    runs = Path(args.runs)
    srt_root = Path(args.srt)

    clips = sorted(path for path in runs.iterdir() if path.is_dir())
    if args.limit:
        clips = clips[:args.limit]

    total_sentences = 0
    injected_sentences = 0
    supported = 0
    unsupported = 0
    audio_hours = 0.0
    per_target_injected = Counter()
    per_target_unsupported = Counter()
    rows: List[dict] = []

    for clip in clips:
        srt_path = srt_root / f"{clip.name}.srt"
        cues = parse_srt(srt_path) if srt_path.is_file() else []
        finals = load_finals(clip)
        if not finals:
            continue
        last_end = max(item["end"] for item in finals)
        audio_hours += max(last_end - finals[0]["begin"], 0.0) / 3600.0
        history: List[str] = []
        memory: set = set()
        for final in finals:
            text = final["source"]
            total_sentences += 1
            targets, _ = pipeline.glossary_targets(
                text, history[-2:], use_decision=True, established=sorted(memory))
            history.append(text)
            del history[:-8]
            if targets:
                injected_sentences += 1
                for target in targets:
                    memory.add(hotword_taxonomy.entity_of(target))
                    per_target_injected[target] += 1
            gold = gold_for(final, cues)
            unsupported_here = [t for t in targets
                                if not _mentioned_in_gold(t, gold)]
            supported += len(targets) - len(unsupported_here)
            unsupported += len(unsupported_here)
            per_target_unsupported.update(unsupported_here)
            if targets:
                rows.append({"clip": clip.name, "begin": round(final["begin"], 1),
                             "ja": text, "gold_zh": gold, "targets": targets,
                             "unsupported": unsupported_here})

    injections = supported + unsupported
    print(f"\n== 流级虚警（分母=所有终句）")
    print(f"   片段 {len(clips)} · 音频 {audio_hours:.2f} h · 终句 {total_sentences}")
    print(f"   有注入的句子 {injected_sentences} ({injected_sentences / max(1, total_sentences):.2%})")
    print(f"   注入名字 {injections} 个：金标也写了 {supported} · 金标没写 {unsupported}"
          f"（金标没写＝需人工复核的上界）")
    print(f"   未支撑虚警率 {unsupported / max(1, total_sentences):.2%} of all sentences "
          f"· {unsupported / max(audio_hours, 1e-6):.1f} 次/h")
    print(f"   每句平均注入 {injections / max(1, total_sentences):.3f} 个名字 "
          f"（金标每句 {sum(len(g.split()) for g in ('',)):.0f}）")
    if per_target_unsupported:
        print("   未支撑最多的词:", per_target_unsupported.most_common(8))
    if per_target_injected:
        print("   注入最多的词:", per_target_injected.most_common(8))

    if args.dump:
        path = Path(args.dump)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
                        encoding="utf-8")
        print(f"\n   逐句 dump -> {path}")
    if args.out:
        path = Path(args.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "clips": len(clips), "audio_hours": round(audio_hours, 3),
            "sentences": total_sentences, "injected_sentences": injected_sentences,
            "injected": injections, "supported": supported,
            "unsupported": unsupported,
            "unsupported_per_hour": round(unsupported / max(audio_hours, 1e-6), 2),
            "per_target_injected": dict(per_target_injected),
            "per_target_unsupported": dict(per_target_unsupported),
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"   报告 -> {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())