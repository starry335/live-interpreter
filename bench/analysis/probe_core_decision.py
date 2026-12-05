"""Probe name-specific core Decision questions on cached ASR rows (with dual ASR)."""
from __future__ import annotations

import json
import os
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

RUN = Path(r"D:\livetran\bench\runs\gold03_full\mini7_base_cur")
UNBIASED = Path(r"D:\livetran\bench\runs\gold03_full\mini2_unbiased")
CLIPS = ["A6Agw2mcEpA_hl07", "A6Agw2mcEpA_hl10", "ebBet1ULGoc_hl01",
         "ebBet1ULGoc_hl06", "ebBet1ULGoc_hl10"]
CFG = hotwords.load(r"D:\livetran\live-interpreter\hotwords\yumemita_bangdream_strict.txt")
IDX = hotword_candidates.build_index(CFG)
LEX = name_score.NameLexicon.load(
    r"D:\livetran\bangdream-hotword-bench\skill\data\name_lexicon.json")
CORE = tuple(core_name_decision.CORE_NAMES)


def load_key():
    settings = Path(os.environ["LOCALAPPDATA"]) / "LiveInterpreter" / "settings.json"
    doc = json.loads(settings.read_text(encoding="utf-8-sig"))
    return (launcher_settings.unprotect_api_key(doc["api_key_dpapi"]).strip(),
            doc["aliyun_workspace_id"])


def finals(path: Path):
    result = []
    if not path.exists():
        return result
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        if event.get("event") == "result" and event.get("source_final"):
            result.append({
                "source": str(event.get("source") or ""),
                "begin": float(event.get("begin_time") or 0),
                "end": float(event.get("end_time") or 0),
            })
    return result


def main():
    key, workspace = load_key()
    client = name_decision.NameDecisionClient(
        key, f"https://{workspace}.cn-beijing.maas.aliyuncs.com", timeout=8.0)
    background = Path(r"D:\livetran\live-interpreter\hotwords\yumemita_background.md").read_text(
        encoding="utf-8")
    decider = core_name_decision.CoreNameDecider(
        client, background=background, stream_mode="solo", stream_type="chat")
    cases = []
    for clip in CLIPS:
        primary = finals(RUN / clip / "events.jsonl")
        secondary = finals(UNBIASED / clip / "events.jsonl")
        metrics_path = RUN / clip / "report" / "metrics.json"
        if not primary or not metrics_path.exists():
            continue
        rows = json.loads(metrics_path.read_text(encoding="utf-8")).get("rows") or []
        row_by_source = {str(row.get("source_text") or ""): row for row in rows}
        for index, item in enumerate(primary):
            source = item["source"]
            row = row_by_source.get(source)
            if not row:
                continue
            gold = str((row.get("cue") or {}).get("text") or "")
            gold_names = {mention.name for mention in LEX.find_mentions(gold)}
            spans = [core_name_decision.CoreSpan(
                surface=candidate.surface, canonical=candidate.canonical,
                start=candidate.start, end=candidate.end, route=candidate.route)
                for candidate in IDX.find(source)
                if candidate.canonical in CORE]
            if not spans:
                continue
            primary_hyp = asr_consensus.Hypothesis(source, item["begin"], item["end"], "primary")
            secondary_hyps = [asr_consensus.Hypothesis(x["source"], x["begin"], x["end"], "secondary")
                              for x in secondary]
            matched = asr_consensus.find_secondary(primary_hyp, secondary_hyps)
            secondary_text = asr_consensus.join_text(matched)
            consensus = asr_consensus.consensus_for(
                primary_hyp, secondary_hyps,
                [span.surface for span in spans])
            primary_only = consensus.primary_only
            wanted = any(span.canonical in gold_names for span in spans)
            false = any(span.canonical not in gold_names for span in spans)
            if not (wanted or false):
                continue
            # Prefer false cases first, then true cases.
            cases.append((clip, source[:120], [x["source"] for x in primary[max(0, index - 2):index]],
                          spans, secondary_text, primary_only, wanted, gold))
    seen = set()
    chosen = []
    for case in sorted(cases, key=lambda item: item[6]):  # false first
        if case[1] in seen:
            continue
        seen.add(case[1])
        chosen.append(case)
        if len(chosen) >= 12:
            break
    hits = 0
    total = 0
    for clip, source, context, spans, secondary, primary_only, wanted, gold in chosen:
        result = decider.decide(source, context, spans, secondary_text=secondary,
                                primary_only=primary_only)
        print("==", clip, "gold:", gold[:55], "wanted:", wanted)
        print("  source:", source[:95])
        print("  secondary:", secondary[:95])
        print("  primary_only:", primary_only)
        for action in result.actions:
            print("  span", action["surface"], "->", action["canonical"],
                  "action=", action["action"], "reason=", action["reason"],
                  "identity=", action["identity"], "err=", action.get("error_prob"),
                  "dual=", action.get("dual"))
        total += 1
        if wanted and any(a["action"] == "keep" for a in result.actions):
            hits += 1
        if not wanted and all(a["action"] != "keep" for a in result.actions):
            hits += 1
        if result.error:
            print("  ERROR", result.error)
    print(f"heuristic agreement {hits}/{total}")


if __name__ == "__main__":
    main()
