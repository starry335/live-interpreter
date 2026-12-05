import json

RUNS = {
    "A": r"D:\livetran\bench\runs\gold03_full\full_A_band7",
    "B1": r"D:\livetran\bench\runs\gold03_full\full_B_demo",
    "B2": r"D:\livetran\bench\runs\gold03_full\full_B2_tags_guard",
    "B3": r"D:\livetran\bench\runs\gold03_full\full_B3_tags_guard_w1",
}
print(f"{'run':4s} {'charF1':>7s} {'cov':>7s} {'p50':>6s} {'recall':>7s} {'strict':>7s} {'FA/h':>5s} {'wrong':>5s}")
for name, root in RUNS.items():
    s = json.load(open(root + r"\summary.json", encoding="utf-8"))
    print(f"{name:4s} {s['char_f1_mean']:.4f} {s['coverage']:.4f} {s['first_zh_p50_macro']:.3f} "
          f"{s['names']['recall']:.4f} {s['names']['strict_precision']:.4f} "
          f"{s['names']['fa_per_hour']:.2f} {s['names']['wrong_forms']}")
    print("    health:", s["health"])
