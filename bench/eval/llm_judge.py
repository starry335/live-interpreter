"""Offline, blind LLM judge for gold-v0.3 streaming runs.

Compares 2-3 run directories on the same cues.  The judge sees the Japanese
ASR source, the human Chinese reference, and the candidate translations with
shuffled labels; the label mapping is kept outside the prompt.  It scores four
dimensions on a 1-5 scale:

  meaning  - does the Chinese convey the reference intent (paraphrase is fine)?
  fluency  - is it natural Chinese?
  subtitle - is it a complete, readable subtitle (not a bare fragment)?
  names    - are person/band names correct, and no name invented?

Usage:
  python bench/eval/llm_judge.py \
    --run baseline=bench/runs/gold03_full/baseline_v032 \
    --run 31_400=bench/runs/gold03_full/candidate_precision_31_400 \
    --sample 120 --out bench/runs/judge/baseline_vs_400

The API key/workspace are read from the local LiveInterpreter settings, so the
script needs no secrets on the command line.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]
LIVE = ROOT

BASE_PROMPT = """你是独立的直播同传评测员。输入是一句人工参考中文译文、以及若干候选中文译文；每个候选还带着它自己的日文 ASR（不同系统的识别结果可能不同）。
你的任务不是判断候选和参考"字面是否一样"，而是判断：作为这一时刻的直播字幕，它是否可理解、忠实、可读。
评分维度（每项 1-5 分，整数）：
- meaning 达意：是否传达了参考译文的意图和关键信息；同义改写、语序不同不扣分；漏掉关键信息或加戏要扣分。
- fluency 通顺：中文是否自然、像人话；病句、翻译腔、重复扣分。
- subtitle 字幕完整：是否是一条完整可读的字幕；只有一个名字/语气词、半句、明显断裂扣分。
- names 名字：只评真实人名、乐队名、角色名是否用了正确写法，或是否把普通词翻成了人名。ASR 里的单个字母、亲属称谓（爸爸/妈妈/舅舅）、生造的食物/物品名不算 names 错误（这些归到达意/字幕）。
关键规则：
1. 每个候选只对照它自己的 ASR 判断是否忠实。不要拿另一个候选的 ASR 当作这个候选的真值。
2. 人工参考是意图基准，但常省略主语/名字，不要因此要求候选逐字一致。
3. 日文 ASR 本身可能错；判断候选在它的 ASR 上做出的中文是否合理。
4. 只输出 JSON，不要解释。格式：
{"scores":{"A":{"meaning":4,"fluency":3,"subtitle":2,"names":5},"B":{...}},"note":"一句话理由"}
"""

CONSTRUCT_PROMPTS = {
    "e2e": "\n本次是端到端评测：ASR 是候选系统的一部分。如果 ASR 错了、译文也跟着错，要算在候选头上；如果 ASR 错了但中文合理补全/纠正，不要扣分。但仍只对照该候选自己的 ASR，不要拿另一边的 ASR 当真值。",
    "translation": "\n本次只评翻译：每个候选只对照自己的 ASR；ASR 错导致的差异不算翻译错误，只看中文对自身 ASR 和参考意图的处理。",
}

NAME_RE = re.compile("由乃|律|都子|阿拉蕾|野乃花|祥子|海铃|梦限大|MyGO|Mujica|MewType|薇欧拉|立希|素世|灯|睦|初华|喵梦|爱音|乐奈")


def load_settings() -> Tuple[str, str]:
    sys.path.insert(0, str(LIVE))
    import launcher_settings  # noqa: WPS433

    path = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "LiveInterpreter" / "settings.json"
    doc = json.loads(path.read_text(encoding="utf-8-sig"))
    key = launcher_settings.unprotect_api_key(doc.get("api_key_dpapi", "")).strip()
    workspace = str(doc.get("aliyun_workspace_id") or "").strip()
    return key, workspace


def load_rows(root: str) -> Dict[Tuple[str, float, float], dict]:
    rows: Dict[Tuple[str, float, float], dict] = {}
    for f in glob.glob(os.path.join(root, "*", "report", "metrics.json")):
        clip = os.path.basename(os.path.dirname(os.path.dirname(f)))
        d = json.load(open(f, encoding="utf-8"))
        for r in d.get("rows", []):
            if not r.get("matched"):
                continue
            cue = r.get("cue") or {}
            key = (clip, round(float(cue.get("start") or 0), 3), round(float(cue.get("end") or 0), 3))
            rows[key] = {
                "clip": clip,
                "gold": str(cue.get("text") or ""),
                "source": str(r.get("source_text") or ""),
                "machine": str(r.get("machine") or ""),
            }
    return rows


def select_keys(runs: List[Dict[Tuple[str, float, float], dict]], sample: int, seed: int,
                mode: str = "random") -> List[Tuple[str, float, float]]:
    common = set(runs[0])
    for r in runs[1:]:
        common &= set(r)
    keys = sorted(common)
    rng = random.Random(seed)
    if mode == "random" or sample >= len(keys):
        picked = rng.sample(keys, min(sample, len(keys)))
        rng.shuffle(picked)
        return picked
    named = [k for k in keys if NAME_RE.search(runs[0][k]["gold"])]
    if mode == "name":
        picked = rng.sample(named, min(sample, len(named)))
        rng.shuffle(picked)
        return picked
    picked: List[Tuple[str, float, float]] = []
    for pool, n in ((named, sample // 2), (keys, sample)):
        for k in rng.sample(pool, min(n, len(pool))):
            if k not in picked:
                picked.append(k)
            if len(picked) >= sample:
                break
        if len(picked) >= sample:
            break
    rng.shuffle(picked)
    return picked[:sample]


def call_judge(url: str, key: str, model: str, prompt: str, system_prompt: str,
               timeout: int = 90) -> dict:
    body = {
        "model": model,
        "temperature": 0,
        "max_tokens": 800,
        "enable_thinking": False,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ],
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read())
    text = str(data["choices"][0]["message"]["content"] or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError(f"judge returned no JSON: {text[:200]}")
    return json.loads(text[start:end + 1])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", action="append", required=True, help="label=path")
    parser.add_argument("--sample", type=int, default=120)
    parser.add_argument("--seed", type=int, default=20261124)
    parser.add_argument("--model", default="deepseek-v4.1-flash-1017")
    parser.add_argument("--construct", choices=["e2e", "translation"], default="e2e")
    parser.add_argument("--sample-mode", choices=["random", "name", "mix"], default="random")
    parser.add_argument("--workspace", default="")
    parser.add_argument("--out", required=True)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()

    key, workspace = load_settings()
    workspace = args.workspace or workspace
    if not workspace:
        raise SystemExit("workspace id missing in settings; pass --workspace")
    url = f"https://{workspace}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/chat/completions"

    labels = []
    runs = []
    for item in args.run:
        label, _, path = item.partition("=")
        labels.append(label)
        runs.append(load_rows(path))
    keys = select_keys(runs, args.sample, args.seed, args.sample_mode)
    system_prompt = BASE_PROMPT + CONSTRUCT_PROMPTS[args.construct]
    print(f"common cues {len(set(runs[0]) & set(runs[1]))}, judging {len(keys)}"
          f" (construct={args.construct}, sample={args.sample_mode})")

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    raw_path = out / "judge_raw.jsonl"
    done = set()
    if raw_path.exists():
        for line in raw_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rec = json.loads(line)
                done.add((rec["clip"], rec["start"], rec["end"]))

    lock = threading.Lock()
    records: List[dict] = []
    errors = 0

    def work(key_tuple):
        nonlocal errors
        if key_tuple in done:
            return
        clip, start, end = key_tuple
        base = runs[0][key_tuple]
        order = list(range(len(runs)))
        random.Random(hash(key_tuple) & 0xFFFFFFFF).shuffle(order)
        label_for = {chr(65 + i): labels[idx] for i, idx in enumerate(order)}
        lines = [f"人工参考：{base['gold']}", "候选（每个候选的 ASR 可能不同）："]
        for i, idx in enumerate(order):
            lines.append(f"{chr(65 + i)}. ASR：{runs[idx][key_tuple]['source'] or '（空）'}")
            lines.append(f"   译文：{runs[idx][key_tuple]['machine'] or '（空）'}")
        prompt = "\n".join(lines)
        try:
            result = call_judge(url, key, args.model, prompt, system_prompt)
            scores = result.get("scores") or {}
            rec = {
                "clip": clip, "start": start, "end": end,
                "construct": args.construct,
                "source": base["source"], "gold": base["gold"],
                "machines": {label_for[l]: runs[idx][key_tuple]["machine"] for l, idx in zip("ABCD"[:len(order)], order)},
                "sources": {label_for[l]: runs[idx][key_tuple]["source"] for l, idx in zip("ABCD"[:len(order)], order)},
                "scores": {label_for[l]: scores.get(l) for l in "ABCD"[:len(order)]},
                "note": result.get("note", ""),
            }
            with lock:
                with raw_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                records.append(rec)
        except Exception as exc:  # judge best-effort; report failures
            with lock:
                errors += 1
                print(f"judge error {clip} {start}: {type(exc).__name__}: {exc}")

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        list(pool.map(work, keys))

    # Re-read all records (including cached) for aggregation.
    if not raw_path.exists():
        msg = f"judge produced no records ({errors} errors); see console output\n"
        (out / "judge_report.md").write_text(msg, encoding="utf-8")
        print(msg)
        return 2
    all_records = []
    for line in raw_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            all_records.append(json.loads(line))
    dims = ["meaning", "fluency", "subtitle", "names"]
    agg = {label: {d: [] for d in dims} for label in labels}
    overall = {label: [] for label in labels}
    for rec in all_records:
        for label, sc in (rec.get("scores") or {}).items():
            if not isinstance(sc, dict):
                continue
            vals = []
            for d in dims:
                try:
                    v = float(sc.get(d))
                except (TypeError, ValueError):
                    continue
                agg[label][d].append(v)
                vals.append(v)
            if vals:
                overall[label].append(sum(vals) / len(vals))
    table = ["| 系统 | 样本 | 达意 | 通顺 | 字幕完整 | 名字 | 综合 |", "|---|---:|---:|---:|---:|---:|---:|"]
    for label in labels:
        n = len(overall[label])
        row = [label, str(n)]
        for d in dims:
            values = agg[label][d]
            row.append(f"{sum(values)/len(values):.2f}" if values else "-")
        row.append(f"{sum(overall[label])/len(overall[label]):.2f}" if n else "-")
        table.append("| " + " | ".join(row) + " |")
    # Pairwise wins vs the first run (baseline).
    base_label = labels[0]
    wins = losses = ties = 0
    for rec in all_records:
        sc = rec.get("scores") or {}
        if not all(isinstance(sc.get(l), dict) for l in labels):
            continue
        def mean(label):
            vals = [float(sc[label][d]) for d in dims if sc[label].get(d) is not None]
            return sum(vals) / len(vals) if vals else 0.0
        b = mean(base_label)
        for label in labels[1:]:
            c = mean(label)
            if c > b + 0.01:
                wins += 1
            elif c < b - 0.01:
                losses += 1
            else:
                ties += 1
    summary = {
        "labels": labels,
        "construct": args.construct,
        "sample_mode": args.sample_mode,
        "records": len(all_records),
        "errors": errors,
        "means": {label: {d: (sum(v)/len(v) if v else None) for d, v in agg[label].items()} for label in labels},
        "overall": {label: (sum(v)/len(v) if v else None) for label, v in overall.items()},
        "pairwise_vs_baseline": {"wins": wins, "losses": losses, "ties": ties},
    }
    (out / "judge_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    md = "\n".join(table) + f"\n\n对比 {base_label}：胜 {wins} / 负 {losses} / 平 {ties}；失败 {errors} 条。\n"
    (out / "judge_report.md").write_text(md, encoding="utf-8")
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
