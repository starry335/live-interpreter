"""Apply core-name Decision / local rules to cached B6 ASR sources.

Inputs:
  full_B6_guard_only   : high-recall ASR + MT baseline (source has false 由乃)
  full_unbiased_asr    : unbiased second transcript for span evidence

Outputs:
  b6_base              : unchanged source (re-translated via mt_replay_lab)
  b6_local_rule        : drop only bare short kana if secondary lacks it
  b6_core_decision     : Decision API keep/drop per candidate span
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, r"D:\livetran\live-interpreter")
sys.path.insert(0, r"D:\livetran\bangdream-hotword-bench\skill\scripts")

import asr_consensus
import core_name_decision
import hotword_candidates
import hotwords
import launcher_settings
import name_decision
import name_score

PRIMARY = Path(r"D:\livetran\bench\runs\gold03_full\full_B6_guard_only")
SECONDARY = Path(r"D:\livetran\bench\runs\gold03_full\full_unbiased_asr")
OUT = Path(r"D:\livetran\bench\runs\mtlab")
CFG = hotwords.load(r"D:\livetran\live-interpreter\hotwords\yumemita_bangdream_strict.txt")
INDEX = hotword_candidates.build_index(CFG)
LEX = name_score.NameLexicon.load(
    r"D:\livetran\bangdream-hotword-bench\skill\data\name_lexicon.json")
CORE = set(core_name_decision.CORE_NAMES)
KANA_ONLY = re.compile(r"^[\u3040-\u309f\u30a0-\u30ffー]+$")


def load_settings():
    path = Path(os.environ["LOCALAPPDATA"]) / "LiveInterpreter" / "settings.json"
    doc = json.loads(path.read_text(encoding="utf-8-sig"))
    return (launcher_settings.unprotect_api_key(doc["api_key_dpapi"]).strip(),
            doc["aliyun_workspace_id"])


def events(path: Path):
    result = []
    if not path.exists():
        return result
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        if event.get("event") == "result" and event.get("source_final"):
            result.append({
                "event": "result", "sentence_id": str(event.get("sentence_id")),
                "source": str(event.get("source") or ""),
                "begin": float(event.get("begin_time") or 0),
                "end": float(event.get("end_time") or 0),
                "_recv_mono": 0.0,
            })
    return result


def core_candidates(text: str):
    return [c for c in INDEX.find(text) if c.canonical in CORE]


def local_drop(source: str, candidates, consensus) -> bool:
    """Drop only short-kana surfaces that the unbiased stream does not support."""
    primary_only = set(consensus.primary_only)
    for candidate in candidates:
        surface = candidate.surface.strip()
        if (KANA_ONLY.fullmatch(surface) and len(surface) <= 2
                and surface in primary_only):
            return True
    return False


def strip_spans(source: str, candidates) -> str:
    spans = sorted({(c.start, c.end) for c in candidates}, reverse=True)
    result = source
    for start, end in spans:
        if 0 <= start < end <= len(result):
            result = result[:start] + result[end:]
    return result.strip()


def main() -> int:
    key, workspace = load_settings()
    client = name_decision.NameDecisionClient(
        key, f"https://{workspace}.cn-beijing.maas.aliyuncs.com", timeout=8.0)
    background = Path(r"D:\livetran\live-interpreter\hotwords\yumemita_background.md").read_text(
        encoding="utf-8")
    decider = core_name_decision.CoreNameDecider(
        client, background=background, stream_mode="unknown", stream_type="unknown")
    decision_log = []
    for primary_path in sorted(PRIMARY.glob("*/events.jsonl")):
        clip = primary_path.parent.name
        secondary_path = SECONDARY / clip / "events.jsonl"
        primary = events(primary_path)
        secondary = events(secondary_path)
        secondary_hyps = [asr_consensus.Hypothesis(x["source"], x["begin"], x["end"], "secondary")
                          for x in secondary]
        variants = {"b6_base": [], "b6_local_rule": [], "b6_core_decision": []}
        history = []
        for index, item in enumerate(primary):
            source = item["source"]
            history.append(source)
            del history[:-4]
            candidates = core_candidates(source)
            secondary_text = ""
            consensus = None
            if candidates:
                hyp = asr_consensus.Hypothesis(source, item["begin"], item["end"], "primary")
                matched = asr_consensus.find_secondary(hyp, secondary_hyps)
                secondary_text = asr_consensus.join_text(matched)
                consensus = asr_consensus.consensus_for(
                    hyp, secondary_hyps, [c.surface for c in candidates])
            local = local_drop(source, candidates, consensus) if consensus else False
            core_source = source
            actions = []
            if candidates:
                spans = [core_name_decision.CoreSpan(
                    surface=c.surface, canonical=c.canonical, start=c.start,
                    end=c.end, route=c.route) for c in candidates]
                decision = decider.decide(
                    source, history[-3:-1], spans,
                    secondary_text=secondary_text,
                    primary_only=consensus.primary_only if consensus else ())
                actions = decision.actions
                drop_spans = []
                for action in decision.actions:
                    drop = action.get("action") == "drop"
                    decision_log.append({
                        "clip": clip, "sentence_id": item["sentence_id"],
                        "source": source[:200], "secondary": secondary_text[:200],
                        "span": action.get("surface"), "canonical": action.get("canonical"),
                        "action": action.get("action"), "reason": action.get("reason"),
                        "identity": action.get("identity"), "error_prob": action.get("error_prob"),
                        "dual": action.get("dual"),
                    })
                    if drop:
                        for candidate in candidates:
                            if candidate.surface == action.get("surface"):
                                drop_spans.append(candidate)
                if drop_spans:
                    core_source = strip_spans(source, drop_spans)
            base_row = {"event": "result", "sentence_id": item["sentence_id"],
                        "source": source, "source_final": True,
                        "begin_time": item["begin"], "end_time": item["end"],
                        "_recv_mono": 0.0}
            variants["b6_base"].append(dict(base_row))
            variants["b6_local_rule"].append({**base_row, "source": strip_spans(source, candidates) if local else source})
            variants["b6_core_decision"].append({**base_row, "source": core_source})
        for name, rows in variants.items():
            clip_dir = OUT / name / clip
            clip_dir.mkdir(parents=True, exist_ok=True)
            (clip_dir / "events.jsonl").write_text(
                "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
                encoding="utf-8")
    (OUT / "b6_core_decision_log.jsonl").write_text(
        "\n".join(json.dumps(item, ensure_ascii=False) for item in decision_log) + "\n",
        encoding="utf-8")
    print("wrote variants and", len(decision_log), "decision rows")


if __name__ == "__main__":
    main()
