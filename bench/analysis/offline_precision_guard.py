"""Estimate aggressive name-precision guard triggers on finished runs (v2)."""
from __future__ import annotations

import glob
import json
import os
import sys

sys.path.insert(0, r"D:\livetran\live-interpreter")
import hotwords

CFG = hotwords.load(r"D:\livetran\live-interpreter\hotwords\yumemita_bangdream_strict.txt")
TERMS = list(CFG.pairs) + list(CFG.aliases)
TARGET_SOURCES = {}
for term in TERMS:
    target = str(term.target or "").strip()
    surface = str(term.source or "").strip().casefold()
    if surface:
        TARGET_SOURCES.setdefault(target, set()).add(surface)
READINGS = {
    "律": ("りつ", "りっ", "リツ", "リッ", "りっちゃん", "リッシー"),
    "由乃": ("ゆの", "ユノ", "ゆのちゃん", "ユノちゃん", "ゆのち", "ユノち"),
    "野乃花": ("ののか", "ノノカ", "ののちゃん", "ノノちゃん"),
    "阿拉蕾": ("あられ", "アラレ"),
    "都子": ("みやこ", "ミヤコ", "みやこちゃん"),
}
COMPOUNDS = ("旋律", "法律", "规律", "自律", "律动", "音律", "律政", "律子")

for arm, root in [
    ("A", r"D:\livetran\bench\runs\gold03_full\full_A_band7"),
    ("B2", r"D:\livetran\bench\runs\gold03_full\full_B2_tags_guard"),
    ("B3", r"D:\livetran\bench\runs\gold03_full\full_B3_tags_guard_w1"),
    ("B4", r"D:\livetran\bench\runs\gold03_full\full_B4_scene_ctx"),
]:
    triggers = 0
    total = 0
    cases = []
    for ep in glob.glob(os.path.join(root, "*", "events.jsonl")):
        clip = os.path.basename(os.path.dirname(ep))
        srcs, trans = {}, {}
        for line in open(ep, encoding="utf-8"):
            e = json.loads(line)
            if e.get("event") == "result" and e.get("source_final"):
                srcs[str(e.get("sentence_id"))] = str(e.get("source") or "")
            if e.get("event") == "result" and e.get("translation"):
                trans[str(e.get("sentence_id"))] = str(e["translation"])
        for sid, zh in trans.items():
            src = srcs.get(sid, "").strip().casefold()
            if len(src) < 2 or str(sid).startswith("pf"):
                continue
            total += 1
            supported = {t for t, surfaces in TARGET_SOURCES.items()
                         if any(surface in src for surface in surfaces)}
            supported |= {t for t in supported if any(t in o for o in supported)}
            unsupported = []
            for target in hotwords.CORE_TARGETS:
                if target not in zh:
                    continue
                if any(r in src for r in READINGS.get(target, ())):
                    continue
                if any(target in o or o in target for o in supported):
                    continue
                if len(target) == 1:
                    remainder = zh
                    for word in COMPOUNDS:
                        remainder = remainder.replace(word, "")
                    if target not in remainder:
                        continue
                unsupported.append(target)
            if unsupported:
                triggers += 1
                if len(cases) < 8:
                    cases.append((clip, unsupported, src[:40], zh[:50]))
    print(f"\n{arm}: checked={total} triggers={triggers} ({triggers / max(1, total):.2%})")
    for case in cases:
        print("  ", case)
