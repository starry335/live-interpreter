"""Aggregate profile summaries into one comparison report.

Usage:
  python bench/eval/compare_profiles.py \
    --run baseline=bench/runs/gold03_full/baseline_v032 \
    --run stable=bench/runs/gold03_full/candidate_stable_32 \
    --run precision31=bench/runs/gold03_full/candidate_precision_31 \
    --laundry baseline=bench/runs/laundry_baseline_v032 \
    --laundry precision31=bench/runs/laundry_candidate_31 \
    --out bench/reports/gold03_full_compare.md
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def summary(path: Path) -> dict:
    file = path / "summary.json"
    if not file.exists():
        raise SystemExit(f"missing {file}")
    return json.loads(file.read_text(encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="append", default=[], help="name=run_dir")
    parser.add_argument("--laundry", action="append", default=[], help="name=run_dir")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    runs = []
    for item in args.run:
        name, _, path = item.partition("=")
        runs.append((name, summary(Path(path))))
    laundry = []
    for item in args.laundry:
        name, _, path = item.partition("=")
        metrics = Path(path) / "report" / "metrics.json"
        if metrics.exists():
            data = json.loads(metrics.read_text(encoding="utf-8"))
            names = data.get("names_v2") or {}
            health = data.get("health") or {}
            laundry.append((name, {
                "recall": names.get("recall", 0), "precision": names.get("precision", 0),
                "fa": names.get("false_alarms", 0), "wrong": names.get("wrong_forms", 0),
                "char_f1": (data.get("char_f1") or {}).get("mean", 0),
                "first": (data.get("first_zh") or {}).get("p50", 0),
                "missing": health.get("missing_translations", 0),
                "fallbacks": health.get("fallbacks", 0),
            }))
    lines = [
        "# gold-v0.3 全量 + 晾衣服：基线 vs 精确优先候选",
        "",
        "口径：`skill/scripts/eval_stream.py` + `name_lexicon.json`；"
        "v0.3 全量 32 条 1.54 小时；晾衣服 106.5 秒 OCR 人工校对参考。",
        "",
        "## v0.3 全量",
        "",
        "| profile | 覆盖 | charF1 | first-zh p50 | 短句率 | 召回 | 精确 | 严格精确 | 虚警 | FA/h | 错形 | 漏翻 | 回退 | worker 坏退出 | worker 重连 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, data in runs:
        names = data["names"]
        health = data["health"]
        lines.append(
            f"| {name} | {data['coverage']:.1%} | {data['char_f1_mean']:.3f} | "
            f"{data['first_zh_p50_macro']:.2f}s | {data['short_src_ratio_macro']:.1%} | "
            f"{names['recall']:.1%} | {names['precision']:.1%} | {names['strict_precision']:.1%} | "
            f"{names['false_alarms']} | {names['fa_per_hour']:.2f} | {names['wrong_forms']} | "
            f"{health['missing_translations']} | {health['fallbacks']} | "
            f"{health.get('worker_bad_exits', 0)} | {health.get('worker_reconnects', 0)} |"
        )
    if laundry:
        lines.extend([
            "",
            "## 野乃花晾衣服（106.5s）",
            "",
            "| profile | charF1 | first-zh p50 | 召回 | 精确 | 虚警 | 错形 | 漏翻 | 回退 |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ])
        for name, data in laundry:
            lines.append(
                f"| {name} | {data['char_f1']:.3f} | {data['first']:.2f}s | "
                f"{data['recall']:.1%} | {data['precision']:.1%} | {data['fa']} | "
                f"{data['wrong']} | {data['missing']} | {data['fallbacks']} |"
            )
    lines.extend([
        "",
        "## 读法",
        "",
        "- **精确**：输出名字有 gold 或强源文证据支持，才算 TP；裸 そよ/たき 等弱同音词不算。",
        "- **严格精确**：只认 gold；人工译文常用“她/好/对对”省略名字，所以这是诊断指标，不是门槛。",
        "- **虚警/小时**：无 gold、无强源文证据的名字提及数 ÷ 音频小时；错形（小夜/小泷/乃乃花）另单列并计入。",
        "- **漏翻**：source_final 没有 translation_final；**回退**：译文等于日文原文。",
        "",
    ])
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
