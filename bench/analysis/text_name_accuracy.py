#!/usr/bin/env python3
"""Text-level hotword accuracy harness (runs on macOS, no Windows capture).

Why this exists
---------------
The live pipeline has three text-only gates between ASR and MT:

1. ``hotword_candidates`` recall (exact / ASCII / kana reading);
2. ``hotwords.select_mt_terms`` precision guard;
3. the Decision judge (``core_name_decision``), which also reads only text.

So every one of them can be measured on recorded Japanese reference text,
without the Windows audio path.  This script replays bench transcripts through
the same code and reports the two indicators the release notes use:

* **recall** – a gold name mention ends up in the MT glossary for that sentence;
* **virtual false alarm (虚警)** – a glossary name is injected for a sentence
  whose gold label says the surface is an ordinary homophone.

Data sets (all shipped in this repo):

* ``test-base``  283句 (141 pos / 142 neg, 15 groups) with ``ja_ref`` + label;
* ``dense20``    85 pos句 from the continuous 20-minute stream;
* ``v04``        471 auto-caption units of a full 40:56 stream (recall only).

Modes:

* ``rules``    – recall + guard only (no network);
* ``decision`` – additionally run the Decision judge for tier<=2 terms, then
  apply its keep/drop verdicts to the glossary (network: Bailian Decision API).

Credentials (never stored in the repo, first match wins):

1. ``--api-key`` / ``--base-url``;
2. ``DASHSCOPE_API_KEY`` (optional ``DASHSCOPE_BASE_URL``);
3. ``~/.bailian/config.json`` ``api_key`` + ``base_url``;
4. ``~/.dsh/.credentials.yaml`` ``QWEN_TOKEN_PLAN_CN_API_KEY`` with the Token
   Plan host ``https://token-plan.cn-beijing.maas.aliyuncs.com``.

Examples::

    python bench/analysis/text_name_accuracy.py --data test-base --mode rules
    python bench/analysis/text_name_accuracy.py --data all --mode decision \
        --out bench/reports/text_accuracy_decision.json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import core_name_decision  # noqa: E402
import decision_gate  # noqa: E402
import hotword_candidates  # noqa: E402
import hotword_taxonomy  # noqa: E402
import hotwords  # noqa: E402
import name_decision  # noqa: E402

DATA_ROOT = ROOT / "bench" / "dataset" / "skill" / "data"
TOKEN_PLAN_BASE = "https://token-plan.cn-beijing.maas.aliyuncs.com"


# -- credentials -------------------------------------------------------------
def candidate_credentials(explicit: str = "", explicit_base: str = "") -> List[Tuple[str, str, str]]:
    """Ordered (api_key, base_url, source) candidates; no key is ever printed."""
    found: List[Tuple[str, str, str]] = []
    if explicit:
        found.append((explicit, explicit_base or TOKEN_PLAN_BASE, "--api-key"))
        return found
    key = os.environ.get("DASHSCOPE_API_KEY", "").strip()
    if key:
        base = os.environ.get("DASHSCOPE_BASE_URL", "").strip() or TOKEN_PLAN_BASE
        found.append((key, base, "DASHSCOPE_API_KEY"))
    config = Path.home() / ".bailian" / "config.json"
    if config.is_file():
        try:
            doc = json.loads(config.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            doc = {}
        config_key = str(doc.get("api_key") or "").strip()
        config_base = str(doc.get("base_url") or "").strip()
        if config_key and config_base:
            found.append((config_key, config_base, "~/.bailian/config.json"))
    credentials = Path.home() / ".dsh" / ".credentials.yaml"
    if credentials.is_file():
        try:
            raw = credentials.read_text(encoding="utf-8")
        except OSError:
            raw = ""
        match = re.search(r"QWEN_TOKEN_PLAN_CN_API_KEY:\s*'([^']+)'", raw)
        if match:
            found.append((match.group(1).strip(), TOKEN_PLAN_BASE,
                          "~/.dsh/.credentials.yaml (Qwen Token Plan)"))
    return found


def probe_credentials(candidates: Sequence[Tuple[str, str, str]], model: str,
                      timeout: float = 15.0) -> Optional[Tuple[str, str, str]]:
    """Return the first credential that the Decision endpoint accepts."""
    question = {"probe": {"type": "noul",
                          "instructions": "这是连通性探测，请回答任意值。"}}
    for key, base, source in candidates:
        client = name_decision.NameDecisionClient(key, base, model=model,
                                                  timeout=timeout)
        try:
            client.ask("连通性探测。", question)
            return key, base, source
        except Exception:  # noqa: BLE001 - try the next candidate
            continue
    return None


# -- data --------------------------------------------------------------------
GROUP_ENTITIES = {
    "p_yuno": "由乃", "p_arale": "阿拉蕾", "p_nonoka": "野乃花",
    "p_ritsu": "律", "p_miyako": "都子",
    "b_mewtype": "梦限大MewType", "b_mygo": "MyGO", "b_avemujica": "Ave Mujica",
    "b_popipa": "Poppin'Party", "b_afterglow": "Afterglow",
    "b_pastel": "Pastel*Palettes", "b_roselia": "Roselia",
    "b_harohapi": "Hello, Happy World!", "b_morfonica": "Morfonica",
    "b_ras": "RAISE A SUILEN",
}


@dataclass
class Sample:
    dataset: str
    sample_id: str
    group: str
    label: str            # pos | neg | semantic | unknown
    text: str
    expected: List[str]   # canonical targets the sentence really mentions
    forbidden: List[str]  # targets that must NOT be injected (neg only)
    # Human labels include mentions the Japanese only implies (pronoun/anaphora;
    # the gold Chinese often adds the subject for fluency).  Those are recorded
    # separately so they never count as missed recall.
    semantic: List[str] = field(default_factory=list)
    forbidden_any: bool = False
    exhaustive: bool = False


def _load_jsonl(path: Path) -> List[dict]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def load_samples(dataset: str) -> List[Sample]:
    samples: List[Sample] = []
    if dataset in {"test-base", "all"}:
        for row in _load_jsonl(DATA_ROOT / "test_base.jsonl"):
            forms = list(dict.fromkeys(list(row.get("allowed_zh") or []) +
                                      list(row.get("name_forms_zh") or [])))
            label = str(row.get("label") or "")
            samples.append(Sample(
                dataset="test-base", sample_id=str(row.get("sample_id") or ""),
                group=str(row.get("group") or ""), label=label,
                text=str(row.get("ja_ref") or ""),
                expected=forms if label == "pos" else [],
                forbidden=forms if label == "neg" else []))
    if dataset in {"dense20", "all"}:
        for row in _load_jsonl(DATA_ROOT / "dense20.jsonl"):
            forms = list(dict.fromkeys(list(row.get("allowed_zh") or []) +
                                      list(row.get("name_forms_zh") or [])))
            samples.append(Sample(
                dataset="dense20", sample_id=str(row.get("sample_id") or ""),
                group=str(row.get("group") or ""),
                label=str(row.get("label") or "pos"),
                text=str(row.get("ja_ref") or row.get("sentence_text") or ""),
                expected=forms if str(row.get("label")) != "neg" else [],
                forbidden=forms if str(row.get("label")) == "neg" else []))
    if dataset in {"dense20-gt", "all"}:
        path = ROOT / "bench" / "data" / "gt" / "dense20_units.json"
        units = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
        stream = hotwords_placeholder = None  # recall is computed by the pipeline
        for unit in units:
            text = str(unit.get("ja_ref") or "")
            if not text.strip():
                continue
            groups = [str(item) for item in (unit.get("groups") or [])]
            targets = list(dict.fromkeys(GROUP_ENTITIES[item] for item in groups
                                         if item in GROUP_ENTITIES))
            samples.append(Sample(
                dataset="dense20-gt", sample_id=f"dense20gt-{unit.get('idx')}",
                group=", ".join(groups) or "-",
                label="pos" if targets else "neg",
                text=text, expected=targets,
                forbidden=[], forbidden_any=not targets,
                exhaustive=True))
    if dataset in {"v04", "all"}:
        for row in _load_jsonl(DATA_ROOT / "v04" / "units.jsonl"):
            mentions = row.get("mentions") or []
            samples.append(Sample(
                dataset="v04", sample_id=f"v04-{row.get('unit_id')}",
                group="v04", label="pos" if mentions else "unknown",
                text=str(row.get("ja_ref") or ""),
                expected=list(dict.fromkeys(str(m.get("target") or "") for m in mentions
                                            if m.get("target"))),
                forbidden=[]))
    return [item for item in samples if item.text.strip()]


# -- history -----------------------------------------------------------------
class RecordingClient:
    """Wrap the Decision client to accumulate input tokens (cost evidence)."""

    def __init__(self, client):
        self.client = client
        self.calls = 0
        self.input_tokens = 0
        self.latency_ms = 0.0

    def ask(self, state, questions):
        reply = self.client.ask(state, questions)
        self.calls += 1
        usage = reply.get("usage") or {}
        self.input_tokens += int(usage.get("input_tokens") or 0)
        self.latency_ms += float(reply.get("latency_ms") or 0.0)
        return reply


def load_stream_history() -> Dict[str, List[dict]]:
    """Consecutive transcripts that can legitimately serve as history.

    dense20 is one 20-minute stream whose transcript ships ja + zh per line;
    v04 is one 41-minute stream (ja only).  test-base clips are cut from 215
    different videos, so there is no valid "previous sentence" for them.
    """
    history: Dict[str, List[dict]] = {}
    dense = _load_jsonl(DATA_ROOT / "dense20_transcript.jsonl")
    if dense:
        history["dense20"] = [{"ja": str(row.get("ja_ref") or ""),
                               "zh": str(row.get("zh_ref") or "")} for row in dense]
    reviewed = ROOT / "bench" / "data" / "gt" / "dense20_units.json"
    if reviewed.is_file():
        # Human-reviewed 20-minute stream: ja + zh per consecutive sentence.
        history["dense20-gt"] = [{"ja": str(row.get("ja_ref") or ""),
                                  "zh": str(row.get("zh_ref") or "")}
                                 for row in json.loads(reviewed.read_text(encoding="utf-8"))]
    v04 = _load_jsonl(DATA_ROOT / "v04" / "units.jsonl")
    if v04:
        history["v04"] = [{"ja": str(row.get("ja_ref") or ""), "zh": ""} for row in v04]
    return history


def history_for(sample: "Sample", stream: Sequence[dict]) -> Tuple[List[List[str]], int]:
    text = sample.text.strip()
    for index, row in enumerate(stream):
        if row["ja"].strip() != text:
            continue
        previous = stream[max(0, index - 2):index]
        return [[item["ja"], item.get("zh", "")] for item in previous], index
    return [], -1


# -- pipeline ----------------------------------------------------------------
@dataclass
class Pipeline:
    config: "hotwords.HotwordConfig"
    index: "hotword_candidates.HotwordCandidateIndex"
    decider: Optional["core_name_decision.CoreNameDecider"] = None
    reading_table: Dict[str, tuple] = field(default_factory=dict)
    max_tier: int = 2
    history_mode: str = "none"
    memory_mode: str = "off"          # off | on  (cross-sentence entity memory)
    memory: Dict[str, set] = field(default_factory=dict)
    forced_surfaces: set = field(default_factory=set)
    streams: Dict[str, List[dict]] = field(default_factory=dict)
    usage: Optional["RecordingClient"] = None

    def recall_targets(self, text: str) -> List[str]:
        return list(dict.fromkeys(item.canonical for item in self.index.find(text)))

    def decide(self, text: str, history: Sequence[str],
               history_pairs: Sequence[Sequence[str]] = (),
               prior_verdicts: Sequence[Sequence[str]] = (),
               confirmed_entities: Sequence[str] = (),
               stream_key: Optional[str] = None) -> Tuple[set, set, set, List[dict]]:
        """Return (blocked canonicals, confirmed canonicals, forced surfaces, action rows)."""
        if self.decider is None:
            return set(), set(), set(), []
        candidates = decision_gate.select_candidates(self.index, text, self.max_tier)
        if not candidates:
            return set(), set(), set(), []
        memory_active = (self.memory_mode == "on" and bool(stream_key))
        memory = self.memory.setdefault(str(stream_key), set()) if memory_active else set()
        decided: List = []
        remembered: set = set()
        if memory_active:
            for item in candidates:
                entity = hotword_taxonomy.entity_of(item.canonical)
                if (entity in memory
                        and not hotwords.is_filler_homophone(item.surface)
                        and not decision_gate.is_ambiguous_candidate(item, self.config)):
                    # Already confirmed earlier in this stream and structurally
                    # unambiguous: mirror runtime skip policy.
                    remembered.add(item.canonical)
                else:
                    decided.append(item)
        else:
            decided = list(candidates)
        if not decided:
            # Every candidate is already in memory: 0 API calls this sentence,
            # and only the remembered candidate canonicals are confirmed.
            return set(), set(remembered), set(), [
                {"memory_hit": len(remembered), "calls": 0}]
        candidates = decided
        spans = decision_gate.build_spans(candidates, self.config)
        evidence = None
        if self.reading_table:
            evidence = pronunciation_evidence_list(spans, self.reading_table)
        try:
            decision = self.decider.decide(text, list(history), spans,
                                           reading_evidence=evidence or None,
                                           intra_cues=True,
                                           history_pairs=history_pairs,
                                           prior_verdicts=prior_verdicts,
                                           confirmed_entities=confirmed_entities)
        except Exception as exc:  # noqa: BLE001 - harness keeps going
            return set(), set(remembered), set(), [{"error": f"{type(exc).__name__}: {exc}"}]
        if getattr(decision, "error", ""):
            return set(), set(remembered), set(), [{"error": str(decision.error)}]
        blocked, confirmed = set(), set(remembered)
        forced: set = set()
        for action, span in zip(decision.actions, spans):
            verdict = str(action.get("action") or "")
            if verdict == "drop":
                if core_name_decision.veto_applies(span, action):
                    blocked.add(span.canonical)
            elif verdict == "keep":
                if (span.tier <= 1
                        and float(action.get("identity_confidence") or 0.0)
                        >= core_name_decision.UNLOCK_MIN_CONFIDENCE):
                    forced.add(span.surface)
                # Mirror runtime confirmation semantics: candidate & filler
                # hazards need explicit judge confirmation.
                if span.candidate or span.filler_hazard:
                    confirmed.add(span.canonical)
                if memory_active:
                    memory.add(hotword_taxonomy.entity_of(span.canonical))
        return blocked, confirmed, forced, decision.actions

    def glossary_targets(self, text: str, history: Sequence[str],
                         use_decision: bool = False,
                         history_pairs: Sequence[Sequence[str]] = (),
                         prior_verdicts: Sequence[Sequence[str]] = (),
                         confirmed_entities: Sequence[str] = (),
                         established: Iterable[str] = (),
                         stream_key: Optional[str] = None,
                         ) -> Tuple[List[str], List[dict]]:
        blocked, confirmed, forced, actions = (
            self.decide(text, history, history_pairs, prior_verdicts,
                        confirmed_entities, stream_key=stream_key)
            if use_decision else (set(), set(), set(), []))
        terms = self.config.select_mt_terms(
            text, history=list(history), confirmed=confirmed,
            confirmed_surfaces=forced,
            established=established)
        targets = [term.target for term in terms if term.target not in blocked]
        return list(dict.fromkeys(targets)), actions


def pronunciation_evidence_list(spans, table):
    import pronunciation_evidence
    return pronunciation_evidence.evidence_list([span.surface for span in spans], table)


def build_pipeline(groups: Optional[Sequence[str]], api_key: str, base_url: str,
                   max_tier: int, model: str, hotword_file: str = "") -> Pipeline:
    config = hotwords.load(hotword_file or hotwords.builtin_path())
    if groups:
        import hotword_groups
        config = hotword_groups.filter_config(config, set(groups))
    index = hotword_candidates.build_index(config)
    pipeline = Pipeline(config=config, index=index, max_tier=max_tier)
    try:
        import pronunciation_evidence
        pipeline.reading_table = pronunciation_evidence.build_reading_table(
            hotword_candidates.entries_from_hotword_config(config),
            entities=core_name_decision.CORE_ENTITIES)
    except Exception:  # noqa: BLE001 - reading evidence is optional
        pipeline.reading_table = {}
    if api_key:
        client = name_decision.NameDecisionClient(api_key, base_url, model=model,
                                                  timeout=20.0)
        recorder = RecordingClient(client)
        pipeline.usage = recorder
        pipeline.decider = core_name_decision.CoreNameDecider(
            recorder, background="", synopsis="", stream_mode="solo",
            stream_type="chat")
    return pipeline


# -- scoring -----------------------------------------------------------------
def _literal_targets(text: str, expected: Sequence[str], pipeline: Pipeline) -> List[str]:
    """Expected entities whose glossary surface literally appears in the text."""
    wanted = {hotword_taxonomy.entity_of(item) for item in expected}
    found = {hotword_taxonomy.entity_of(item.canonical)
             for item in pipeline.index.find(text)}
    return [item for item in expected
            if hotword_taxonomy.entity_of(item) in (wanted & found)]


def score(samples: Sequence[Sample], pipeline: Pipeline, use_decision: bool,
          workers: int, dump: List[dict]) -> dict:
    histories: Dict[str, List[str]] = defaultdict(list)
    prior_verdicts: Dict[str, List[List[str]]] = defaultdict(list)
    confirmed_entities: Dict[str, set] = defaultdict(set)
    per_group = defaultdict(lambda: Counter())
    false_counter: Counter = Counter()
    missed_counter: Counter = Counter()
    semantic_counter: Counter = Counter()

    # Only dense20 and v04 are continuous streams, so only there is "the
    # previous two sentences" real context.  test-base samples are clipped from
    # 215 different videos; joining them would hand the judge unrelated context.
    continuous = {"v04", "dense20", "dense20-gt"}
    full_history = pipeline.history_mode == "full"

    def run(sample: Sample) -> Tuple[Sample, List[str], int, Counter]:
        is_stream = sample.dataset in continuous
        history = histories[sample.dataset] if is_stream else []
        pairs: List[List[str]] = []
        prior: List[List[str]] = []
        entities: List[str] = []
        if pipeline.history_mode in {"pairs", "full"} and is_stream:
            stream = pipeline.streams.get(sample.dataset) or []
            pairs, _ = history_for(sample, stream)
        if full_history and is_stream:
            prior = prior_verdicts[sample.dataset][-4:]
            entities = sorted(confirmed_entities[sample.dataset])[-8:]
        targets, actions = pipeline.glossary_targets(
            sample.text, history[-2:], use_decision=use_decision,
            history_pairs=pairs,
            prior_verdicts=prior if full_history else (),
            confirmed_entities=entities if full_history else (),
            established=sorted(confirmed_entities[sample.dataset])
            if (pipeline.memory_mode == "on" and is_stream)
            else (),
            stream_key=sample.dataset if is_stream else None)
        if is_stream:
            history.append(sample.text)
            del history[:-8]
        # Memory is per stream: test-base clips come from 215 different videos,
        # so there is no "earlier in this stream" to rely on.
        if pipeline.memory_mode == "on" and is_stream:
            for action in actions:
                if action.get("action") == "keep" and not action.get("error"):
                    confirmed_entities[sample.dataset].add(
                        hotword_taxonomy.entity_of(str(action.get("canonical") or "")))
        if full_history and is_stream:
            rows = list(prior_verdicts[sample.dataset])
            for action in actions:
                if action.get("error"):
                    continue
                rows.append([str(action.get("surface") or ""),
                             str(action.get("action") or ""),
                             str(action.get("identity") or action.get("kind_choice") or "")])
                if action.get("action") == "keep":
                    confirmed_entities[sample.dataset].add(
                        hotword_taxonomy.entity_of(str(action.get("canonical") or "")))
            prior_verdicts[sample.dataset] = rows[-8:]
        errors = sum(1 for action in actions if action.get("error"))
        verdicts = Counter(str(action.get("action") or "") for action in actions
                           if not action.get("error"))
        dump.append({"dataset": sample.dataset, "id": sample.sample_id,
                     "group": sample.group, "label": sample.label,
                     "text": sample.text, "expected": sample.expected,
                     "forbidden": sample.forbidden, "targets": targets,
                     "actions": actions})
        return sample, targets, errors, verdicts

    # Continuous streams carry sequential history/memory state and MUST run
    # sequentially to avoid data races and future-to-past temporal leakage.
    has_continuous = any(sample.dataset in continuous for sample in samples)
    if use_decision and workers > 1 and not has_continuous:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(run, samples))
    else:
        results = [run(sample) for sample in samples]

    pos = hit = 0
    index_recalled_pos = 0
    index_recalled_hit = 0
    neg = false = 0
    entity_gold = 0
    entity_tp = 0
    entity_fp = 0
    decision_errors = 0
    decision_calls = 0
    verdicts: Counter = Counter()
    for sample, targets, errors, sample_verdicts in results:
        bucket = per_group[sample.group]
        joined = set(targets)
        predicted_entities = {hotword_taxonomy.entity_of(item) for item in joined}
        decision_errors += errors
        if sample_verdicts:
            decision_calls += 1
            verdicts.update(sample_verdicts)
        if sample.label == "pos":
            expected_entities = {hotword_taxonomy.entity_of(item) for item in sample.expected}
            semantic_entities = {hotword_taxonomy.entity_of(item) for item in sample.semantic}
            # Never shrink the recall denominator with the system's own index:
            # evaluate every annotated positive sample, and track index-recalled
            # pass rate separately as a diagnostic.
            literal_found = _literal_targets(sample.text, sample.expected, pipeline)
            unrecalled = [item for item in sample.expected if item not in literal_found]
            if unrecalled:
                semantic_counter.update(unrecalled)
            pos += 1
            bucket["pos"] += 1
            matched_entities = predicted_entities & expected_entities
            entity_gold += len(expected_entities)
            entity_tp += len(matched_entities)
            if sample.exhaustive:
                extra_fp_entities = predicted_entities - expected_entities - semantic_entities
                if extra_fp_entities:
                    entity_fp += len(extra_fp_entities)
                    false_counter.update(extra_fp_entities)
            if matched_entities:
                hit += 1
                bucket["hit"] += 1
            else:
                missed_counter.update(sample.expected)
            if literal_found:
                index_recalled_pos += 1
                if matched_entities:
                    index_recalled_hit += 1
        elif sample.label == "neg":
            neg += 1
            bucket["neg"] += 1
            if sample.forbidden_any:
                bad = set(joined)
            else:
                # Penalize both explicitly forbidden targets and unexpected
                # entity injections on negative samples.
                forbidden_entities = {hotword_taxonomy.entity_of(item)
                                      for item in sample.forbidden}
                bad = {item for item in joined
                       if (hotword_taxonomy.entity_of(item) in forbidden_entities
                           or not forbidden_entities)}
            if bad:
                false += 1
                bucket["false"] += 1
                entity_fp += len({hotword_taxonomy.entity_of(item) for item in bad})
                false_counter.update(bad)
    recall = entity_tp / entity_gold if entity_gold else 0.0
    precision = (entity_tp / (entity_tp + entity_fp)
                 if (entity_tp + entity_fp) else (1.0 if entity_fp == 0 else 0.0))
    specificity = 1 - (false / neg) if neg else 0.0
    f1 = (2 * recall * precision / (recall + precision)
          if (recall + precision) else 0.0)
    cond_recall = (index_recalled_hit / index_recalled_pos
                   if index_recalled_pos else 0.0)
    return {
        "pos": pos, "hit": hit, "recall": round(recall, 4),
        "neg": neg, "false": false,
        "precision": round(precision, 4),
        "specificity": round(specificity, 4),
        "f1": round(f1, 4),
        "entity_gold": entity_gold, "entity_tp": entity_tp, "entity_fp": entity_fp,
        "index_recalled_pos": index_recalled_pos,
        "conditional_recall_given_index": round(cond_recall, 4),
        "per_group": {group: dict(counter) for group, counter in sorted(per_group.items())},
        "semantic_only": semantic_counter.most_common(20),
        "false_targets": false_counter.most_common(20),
        "missed_targets": missed_counter.most_common(20),
        "decision_sentences": decision_calls,
        "decision_errors": decision_errors,
        "verdicts": dict(verdicts),
    }


def same_entity(target: str, forms: Iterable[str]) -> bool:
    """Gold forms and glossary targets must be compared per entity."""
    wanted = hotword_taxonomy.entity_of(target)
    return any(hotword_taxonomy.entity_of(form) == wanted for form in forms)


GROUP_TO_TARGET = {
    "p_yuno": "由乃", "p_arale": "阿拉蕾", "p_nonoka": "野乃花",
    "p_ritsu": "律", "p_miyako": "都子",
    "b_mewtype": "梦限大MewType", "b_mygo": "MyGO", "b_avemujica": "Ave Mujica",
    "b_popipa": "Poppin'Party", "b_afterglow": "Afterglow",
    "b_pastel": "Pastel*Palettes", "b_roselia": "Roselia",
    "b_harohapi": "Hello, Happy World!", "b_morfonica": "Morfonica",
    "b_ras": "RAISE A SUILEN",
}


def per_word(dump: Sequence[dict]) -> List[dict]:
    """Per-word indicator table: which terms are weak, over-firing or dead."""
    rows: Dict[str, dict] = {}
    for item in dump:
        if item["dataset"] not in {"test-base", "dense20"}:
            continue
        target = GROUP_TO_TARGET.get(item["group"], "")
        if not target:
            continue
        row = rows.setdefault(target, {"target": target, "pos": 0, "hit": 0,
                                       "neg": 0, "false": 0})
        joined = set(item["targets"])
        if item["label"] == "pos":
            row["pos"] += 1
            if any(same_entity(x, item["expected"]) for x in joined):
                row["hit"] += 1
        elif item["label"] == "neg":
            row["neg"] += 1
            if any(same_entity(x, item["forbidden"]) for x in joined):
                row["false"] += 1
    table = []
    for target, row in rows.items():
        profile = hotword_taxonomy.profile_for(target)
        recall = row["hit"] / row["pos"] if row["pos"] else 0.0
        table.append({
            **row, "recall": round(recall, 3),
            "kind": profile.kind, "tier": profile.tier,
        })
    table.sort(key=lambda item: (item["recall"], item["false"] * -1))
    return table


def weak_terms(dump: Sequence[dict], pipeline: Pipeline) -> dict:
    """Terms that never fire on the corpus (dead weight) or fire but are gold-wrong."""
    fired = Counter()
    for item in dump:
        fired.update(item["targets"])
    dead = [target for target in sorted({term.target for term in pipeline.config.mt_terms()})
            if not fired.get(target)]
    return {"dead": dead, "fired": dict(fired.most_common())}


def print_report(title: str, result: dict) -> None:
    print(f"\n== {title}")
    print(f"   pos {result['pos']}  hit {result['hit']}  recall {result['recall']:.3f}"
          f" | neg {result['neg']}  false {result['false']}"
          f"  precision {result['precision']:.3f}  F1 {result['f1']:.3f}")
    print("   per group:")
    for group, counter in result["per_group"].items():
        pos_n, hit_n = counter.get("pos", 0), counter.get("hit", 0)
        neg_n, false_n = counter.get("neg", 0), counter.get("false", 0)
        bits = []
        if pos_n:
            bits.append(f"pos {hit_n}/{pos_n}")
        if neg_n:
            bits.append(f"false {false_n}/{neg_n}")
        print(f"     {group:<18} " + "  ".join(bits))
    if result.get("decision_sentences"):
        print(f"   judge: {result['decision_sentences']} sentences, "
              f"{result['decision_errors']} errors, verdicts {result.get('verdicts')}")
    if result["false_targets"]:
        print("   false targets:", result["false_targets"])
    if result["missed_targets"]:
        print("   missed targets:", result["missed_targets"][:10])


def anon_probe(pipeline: Pipeline, samples: Sequence[Sample], use_decision: bool) -> dict:
    """Filler-词 cases: does the pipeline inject 爱音 for あのん?"""
    rows = []
    for sample in samples:
        text = sample.text
        if "あのん" not in text and "アノン" not in text:
            continue
        targets, actions = pipeline.glossary_targets(text, [], use_decision=use_decision)
        rows.append({"id": sample.sample_id, "text": text, "targets": targets,
                     "expected": sample.expected, "actions": actions})
    return {"cases": len(rows), "rows": rows}


def new_term_probe(pipeline: Pipeline, samples: Sequence[Sample], use_decision: bool,
                   targets: Sequence[str]) -> dict:
    hits = Counter()
    examples = defaultdict(list)
    for sample in samples:
        got, _ = pipeline.glossary_targets(sample.text, [], use_decision=use_decision)
        for target in targets:
            if target in got:
                hits[target] += 1
                if len(examples[target]) < 3:
                    examples[target].append({"id": sample.sample_id, "text": sample.text})
    return {"counts": dict(hits), "examples": {k: v for k, v in examples.items()}}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", default="test-base",
                        choices=["test-base", "dense20", "dense20-gt", "v04", "all"])
    parser.add_argument("--mode", default="rules", choices=["rules", "decision"])
    parser.add_argument("--hotwords", default="",
                        help="Alternative hotword file (default: builtin strict list).")
    parser.add_argument("--groups", default="",
                        help="Comma-separated launcher groups (mewtype,bangdream,family).")
    parser.add_argument("--max-tier", type=int, default=2,
                        help="Judge glossary terms up to this relationship tier.")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--memory", default="off", choices=["off", "on"],
                        help="Cross-sentence entity memory: an entity the judge "
                             "confirmed once in this stream is re-admitted for "
                             "later bare-kana candidates without another call.")
    parser.add_argument("--history", default="none",
                        choices=["none", "pairs", "full"],
                        help="What the Decision judge sees about the past: "
                             "pairs = previous ja + Chinese output (dense20), "
                             "full = pairs + previous verdicts + confirmed entities "
                             "(sequential, dense20/v04).")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--model", default="decision-model-preview")
    parser.add_argument("--api-key", default="")
    parser.add_argument("--base-url", default="")
    parser.add_argument("--out", default="")
    parser.add_argument("--dump", default="")
    args = parser.parse_args()

    groups = [item.strip() for item in args.groups.split(",") if item.strip()] or None
    api_key, base_url, credential_source = "", "", ""
    if args.mode == "decision":
        candidates = candidate_credentials(args.api_key, args.base_url)
        if not candidates:
            print("No Decision API credential found. Pass --api-key/--base-url, "
                  "set DASHSCOPE_API_KEY, or configure ~/.bailian/config.json.",
                  file=sys.stderr)
            return 2
        chosen = probe_credentials(candidates, args.model)
        if chosen is None:
            print("None of the available credentials can reach the Decision endpoint "
                  f"({len(candidates)} tried).", file=sys.stderr)
            return 2
        api_key, base_url, credential_source = chosen
        print(f"Decision endpoint: {base_url} (model {args.model}, "
              f"credential {credential_source})")

    pipeline = build_pipeline(groups, api_key, base_url, args.max_tier, args.model,
                              args.hotwords)
    pipeline.history_mode = args.history
    pipeline.memory_mode = args.memory
    pipeline.streams = load_stream_history()
    samples = load_samples(args.data)
    if args.limit:
        samples = samples[:args.limit]
    print(f"data={args.data} mode={args.mode} groups={groups or 'all'} "
          f"samples={len(samples)} tier<={args.max_tier}")

    dump: List[dict] = []
    use_decision = args.mode == "decision"
    result = score(samples, pipeline, use_decision, max(1, args.workers), dump)
    print_report(f"{args.data} / {args.mode}", result)

    table = per_word(dump)
    if table:
        print("\n   每个词（按召回升序，kind=词性）:")
        for row in table:
            print(f"     {row['target']:<20} {row['kind']:<8} tier{row['tier']}  "
                  f"pos {row['hit']}/{row['pos']} ({row['recall']:.2f})  "
                  f"false {row['false']}/{row['neg']}")
        dead = weak_terms(dump, pipeline)["dead"]
        print(f"   本语料从未命中的词条（{len(dead)}）: {dead[:12]}")
        result["per_word"] = table

    if pipeline.usage is not None:
        used = pipeline.usage
        cost = used.input_tokens / 1_000_000.0 * 0.3  # decision input ~0.3 CNY/M
        print(f"\n   判定成本: {used.calls} 次调用 / {used.input_tokens} 输入 token"
              f" ≈ ¥{cost:.4f}（平均 {used.latency_ms / max(1, used.calls):.0f} ms/次）")
        result["decision_usage"] = {"calls": used.calls,
                                    "input_tokens": used.input_tokens,
                                    "estimated_cny": round(cost, 4)}

    anon = anon_probe(pipeline, samples, use_decision)
    print(f"\n   あのん cases: {anon['cases']}")
    for row in anon["rows"][:6]:
        print(f"     {row['id']}: targets={row['targets']} expected={row['expected']}"
              f" | {row['text'][:50]}")

    new_terms = new_term_probe(pipeline, samples, use_decision,
                               ["少女乐团派对", "Our Notes"])
    print(f"\n   新词命中: {new_terms['counts']}")
    for target, examples in new_terms["examples"].items():
        for item in examples[:2]:
            print(f"     {target}: {item['text'][:60]}")

    if args.dump:
        path = Path(args.dump)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in dump) + "\n",
                        encoding="utf-8")
        print(f"\n   per-sentence dump -> {path}")
    if args.out:
        path = Path(args.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"data": args.data, "mode": args.mode,
                                    "groups": groups, "max_tier": args.max_tier,
                                    "summary": result, "anon": anon,
                                    "new_terms": new_terms},
                                   ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"   report -> {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())