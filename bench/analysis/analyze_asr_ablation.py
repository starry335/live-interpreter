"""ASR ablation stats: judge deltas + 9-clip aggregate metrics for base/variants."""
from __future__ import annotations

import glob
import json
import os
import statistics

RUNS = {
    "B2(base)": r"D:\livetran\bench\runs\gold03_full\full_B2_tags_guard",
    "e650": r"D:\livetran\bench\runs\gold03_full\mini_end650",
    "e800": r"D:\livetran\bench\runs\gold03_full\mini_end800",
    "ctx": r"D:\livetran\bench\runs\gold03_full\mini_scene_ctx",
}
MINI_CLIPS = ["2VKq21Xg-28_hl05", "wpbPnxo4a2o_hl03", "ebBet1ULGoc_hl10", "NRywom_W8sE_hl05",
              "9u5-VQG61So_hl08", "C5C_RwOhfC8_hl01", "C5C_RwOhfC8_hl02", "C5C_RwOhfC8_hl03",
              "Fd47-ZE1GVs_hl09"]

print(f"{'run':10s} {'cues':>5s} {'charF1':>7s} {'p50':>6s} {'recall':>7s} {'strict':>7s} {'FA/h':>5s} {'wrong':>5s} {'finals':>6s}")
for name, root in RUNS.items():
    rows_total = 0
    char_f1 = []
    p50 = []
    tp = fn = extra = fa = wrong = 0
    finals = 0
    for clip in MINI_CLIPS:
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
                rows_total += 1
                char_f1.append(float(r.get("char_f1") or 0))
        for p in glob.glob(os.path.join(root, clip, "events.jsonl")):
            for line in open(p, encoding="utf-8"):
                e = json.loads(line)
                if e.get("event") == "result" and e.get("source_final"):
                    finals += 1
    recall = tp / (tp + fn) if tp + fn else 1.0
    strict = tp / (tp + extra + fa) if tp + extra + fa else 1.0
    audio_h = (667 + 855) / 3600
    print(f"{name:10s} {rows_total:5d} {statistics.mean(char_f1):7.4f} "
          f"{statistics.mean(p50) if p50 else float('nan'):6.2f} {recall:7.2%} {strict:7.2%} "
          f"{fa/audio_h:5.2f} {wrong:5d} {finals:6d}")

print("\njudge deltas (base vs variant):")
for judge in ("asr_ablation_deepseek", "asr_ablation_qwen"):
    path = rf"D:\livetran\bench\runs\judge\{judge}\judge_raw.jsonl"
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
        if label in ("base",):
            continue
        pairs = []
        for r in recs:
            a, b = overall(r, "base"), overall(r, label)
            if a is not None and b is not None:
                pairs.append(b - a)
        print(f"{judge} base vs {label}: n={len(pairs)} delta={statistics.mean(pairs):+.4f}")
