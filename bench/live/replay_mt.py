"""Replay only the translation LLM calls over fixed ASR output (no ASR requests).

Sentence sources come from an existing clip run's worker logs, so every prompt
variant sees the exact same Japanese text. Output is a per-sample Chinese
submission that the official scorer can consume, plus exact token/latency usage.

Usage:
  python replay_mt.py --model qwen3.8-max --mode reference --out runs/replay/ref_qwen
  python replay_mt.py --model deepseek-v4.1-flash-1017 --mode icl --cards <json>
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import ssl
import sys
import threading
import time
import urllib.request
from pathlib import Path

import certifi

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "bench" / "live"))
import hotwords  # noqa: E402
from run_headless import SETTINGS, unprotect_api_key  # noqa: E402

URL = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
CTX = ssl.create_default_context(cafile=certifi.where())
LOGS = Path(os.environ.get("LIVE_INTERPRETER_BENCH_LOGS",
                          str(ROOT / "bench" / "runs" / "clips" / "logs")))
HOTWORDS = Path(os.environ.get("LIVE_INTERPRETER_BENCH_HOTWORDS",
                               str(ROOT / "bench" / "data" / "hotwords_lists" / "ymmt_v01_noalias.txt")))
CARDS = Path(os.environ.get("LIVE_INTERPRETER_BENCH_CARDS",
                            str(ROOT / "bench" / "data" / "hotwords_ref" / "export" / "icl_cards.json")))
PRICES = {  # CNY per million tokens (input, output) - Beijing snapshot
    "qwen3.8-max": (12.00, 36.00),
    "deepseek-v4.1-flash-1017": (2.00, 8.00),
}


def load_sentences(logs_dir: str | None = None) -> dict[str, list[str]]:
    logs_dir = Path(logs_dir) if logs_dir else LOGS
    """sample_id -> ordered final ASR sentences."""
    result = {}
    for path in sorted(logs_dir.glob("*.jsonl")):
        sentences = []
        with path.open(encoding="utf-8-sig", errors="replace") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if event.get("event") == "result" and event.get("source_final") and event.get("source"):
                    sentences.append(str(event["source"]))
        if sentences:
            result[path.stem] = sentences
    return result


SELFCHECK_SUFFIX = (
    "\nAfter the translation, add a second line in the form NAMES: name1|name2 listing only the "
    "Chinese names you actually used for a real person/band in this sentence (NAMES: - when none)."
)


def split_selfcheck(raw: str, terms: list) -> str:
    """Keep the translation line; drop names the model did not list in NAMES."""
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    names_line = ""
    translation_lines = []
    for line in lines:
        if line.upper().startswith("NAMES:"):
            names_line = line.split(":", 1)[1]
        else:
            translation_lines.append(line)
    translation = "".join(translation_lines).strip()
    declared = names_line.replace("|", " ")
    for term in terms:
        if term.target and term.target in translation and term.target not in declared:
            translation = translation.replace(term.target, "")
    return translation.strip() or "".join(lines).strip()


def translate(model: str, key: str, system: str, context: list, text: str,
              context_style: str = "json", temperature: float = 0.2) -> tuple[str, dict]:
    if context_style == "turns":
        messages = [{"role": "system", "content": system}]
        for item in context:
            messages.append({"role": "user", "content": str(item.get("source") or "")})
            messages.append({"role": "assistant", "content": str(item.get("translation") or "")})
        messages.append({"role": "user", "content": text})
    else:
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps(
                {"previous_subtitles": context, "current_text": text}, ensure_ascii=False)},
        ]
    body = {
        "model": model,
        "enable_thinking": False,
        "temperature": temperature,
        "max_tokens": 1024,
        "messages": messages,
    }
    request = urllib.request.Request(
        URL, data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"}, method="POST")
    started = time.monotonic()
    with urllib.request.urlopen(request, timeout=30, context=CTX) as response:
        data = json.loads(response.read())
    latency = round((time.monotonic() - started) * 1000)
    text_out = str(data["choices"][0]["message"]["content"] or "").strip()
    usage = data.get("usage") or {}
    return text_out, {"prompt_tokens": usage.get("prompt_tokens", 0),
                      "completion_tokens": usage.get("completion_tokens", 0),
                      "latency_ms": latency}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--mode", choices=["force", "reference", "icl", "icl2", "selfcheck"], required=True)
    ap.add_argument("--correct-names", action="store_true")
    ap.add_argument("--context-style", choices=["json", "turns"], default="json")
    ap.add_argument("--temperature", type=float, default=0.2)
    ap.add_argument("--cards", default=str(CARDS))
    ap.add_argument("--hotwords", default=str(HOTWORDS))
    ap.add_argument("--logs", default=str(LOGS), help="Directory of per-sample worker logs.")
    ap.add_argument("--out", required=True)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--limit", type=int, default=0, help="Only replay the first N samples (smoke test).")
    ap.add_argument("--context", type=int, default=2, help="How many previous subtitles to send (0 disables).")
    args = ap.parse_args()

    key = unprotect_api_key(json.loads(SETTINGS.read_text(encoding="utf-8-sig"))["api_key_dpapi"])
    config = hotwords.load(args.hotwords)
    attributes = hotwords.load_attributes(args.cards) if args.mode in {"icl", "icl2", "selfcheck"} else {}
    sentences = load_sentences(args.logs)
    if args.limit:
        sentences = dict(list(sentences.items())[: args.limit])
    print(f"samples={len(sentences)} calls={sum(len(v) for v in sentences.values())}", flush=True)

    lock = threading.Lock()
    usage_total = {"prompt_tokens": 0, "completion_tokens": 0, "latency_ms": []}

    def run_sample(item: tuple[str, list[str]]) -> tuple[str, str]:
        sample_id, lines = item
        context: list[dict] = []
        parts = []
        for line in lines:
            prepared = config.correct_kana_surfaces(line) if (args.correct_names and config) else line
            terms = config.select_mt_terms(prepared) if config else []
            mode = "icl" if args.mode == "selfcheck" else args.mode
            system = hotwords.build_system_prompt(mode, terms, "ja", "Chinese", attributes)
            if args.mode == "selfcheck":
                system += SELFCHECK_SUFFIX
            try:
                translated, usage = translate(args.model, key, system, context, prepared, args.context_style, args.temperature)
                if args.mode == "selfcheck":
                    translated = split_selfcheck(translated, terms)
            except Exception as exc:  # noqa: BLE001
                translated, usage = line, {"prompt_tokens": 0, "completion_tokens": 0, "latency_ms": 0}
                print("call error:", str(exc)[:90], flush=True)
            with lock:
                usage_total["prompt_tokens"] += usage["prompt_tokens"]
                usage_total["completion_tokens"] += usage["completion_tokens"]
                usage_total["latency_ms"].append(usage["latency_ms"])
            parts.append(translated)
            context.append({"source": prepared[:240], "translation": translated[:240]})
            context = context[-args.context:] if args.context else []
        return sample_id, "".join(parts)

    started = time.monotonic()
    rows = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        for index, (sample_id, text) in enumerate(pool.map(run_sample, sentences.items()), 1):
            rows.append({"sample_id": sample_id, "text": text})
            if index % 50 == 0:
                print(f"  {index}/{len(sentences)}", flush=True)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "submission_zh.jsonl").write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n", encoding="utf-8")
    latencies = sorted(usage_total["latency_ms"])
    price_in, price_out = PRICES.get(args.model, (0.0, 0.0))
    cost = (usage_total["prompt_tokens"] * price_in + usage_total["completion_tokens"] * price_out) / 1_000_000
    summary = {
        "model": args.model, "mode": args.mode, "samples": len(rows),
        "calls": len(latencies),
        "prompt_tokens": usage_total["prompt_tokens"],
        "completion_tokens": usage_total["completion_tokens"],
        "avg_prompt_tokens": round(usage_total["prompt_tokens"] / max(1, len(latencies))),
        "avg_completion_tokens": round(usage_total["completion_tokens"] / max(1, len(latencies))),
        "latency_p50_ms": latencies[len(latencies) // 2] if latencies else 0,
        "latency_p95_ms": latencies[int(len(latencies) * 0.95)] if latencies else 0,
        "cost_cny": round(cost, 2),
        "wall_seconds": round(time.monotonic() - started, 1),
    }
    (out / "usage.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
