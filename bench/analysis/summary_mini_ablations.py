"""Mini ASR/MT ablations summary: metrics for all 9-clip variant runs vs base."""
from __future__ import annotations

import glob
import json
import os
import statistics

BASE = r"D:\livetran\bench\runs\gold03_full\full_B2_tags_guard"
VARIANTS = {
    "e650": r"D:\livetran\bench\runs\gold03_full\mini_end650",
    "e800": r"D:\livetran\bench\runs\gold03_full\mini_end800",
    "ctx": r"D:\livetran\bench\runs\gold03_full\mini_scene_ctx",
    "vadoff": r"D:\livetran\bench\runs\gold03_full\mini_vad_official",
    "shw": r"D:\livetran\bench\runs\gold03_full\mini_superhw",
}
MINI = ["2VKq21Xg-28_hl05", "wpbPnxo4a2o_hl03", "ebBet1ULGoc_hl10", "NRywom_W8sE_hl05",
        "9u5-VQG61So_hl08", "C5C_RwOhfC8_hl01", "C5C_RwOhfC8_hl02", "C5C_RwOhfC8_hl03",
        "Fd47-ZE1GVs_hl09"]
AUDIO_H = (667 + 855) / 3600


def agg(root):
    cues = 0
    f1 = []
    p50 = []
    tp = fn = extra = fa = wrong = 0
    finals = 0
    for clip in MINI:
        mp = os.path.join(root, clip, "report", "metrics.json")
        if not os.path.exists(mp):
            continue
        d = json.load(open(mp, encoding="utf-8"))
        nv = d.get("names_v2") or {}
        tp += int(nv.get("tp") or 0)
        fn += int(nv.get("fn") or 0)
        extra += int(nv.get("supported_extra") or 0)
        fa += int(nv.get("false_alarms") or 0)
        wrong += int(nv.get("wrong_forms") or 0)
        fz = d.get("first_zh") or {}
        if fz.get("p50") is not None:
            p50.append(float(fz["p50"]))
        for r in d.get("rows") or []:
            if r.get("matched"):
                cues += 1
                f1.append(float(r.get("char_f1") or 0))
    for clip in MINI:
        ep = os.path.join(root, clip, "events.jsonl")
        if os.path.exists(ep):
            for line in open(ep, encoding="utf-8"):
                e = json.loads(line)
                if e.get("event") == "result" and e.get("source_final"):
                    finals += 1
    return {
        "cues": cues, "charF1": statistics.mean(f1) if f1 else 0,
        "p50": statistics.mean(p50) if p50 else 0,
        "recall": tp / (tp + fn) if tp + fn else 1,
        "strict": tp / (tp + extra + fa) if tp + extra + fa else 1,
        "FA/h": fa / AUDIO_H, "wrong": wrong, "finals": finals,
    }


print(f"{'run':8s} {'cues':>5s} {'charF1':>7s} {'p50':>6s} {'recall':>7s} {'strict':>7s} {'FA/h':>5s} {'wrong':>5s} {'finals':>6s}")
for name, root in [("base", BASE), *VARIANTS.items()]:
    a = agg(root)
    print(f"{name:8s} {a['cues']:5d} {a['charF1']:7.4f} {a['p50']:6.2f} {a['recall']:7.2%} "
          f"{a['strict']:7.2%} {a['FA/h']:5.2f} {a['wrong']:5d} {a['finals']:6d}")

print("\njudge deltas vs base:")
for judge in ("asr_next_deepseek", "asr_next_qwen"):
    path = rf"D:\livetran\bench\runs\judge\{judge}\judge_raw.jsonl"
    if not os.path.exists(path):
        continue
    recs = [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]
    labels = [k for k in (recs[0].get("scores") or {}) if isinstance((recs[0]["scores"]).get(k), dict)]

    def overall(rec, label):
        sc = (rec.get("scores") or {}).get(label)
        if not isinstance(sc, dict):
            return None
        vals = [float(sc[d]) for d in ("meaning", "fluency", "subtitle", "names")
                if sc.get(d) is not None]
        return sum(vals) / len(vals) if vals else None

    for label in labels:
        if label == "base":
            continue
        diffs = []
        for r in recs:
            a, b = overall(r, "base"), overall(r, label)
            if a is not None and b is not None:
                diffs.append(b - a)
        print(f"{judge} base→{label}: n={len(diffs)} delta={statistics.mean(diffs):+.4f}")

print("\ntwo-pass judge deltas vs one-pass:")
path = r"D:\livetran\bench\runs\judge\twopass_deepseek\judge_raw.jsonl"
if os.path.exists(path):
    recs = [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]
    for label in ("A", "B"):
        diffs = []
        for r in recs:
            one = (r.get("scores") or {}).get("one")
            cand = (r.get("scores") or {}).get(label)
            if isinstance(one, dict) and isinstance(cand, dict):
                a = sum(float(one[d]) for d in ("meaning", "fluency", "subtitle", "names") if one.get(d) is not None) / 4
                b = sum(float(cand[d]) for d in ("meaning", "fluency", "subtitle", "names") if cand.get(d) is not None) / 4
                diffs.append(b - a)
        print(f"one→{label}: n={len(diffs)} delta={statistics.mean(diffs):+.4f}")
