"""Qwen-Audio-ASR-Streaming worker (Bailian realtime ASR) + text-model translation.

Not part of Live Interpreter's shipped engine list: the benchmark needs
``qwen-audio-3.0-asr-flash-streaming`` (instant ``vocabulary`` hotwords) paired
with a general chat model for translation. The protocol is the same DashScope
duplex WebSocket used by the Paraformer worker, so the event surface matches
``--paraformer-mt-worker`` exactly and the same subtitles/telemetry work.

Usage:
  set DASHSCOPE_API_KEY=sk-...
  python qwen_asr_stream_worker.py --hotwords list.txt --mt-model deepseek-v4.1-flash-1214
  # PCM16 16 kHz mono on stdin, 3200-byte frames
"""
from __future__ import annotations

import argparse
import datetime as dt
import http.client
import io
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import queue
import ssl
import sys
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit
from typing import Dict, Iterable, List, Optional

from gummy_realtime_worker import GummyConnection
import asr_consensus
import chunk_committer
import chunk_decision
import core_name_decision
import decision_gate
import dual_asr
import hotword_candidates
import hotword_taxonomy
import hotwords
import name_decision
import pronunciation_evidence
import runtime_safety
import subtitle_units


ASR_MODEL = "qwen-audio-3.0-asr-flash-streaming"
DEFAULT_MT_MODEL = "deepseek-v4.1-flash-1214"
TRANSIENT_HTTP = {408, 425, 429, 500, 502, 503, 504}
MT_ATTEMPTS = 3
MT_TIMEOUT = 10
TRANSLATION_PLACEHOLDER = "（翻译中断）"
PRECISION_DROP_ALIASES = {"峰つき率", "峰つき律", "峰附率"}
LOGGER = logging.getLogger("qwen-asr-stream")


def emit(payload: Dict[str, object]) -> None:
    runtime_safety.write_json(payload)
    if payload.get("event") != "heartbeat" and (
        payload.get("event") != "result" or payload.get("source_final") or payload.get("translation_final")
    ):
        LOGGER.info(json.dumps({
            "time": dt.datetime.now().isoformat(timespec="milliseconds"),
            "ts_utc": runtime_safety.utc_now_iso(),
            **payload,
        }, ensure_ascii=True))


def _safe_float(value: object, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


BACKGROUND_FILE = "yumemita_background.md"


def discover_background_file(roots: Optional[Iterable[Path]] = None) -> Optional[Path]:
    """Find the packaged/shipped background block without any launcher change."""
    candidates = list(roots) if roots is not None else []
    if roots is None:
        candidates.append(Path(__file__).resolve().parent)
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass))
        executable = Path(sys.executable).resolve()
        candidates.extend([
            executable.parent,
            executable.parent.parent,
            executable.parent.parent / "Resources",
            executable.parent.parent.parent / "Resources",
        ])
    for root in candidates:
        for relative in (Path("hotwords") / BACKGROUND_FILE, Path(BACKGROUND_FILE)):
            candidate = Path(root) / relative
            try:
                if candidate.is_file():
                    return candidate
            except OSError:
                continue
    return None


def compose_rolling_summary(entries, now: float, window_s: float,
                            max_chars: int) -> str:
    """Recent-final digest for the Decision judge (never sent to the ASR)."""
    if not entries or max_chars <= 0:
        return ""
    window = max(1.0, float(window_s))
    recent = [str(text).strip() for stamp, text in entries
              if now - float(stamp) <= window and str(text).strip()]
    if not recent:
        return ""
    digest = "／".join(recent[-6:])
    return digest[-max_chars:]


def load_vocabulary(path: str) -> Dict[str, int]:
    """Bench export: {"term": weight 1..5} JSON."""
    document = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise ValueError("vocabulary JSON must be an object of term -> weight")
    result = {}
    for term, weight in document.items():
        if not isinstance(term, str) or not term.strip():
            continue
        try:
            value = int(weight)
        except (TypeError, ValueError):
            value = 5
        result[term.strip()] = max(1, min(50, value))
    return result


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Qwen-Audio-ASR-Streaming + chat-model translation worker.")
    parser.add_argument("--model", default=ASR_MODEL)
    parser.add_argument("--source-language", choices=["auto", "ja", "zh", "en", "yue", "ko"], default="ja")
    parser.add_argument("--target-language", default="Chinese")
    parser.add_argument("--mt-model", default=DEFAULT_MT_MODEL)
    parser.add_argument("--max-end-silence", type=int, default=800)
    parser.add_argument("--no-translation", dest="translation_enabled", action="store_false")
    parser.add_argument("--workspace-id", default=os.environ.get("DASHSCOPE_WORKSPACE_ID", ""))
    parser.add_argument("--region", choices=["beijing"], default="beijing")
    parser.add_argument("--log-file", default="")
    parser.add_argument("--hotwords", "--hotwords-file", dest="hotwords", default="",
                        help="Glossary (.txt or kb-terms JSON) for translation terms.")
    parser.add_argument("--vocabulary-file", default="",
                        help="Instant ASR vocabulary JSON {term: weight}; enables parameters.vocabulary.")
    parser.add_argument("--vocabulary-weight", type=int, default=5)
    parser.add_argument("--super-hotword-terms", default="",
                        help="Comma-separated ASR surfaces to bump to the provider's "
                             "super-hotword weight (official: weight 50, at most 50 terms).")
    parser.add_argument("--super-hotword-weight", type=int, default=50)
    parser.add_argument("--asr-vocabulary-limit", type=int, default=300,
                        help="Cap instant ASR vocabulary terms; keeps the task request small "
                             "enough for long 3.1 sessions.")
    parser.add_argument("--mt-mode", choices=["force", "reference", "background"], default="reference",
                        help="force: current Live Interpreter wording; reference: names are reference "
                             "spellings and may never be inserted when not spoken.")
    parser.add_argument("--mt-min-chars", type=int, default=0,
                        help="Drop translation terms whose source is shorter than this many characters.")
    parser.add_argument("--mt-drop-aliases", action="store_true",
                        help="Never send ASR-error-form aliases as translation terms.")
    parser.add_argument("--mt-honorific", action=argparse.BooleanOptionalAction, default=True,
                        help="Kana-only short terms are only injected when the sentence has an "
                             "honorific right after them (cuts homophone false triggers).")
    parser.add_argument("--mt-kana-min", type=int, default=4,
                        help="Kana-only terms at least this long skip the honorific requirement.")
    parser.add_argument("--context-turns", type=int, default=0,
                        help="Previous subtitles sent as context; 0 disables it (legacy).")
    parser.add_argument("--context-units", type=int, default=2,
                        help="Number of recent finalized subtitle units injected as "
                             "previous_subtitles for EVERY sentence (default 2; 0 keeps legacy).")
    parser.add_argument("--context-format", choices=["tags", "json"], default="tags",
                        help="tags: isolated <context>/<current> blocks (default, avoids context bleed); "
                             "json: legacy JSON user message.")
    parser.add_argument("--context-bleed-guard", action=argparse.BooleanOptionalAction, default=True,
                        help="Retry without context when the translation copies a previous line or "
                             "balloons past the source (default on).")
    parser.add_argument("--name-guard", action=argparse.BooleanOptionalAction, default=True,
                        help="Retry once when an injected glossary name is missing from the "
                             "translation (default on).")
    parser.add_argument("--name-precision-guard", action=argparse.BooleanOptionalAction, default=True,
                        help="Retry when the translation adds one of the five cast names while the "
                             "current source sentence does not mention it (default on: false name "
                             "inserts are more confusing than a missed name).")
    parser.add_argument("--name-decision", action=argparse.BooleanOptionalAction, default=False,
                        help="Ask the Decision API (decision-model) whether each candidate cast "
                             "name is explicitly mentioned before translating (default off).")
    parser.add_argument("--decision-model", default="decision-model")
    parser.add_argument("--decision-allow", type=float, default=0.70)
    parser.add_argument("--decision-forbid", type=float, default=0.30)
    parser.add_argument("--decision-timeout", type=float, default=5.0)
    parser.add_argument("--decision-context", choices=["ja", "ja_zh", "zh"], default="ja",
                        help="Which previous-line text to send to the Decision API: Japanese "
                             "source only (default, no translation bias), source+Chinese, or "
                             "Chinese only.")
    parser.add_argument("--synopsis", default="",
                        help="Optional per-stream synopsis text for the Decision API.")
    parser.add_argument("--background-context", default="",
                        help="Short structured knowledge block for MT/Decision (group tree, "
                             "members, stream priors). Never translated into subtitles.")
    parser.add_argument("--background-file", default="",
                        help="Path to a UTF-8 Markdown/text background block.")
    parser.add_argument("--mt-style", choices=["natural", "tonggan", "plain"], default="natural",
                        help="natural: fluent Chinese word order; tonggan: natural + 3 compact "
                             "sense-for-sense examples; plain: old prompt for A/B.")
    parser.add_argument("--joint-refine", action=argparse.BooleanOptionalAction, default=False,
                        help="Experimental: re-translate a pause-split continuation pair jointly "
                             "and revise the previous sentence. Off by default: on the v0.3 "
                             "subset it was neutral for the judge and slightly hurt the subtitle "
                             "dimension while its boundary marker is tuned.")
    parser.add_argument("--joint-max-gap-ms", type=int, default=1200,
                        help="Only join the previous sentence when the pause gap is at most this.")
    parser.add_argument("--joint-max-chars", type=int, default=80,
                        help="Only join when the two fragment sources together are at most this long.")
    parser.add_argument("--draft-strict-names", action=argparse.BooleanOptionalAction, default=True,
                        help="Draft lines never inject bare short kana names (default on).")
    parser.add_argument("--bare-name-asr-weight", type=int, default=1,
                        help="Instant-ASR weight for kana-only surfaces of length<=2 (default 1; "
                             "cuts ゆの/ユノ/りつ homophone bias in the quality profile).")
    parser.add_argument("--asr-drop-bare-names", action=argparse.BooleanOptionalAction, default=False,
                        help="Drop bare 2-mora kana cast names from the instant ASR vocabulary "
                             "entirely (precision-first: a missed bare name is better than a "
                             "hallucinated one).")
    parser.add_argument("--asr-drop-terms", default="",
                        help="Comma-separated ASR source surfaces to omit from the instant "
                             "vocabulary (e.g. ゆの,ユノ to stop の→ゆの hallucination).")
    parser.add_argument("--asr-exclude-hiragana", action=argparse.BooleanOptionalAction,
                        default=False,
                        help="Experiment: keep only non-hiragana surfaces in the ASR "
                             "vocabulary (hiragana-only names are already in the model's "
                             "natural space and may pull ordinary kana words).")
    parser.add_argument("--asr-hiragana-policy", choices=("off", "all", "bare", "short"),
                        default="off",
                        help="Experiment: off=keep all hiragana ASR surfaces; all=exclude all "
                             "pure-hiragana surfaces; bare=exclude only hiragana-only surfaces "
                             "without an honorific suffix (keep ゆのっち/ゆのちゃん); "
                             "short=exclude hiragana-only surfaces of <=2 characters.")
    parser.add_argument("--asr-hiragana-weight", type=int, default=None,
                        help="Experiment: keep hiragana-only ASR surfaces at this weight "
                             "instead of excluding them (1..5).")
    parser.add_argument("--asr-drop-short-kana", action=argparse.BooleanOptionalAction,
                        default=False,
                        help="General precision rule: drop kana-only ASR surfaces of <=2 "
                             "characters (e.g. ゆの/ユノ) from the instant vocabulary.")
    parser.add_argument("--dual-asr", action=argparse.BooleanOptionalAction, default=False,
                        help="Run a second, unbiased Qwen ASR stream on the same audio and use "
                             "its transcript as an evidence check (default off until validated).")
    parser.add_argument("--dual-asr-model", default="qwen-audio-3.1-asr-flash-streaming")
    parser.add_argument("--dual-asr-wait-ms", type=float, default=800.0,
                        help="Max wait for the unbiased stream's final when the biased final "
                             "contains a hotword surface.")
    parser.add_argument("--dual-asr-prefer-secondary", action=argparse.BooleanOptionalAction,
                        default=True,
                        help="When the two streams disagree on a hotword surface, use the "
                             "unbiased transcript for MT (default on).")
    parser.add_argument("--dual-asr-stall-seconds", type=float, default=6.0,
                        help="If the primary ASR produces no final for this long while audio "
                             "arrives, use secondary finals as a failover.")
    parser.add_argument("--core-name-decision", action=argparse.BooleanOptionalAction,
                        default=True,
                        help="Ask the Decision API to keep/drop candidate spans for the five "
                             "members + MewType before translation; drops remove the span from "
                             "the MT source. Generic hotwords are unaffected.")
    parser.add_argument("--term-memory", action=argparse.BooleanOptionalAction,
                        default=True,
                        help="Cross-sentence entity memory: an entity the judge "
                             "confirmed once in this session is re-admitted for "
                             "later candidates without another Decision call "
                             "(measured: same recall, ~26%% fewer calls). A "
                             "filler-homophone surface always asks again.")
    parser.add_argument("--term-decision-tier", type=int, default=2,
                        help="Extend the same Decision call to glossary terms whose "
                             "relationship tier is <= this value (1 = five members + MewType, "
                             "2 = also 邦多利其他, 3 = everything). The judge's verdict then "
                             "gates the MT glossary for that sentence, and can re-admit a "
                             "filler-looking surface such as あのん. Requires "
                             "--core-name-decision.")
    parser.add_argument("--stream-mode-hint", default="unknown",
                        help="solo/duo/group/unknown; passed to the core Decision state.")
    parser.add_argument("--stream-type-hint", default="unknown",
                        help="game/singing/chat/guitar/other/unknown; core Decision prior.")
    parser.add_argument("--core-decision-min-error", type=float, default=0.0,
                        help="Drop a short-kana candidate only when the core Decision "
                             "error_prob is at least this value.")
    parser.add_argument("--core-reading-evidence", action=argparse.BooleanOptionalAction,
                        default=True,
                        help="Add a text-only pronunciation-similarity evidence line and a "
                             "reading question to the core Decision call (default on).")
    parser.add_argument("--core-reading-shortcut", action=argparse.BooleanOptionalAction,
                        default=True,
                        help="Skip the Decision call when every candidate is an exact, "
                             "unambiguous, long-enough glossary surface (default on).")
    parser.add_argument("--core-intra-utterance-cues", action=argparse.BooleanOptionalAction,
                        default=True,
                        help="Ask the core Decision extra in-utterance questions (negation, "
                             "contrast, speaker explaining a name) and use them in the fuse "
                             "step (default on).")
    parser.add_argument("--core-rolling-summary", action=argparse.BooleanOptionalAction,
                        default=True,
                        help="Give the core Decision a rolling digest of the last N minutes "
                             "of finals (judge only, never the ASR; default on).")
    parser.add_argument("--rolling-summary-minutes", type=float, default=5.0)
    parser.add_argument("--rolling-summary-max-chars", type=int, default=300)
    parser.add_argument("--core-background-auto", action=argparse.BooleanOptionalAction,
                        default=True,
                        help="Load hotwords/yumemita_background.md automatically when no "
                             "--background-file is given (default on).")
    parser.add_argument("--core-reading-min-chars", type=int, default=4,
                        help="Minimum kana length for the reading shortcut.")
    parser.add_argument("--core-reading-min-margin", type=int, default=2,
                        help="Minimum distance margin between the best and second name "
                             "for the reading shortcut.")
    parser.add_argument("--short-context-chars", type=int, default=12,
                        help="Also send one previous subtitle when the source is at most this many chars (0 disables).")
    parser.add_argument("--short-context-turns", type=int, default=1,
                        help="How many previous subtitles to send for a short source.")
    parser.add_argument("--vad-model", default="", choices=["", "near_meeting_16k", "far_field_meeting_16k"],
                        help="3.1 only; empty keeps the server default.")
    parser.add_argument("--speech-noise-threshold", type=float, default=None,
                        help="3.1 only; -1..1, omitted keeps the server default.")
    parser.add_argument("--multi-threshold", action=argparse.BooleanOptionalAction, default=True,
                        help="3.1 only; server multi-threshold VAD (default on).")
    parser.add_argument("--stream-translation", action=argparse.BooleanOptionalAction, default=False,
                        help="Stream the final translation so the first Chinese reaches the overlay sooner.")
    parser.add_argument("--stream-min-interval", type=float, default=0.15,
                        help="Minimum seconds between streamed translation updates.")
    parser.add_argument("--precision-hotwords", action=argparse.BooleanOptionalAction,
                        default=True,
                        help="Precision-first hotword mode: drop short kana ASR surfaces "
                             "and known ordinary-word aliases; recall may fall to ~50%%.")
    parser.add_argument("--chunk-commit", action=argparse.BooleanOptionalAction, default=True,
                        help="Translate stable clause chunks as they commit instead of waiting "
                             "for the whole VAD sentence.")
    parser.add_argument("--chunk-min-seconds", type=float, default=1.0)
    parser.add_argument("--chunk-target-seconds", type=float, default=7.5)
    parser.add_argument("--chunk-min-chars", type=int, default=8)
    parser.add_argument("--chunk-check-interval", type=float, default=1.0)
    parser.add_argument("--chunk-stable-seconds", type=float, default=0.5)
    parser.add_argument("--chunk-max-drafts", type=int, default=2,
                        help="Maximum live-draft updates for one uncommitted chunk.")
    parser.add_argument("--chunk-draft-after", type=float, default=4.0)
    parser.add_argument("--chunk-draft-interval", type=float, default=4.0)
    parser.add_argument("--chunk-context-blocks", type=int, default=2)
    parser.add_argument("--chunk-qa", action=argparse.BooleanOptionalAction, default=True,
                        help="Ask the Decision API to review each frozen chunk translation.")
    parser.add_argument("--chunk-max-retry", type=int, default=1)
    parser.add_argument("--draft-translation", action=argparse.BooleanOptionalAction, default=True,
                        help="Translate a long unfinished sentence provisionally, then replace it with the final translation.")
    parser.add_argument("--draft-after", type=float, default=4.0,
                        help="Start a draft after the sentence has been open this many seconds.")
    parser.add_argument("--draft-after-chars", type=int, default=12,
                        help="Also start a draft once the partial reaches this many characters (0 disables).")
    parser.add_argument("--draft-interval", type=float, default=4.0,
                        help="Minimum seconds between drafts for one sentence.")
    parser.add_argument("--draft-min-chars", type=int, default=12,
                        help="Do not draft sentences shorter than this many characters.")
    parser.add_argument("--draft-growth", type=int, default=6,
                        help="Require at least this many new characters since the previous draft.")
    parser.add_argument("--draft-max", type=int, default=1,
                        help="Maximum drafts per sentence (one per --draft-interval).")
    parser.add_argument("--draft-mt-model", default="deepseek-v4.1-flash-1214",
                        help="Model used only for provisional drafts; empty reuses --mt-model.")
    parser.add_argument("--draft-max-tokens", type=int, default=256,
                        help="Maximum output tokens for a provisional draft.")
    parser.add_argument("--context-text", default="",
                        help="Background context for qwen-audio-3.1 input.context (names, readings, domain).")
    parser.add_argument("--correct-names", action="store_true",
                        help="Snap near-miss kana name spellings onto known readings before MT.")
    parser.add_argument("--asr-warm", action=argparse.BooleanOptionalAction, default=True,
                        help="Send [asr-warm] terms at weight 1; --no-asr-warm keeps the hot list only.")
    parser.add_argument("--asr-backup-engine", default="paraformer-mt",
                        choices=["paraformer-mt", "local-asr"],
                        help="Engine the backup controller starts on a stall.")
    parser.add_argument("--asr-backup-max-end-silence", type=int, default=0,
                        help="Silence used by a local backup engine; 0 = inherit.")
    parser.add_argument("--asr-backup", action=argparse.BooleanOptionalAction, default=True,
                        help="Start a public Paraformer backup when this ASR stalls.")
    args = parser.parse_args(argv)
    raw_workspace = str(args.workspace_id or "").strip()
    args.workspace_id = hotwords.normalize_workspace_id(raw_workspace)
    if raw_workspace and not args.workspace_id:
        parser.error("Workspace ID must be the bare ws-... id, not a full URL.")
    return args


def _is_hiragana_only(surface: str) -> bool:
    """True when a hotword surface uses only hiragana (plus the length mark)."""
    chars = [char for char in str(surface or "") if not char.isspace()]
    if not chars:
        return False
    return all(("\u3040" <= char <= "\u309f") or char == "ー" for char in chars)


_HONORIFIC_SUFFIXES = ("ちゃん", "さん", "くん", "様", "さま", "ちん", "たん", "氏", "っち")


def _has_honorific_suffix(surface: str) -> bool:
    value = str(surface or "").strip()
    return any(value.endswith(suffix) for suffix in _HONORIFIC_SUFFIXES)


def _is_kana_only(surface: str) -> bool:
    chars = [char for char in str(surface or "") if not char.isspace()]
    if not chars:
        return False
    return all(("\u3040" <= char <= "\u309f") or ("\u30a0" <= char <= "\u30ff")
               or char == "ー" for char in chars)


def _strip_spans(text: str, spans) -> str:
    for start, end in sorted({(int(a), int(b)) for a, b in spans}, reverse=True):
        if 0 <= start < end <= len(text):
            text = text[:start] + text[end:]
    return " ".join(text.split()).strip()


class QwenASRStreamConnection(GummyConnection):
    engine_name = "Qwen-Audio-ASR-Streaming"

    def __init__(self, args: argparse.Namespace, api_key: str) -> None:
        # With a continuous second ASR stream there is no need for the legacy
        # Paraformer fallback/backoff machinery: if either stream survives we
        # can keep producing subtitles.  The backup is deliberately disabled in
        # dual-ASR mode (the secondary stream takes over on a primary stall).
        if bool(getattr(args, "dual_asr", False)):
            args.asr_backup = False
        super().__init__(args, api_key)
        host = (f"{args.workspace_id}.cn-beijing.maas.aliyuncs.com" if args.workspace_id
                else "dashscope.aliyuncs.com")
        self.websocket_url = f"wss://{host}/api-ws/v1/inference"
        self.translation_url = f"https://{host}/compatible-mode/v1/chat/completions"
        self.ssl_context = ssl.create_default_context(cafile=self.certifi.where())
        self.translation_context = []
        self.source_history: List[str] = []
        self.pending: queue.Queue = queue.Queue(maxsize=24)
        self.draft_cache: Dict[str, str] = {}
        self.translation_queued = 0
        self.translation_fallbacks = 0
        self.mt_thread: Optional[threading.Thread] = None
        self.mt_stop = threading.Event()
        self.mt_fatal = threading.Event()
        self.draft_thread: Optional[threading.Thread] = None
        self.draft_stop = threading.Event()
        self.draft_queue: queue.Queue = queue.Queue(maxsize=2)
        self.draft_state: Dict[str, Dict[str, object]] = {}
        self.retry_queue: queue.Queue = queue.Queue(maxsize=8)
        self.retry_thread: Optional[threading.Thread] = None
        self.retry_stop = threading.Event()
        self.chunk_queue: queue.Queue = queue.PriorityQueue(maxsize=8)
        self.chunk_seq = 0
        self.chunk_thread: Optional[threading.Thread] = None
        self.chunk_tick_thread: Optional[threading.Thread] = None
        self.chunk_tick_stop = threading.Event()
        self.chunk_stop = threading.Event()
        self.chunk_states: Dict[str, chunk_committer.ChunkCommitter] = {}
        self.chunk_commits = 0
        self.chunk_drafts = 0
        self.chunk_retries = 0
        self.chunk_errors = 0
        self.finalized: set = set()
        self.finalizing: set = set()
        self.final_lock = threading.Lock()
        self.draft_requests = 0
        self.draft_failures = 0
        self.draft_input_tokens = 0
        self.draft_output_tokens = 0
        self.joint_requests = 0
        self.joint_ok = 0
        self.joint_fallback = 0
        self.kana_retries = 0
        self.kana_leaks = 0
        self.context_bleed_retries = 0
        self.context_bleed_fallbacks = 0
        self.dual_asr_checks = 0
        self.dual_asr_corrections = 0
        self.dual_asr_failures = 0
        self.dual_asr_failovers = 0
        self.core_decision_calls = 0
        self.core_decision_drops = 0
        self.core_decision_errors = 0
        self.core_decision_shortcuts = 0
        self.core_reading_evidence_hits = 0
        self.rolling_summary: List[tuple] = []
        self.core_decision_cache: Dict[tuple, tuple] = {}
        # Per-sentence judge verdicts that gate the MT glossary: canonicals the
        # judge dropped, and filler-looking surfaces it explicitly confirmed.
        self._verdict_lock = threading.RLock()
        self._chunk_lock = threading.RLock()
        self.term_blocked: Dict[str, set] = {}
        self.term_confirmed: Dict[str, set] = {}
        self.entity_memory: set = set()
        self.core_prior_verdicts: List[List[str]] = []
        self.term_forced: Dict[str, set] = {}
        self.term_verdict_touched: Dict[str, float] = {}
        self.legacy_name_decision = False
        self.core_decider = None
        self.core_candidate_index = None
        self.core_reading_table: Dict[str, tuple] = {}
        self.primary_stalled = False
        self.secondary_asr = None
        self.dual_failover_thread = None
        self.dual_failover_stop = threading.Event()
        self._dual_failover_emitted = set()
        self.name_guard_retries = 0
        self.name_guard_fallbacks = 0
        self.name_precision_retries = 0
        self.name_precision_fallbacks = 0
        self.decision_calls = 0
        self.decision_allowed = 0
        self.decision_forbidden = 0
        self.decision_fallbacks = 0
        self.decision_latency_ms = 0.0
        self.last_finalized: Optional[Dict[str, object]] = None
        self.seen_sentences = set()
        self.fallback_bytes = 0
        self.audio_bytes = 0
        self.asr_duration = 0.0
        self.mt_requests = 0
        self.mt_failures = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.hotword_config = (
            hotwords.load(args.hotwords) if str(getattr(args, "hotwords", "")).strip() else None
        )
        self.context_text = str(
            getattr(args, "context_text", "")
            or (self.hotword_config.context if self.hotword_config else "")
        )[:400]
        self.synopsis = str(
            getattr(args, "synopsis", "")
            or self.context_text
            or (self.hotword_config.context if self.hotword_config else "")
        )[:600]
        background = str(getattr(args, "background_context", "") or "")
        background_file = str(getattr(args, "background_file", "") or "").strip()
        if background_file:
            try:
                background = Path(background_file).read_text(encoding="utf-8-sig")
            except OSError:
                background = background or ""
        explicit_background = str(background).strip()
        self.decision_synopsis_static = self.synopsis
        self.decision_background = explicit_background
        # The built-in glossary ships a background block so the Decision judge
        # knows who the five members are.  It is JUDGE ONLY: putting it in every
        # MT system prompt cost ~650 extra input tokens per request (measured
        # 2026-12-13: 387 -> 1038 tokens/request against origin/main), while the
        # translator gains nothing from it.
        if explicit_background:
            self.background_context = explicit_background[:1600]
        else:
            self.background_context = ""
            if bool(getattr(args, "core_background_auto", True)):
                discovered = discover_background_file()
                if discovered is not None:
                    try:
                        self.decision_background = discovered.read_text(
                            encoding="utf-8-sig").strip()[:1600]
                    except OSError:
                        self.decision_background = ""
        if self.decision_background:
            self.synopsis = (self.synopsis + "\n" + self.decision_background).strip()[:1400]
        self.decision_synopsis_base = self.synopsis
        self.decision_client = None
        self.legacy_name_decision = bool(getattr(args, "name_decision", False))
        if self.legacy_name_decision:
            base_url = self.translation_url.rsplit("/compatible-mode", 1)[0]
            self.decision_client = name_decision.NameDecisionClient(
                self.api_key, base_url,
                model=str(getattr(args, "decision_model", "decision-model")),
                timeout=float(getattr(args, "decision_timeout", 5.0)),
                allow=float(getattr(args, "decision_allow", 0.70)),
                forbid=float(getattr(args, "decision_forbid", 0.30)),
            )
        if bool(getattr(args, "core_name_decision", False)):
            if self.decision_client is None:
                base_url = self.translation_url.rsplit("/compatible-mode", 1)[0]
                self.decision_client = name_decision.NameDecisionClient(
                    self.api_key, base_url,
                    model=str(getattr(args, "decision_model", "decision-model")),
                    timeout=float(getattr(args, "decision_timeout", 5.0)),
                )
            self.core_candidate_index = hotword_candidates.build_index(self.hotword_config)
            self.core_reading_table = (
                pronunciation_evidence.build_reading_table(
                    hotword_candidates.entries_from_hotword_config(self.hotword_config),
                    entities=core_name_decision.CORE_ENTITIES)
                if self.hotword_config else {})
            self.core_decider = core_name_decision.CoreNameDecider(
                self.decision_client,
                background=self.decision_background,
                synopsis=self.synopsis,
                stream_mode=str(getattr(args, "stream_mode_hint", "unknown")),
                stream_type=str(getattr(args, "stream_type_hint", "unknown")),
            )
        self.chunk_decider = None
        self.precision_hotwords = bool(getattr(args, "precision_hotwords", False))
        if self.precision_hotwords:
            args.asr_drop_short_kana = True
        if bool(getattr(args, "chunk_commit", False)):
            if self.decision_client is None:
                base_url = self.translation_url.rsplit("/compatible-mode", 1)[0]
                self.decision_client = name_decision.NameDecisionClient(
                    self.api_key, base_url,
                    model=str(getattr(args, "decision_model", "decision-model")),
                    timeout=float(getattr(args, "decision_timeout", 5.0)),
                )
            self.chunk_decider = chunk_decision.ChunkDecision(self.decision_client)
        self.vocabulary: Dict[str, int] = {}
        vocabulary_limit = max(1, int(getattr(args, "asr_vocabulary_limit", 175)))
        bare_weight = max(1, int(getattr(args, "bare_name_asr_weight", 1)))
        if args.vocabulary_file:
            self.vocabulary = dict(list(load_vocabulary(args.vocabulary_file).items())[:vocabulary_limit])
        elif self.hotword_config:
            bare_terms = [term.source for term in self.hotword_config.mt_terms()
                          if self.hotword_config.is_bare_kana_surface(term.source)]
            drop_bare = bool(getattr(args, "asr_drop_bare_names", False))
            exclude_hiragana = bool(getattr(args, "asr_exclude_hiragana", False))
            hiragana_policy = str(getattr(args, "asr_hiragana_policy", "off") or "off")
            if exclude_hiragana:
                hiragana_policy = "all"
            hiragana_weight = getattr(args, "asr_hiragana_weight", None)
            drop_short_kana = bool(getattr(args, "asr_drop_short_kana", False))
            drop_terms = {item.strip() for item in
                          str(getattr(args, "asr_drop_terms", "") or "").split(",")
                          if item.strip()}
            for term, weight in self.hotword_config.asr_weights(
                args.vocabulary_weight, include_warm=bool(getattr(args, "asr_warm", True))
            ).items():
                if len(self.vocabulary) >= vocabulary_limit:
                    break
                if term in drop_terms:
                    continue
                if self.precision_hotwords and (
                        term in PRECISION_DROP_ALIASES
                        or (_is_kana_only(term) and len(term.strip()) <= 2)):
                    continue
                if drop_short_kana and _is_kana_only(term) and len(term.strip()) <= 2:
                    continue
                if _is_hiragana_only(term):
                    if hiragana_policy == "all":
                        continue
                    if hiragana_policy == "bare" and not _has_honorific_suffix(term):
                        continue
                    if hiragana_policy == "short" and len(term) <= 2:
                        continue
                    if hiragana_weight is not None:
                        weight = max(1, min(5, int(hiragana_weight)))
                if term in bare_terms:
                    # Homophone hazard: a 2-mora kana name makes the recogniser
                    # emit ゆの/りつ for ordinary の-initial words.  Precision-
                    # first default: drop it entirely; optional weight clamp for
                    # ablation profiles.
                    if drop_bare:
                        continue
                    if int(weight) > bare_weight:
                        weight = bare_weight
                self.vocabulary[term] = weight
        super_terms = [item.strip() for item in
                       str(getattr(args, "super_hotword_terms", "") or "").split(",")
                       if item.strip()]
        if self.core_decider is not None:
            self.core_decider.asr_biased = bool(self.vocabulary or super_terms)
        super_weight = max(1, min(50, int(getattr(args, "super_hotword_weight", 50))))
        for term in super_terms:
            if term in self.vocabulary:
                self.vocabulary[term] = super_weight
        if super_terms:
            emit({"event": "super_hotwords", "requested": super_terms,
                  "applied": [term for term in super_terms if term in self.vocabulary],
                  "weight": super_weight})
        for warning in self.hotword_config.warnings if self.hotword_config else []:
            LOGGER.warning(warning)
            emit({"event": "warning", "message": warning})
        emit({
            "event": "session_config",
            "model": args.model,
            "source_language": args.source_language,
            "language_hints": [] if args.source_language == "auto" else [args.source_language],
            "hotwords": str(getattr(args, "hotwords", "")),
            "mt_mode": args.mt_mode,
        })
        emit({
            "event": "hotword_vocabulary",
            "asr_terms": len(self.hotword_config.asr_terms()) if self.hotword_config else 0,
            "mt_terms": len(self.hotword_config.mt_terms()) if self.hotword_config else 0,
            "vocabulary": len(self.vocabulary),
            "asr_term_list": (self.hotword_config.asr_terms()[:30] if self.hotword_config else []),
            "mt_term_list": ([term.source for term in self.hotword_config.mt_terms()][:30]
                             if self.hotword_config else []),
        })

    def task_request(self) -> Dict[str, object]:
        parameters = {
            "format": "pcm",
            "sample_rate": 16000,
            "max_sentence_silence": max(200, min(6000, self.args.max_end_silence)),
            "multi_threshold_mode_enabled": bool(getattr(self.args, "multi_threshold", True)),
            "heartbeat": True,
        }
        if self.args.vad_model:
            parameters["vad_model"] = self.args.vad_model
        if self.args.speech_noise_threshold is not None:
            parameters["speech_noise_threshold"] = self.args.speech_noise_threshold
        if self.args.source_language != "auto":
            # qwen-audio-3.0 speaks language_hints; a plain string is also accepted.
            parameters["language_hints"] = [self.args.source_language]
        if self.vocabulary:
            parameters["vocabulary"] = dict(list(self.vocabulary.items())[:2000])
        task_input = {}
        if self.context_text:
            task_input["context"] = [{
                "role": "user",
                "content": [{"type": "input_text", "text": self.context_text}],
            }]
        return {
            "header": {"action": "run-task", "task_id": self.task_id, "streaming": "duplex"},
            "payload": {
                "task_group": "audio", "task": "asr", "function": "recognition",
                "model": self.args.model, "parameters": parameters, "input": task_input,
            },
        }

    def open(self) -> None:
        self.mt_thread = threading.Thread(target=self._translate_loop, daemon=True)
        self.mt_thread.start()
        self.draft_thread = threading.Thread(target=self._draft_loop, daemon=True)
        self.draft_thread.start()
        self.retry_thread = threading.Thread(target=self._retry_loop, daemon=True)
        self.retry_thread.start()
        if self.chunk_decider is not None:
            self.chunk_thread = threading.Thread(target=self._chunk_loop, daemon=True)
            self.chunk_thread.start()
            self.chunk_tick_thread = threading.Thread(target=self._chunk_tick_loop, daemon=True)
            self.chunk_tick_thread.start()
        super().open()
        if bool(getattr(self.args, "dual_asr", False)):
            self._open_dual_asr()
        emit({
            "event": "asr_config",
            "model": self.args.model,
            "vocabulary_terms": len(self.vocabulary),
            "vocabulary_limit": getattr(self.args, "asr_vocabulary_limit", 0),
            "mt_model": self.args.mt_model,
            "max_end_silence": self.args.max_end_silence,
            "vad_model": self.args.vad_model or "(server default)",
            "multi_threshold": bool(getattr(self.args, "multi_threshold", True)),
            "stream_translation": bool(getattr(self.args, "stream_translation", True)),
            "draft_translation": bool(getattr(self.args, "draft_translation", True)),
            "draft_after": getattr(self.args, "draft_after", 0),
            "draft_after_chars": getattr(self.args, "draft_after_chars", 0),
            "context_units": max(0, int(getattr(self.args, "context_units", 2))),
            "context_format": getattr(self.args, "context_format", "tags"),
            "context_bleed_guard": bool(getattr(self.args, "context_bleed_guard", True)),
            "name_guard": bool(getattr(self.args, "name_guard", True)),
            "name_precision_guard": bool(getattr(self.args, "name_precision_guard", True)),
            "name_decision": bool(getattr(self.args, "name_decision", False)),
            "decision_model": getattr(self.args, "decision_model", "decision-model"),
            "decision_context": getattr(self.args, "decision_context", "ja"),
            "mt_style": getattr(self.args, "mt_style", "natural"),
            "joint_refine": bool(getattr(self.args, "joint_refine", True)),
            "draft_strict_names": bool(getattr(self.args, "draft_strict_names", True)),
            "bare_name_asr_weight": int(getattr(self.args, "bare_name_asr_weight", 1)),
            "asr_drop_bare_names": bool(getattr(self.args, "asr_drop_bare_names", False)),
            "asr_drop_terms": str(getattr(self.args, "asr_drop_terms", "") or ""),
            "asr_exclude_hiragana": bool(
                getattr(self.args, "asr_exclude_hiragana", False)),
            "asr_hiragana_policy": str(getattr(self.args, "asr_hiragana_policy", "off")),
            "asr_hiragana_weight": getattr(self.args, "asr_hiragana_weight", None),
            "asr_drop_short_kana": bool(
                getattr(self.args, "asr_drop_short_kana", False)),
            "dual_asr": bool(getattr(self.args, "dual_asr", False)),
            "core_name_decision": bool(
                getattr(self.args, "core_name_decision", False)),
            "core_decision_min_error": float(
                getattr(self.args, "core_decision_min_error", 0.0) or 0.0),
            "stream_mode_hint": str(getattr(self.args, "stream_mode_hint", "unknown")),
            "stream_type_hint": str(getattr(self.args, "stream_type_hint", "unknown")),
            "dual_asr_model": getattr(self.args, "dual_asr_model", ""),
            "dual_asr_wait_ms": float(getattr(self.args, "dual_asr_wait_ms", 800.0)),
            "dual_asr_prefer_secondary": bool(getattr(self.args, "dual_asr_prefer_secondary", True)),
            "hotwords": self.hotword_config.summary() if self.hotword_config else None,
        })

    def send_audio(self, data: bytes) -> None:
        if len(data) % 2:
            raise ValueError("PCM16 audio must contain complete 2-byte samples.")
        if self.secondary_asr is not None:
            self.secondary_asr.send_audio(data)
        route = self.audio_route()
        if route == "backup":
            self.fallback_bytes += len(data)
            # The base method counts absolute audio bytes and feeds the ring.
            super().send_audio(data)
            return
        super().send_audio(data)
        self.audio_bytes += len(data)
        if route == "both":
            self.fallback_bytes += len(data)

    def _open_dual_asr(self) -> None:
        try:
            secondary = dual_asr.SecondaryQwenAsr(
                self.websocket_url, self.api_key,
                model=str(getattr(self.args, "dual_asr_model",
                                  "qwen-audio-3.1-asr-flash-streaming")),
                max_end_silence=int(getattr(self.args, "max_end_silence", 500)),
                language=str(getattr(self.args, "source_language", "ja")),
                vad_model=getattr(self.args, "vad_model", None),
                multi_threshold=bool(getattr(self.args, "multi_threshold", True)),
                cert_path=self.certifi.where())
            if secondary.start():
                self.secondary_asr = secondary
                self.dual_failover_stop.clear()
                self.dual_failover_thread = threading.Thread(
                    target=self._dual_failover_loop, name="dual-asr-failover",
                    daemon=True)
                self.dual_failover_thread.start()
                emit({"event": "dual_asr_started",
                      "model": str(getattr(self.args, "dual_asr_model", ""))})
            else:
                self.dual_asr_failures += 1
                emit({"event": "warning",
                      "message": f"dual ASR did not start: {secondary.error}"})
        except Exception as exc:  # noqa: BLE001
            self.dual_asr_failures += 1
            emit({"event": "warning",
                  "message": f"dual ASR setup failed: {type(exc).__name__}: {exc}"})

    def _dual_failover_loop(self) -> None:
        while not self.dual_failover_stop.is_set():
            if self.dual_failover_stop.wait(0.25):
                return
            try:
                self._dual_failover_tick(time.monotonic())
            except Exception as exc:  # noqa: BLE001
                self.dual_asr_failures += 1
                LOGGER.warning("dual ASR failover tick failed: %s", exc)

    def _dual_failover_tick(self, now: float) -> None:
        """Use secondary finals when the primary stream stops producing text."""
        secondary = self.secondary_asr
        if secondary is None or secondary.failed.is_set():
            return
        stall_seconds = float(getattr(self.args, "dual_asr_stall_seconds", 6.0))
        audio_active = (self.last_audio_monotonic > 0
                        and now - self.last_audio_monotonic < 1.5)
        primary_age = now - self.last_result_monotonic if self.last_result_monotonic else 1e9
        primary_broken = self.failed.is_set() or self.finished.is_set()
        stalled = bool(audio_active and (primary_broken or primary_age > stall_seconds))
        if stalled and not self.primary_stalled:
            self.primary_stalled = True
            emit({"event": "dual_asr_failover", "reason": "primary_stalled",
                  "primary_age_s": round(min(primary_age, 999.0), 1)})
        elif not stalled and self.primary_stalled:
            self.primary_stalled = False
            emit({"event": "dual_asr_recovered"})
        if not self.primary_stalled:
            return
        for hypothesis in secondary.hypotheses():
            key = (round(hypothesis.begin, 1), hypothesis.text)
            if key in self._dual_failover_emitted:
                continue
            # Do not re-emit audio the primary already covered before the stall.
            if hypothesis.end <= float(self.last_result_end_ms or 0):
                continue
            self._dual_failover_emitted.add(key)
            if len(self._dual_failover_emitted) > 256:
                self._dual_failover_emitted = set(list(self._dual_failover_emitted)[-128:])
            self.dual_asr_failovers += 1
            sentence_id = f"s2-{int(hypothesis.begin)}"
            result = {
                "event": "result", "sentence_id": sentence_id,
                "source": hypothesis.text, "source_final": True,
                "begin_time": hypothesis.begin, "end_time": hypothesis.end,
                "dual_failover": True,
            }
            emit(result)
            if self.args.translation_enabled:
                try:
                    queued = dict(result)
                    queued["_history"] = list(self.source_history[-4:])
                    self.pending.put_nowait(queued)
                    self.translation_queued += 1
                    emit({"event": "translation_queued", "sentence_id": sentence_id,
                          "dual_failover": True})
                except queue.Full:
                    LOGGER.warning("translation queue full during dual failover")
            self.source_history.append(hypothesis.text)
            del self.source_history[:-8]

    def _apply_core_decision(self, text: str, sentence_id: str,
                             secondary_text: str = "",
                             primary_only=()) -> tuple:
        """Keep/drop candidate spans before translation.

        Tier 1 candidates (five members + MewType) may be removed from the MT
        source as before.  With ``--term-decision-tier 2`` the same call also
        covers first-degree glossary terms (邦多利其他): their verdict gates the
        MT glossary for this sentence instead of rewriting the source, and a
        filler-looking surface (あのん) can be confirmed only by the judge.
        """
        if self.core_decider is None or self.core_candidate_index is None:
            return text, {}
        max_tier = max(1, int(getattr(self.args, "term_decision_tier", 1) or 1))
        candidates = decision_gate.select_candidates(
            self.core_candidate_index, text, max_tier)
        if not candidates:
            return text, {}
        history = tuple(self.source_history[-2:])
        key = (text, history, secondary_text, tuple(primary_only))
        cached = self.core_decision_cache.get(key)
        if cached is not None:
            # A repeated sentence still needs its verdicts published for this
            # sentence_id: translate() pops them by sentence, not by text.
            self._publish_term_verdicts(sentence_id, cached[1])
            return cached
        memory_on = bool(getattr(self.args, "term_memory", True))

        def ambiguous_candidate(item) -> bool:
            return decision_gate.is_ambiguous_candidate(item, self.hotword_config)

        remembered: set = set()
        if memory_on and self.entity_memory:
            pending = []
            for item in candidates:
                entity = hotword_taxonomy.entity_of(item.canonical)
                if (entity in self.entity_memory
                        and not hotwords.is_filler_homophone(item.surface)
                        and not ambiguous_candidate(item)):
                    remembered.add(item.canonical)
                else:
                    pending.append(item)
            if not pending:
                # Every candidate was confirmed earlier in this session: no call.
                info = {"actions": [], "drops": [], "memory_hit": len(remembered),
                        "term_blocked": [], "term_confirmed": sorted(remembered),
                        "latency_ms": 0.0}
                self._publish_term_verdicts(sentence_id, info)
                emit({"event": "core_name_decision", "sentence_id": sentence_id,
                      "source": text[:160], "actions": [], "drops": [],
                      "term_blocked": info["term_blocked"],
                      "term_confirmed": info["term_confirmed"],
                      "term_forced_surfaces": [],
                      "memory_hit": len(remembered), "latency_ms": 0.0})
                if len(self.core_decision_cache) > 256:
                    self.core_decision_cache.clear()
                self.core_decision_cache[key] = (text, info)
                return text, info
            candidates = pending
        spans = decision_gate.build_spans(candidates, self.hotword_config)
        evidence_items = []
        if bool(getattr(self.args, "core_reading_evidence", True)) and self.core_reading_table:
            evidence_items = pronunciation_evidence.evidence_list(
                [span.surface for span in spans], self.core_reading_table)
            self.core_reading_evidence_hits += sum(1 for item in evidence_items if item.best_name)
            if (bool(getattr(self.args, "core_reading_shortcut", True))
                    and not any(span.candidate or span.filler_hazard for span in spans)
                    and all(
                        pronunciation_evidence.shortcut_keep(
                            item, candidate.route,
                            min_chars=int(getattr(self.args, "core_reading_min_chars", 4)),
                            min_margin=int(getattr(self.args, "core_reading_min_margin", 2)))
                        for item, candidate in zip(evidence_items, candidates))):
                self.core_decision_shortcuts += 1
                shortcut_confirmed: set = set(remembered)
                for span in spans:
                    if memory_on:
                        self.entity_memory.add(hotword_taxonomy.entity_of(span.canonical))
                info = {
                    "shortcut": True,
                    "actions": [],
                    "drops": [],
                    "term_blocked": [],
                    "term_confirmed": sorted(shortcut_confirmed),
                    "term_forced_surfaces": [],
                    "reading_evidence": [item.as_dict() for item in evidence_items],
                    "latency_ms": 0.0,
                }
                self._publish_term_verdicts(sentence_id, info)
                emit({"event": "core_name_decision", "sentence_id": sentence_id,
                      "source": text[:160], "actions": [], "drops": [],
                      "term_blocked": info["term_blocked"],
                      "term_confirmed": info["term_confirmed"],
                      "term_forced_surfaces": info["term_forced_surfaces"],
                      "shortcut": True, "latency_ms": 0.0,
                      "reading": info["reading_evidence"]})
                if len(self.core_decision_cache) > 256:
                    self.core_decision_cache.clear()
                self.core_decision_cache[key] = (text, info)
                return text, info
        self._refresh_decision_synopsis()
        self.core_decision_calls += 1
        history_pairs = [
            [str(item.get("source") or ""), str(item.get("translation") or "")]
            for item in self.translation_context[-2:]
        ]
        try:
            decision = self.core_decider.decide(
                text, list(history), spans,
                secondary_text=secondary_text, primary_only=primary_only,
                reading_evidence=evidence_items or None,
                intra_cues=bool(getattr(self.args, "core_intra_utterance_cues", True)),
                history_pairs=history_pairs,
                prior_verdicts=self.core_prior_verdicts[-4:],
                confirmed_entities=(sorted(self.entity_memory)[-8:] if memory_on else ()))
        except Exception as exc:  # noqa: BLE001 - best effort
            self.core_decision_errors += 1
            emit({"event": "warning",
                  "message": f"core name decision failed: {type(exc).__name__}: {exc}"})
            return text, {}
        if getattr(decision, "error", ""):
            self.core_decision_errors += 1
            emit({"event": "warning", "code": "decision_unavailable",
                  "message": f"core name decision error: {str(decision.error)[:200]}"})
            return text, {}
        drop_spans = []
        drop_surfaces: List[str] = []
        guarded_keeps = []
        blocked_canonicals: set = set()
        confirmed_canonicals: set = set()
        forced_surfaces: set = set()
        min_error = float(getattr(self.args, "core_decision_min_error", 0.0) or 0.0)
        for action, span in zip(decision.actions, spans):
            verdict = str(action.get("action") or "")
            core_span = span.canonical in core_name_decision.CORE_NAMES
            if verdict == "drop":
                if span.proper or (span.tier > 1 and not core_span):
                    # Proper nouns (including Tier-1 band/work names like 梦限大) and
                    # Tier 2/3 terms: never rewrite the ASR text; withhold the glossary
                    # term when veto_applies says this surface is ambiguous/ordinary.
                    if core_name_decision.veto_applies(span, action):
                        blocked_canonicals.add(span.canonical)
                    else:
                        guarded_keeps.append(span.surface)
                    continue
                if float(action.get("error_prob") or 0.0) < min_error:
                    guarded_keeps.append(span.surface)
                    continue
                # Precision guard: only a bare short-kana surface may be removed
                # from the source.  Longer/strong surfaces are often real names
                # (あられの分, 峰月律) and the Decision model is not reliable
                # enough to delete them.
                if _is_kana_only(span.surface) and len(span.surface.strip()) <= 2:
                    drop_spans.append((span.start, span.end))
                    drop_surfaces.append(span.surface)
                    blocked_canonicals.add(span.canonical)
                else:
                    guarded_keeps.append(span.surface)
                continue
            if verdict == "keep":
                if (span.tier <= 1
                        and float(action.get("identity_confidence") or 0.0)
                        >= core_name_decision.UNLOCK_MIN_CONFIDENCE):
                    forced_surfaces.add(span.surface)
                if bool(getattr(self.args, "term_memory", True)):
                    self.entity_memory.add(
                        hotword_taxonomy.entity_of(span.canonical))
                if span.candidate:
                    # Same-sentence recall-only candidate: the judge just saw
                    # the context and said keep, so it must be injectable now,
                    # not only after a later entity-memory hit.
                    confirmed_canonicals.add(span.canonical)
                if span.filler_hazard:
                    # あのん: the judge saw the context and says it is the name.
                    confirmed_canonicals.add(span.canonical)
        for action in decision.actions:
            if action.get("error"):
                continue
            self.core_prior_verdicts.append([
                str(action.get("surface") or ""),
                str(action.get("action") or ""),
                str(action.get("identity") or action.get("kind_choice") or ""),
            ])
        self.core_prior_verdicts = self.core_prior_verdicts[-8:]
        info = {
            "actions": decision.actions,
            "reading_evidence": [item.as_dict() for item in evidence_items],
            "drops": list(drop_surfaces),
            "guarded_keeps": guarded_keeps,
            "term_blocked": sorted(blocked_canonicals),
            "term_confirmed": sorted(confirmed_canonicals | remembered),
            "term_forced_surfaces": sorted(forced_surfaces),
            "latency_ms": round(decision.latency_ms, 1),
        }
        self._publish_term_verdicts(sentence_id, info)
        new_text = _strip_spans(text, drop_spans) if drop_spans else text
        if len(new_text) < max(1, int(len(text) * 0.35)):
            new_text = text
            drop_spans = []
            info["drops"] = []
        if drop_spans:
            self.core_decision_drops += len(drop_spans)
        emit({"event": "core_name_decision", "sentence_id": sentence_id,
              "source": text[:160], "actions": decision.actions,
              "drops": info["drops"],
              "term_blocked": info["term_blocked"],
              "term_confirmed": info["term_confirmed"],
              "term_forced_surfaces": info["term_forced_surfaces"],
              "latency_ms": info["latency_ms"]})
        if len(self.core_decision_cache) > 256:
            self.core_decision_cache.clear()
        self.core_decision_cache[key] = (new_text, info)
        return new_text, info

    def _publish_term_verdicts(self, sentence_id: str, info: dict) -> None:
        """Merge this sentence's judge verdicts into a sentence-scoped cache.

        Verdicts are deliberately *not* consumed by translate(): one final
        sentence can span several chunks/drafts, and every chunk must see the
        same gate.  Entries are cleared when the sentence finishes, with a
        TTL/size fallback for aborted/oversized sessions.
        """
        if not sentence_id:
            return
        lock = getattr(self, "_verdict_lock", None)
        if lock is None:
            lock = self._verdict_lock = threading.RLock()
        with lock:
            if not hasattr(self, "term_blocked"):
                self.term_blocked = {}
                self.term_confirmed = {}
                self.term_forced = {}
                self.term_verdict_touched = {}
            now = time.monotonic()
            blocked = set(info.get("term_blocked") or ())
            confirmed = set(info.get("term_confirmed") or ())
            forced = set(info.get("term_forced_surfaces") or ())
            if blocked:
                self.term_blocked.setdefault(sentence_id, set()).update(blocked)
            if confirmed:
                self.term_confirmed.setdefault(sentence_id, set()).update(confirmed)
            if forced:
                self.term_forced.setdefault(sentence_id, set()).update(forced)
            self.term_verdict_touched[sentence_id] = now
            # Hard fallback: aborted/dropped sentences and very long sessions must
            # not grow these maps forever.
            cutoff = now - 120.0
            for sid, touched in list(self.term_verdict_touched.items()):
                if touched < cutoff:
                    self._clear_term_verdicts(sid)
            while len(self.term_verdict_touched) > 256:
                oldest = min(self.term_verdict_touched, key=self.term_verdict_touched.get)
                self._clear_term_verdicts(oldest)

    def _term_verdicts(self, sentence_id: str) -> tuple:
        """Return a snapshot; unlike the old code this never consumes it."""
        if not sentence_id:
            return set(), set(), set()
        lock = getattr(self, "_verdict_lock", None)
        if lock is None:
            lock = self._verdict_lock = threading.RLock()
        with lock:
            return (set(getattr(self, "term_blocked", {}).get(sentence_id) or ()),
                    set(getattr(self, "term_confirmed", {}).get(sentence_id) or ()),
                    set(getattr(self, "term_forced", {}).get(sentence_id) or ()))

    def _clear_term_verdicts(self, sentence_id: str) -> None:
        lock = getattr(self, "_verdict_lock", None)
        if lock is None:
            lock = self._verdict_lock = threading.RLock()
        with lock:
            getattr(self, "term_blocked", {}).pop(sentence_id, None)
            getattr(self, "term_confirmed", {}).pop(sentence_id, None)
            getattr(self, "term_forced", {}).pop(sentence_id, None)
            getattr(self, "term_verdict_touched", {}).pop(sentence_id, None)

    def _refresh_decision_synopsis(self) -> None:
        """Give the judge the static background plus a rolling topic digest.

        Judge only: the ASR ``input.context`` stays untouched (bench evidence
        says session-level ASR context lowers name recall).
        """
        if self.core_decider is None:
            return
        base = getattr(self, "decision_synopsis_base", self.synopsis)
        if not bool(getattr(self.args, "core_rolling_summary", True)):
            self.core_decider.synopsis = base
            return
        digest = compose_rolling_summary(
            self.rolling_summary, time.monotonic(),
            float(getattr(self.args, "rolling_summary_minutes", 5.0)) * 60.0,
            int(getattr(self.args, "rolling_summary_max_chars", 300)))
        static = str(getattr(self, "decision_synopsis_static", ""))[:150]
        combined = (static + ("\n【最近话题】" + digest if digest else "")).strip()
        # build_state only keeps the first 300 chars of synopsis; the full
        # static background travels in the decider's background attribute.
        self.core_decider.synopsis = (combined or base)[:300]

    def _apply_dual_asr(self, text: str, begin: float, end: float) -> tuple:
        """Compare the biased final with the unbiased stream's overlap.

        Only called for finals containing a hotword surface; waits at most
        ``--dual-asr-wait-ms`` for the secondary final.  Returns the text to
        translate and a small metadata dict.
        """
        if self.secondary_asr is None or not self.hotword_config:
            return text, {}
        surfaces = sorted(set(self.hotword_config.asr_terms()))
        if not any(surface and surface in text for surface in surfaces):
            return text, {}
        self.dual_asr_checks += 1
        primary = asr_consensus.Hypothesis(text=text, begin=begin, end=end,
                                           engine="primary")
        timeout = float(getattr(self.args, "dual_asr_wait_ms", 800.0))
        matched = self.secondary_asr.wait_for_hypotheses(primary, timeout)
        if not matched:
            hits = self.secondary_asr.hypotheses()
            return text, {
                "dual_asr": "no_secondary",
                "secondary_count": len(hits),
                "secondary_last": [(round(item.begin, 1), round(item.end, 1))
                                   for item in hits[-3:]],
                "primary_span": [round(begin, 1), round(end, 1)],
            }
        consensus = asr_consensus.consensus_for(
            primary, matched, surfaces,
            prefer_secondary_on_conflict=bool(
                getattr(self.args, "dual_asr_prefer_secondary", True)))
        info = {
            "dual_asr": consensus.reason,
            "primary_only": consensus.primary_only[:8],
            "secondary_only": consensus.secondary_only[:8],
            "agreed": consensus.agreed[:8],
            "secondary_text": consensus.secondary_text[:240],
        }
        emit({"event": "dual_asr", "sentence_id": str(begin),
              "reason": consensus.reason,
              "primary_only": consensus.primary_only[:8],
              "secondary_only": consensus.secondary_only[:8],
              "agreed": consensus.agreed[:8],
              "primary": text[:160],
              "secondary": consensus.secondary_text[:160]})
        if consensus.source and consensus.source != text:
            # Only let an unbiased conflicting transcript replace the primary when
            # every unsupported surface is a short kana word (ゆの/ユノ-style).
            # Strong names (kanji/katakana/full/long kana) are kept: the unbiased
            # stream can miss real names, and blind replacement costs recall.
            weak_only = bool(consensus.primary_only) and all(
                _is_kana_only(surface) and len(surface.strip()) <= 2
                for surface in consensus.primary_only)
            if weak_only:
                self.dual_asr_corrections += 1
                return consensus.source, info
            info["dual_asr"] = "strong_conflict_kept_primary"
            return text, info
        return text, info

    # -- clause-chunk pipeline ------------------------------------------------
    def _chunk_state(self, sentence_id: str) -> chunk_committer.ChunkCommitter:
        state = self.chunk_states.get(sentence_id)
        if state is None:
            state = chunk_committer.ChunkCommitter(
                min_seconds=float(getattr(self.args, "chunk_min_seconds", 4.5)),
                target_seconds=float(getattr(self.args, "chunk_target_seconds", 7.5)),
                min_chars=int(getattr(self.args, "chunk_min_chars", 8)),
                check_interval=float(getattr(self.args, "chunk_check_interval", 2.0)),
                stable_seconds=float(getattr(self.args, "chunk_stable_seconds", 0.8)),
                max_drafts=int(getattr(self.args, "chunk_max_drafts", 2)),
            )
            state.reset(sentence_id, time.monotonic())
            self.chunk_states[sentence_id] = state
        return state

    def _enqueue_chunk(self, job: Dict[str, object], *, drop_old: bool = True) -> None:
        kind = str(job.get("kind") or "")
        priority = 0 if kind in {"boundary", "flush"} else 1
        lock = getattr(self, "_chunk_lock", None)
        if lock is None:
            lock = self._chunk_lock = threading.RLock()
        with lock:
            self.chunk_seq += 1
            item = (priority, self.chunk_seq, job)
        try:
            self.chunk_queue.put_nowait(item)
            return
        except queue.Full:
            pass
        # Never evict a priority-0 flush/boundary job to make room for a draft.
        if priority > 0:
            return
        if drop_old:
            # Drain items, discard low-priority drafts first, keep flushes/boundaries.
            kept = []
            dropped_draft = False
            while True:
                try:
                    existing = self.chunk_queue.get_nowait()
                    self.chunk_queue.task_done()
                except queue.Empty:
                    break
                if not dropped_draft and existing[0] > 0:
                    dropped_draft = True
                    continue
                kept.append(existing)
            for existing in kept:
                try:
                    self.chunk_queue.put_nowait(existing)
                except queue.Full:
                    break
        try:
            self.chunk_queue.put(item, timeout=2.0 if kind == "flush" else 0.1)
        except queue.Full:
            pass

    def _handle_chunk_result(self, result: Dict[str, object], final: bool) -> None:
        sentence_id = str(result["sentence_id"])
        text = str(result.get("source") or "")
        state = self._chunk_state(sentence_id)
        now = time.monotonic()
        if final:
            self.seen_sentences.add(sentence_id)
            with self.final_lock:
                self.finalizing.add(sentence_id)
            self.draft_state.pop(sentence_id, None)
            self._enqueue_chunk({
                "kind": "flush", "sentence_id": sentence_id,
                "text": text, "begin_time": result.get("begin_time"),
                "end_time": result.get("end_time"),
            })
            return
        request = state.feed(text, now)
        if request is not None:
            self._enqueue_chunk({"kind": "boundary", "sentence_id": sentence_id,
                                 "request": request})
        draft = state.draft_request(
            now,
            after_seconds=float(getattr(self.args, "chunk_draft_after", 4.0)),
            interval=float(getattr(self.args, "chunk_draft_interval", 4.0)),
            min_chars=int(getattr(self.args, "chunk_min_chars", 8)),
        )
        if draft is not None:
            self._enqueue_chunk({"kind": "draft", "sentence_id": sentence_id,
                                 "draft": draft})

    def _chunk_emit(self, sentence_id: str, chunk_index: int, source: str,
                    translation: str, *, final: bool,
                    begin_time=None, end_time=None) -> None:
        emit({
            "event": "chunk_result", "sentence_id": sentence_id,
            "chunk_index": int(chunk_index), "source": str(source),
            "translation": str(translation), "chunk_final": bool(final),
            "draft": not bool(final), "begin_time": begin_time,
            "end_time": end_time,
        })

    def _emit_sentence_state(self, state: chunk_committer.ChunkCommitter,
                             sentence_id: str, *, final: bool,
                             begin_time=None, end_time=None) -> None:
        emit({
            "event": "sentence_state", "sentence_id": sentence_id,
            "committed": state.committed_text(),
            "live": state.draft_translation,
            "sentence_final": bool(final),
            "begin_time": begin_time, "end_time": end_time,
        })

    def _chunk_terms(self, source: str) -> List[str]:
        if self.hotword_config is None:
            return []
        try:
            terms = self.hotword_config.select_mt_terms(
                source, history=list(self.source_history[-4:]),
                honorific=bool(getattr(self.args, "mt_honorific", True)),
                kana_min=int(getattr(self.args, "mt_kana_min", 4)))
        except Exception:
            return []
        return [term.source for term in terms]

    def _translate_chunk(self, state: chunk_committer.ChunkCommitter,
                         sentence_id: str, source: str) -> str:
        history = [chunk.source for chunk in state.frozen[-2:]]
        translated = ""
        for attempt in range(1, MT_ATTEMPTS + 1):
            try:
                translated = self.translate(source, sentence_id, history=history,
                                            stream_override=False)
                break
            except urllib.error.HTTPError as exc:
                if exc.code in {400, 401, 403, 404}:
                    raise
                if attempt >= MT_ATTEMPTS:
                    raise
                time.sleep(0.25 * attempt)
            except (urllib.error.URLError, TimeoutError, socket.timeout,
                    http.client.HTTPException, OSError):
                if attempt >= MT_ATTEMPTS:
                    raise
                time.sleep(0.25 * attempt)
        if not bool(getattr(self.args, "chunk_qa", True)):
            return translated
        context = state.context_pairs(int(getattr(self.args, "chunk_context_blocks", 2)))
        ok, issue, _ = self.chunk_decider.review_translation(
            source, translated, context, self._chunk_terms(source))
        retries = max(0, int(getattr(self.args, "chunk_max_retry", 1)))
        attempt = 0
        while not ok and attempt < retries:
            attempt += 1
            self.chunk_retries += 1
            instruction = (
                "\n\n【上一版译文质检问题】" + issue
                + "\n请只修正这个问题，保持原意，不要扩写，不要新增原文没有的信息。")
            try:
                translated = self.translate(
                    source, sentence_id, history=history,
                    extra_instruction=instruction, stream_override=False)
            except Exception:
                break
            ok, issue, _ = self.chunk_decider.review_translation(
                source, translated, context, self._chunk_terms(source))
        return translated

    def _run_chunk_job(self, job: Dict[str, object]) -> None:
        sentence_id = str(job.get("sentence_id") or "")
        state = self.chunk_states.get(sentence_id)
        if state is None:
            return
        kind = str(job.get("kind") or "")
        try:
            if kind == "boundary":
                request = job.get("request")
                if not isinstance(request, chunk_committer.BoundaryRequest):
                    return
                if request.chunk_index != len(state.frozen):
                    return
                commit, reason, _ = self.chunk_decider.judge_boundary(
                    request.source, request.tail, request.context)
                if not commit:
                    state.resolve(False)
                    emit({"event": "chunk_boundary", "sentence_id": sentence_id,
                          "chunk_index": request.chunk_index, "commit": False,
                          "reason": reason})
                    return
                translation = self._translate_chunk(state, sentence_id, request.source)
                chunk = state.resolve(True, translation=translation)
                if chunk is not None:
                    self.chunk_commits += 1
                    self._chunk_emit(sentence_id, chunk.index, chunk.source,
                                     chunk.translation, final=True)
                    self._emit_sentence_state(state, sentence_id, final=False)
                    # Give the next chunk the previous chunk as MT context.
                    self.translation_context.append({
                        "source": chunk.source, "translation": chunk.translation})
                    del self.translation_context[:-8]
                    emit({"event": "chunk_boundary", "sentence_id": sentence_id,
                          "chunk_index": request.chunk_index, "commit": True,
                          "reason": reason})
            elif kind == "draft":
                draft = job.get("draft") or {}
                index = int(draft.get("chunk_index") or 0)
                if index != len(state.frozen):
                    return
                source = str(draft.get("source") or "")
                if not source:
                    return
                translated = self.translate_draft(source, sentence_id)
                if translated:
                    self.chunk_drafts += 1
                    state.set_draft_translation(translated)
                    self._chunk_emit(sentence_id, index, source, translated, final=False)
                    self._emit_sentence_state(state, sentence_id, final=False)
            elif kind == "flush":
                text = str(job.get("text") or "")
                source = state.flush_source(text)
                if not source:
                    self._emit_sentence_state(state, sentence_id, final=True,
                                              begin_time=job.get("begin_time"),
                                              end_time=job.get("end_time"))
                    with self.final_lock:
                        self.finalized.add(sentence_id)
                        self.finalizing.discard(sentence_id)
                    self.chunk_states.pop(sentence_id, None)
                    self._clear_term_verdicts(sentence_id)
                    return
                translation = self._translate_chunk(state, sentence_id, source)
                chunk = state.flush(text, translation)
                if chunk is not None:
                    self.chunk_commits += 1
                    self._chunk_emit(sentence_id, chunk.index, chunk.source,
                                     chunk.translation, final=True,
                                     begin_time=job.get("begin_time"),
                                     end_time=job.get("end_time"))
                    self._emit_sentence_state(state, sentence_id, final=True,
                                              begin_time=job.get("begin_time"),
                                              end_time=job.get("end_time"))
                    self.translation_context.append({
                        "source": chunk.source, "translation": chunk.translation})
                    del self.translation_context[:-8]
                with self.final_lock:
                    self.finalized.add(sentence_id)
                    self.finalizing.discard(sentence_id)
                if self.last_finalized is None:
                    self.last_finalized = {
                        "sentence_id": sentence_id,
                        "source": text,
                        "translation": "".join(state.frozen_translations),
                        "end_time": job.get("end_time"),
                        "begin_time": job.get("begin_time"),
                    }
                self.chunk_states.pop(sentence_id, None)
                self._clear_term_verdicts(sentence_id)
        except urllib.error.HTTPError as exc:
            self.chunk_errors += 1
            detail = ""
            try:
                detail = exc.read().decode("utf-8", errors="replace").strip()[:300]
            except Exception:
                pass
            reason = f"{self.args.mt_model} HTTP {exc.code}: {detail or exc.reason}"
            if exc.code in {400, 401, 403, 404}:
                self.mt_failures += 1
                self.mt_fatal = reason
                self.error = reason
                self.failed.set()
                self.finished.set()
                emit({"event": "fatal_error", "code": f"mt_http_{exc.code}", "message": reason})
            else:
                LOGGER.warning("chunk %s failed sentence=%s: %s", kind, sentence_id,
                               reason.replace(self.api_key, "[redacted]")[:240])
            if kind == "flush":
                self._emit_sentence_state(state, sentence_id, final=True,
                                          begin_time=job.get("begin_time"),
                                          end_time=job.get("end_time"))
                emit({"event": "translation_failed", "sentence_id": sentence_id,
                      "reason": reason[:200], "fallback": True})
                with self.final_lock:
                    self.finalized.add(sentence_id)
                    self.finalizing.discard(sentence_id)
                self.chunk_states.pop(sentence_id, None)
                self._clear_term_verdicts(sentence_id)
            elif kind == "boundary":
                try:
                    state.resolve(False)
                except Exception:
                    pass
        except Exception as exc:  # chunk failures must not kill ASR
            self.chunk_errors += 1
            reason = str(exc).replace(self.api_key, "[redacted]")[:240]
            LOGGER.warning("chunk %s failed sentence=%s: %s", kind, sentence_id, reason)
            if kind == "flush":
                self._emit_sentence_state(state, sentence_id, final=True,
                                          begin_time=job.get("begin_time"),
                                          end_time=job.get("end_time"))
                emit({"event": "translation_failed", "sentence_id": sentence_id,
                      "reason": f"{type(exc).__name__}: {reason}"[:200], "fallback": True})
                with self.final_lock:
                    self.finalized.add(sentence_id)
                    self.finalizing.discard(sentence_id)
                self.chunk_states.pop(sentence_id, None)
                self._clear_term_verdicts(sentence_id)
            elif kind == "boundary":
                try:
                    state.resolve(False)
                except Exception:
                    pass

    def _chunk_loop(self) -> None:
        while not self.chunk_stop.is_set() or not self.chunk_queue.empty():
            try:
                _, _, job = self.chunk_queue.get(timeout=0.1)
            except queue.Empty:
                continue
            try:
                self._run_chunk_job(job)
            finally:
                self.chunk_queue.task_done()

    def _chunk_tick_loop(self) -> None:
        while not self.chunk_tick_stop.is_set():
            if self.chunk_tick_stop.wait(0.5):
                break
            now = time.monotonic()
            for state in list(self.chunk_states.values()):
                request = state.tick(now)
                if request is not None:
                    self._enqueue_chunk({"kind": "boundary",
                                         "sentence_id": request.sentence_id,
                                         "request": request})
                draft = state.draft_request(
                    now,
                    after_seconds=float(getattr(self.args, "chunk_draft_after", 4.0)),
                    interval=float(getattr(self.args, "chunk_draft_interval", 4.0)),
                    min_chars=int(getattr(self.args, "chunk_min_chars", 8)),
                )
                if draft is not None:
                    self._enqueue_chunk({"kind": "draft",
                                         "sentence_id": request.sentence_id if request else
                                         state.sentence_id,
                                         "draft": draft})

    def _emit_result(self, message: Dict[str, object]) -> None:
        payload = message.get("payload") or {}
        output = payload.get("output") or {}
        usage = payload.get("usage") or output.get("usage") or {}
        if usage.get("duration"):
            self.asr_duration = max(self.asr_duration, float(usage["duration"]))
        if usage.get("input_tokens"):
            self.asr_input_tokens = max(getattr(self, "asr_input_tokens", 0), int(usage["input_tokens"]))
        if usage.get("output_tokens"):
            self.asr_output_tokens = max(getattr(self, "asr_output_tokens", 0), int(usage["output_tokens"]))
        sentence = output.get("sentence") or {}
        if sentence.get("heartbeat"):
            return
        text = str(sentence.get("text") or "").strip()
        if not text:
            return
        now_result = time.monotonic()
        self.last_result_monotonic = now_result
        self.last_real_result_monotonic = now_result
        try:
            end_time = float(sentence.get("end_time") or 0)
        except (TypeError, ValueError):
            end_time = 0.0
        if end_time > 0:
            absolute_end = self.stream_start_ms + end_time
            self.last_result_end_ms = max(self.last_result_end_ms, absolute_end)
        if self.probation:
            return
        sentence_id = str(sentence.get("begin_time", len(self.seen_sentences)))
        if self.stream_epoch:
            sentence_id = f"r{self.stream_epoch}-{sentence_id}"
        final = bool(sentence.get("sentence_end"))
        if final and sentence_id in self.seen_sentences:
            return
        begin_time = sentence.get("begin_time")
        try:
            begin_float = float(begin_time or 0.0)
            end_float = float(sentence.get("end_time") or 0.0)
        except (TypeError, ValueError):
            begin_float = end_float = 0.0
        dual_info: Dict[str, object] = {}
        if final and self.secondary_asr is not None:
            text, dual_info = self._apply_dual_asr(text, begin_float, end_float)
        core_info: Dict[str, object] = {}
        if final and self.core_decider is not None:
            secondary_text = str(dual_info.get("secondary_text") or "")
            primary_only = tuple(dual_info.get("primary_only") or ())
            text, core_info = self._apply_core_decision(
                text, sentence_id, secondary_text=secondary_text,
                primary_only=primary_only)
        history: List[str] = []
        if final:
            # Snapshot the previous finals before this one is appended; the MT
            # prompt uses them to resolve bare-name ambiguity.
            history = list(self.source_history[-4:])
            self.source_history.append(text)
            del self.source_history[:-8]
            if bool(getattr(self.args, "core_rolling_summary", True)):
                self.rolling_summary.append((time.monotonic(), text))
                del self.rolling_summary[:-200]
        result = {
            "event": "result", "sentence_id": sentence_id, "source": text,
            "source_final": final, "begin_time": begin_time,
            "end_time": sentence.get("end_time"),
        }
        if dual_info:
            result["dual_asr"] = dual_info
        if core_info:
            result["core_decision"] = core_info
        emit(result)
        if self.chunk_decider is not None:
            self._handle_chunk_result(result, final)
            return
        if final:
            self.seen_sentences.add(sentence_id)
            with self.final_lock:
                self.finalizing.add(sentence_id)
            self.draft_state.pop(sentence_id, None)
            if self.args.translation_enabled:
                try:
                    queued = dict(result)
                    queued["_history"] = history
                    self.pending.put_nowait(queued)
                    self.translation_queued += 1
                    emit({"event": "translation_queued", "sentence_id": sentence_id})
                except queue.Full:
                    self._translation_failed(result, "Translation queue full; showing original text.")
        else:
            self._maybe_draft(sentence_id, text)

    def translate(self, text: str, sentence_id: str = "",
                  history: Optional[List[str]] = None,
                  extra_instruction: str = "",
                  stream_override: Optional[bool] = None,
                  no_context: bool = False,
                  _skip_guards: bool = False) -> str:
        if getattr(self.args, "correct_names", False) and self.hotword_config:
            text = self.hotword_config.correct_kana_surfaces(text)
        recent = list(history) if history is not None else list(self.source_history[-4:])
        blocked, confirmed, forced = self._term_verdicts(sentence_id)
        # User-authorized hard in-domain reading rule: keep the source subtitle
        # as ASR wrote it, but make sure MT sees 夢限大 / 夢限大MewType unless
        # the Decision layer explicitly blocked it for this sentence.
        allow_hard_readings = not bool(blocked & {"梦限大", "梦限大MewType"})
        if allow_hard_readings:
            text = hotwords.rewrite_hard_readings(text)
        terms = (self.hotword_config.select_mt_terms(
                     text, history=recent,
                     honorific=bool(getattr(self.args, "mt_honorific", True)),
                     kana_min=int(getattr(self.args, "mt_kana_min", 4)),
                     confirmed=confirmed, confirmed_surfaces=forced,
                     blocked=blocked)
                 if self.hotword_config else [])
        if blocked and terms:
            terms = [term for term in terms if term.target not in blocked]
        if terms:
            emit({
                "event": "hotword_hit",
                "sentence_id": sentence_id,
                "source": text[:120],
                "terms": [{"source": term.source, "target": term.target} for term in terms],
            })
        if terms and getattr(self.args, "mt_drop_aliases", False):
            alias_sources = {term.source for term in self.hotword_config.aliases}
            terms = [term for term in terms if term.source not in alias_sources]
        if terms and getattr(self.args, "mt_min_chars", 0):
            terms = [term for term in terms if len(term.source) >= self.args.mt_min_chars]
        if terms and self.precision_hotwords:
            terms = [term for term in terms
                     if term.source not in PRECISION_DROP_ALIASES]
        decision_note = ""
        if (self.legacy_name_decision
                and self.decision_client is not None
                and not no_context and not _skip_guards):
            terms, decision_note = self._apply_name_decision(text, terms)
            if decision_note:
                extra_instruction = str(extra_instruction or "") + decision_note
        style = getattr(self.args, "mt_style", "natural")
        mode = getattr(self.args, "mt_mode", "force")
        if mode == "background" and self.hotword_config:
            background_pairs = "; ".join(
                f"{term.source}=>{term.target}" for term in self.hotword_config.mt_terms()[:200])
            system_prompt = hotwords.build_system_prompt(
                "reference", [], self.args.source_language, self.args.target_language, style)
            system_prompt += f"\nKnown name translations in this stream: {background_pairs}"
        else:
            system_prompt = hotwords.build_system_prompt(
                mode, terms, self.args.source_language, self.args.target_language, style)
        if self.background_context:
            system_prompt += (
                "\n\n【直播背景（只用于理解语境与名字关系，不要翻译进字幕）】\n"
                + self.background_context
                + "\n【背景使用规则】背景只帮助理解人物关系；不要因为背景里出现某个名字，"
                  "就把原文没有出现的人名/专有名词加进译文。"
            )
        if extra_instruction:
            system_prompt += extra_instruction
        context_units = max(0, int(getattr(self.args, "context_units", 2)))
        if no_context:
            context = []
        elif context_units:
            # Every sentence gets the last N finalized units, not only shorts.
            context = [dict(item) for item in self.translation_context[-context_units:]]
        else:
            context = []
            context_turns = max(0, int(getattr(self.args, "context_turns", 0)))
            if context_turns:
                context = [dict(item) for item in self.translation_context[-context_turns:]]
            short_limit = max(0, int(getattr(self.args, "short_context_chars", 0)))
            if not context and short_limit and len(text) <= short_limit:
                short_turns = max(1, int(getattr(self.args, "short_context_turns", 1)))
                context = [dict(item) for item in self.translation_context[-short_turns:]]
                system_prompt += subtitle_units.SHORT_CONTEXT_SUFFIX
        if context:
            if str(getattr(self.args, "context_format", "tags")) == "tags":
                system_prompt += subtitle_units.CONTEXT_TAG_INSTRUCTION
                user_content = subtitle_units.build_tagged_user_content(context, text)
            else:
                user_content = json.dumps(
                    {"previous_subtitles": context, "current_text": text}, ensure_ascii=False
                )
        else:
            # A bare subtitle is a few tokens cheaper than a JSON wrapper and
            # works with the same system prompt.
            user_content = text
        if str(self.args.mt_model).startswith("qwen-mt-"):
            # Qwen-MT is the cheap dedicated translation model.  It takes the
            # DashScope translation_options payload, not a chat system prompt,
            # and does not stream.
            body = {
                "model": self.args.mt_model,
                "messages": [{"role": "user", "content": text}],
                "translation_options": {
                    "source_lang": self.args.source_language,
                    "target_lang": self.args.target_language,
                },
            }
            if terms:
                body["translation_options"]["terms"] = [
                    {"source": term.source, "target": term.target} for term in terms
                ]
            streaming = False
        else:
            body = {
                "model": self.args.mt_model,
                "enable_thinking": False,
                "temperature": 0.2,
                "max_tokens": 1024,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_content},
                ],
            }
            streaming = (bool(getattr(self.args, "stream_translation", True))
                         if stream_override is None else bool(stream_override))
            if streaming:
                body["stream"] = True
                body["stream_options"] = {"include_usage": True}
        request = urllib.request.Request(
            self.translation_url,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
            method="POST",
        )
        self.mt_requests += 1
        started = time.monotonic()
        if not streaming:
            with urllib.request.urlopen(request, timeout=MT_TIMEOUT, context=self.ssl_context) as response:
                data = json.loads(response.read())
            usage = data.get("usage") or {}
            self.input_tokens += int(usage.get("prompt_tokens") or 0)
            self.output_tokens += int(usage.get("completion_tokens") or 0)
            emit({"event": "translation_usage", "model": self.args.mt_model,
                  "request_id": data.get("id"), "usage": usage,
                  "latency_ms": round((time.monotonic() - started) * 1000)})
            translated = str(data["choices"][0]["message"]["content"] or "").strip()
            if not translated:
                raise RuntimeError(f"{self.args.mt_model} returned empty translation.")
            if data["choices"][0].get("finish_reason") == "length":
                raise RuntimeError(f"{self.args.mt_model} output was truncated; showing original text.")
            if self.hotword_config:
                translated = self.hotword_config.postprocess(
                    translated, allow_hard_readings=allow_hard_readings)
            if _skip_guards:
                return translated
            translated = self._guard_context_bleed(
                text, translated, context, history, sentence_id)
            translated = self._guard_name_consistency(
                text, translated, terms, sentence_id, history)
            result = self._guard_name_precision(translated, text, context, sentence_id, history)
            if self.precision_hotwords:
                result = self._precision_name_cleanup(result)
            return result

        # Streaming: publish the first characters as soon as the model emits
        # them, so the overlay shows Chinese before the full sentence is done.
        # Use http.client directly: urllib's response object buffers SSE lines
        # until the connection closes on Python 3.10 (the frozen backend).
        content: List[str] = []
        usage: Dict[str, object] = {}
        finish_reason = ""
        request_id = ""
        last_emit = 0.0
        split = urlsplit(self.translation_url)
        connection = http.client.HTTPSConnection(
            split.hostname, split.port or 443, timeout=MT_TIMEOUT, context=self.ssl_context
        )
        try:
            connection.request(
                "POST",
                split.path or "/",
                body=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                    "Accept": "text/event-stream",
                },
            )
            response = connection.getresponse()
            if response.status >= 400:
                detail = response.read(65536)
                raise urllib.error.HTTPError(
                    self.translation_url, response.status, response.reason,
                    response.getheaders(), io.BytesIO(detail),
                )
            while True:
                raw = response.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                try:
                    chunk = json.loads(payload)
                except json.JSONDecodeError:
                    continue
                request_id = str(chunk.get("id") or request_id)
                if chunk.get("usage"):
                    usage = chunk["usage"]
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                choice = choices[0]
                if choice.get("finish_reason"):
                    finish_reason = str(choice["finish_reason"])
                delta = (choice.get("delta") or {}).get("content") or ""
                if not delta:
                    continue
                content.append(delta)
                now = time.monotonic()
                if now - last_emit >= float(getattr(self.args, "stream_min_interval", 0.06)):
                    emit({
                        "event": "result", "sentence_id": sentence_id,
                        "translation": "".join(content),
                        "translation_final": False, "streaming": True,
                    })
                    last_emit = now
        except Exception as exc:
            partial = "".join(content).strip()
            if partial:
                raise runtime_safety.PartialTranslation(partial) from exc
            raise
        finally:
            connection.close()
        latency_ms = round((time.monotonic() - started) * 1000)
        self.input_tokens += int(usage.get("prompt_tokens") or 0)
        self.output_tokens += int(usage.get("completion_tokens") or 0)
        emit({"event": "translation_usage", "model": self.args.mt_model,
              "request_id": request_id, "usage": usage, "latency_ms": latency_ms})
        translated = "".join(content).strip()
        if not translated:
            raise RuntimeError(f"{self.args.mt_model} returned empty translation.")
        if finish_reason == "length":
            raise RuntimeError(f"{self.args.mt_model} output was truncated; showing original text.")
        if self.hotword_config:
            translated = self.hotword_config.postprocess(
                translated, allow_hard_readings=allow_hard_readings)
        if _skip_guards:
            return translated
        translated = self._guard_context_bleed(
            text, translated, context, history, sentence_id)
        translated = self._guard_name_consistency(
            text, translated, terms, sentence_id, history)
        return self._guard_name_precision(translated, text, context, sentence_id, history)

    def _guard_context_bleed(self, source: str, translated: str, context,
                             history: Optional[List[str]], sentence_id: str) -> str:
        """Retry without context when the output copied/merged earlier lines.

        The 2026-11 full v0.3 A/B showed the meaning dimension dropping because
        the model sometimes folded ``previous_subtitles`` into the current
        subtitle.  One no-context retry recovers that case; it only fires for a
        small fraction of sentences.
        """
        if not context or not bool(getattr(self.args, "context_bleed_guard", True)):
            return translated
        reason = subtitle_units.context_bleed_reason(
            source, translated,
            [item.get("translation", "") for item in context])
        if not reason:
            return translated
        self.context_bleed_retries += 1
        emit({"event": "context_bleed", "sentence_id": sentence_id,
              "reason": reason, "source": str(source)[:120]})
        try:
            retried = self.translate(source, sentence_id, history, no_context=True,
                                     stream_override=False)
        except Exception as exc:  # retry is best-effort
            LOGGER.warning("context bleed retry failed: %s",
                           str(exc).replace(self.api_key, "[redacted]")[:160])
            retried = ""
        if retried and not subtitle_units.contains_kana(retried):
            return retried
        self.context_bleed_fallbacks += 1
        return translated

    def _guard_name_consistency(self, source: str, translated: str, terms,
                                sentence_id: str, history: Optional[List[str]]) -> str:
        """Retry once when an injected glossary name is missing from the output.

        Bad transliterations (阿拉蕾 -> 阿霰) and dropped cast names were visible
        in the full v0.3 losses; the glossary already knows the spelling, so one
        retry that lists the required targets is cheap and safe.
        """
        if not terms or not bool(getattr(self.args, "name_guard", True)):
            return translated
        missing = [term for term in terms
                   if str(term.target or "").strip()
                   and str(term.target) not in translated]
        if not missing:
            return translated
        self.name_guard_retries += 1
        emit({"event": "name_guard", "sentence_id": sentence_id,
              "missing": [{"source": term.source, "target": term.target}
                          for term in missing[:8]],
              "source": str(source)[:120]})
        instruction = ("\n译名必须使用以下写法（原文确实出现了这些名字）："
                       + "; ".join(f"{term.source}=>{term.target}" for term in missing))
        try:
            retried = self.translate(source, sentence_id, history,
                                     extra_instruction=instruction, _skip_guards=True)
        except Exception as exc:  # best-effort guard
            LOGGER.warning("name guard retry failed: %s",
                           str(exc).replace(self.api_key, "[redacted]")[:160])
            retried = ""
        if (retried
                and all(str(term.target) in retried for term in missing)
                and not subtitle_units.contains_kana(retried)):
            return retried
        self.name_guard_fallbacks += 1
        return translated

    def _core_name_profiles(self) -> list:
        """Decision-API profiles for the five core cast names."""
        target_sources = {}
        for term in list(self.hotword_config.pairs) + list(self.hotword_config.aliases):
            target = str(term.target or "").strip()
            surface = str(term.source or "").strip()
            if target in hotwords.CORE_TARGETS and surface:
                target_sources.setdefault(target, set()).add(surface)
        profiles = []
        for target in hotwords.CORE_TARGETS:
            seen = set()
            surfaces = []
            for surface in (list(target_sources.get(target, set()))
                            + list(self._CORE_NAME_READINGS.get(target, ()))):
                if surface and surface not in seen:
                    seen.add(surface)
                    surfaces.append(surface)
            if surfaces:
                profiles.append(name_decision.NameProfile(
                    target, tuple(surfaces), "梦限大MewType成员"))
        return profiles

    def _apply_name_decision(self, text: str, terms):
        """Ask the Decision API which core names the current sentence mentions.

        Only candidate names with a surface/reading in the current sentence or
        the recent subtitles are queried.  Forbidden names are removed from the
        MT glossary block and an explicit "do not add" instruction is appended;
        a transport error falls back to the existing rule-based gating.
        """
        if self.decision_client is None or not self.hotword_config:
            return terms, ""
        profiles = self._core_name_profiles()
        recent = [dict(item) for item in self.translation_context[-2:]]
        mode = str(getattr(self.args, "decision_context", "ja"))
        if mode == "ja":
            recent = [{"source": item.get("source", ""), "translation": ""}
                      for item in recent]
        elif mode == "zh":
            recent = [{"source": "", "translation": item.get("translation", "")}
                      for item in recent]
        candidates = [
            profile for profile in profiles
            if profile.matches(text)
            or any(profile.matches(item.get("source", ""))
                   or profile.matches(item.get("translation", "")) for item in recent)
        ]
        if not candidates:
            return terms, ""
        folded = text.casefold()
        span_surfaces: Dict[str, str] = {}
        for profile in candidates:
            for surface in profile.surfaces:
                if surface.casefold() in folded:
                    span_surfaces[profile.target] = surface
                    break
        decision = self.decision_client.decide(
            self.synopsis, recent, text, candidates, span_surfaces=span_surfaces)
        self.decision_calls += 1
        self.decision_latency_ms += decision.latency_ms
        emit({"event": "name_decision", "source": str(text)[:120],
              "probabilities": {name: round(p, 3)
                                for name, p in decision.probabilities.items()},
              "allowed": decision.allowed, "forbidden": decision.forbidden,
              "uncertain": decision.uncertain,
              "latency_ms": round(decision.latency_ms, 1)})
        if decision.error:
            self.decision_fallbacks += 1
            return terms, ""
        forbidden = set(decision.forbidden)
        allowed = set(decision.allowed)
        self.decision_allowed += len(allowed)
        self.decision_forbidden += len(forbidden)
        kept = [term for term in terms if str(term.target).strip() not in forbidden]
        notes = []
        if forbidden:
            notes.append("当前句原文没有出现这些名字，译文里不要出现或补充："
                         + "、".join(sorted(forbidden)) + "。")
        if allowed:
            notes.append("当前句提到/可能提到：" + "、".join(sorted(allowed))
                         + "；若译文需要称呼，使用这些写法。")
        return kept, ("\n" + "".join(notes)) if notes else ""

    _NAME_COMPOUNDS_ZH = ("旋律", "法律", "规律", "自律", "律动", "音律", "律政", "律子")
    _CORE_NAME_READINGS = {
        "律": ("律", "りつ", "りっ", "リツ", "リッ", "りっちゃん", "リッシー", "峰月律"),
        "由乃": ("由乃", "ゆの", "ユノ", "ゆのちゃん", "ユノちゃん", "ゆのち", "ユノち"),
        "野乃花": ("野乃花", "ののか", "ノノカ", "ののちゃん", "ノノちゃん"),
        "阿拉蕾": ("阿拉蕾", "あられ", "アラレ"),
        "都子": ("都子", "みやこ", "ミヤコ", "みやこちゃん", "宮古"),
    }

    def _guard_name_precision(self, translated: str, source: str, context,
                              sentence_id: str, history: Optional[List[str]]) -> str:
        """Remove context-induced inserts of the five cast names.

        The user-visible failure is a line that says 由乃/律/野乃花/阿拉蕾/都子
        although the speaker never mentioned that person.  We prefer precision
        over recall here: if the current ASR source has no plausible surface or
        reading for one of the five names, retry once *without context* and with
        an explicit "do not add this name" instruction.  Ordinary Chinese words
        such as 旋律/法律 do not trigger it, and source-supported names (even
        when ASR wrote a bare kana reading) are kept.
        """
        if (not self.hotword_config
                or not bool(getattr(self.args, "name_precision_guard", True))):
            return translated
        source = str(source or "").strip()
        if len(source) < 2 or str(sentence_id).startswith("pf"):
            return translated
        terms = list(self.hotword_config.pairs) + list(self.hotword_config.aliases)
        target_sources: Dict[str, set] = {}
        for term in terms:
            target = str(term.target or "").strip()
            surface = str(term.source or "").strip()
            if surface:
                target_sources.setdefault(target, set()).add(surface.casefold())
        # Every glossary target whose source surface occurs in this sentence is
        # considered supported; a longer supported name also supports its core
        # substring (峰月律 keeps 律 legitimate, 千石由乃 keeps 由乃).
        supported_targets = {target for target, surfaces in target_sources.items()
                             if any(surface in source.casefold() for surface in surfaces)}
        supported_targets |= {target for target in supported_targets
                              if any(target in other for other in supported_targets)}
        folded_source = source.casefold()
        unsupported: List[str] = []
        for target in hotwords.CORE_TARGETS:
            if target not in translated:
                continue
            if target in source:
                continue
            if any(reading in folded_source for reading in self._CORE_NAME_READINGS.get(target, ())):
                continue
            if any(target in other or other in target for other in supported_targets):
                continue
            if len(target) == 1:
                remainder = translated
                for word in self._NAME_COMPOUNDS_ZH:
                    remainder = remainder.replace(word, "")
                if target not in remainder:
                    continue
            unsupported.append(target)
        if not unsupported:
            return translated
        self.name_precision_retries += 1
        emit({"event": "name_precision_guard", "sentence_id": sentence_id,
              "unsupported": unsupported[:8], "source": source[:120]})
        instruction = ("\n当前句原文没有出现这些名字，译文里不要出现或补充："
                       + "、".join(unsupported))
        try:
            retried = self.translate(source, sentence_id, history,
                                     extra_instruction=instruction,
                                     no_context=True, _skip_guards=True)
        except Exception as exc:  # best-effort guard
            LOGGER.warning("name precision retry failed: %s",
                           str(exc).replace(self.api_key, "[redacted]")[:160])
            retried = ""
        if (retried
                and not any(target in retried for target in unsupported)
                and not subtitle_units.contains_kana(retried)):
            return retried
        self.name_precision_fallbacks += 1
        return translated

    # --- context / joint refine / kana guard helpers -----------------------
    def _remember_translation(self, source: str, translation: str) -> None:
        self.translation_context.append(
            {"source": str(source)[:240], "translation": str(translation)[:240]})
        del self.translation_context[:-12]

    def _update_translation(self, sentence_id: str, source: str, translation: str) -> None:
        for item in reversed(self.translation_context):
            if item.get("source") == str(source)[:240]:
                item["translation"] = str(translation)[:240]
                return
        if self.last_finalized and self.last_finalized.get("sentence_id") == sentence_id:
            self.last_finalized["translation"] = translation

    def _record_final(self, sentence_id: str, source: str, translation: str,
                      end_time: object, begin_time: object = None) -> None:
        self.last_finalized = {
            "sentence_id": sentence_id,
            "source": str(source),
            "translation": str(translation),
            "begin_time": begin_time,
            "end_time": end_time,
        }
        # Non-chunk finals consume the term verdicts exactly once, here.
        self._clear_term_verdicts(sentence_id)

    def translate_joint(self, previous_source: str, current_source: str,
                        sentence_id: str = "",
                        history: Optional[List[str]] = None) -> Optional[tuple]:
        """Translate a pause-split pair together; returns (prev, current) or None."""
        combined = hotwords.rewrite_hard_readings(f"{previous_source}\n{current_source}")
        recent = list(history) if history is not None else list(self.source_history[-4:])
        terms = (self.hotword_config.select_mt_terms(
                     combined, history=recent,
                     honorific=bool(getattr(self.args, "mt_honorific", True)),
                     kana_min=int(getattr(self.args, "mt_kana_min", 4)))
                 if self.hotword_config else [])
        if terms:
            emit({
                "event": "hotword_hit",
                "sentence_id": sentence_id,
                "source": combined[:120],
                "joint": True,
                "terms": [{"source": term.source, "target": term.target} for term in terms],
            })
        style = getattr(self.args, "mt_style", "natural")
        mode = getattr(self.args, "mt_mode", "force")
        system_prompt = hotwords.build_system_prompt(
            mode, terms, self.args.source_language, self.args.target_language, style)
        system_prompt = subtitle_units.build_joint_system_prompt(system_prompt)
        if self.background_context:
            system_prompt += (
                "\n\n【直播背景（只用于理解语境与名字关系，不要翻译进字幕）】\n"
                + self.background_context
                + "\n【背景使用规则】背景只帮助理解人物关系；不要因为背景里出现某个名字，"
                  "就把原文没有出现的人名/专有名词加进译文。"
            )
        body = {
            "model": str(getattr(self.args, "joint_mt_model", "") or self.args.mt_model),
            "enable_thinking": False,
            "temperature": 0.2,
            "max_tokens": 300,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user",
                 "content": subtitle_units.build_joint_user_content(previous_source, current_source)},
            ],
        }
        request = urllib.request.Request(
            self.translation_url,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
            method="POST",
        )
        self.mt_requests += 1
        started = time.monotonic()
        try:
            with urllib.request.urlopen(request, timeout=MT_TIMEOUT, context=self.ssl_context) as response:
                data = json.loads(response.read())
        except Exception as exc:  # joint refine is best-effort
            LOGGER.warning("joint refine skipped: %s", str(exc).replace(self.api_key, "[redacted]")[:200])
            return None
        usage = data.get("usage") or {}
        self.input_tokens += int(usage.get("prompt_tokens") or 0)
        self.output_tokens += int(usage.get("completion_tokens") or 0)
        emit({"event": "translation_usage", "model": self.args.mt_model,
              "request_id": data.get("id"), "usage": usage, "joint": True,
              "latency_ms": round((time.monotonic() - started) * 1000)})
        if data.get("choices") and data["choices"][0].get("finish_reason") == "length":
            return None
        raw = str(data["choices"][0]["message"]["content"] or "").strip()
        pair = subtitle_units.parse_joint_output(raw)
        if pair is None:
            return None
        left, right = pair
        if self.hotword_config:
            left = self.hotword_config.postprocess(left)
            right = self.hotword_config.postprocess(right)
        if not left or not right:
            return None
        return left, right

    def _joint_pair(self, result: Dict[str, object],
                    history: Optional[List[str]] = None) -> Optional[tuple]:
        """Joint-refine the previous + current sentence when they are one clause.

        Returns (previous_meta, previous_translation, current_translation) or
        None.  Counters/events are recorded here so the caller stays simple.
        """
        if not bool(getattr(self.args, "joint_refine", True)):
            return None
        previous = self.last_finalized
        if not previous:
            return None
        prev_id = str(previous.get("sentence_id") or "")
        source = str(result.get("source") or "")
        if not prev_id or not source or prev_id == str(result.get("sentence_id") or ""):
            return None
        with self.final_lock:
            if prev_id not in self.finalized:
                return None
        if not subtitle_units.should_joint_refine(
                str(previous.get("source") or ""), previous.get("end_time"),
                result.get("begin_time"), source,
                max_gap_ms=int(getattr(self.args, "joint_max_gap_ms", 1200)),
                max_chars=int(getattr(self.args, "joint_max_chars", 80))):
            return None
        self.joint_requests += 1
        pair = self.translate_joint(
            str(previous.get("source") or ""), source,
            str(result.get("sentence_id") or ""), history)
        if pair is None or subtitle_units.contains_kana(pair[0]) or subtitle_units.contains_kana(pair[1]):
            self.joint_fallback += 1
            emit({"event": "joint_refine",
                  "sentence_id": result.get("sentence_id"),
                  "previous_sentence_id": prev_id,
                  "ok": False, "fallback": True})
            return None
        self.joint_ok += 1
        emit({"event": "joint_refine",
              "sentence_id": result.get("sentence_id"),
              "previous_sentence_id": prev_id,
              "ok": True, "gap_ms": _safe_float(result.get("begin_time")) - _safe_float(previous.get("end_time")),
              "translation": pair[1], "previous_translation": pair[0]})
        return previous, pair[0], pair[1]

    def _apply_kana_guard(self, source: str, sentence_id: str, translated: str,
                          history: Optional[List[str]] = None) -> str:
        """Keep kana out of final subtitles: retry once, then draft/placeholder."""
        if not subtitle_units.contains_kana(translated):
            return translated
        self.kana_retries += 1
        retried = ""
        try:
            retried = self.translate(source, sentence_id, history,
                                     extra_instruction=subtitle_units.NO_KANA_INSTRUCTION,
                                     stream_override=False)
        except Exception as exc:
            LOGGER.warning("kana retry failed: %s", str(exc).replace(self.api_key, "[redacted]")[:160])
        if retried and not subtitle_units.contains_kana(retried):
            return retried
        draft = self.draft_cache.pop(sentence_id, "")
        self.kana_leaks += 1
        if draft and not subtitle_units.contains_kana(draft):
            return draft
        return TRANSLATION_PLACEHOLDER

    def _emit_previous_revision(self, previous: Dict[str, object], translation: str) -> None:
        prev_id = str(previous.get("sentence_id") or "")
        emit({"event": "result", "sentence_id": prev_id,
              "translation": translation, "translation_final": True,
              "revision": True, "joint": True})
        self._update_translation(prev_id, str(previous.get("source") or ""), translation)
        previous["translation"] = translation

    def _maybe_draft(self, sentence_id: str, text: str) -> None:
        """Translate a long unfinished sentence provisionally.

        Drafts only exist to fill the silence before the server VAD finalizes a
        long utterance; the final translation always replaces them.
        """
        if not bool(getattr(self.args, "draft_translation", True)):
            return
        if not self.args.translation_enabled:
            return
        with self.final_lock:
            if sentence_id in self.finalizing or sentence_id in self.finalized:
                return
        now = time.monotonic()
        state = self.draft_state.get(sentence_id)
        if state is None:
            state = {"first": now, "last_text": "", "last_at": 0.0, "count": 0}
            self.draft_state[sentence_id] = state
        if now - float(state["first"]) < float(getattr(self.args, "draft_after", 1.8)):
            after_chars = int(getattr(self.args, "draft_after_chars", 0))
            if after_chars <= 0 or len(text) < after_chars:
                return
        if len(text) < int(getattr(self.args, "draft_min_chars", 12)):
            return
        if int(state["count"]) >= int(getattr(self.args, "draft_max", 2)):
            return
        previous = str(state["last_text"])
        if previous and len(text) - len(previous) < int(getattr(self.args, "draft_growth", 6)):
            return
        if now - float(state["last_at"]) < float(getattr(self.args, "draft_interval", 1.0)):
            return
        state["last_text"] = text
        state["last_at"] = now
        state["count"] = int(state["count"]) + 1
        job = (sentence_id, text)
        try:
            self.draft_queue.put_nowait(job)
        except queue.Full:
            try:
                self.draft_queue.get_nowait()
                self.draft_queue.task_done()
            except queue.Empty:
                pass
            try:
                self.draft_queue.put_nowait(job)
            except queue.Full:
                pass

    def translate_draft(self, text: str, sentence_id: str = "") -> str:
        if getattr(self.args, "correct_names", False) and self.hotword_config:
            text = self.hotword_config.correct_kana_surfaces(text)
        terms = (self.hotword_config.select_mt_terms(
                     text, history=list(self.source_history[-4:]),
                     honorific=bool(getattr(self.args, "mt_honorific", True)),
                     kana_min=int(getattr(self.args, "mt_kana_min", 4)))
                 if self.hotword_config else [])
        if terms and getattr(self.args, "draft_strict_names", True):
            # Never flash a bare short kana name in a provisional line: the ASR
            # partial can be a homophone (ゆの期間 / ゆの赤い) and the final
            # translation usually corrects it.
            terms = [term for term in terms
                     if not self.hotword_config.is_bare_kana_name_term(term)]
        if terms and getattr(self.args, "mt_drop_aliases", False):
            alias_sources = {term.source for term in self.hotword_config.aliases}
            terms = [term for term in terms if term.source not in alias_sources]
        if terms and getattr(self.args, "mt_min_chars", 0):
            terms = [term for term in terms if len(term.source) >= self.args.mt_min_chars]
        if terms and self.precision_hotwords:
            terms = [term for term in terms
                     if term.source not in PRECISION_DROP_ALIASES]
        mode = getattr(self.args, "mt_mode", "force")
        style = getattr(self.args, "mt_style", "natural")
        system_prompt = hotwords.build_system_prompt(
            mode, terms, self.args.source_language, self.args.target_language, style)
        if self.background_context:
            system_prompt += (
                "\n\n【直播背景（只用于理解语境与名字关系，不要翻译进字幕）】\n"
                + self.background_context
                + "\n【背景使用规则】背景只帮助理解人物关系；不要因为背景里出现某个名字，"
                  "就把原文没有出现的人名/专有名词加进译文。"
            )
        system_prompt += (
            "\n这是实时字幕中说话者尚未说完的半句。只翻译已经说出的部分，"
            "保持未完成的状态；不要补全、不要重复、不要解释。"
            "不得新增原文没有的信息或情绪。只输出中文译文。"
        )
        body = {
            "model": str(getattr(self.args, "draft_mt_model", "") or self.args.mt_model),
            "enable_thinking": False,
            "temperature": 0.2,
            "max_tokens": int(getattr(self.args, "draft_max_tokens", 256)),
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": text},
            ],
        }
        request = urllib.request.Request(
            self.translation_url,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
            method="POST",
        )
        self.draft_requests += 1
        with urllib.request.urlopen(request, timeout=MT_TIMEOUT, context=self.ssl_context) as response:
            data = json.loads(response.read())
        usage = data.get("usage") or {}
        self.draft_input_tokens += int(usage.get("prompt_tokens") or 0)
        self.draft_output_tokens += int(usage.get("completion_tokens") or 0)
        translated = str(data["choices"][0]["message"]["content"] or "").strip()
        if not translated:
            raise RuntimeError("empty draft translation")
        if self.hotword_config:
            translated = self.hotword_config.postprocess(
                translated, allow_hard_readings=allow_hard_readings)
        if self.precision_hotwords:
            translated = self._precision_name_cleanup(translated)
        return translated

    def _precision_name_cleanup(self, translated: str) -> str:
        # These are the two surface forms that an ordinary-word ASR alias
        # (峰つき率) most often creates.  Removing them is the precision-first
        # tradeoff: lose a few true 律 mentions to remove a false 律.
        if not translated:
            return translated
        return str(translated).replace("峰月律", "").replace("律酱", "")

    def _draft_loop(self) -> None:
        while not self.draft_stop.is_set() or not self.draft_queue.empty():
            try:
                sentence_id, text = self.draft_queue.get(timeout=0.1)
            except queue.Empty:
                continue
            try:
                with self.final_lock:
                    if sentence_id in self.finalizing or sentence_id in self.finalized:
                        continue
                translated = self.translate_draft(text, sentence_id)
                with self.final_lock:
                    if sentence_id in self.finalizing or sentence_id in self.finalized:
                        continue
                    self.draft_cache[sentence_id] = translated
                    if len(self.draft_cache) > 64:
                        for old_key in list(self.draft_cache)[:-32]:
                            self.draft_cache.pop(old_key, None)
                    emit({
                        "event": "result", "sentence_id": sentence_id,
                        "translation": translated, "translation_final": False,
                        "draft": True,
                    })
            except Exception as exc:  # drafts are best-effort
                self.draft_failures += 1
                LOGGER.warning("draft skipped: %s", str(exc).replace(self.api_key, "[redacted]")[:300])
            finally:
                self.draft_queue.task_done()

    def _translation_failed(self, result: Dict[str, object], reason: str,
                            partial: str = "") -> bool:
        self.mt_failures += 1
        sentence_id = str(result["sentence_id"])
        source = str(result["source"] or "")
        draft = self.draft_cache.pop(sentence_id, "")
        translated = (partial or draft or "").strip()
        fallback = not partial and not draft
        if fallback:
            # Never echo the Japanese source into the subtitle: an empty Chinese
            # placeholder is less confusing than raw Japanese.
            self.translation_fallbacks += 1
            translated = TRANSLATION_PLACEHOLDER
        elif subtitle_units.contains_kana(translated):
            self.kana_leaks += 1
            translated = TRANSLATION_PLACEHOLDER
        with self.final_lock:
            self.finalized.add(sentence_id)
        reason = str(reason).replace(self.api_key, "[redacted]")[:300]
        emit({"event": "warning", "message": f"{self.args.mt_model}: {reason}",
              "sentence_id": result["sentence_id"]})
        emit({"event": "translation_failed", "sentence_id": result["sentence_id"],
              "reason": reason, "fallback": fallback})
        emit({"event": "result", "sentence_id": result["sentence_id"],
              "translation": translated, "translation_final": True,
              "fallback": fallback, "partial": bool(partial)})
        self._remember_translation(source, translated)
        self._record_final(sentence_id, source, translated,
                           result.get("end_time"), result.get("begin_time"))
        runtime_safety.log_mt_timeout({
            "model": self.args.mt_model,
            "sentence_id": sentence_id,
            "reason": reason,
            "fallback": fallback,
        })
        return fallback

    def _enqueue_retry(self, result: Dict[str, object]) -> None:
        """One asynchronous retry after a timeout; never blocks the main queue."""
        try:
            self.retry_queue.put_nowait({
                "sentence_id": result["sentence_id"],
                "source": result["source"],
                "history": list(result.get("_history") or []),
                "begin_time": result.get("begin_time"),
                "end_time": result.get("end_time"),
            })
        except queue.Full:
            LOGGER.warning("MT retry queue full; skip sentence %s", result["sentence_id"])

    def _retry_loop(self) -> None:
        while not self.retry_stop.is_set() or not self.retry_queue.empty():
            try:
                item = self.retry_queue.get(timeout=0.1)
            except queue.Empty:
                continue
            sentence_id = str(item["sentence_id"])
            try:
                translated = self.translate(
                    str(item["source"]), sentence_id, list(item.get("history") or []))
                translated = self._apply_kana_guard(
                    str(item["source"]), sentence_id, translated,
                    list(item.get("history") or []))
                if translated and translated.strip():
                    with self.final_lock:
                        self.finalized.add(sentence_id)
                    self._update_translation(sentence_id, str(item["source"]), translated)
                    self._record_final(sentence_id, str(item["source"]), translated,
                                       item.get("end_time"), item.get("begin_time"))
                    emit({"event": "result", "sentence_id": sentence_id,
                          "translation": translated, "translation_final": True,
                          "retry": True})
                    LOGGER.info("MT retry ok sentence=%s", sentence_id)
            except Exception as exc:
                LOGGER.warning("MT retry failed sentence=%s: %s", sentence_id,
                               str(exc).replace(self.api_key, "[redacted]")[:200])
            finally:
                self.retry_queue.task_done()

    def _translate_loop(self) -> None:
        while not self.mt_stop.is_set() or not self.pending.empty():
            try:
                result = self.pending.get(timeout=0.1)
            except queue.Empty:
                continue
            sentence_id = str(result["sentence_id"])
            with self.final_lock:
                self.finalizing.add(sentence_id)
            emit({"event": "translation_started", "sentence_id": result["sentence_id"]})
            attempt = 0
            history = list(result.get("_history") or [])
            source = str(result.get("source") or "")
            try:
                joint = self._joint_pair(result, history)
                if joint is not None:
                    previous, previous_text, current_text = joint
                    self.draft_cache.pop(sentence_id, None)
                    # Revision must be emitted AFTER the previous final: the
                    # display key is the same sentence_id, and bench takes the
                    # last translation_final for a sentence.
                    self._emit_previous_revision(previous, previous_text)
                    with self.final_lock:
                        self.finalized.add(sentence_id)
                    self._remember_translation(source, current_text)
                    self._record_final(sentence_id, source, current_text,
                                       result.get("end_time"), result.get("begin_time"))
                    emit({"event": "result", "sentence_id": result["sentence_id"],
                          "translation": current_text, "translation_final": True,
                          "joint": True})
                else:
                    while attempt < MT_ATTEMPTS:
                        attempt += 1
                        try:
                            translated = self.translate(source, sentence_id, history)
                            self.draft_cache.pop(sentence_id, None)
                            translated = self._apply_kana_guard(
                                source, sentence_id, translated, history)
                            with self.final_lock:
                                self.finalized.add(sentence_id)
                                self._remember_translation(source, translated)
                                self._record_final(sentence_id, source, translated,
                                                   result.get("end_time"), result.get("begin_time"))
                                emit({"event": "result", "sentence_id": result["sentence_id"],
                                      "translation": translated, "translation_final": True})
                            break
                        except runtime_safety.PartialTranslation as exc:
                            self.draft_cache.pop(sentence_id, None)
                            partial_text = self._apply_kana_guard(
                                source, sentence_id, exc.text, history)
                            with self.final_lock:
                                self.finalized.add(sentence_id)
                                self._remember_translation(source, partial_text)
                                self._record_final(sentence_id, source, partial_text,
                                                   result.get("end_time"), result.get("begin_time"))
                                emit({"event": "result", "sentence_id": result["sentence_id"],
                                      "translation": partial_text, "translation_final": True,
                                      "partial": True})
                            break
                        except urllib.error.HTTPError as exc:
                            reason = f"HTTP {exc.code}: {exc.read(2048).decode('utf-8', errors='replace')}"
                            if exc.code in {400, 401, 403, 404}:
                                self._translation_failed(result, reason)
                                self.error = (
                                    f"{self.args.mt_model} configuration or authorization failed; stopping."
                                )
                                self.mt_fatal.set()
                                emit({"event": "fatal_error", "message": self.error})
                                return
                            if exc.code not in TRANSIENT_HTTP or attempt >= MT_ATTEMPTS:
                                self._translation_failed(result, reason)
                                break
                            time.sleep(0.25 * attempt)
                        except TimeoutError as exc:
                            fallback = self._translation_failed(
                                result, f"MT timeout after {MT_TIMEOUT}s: {exc}")
                            if fallback:
                                self._enqueue_retry(result)
                            break
                        except (urllib.error.URLError, ConnectionError, OSError) as exc:
                            reason = f"{type(exc).__name__}: {exc}"
                            if attempt >= MT_ATTEMPTS:
                                self._translation_failed(result, reason)
                                break
                            time.sleep(0.25 * attempt)
                        except Exception as exc:
                            self._translation_failed(result, f"{type(exc).__name__}: {exc}")
                            break
            finally:
                self.pending.task_done()

    def close(self) -> None:
        self.dual_failover_stop.set()
        if self.dual_failover_thread is not None:
            self.dual_failover_thread.join(timeout=2)
            self.dual_failover_thread = None
        if self.secondary_asr is not None:
            try:
                self.secondary_asr.close()
            except Exception:  # noqa: BLE001
                pass
            self.secondary_asr = None
        super().close()
        self.mt_stop.set()
        self.draft_stop.set()
        self.chunk_stop.set()
        self.chunk_tick_stop.set()
        self.retry_stop.set()
        if self.chunk_tick_thread:
            self.chunk_tick_thread.join(timeout=2)
        if self.chunk_thread:
            self.chunk_thread.join(timeout=5)
        if self.mt_thread:
            self.mt_thread.join(timeout=10)
        if self.draft_thread:
            self.draft_thread.join(timeout=3)
        if self.retry_thread:
            self.retry_thread.join(timeout=3)
        emit({
            "event": "usage_summary", "task_id": self.task_id,
            "asr_model": self.args.model, "translation_model": self.args.mt_model,
            "audio_sent_seconds": round(self.audio_bytes / 32000, 3),
            "fallback_audio_seconds": round(self.fallback_bytes / 32000, 3),
            "fallback_active": bool(self.fallback and self.fallback.active),
            "asr_billed_seconds": self.asr_duration,
            "asr_input_tokens": getattr(self, "asr_input_tokens", 0),
            "asr_output_tokens": getattr(self, "asr_output_tokens", 0),
            "translation_requests": self.mt_requests, "translation_failures": self.mt_failures,
            "translation_queued": self.translation_queued,
            "translation_fallbacks": self.translation_fallbacks,
            "draft_requests": self.draft_requests, "draft_failures": self.draft_failures,
            "joint_requests": self.joint_requests, "joint_ok": self.joint_ok,
            "joint_fallback": self.joint_fallback,
            "kana_retries": self.kana_retries, "kana_leaks": self.kana_leaks,
            "context_bleed_retries": self.context_bleed_retries,
            "context_bleed_fallbacks": self.context_bleed_fallbacks,
            "name_guard_retries": self.name_guard_retries,
            "name_guard_fallbacks": self.name_guard_fallbacks,
            "name_precision_retries": self.name_precision_retries,
            "name_precision_fallbacks": self.name_precision_fallbacks,
            "dual_asr_checks": self.dual_asr_checks,
            "dual_asr_corrections": self.dual_asr_corrections,
            "dual_asr_failures": self.dual_asr_failures,
            "dual_asr_failovers": self.dual_asr_failovers,
            "core_decision_calls": self.core_decision_calls,
            "core_decision_drops": self.core_decision_drops,
            "core_decision_errors": self.core_decision_errors,
            "core_decision_shortcuts": self.core_decision_shortcuts,
            "core_reading_evidence_hits": self.core_reading_evidence_hits,
            "decision_calls": self.decision_calls,
            "decision_allowed": self.decision_allowed,
            "decision_forbidden": self.decision_forbidden,
            "decision_fallbacks": self.decision_fallbacks,
            "decision_latency_ms": round(self.decision_latency_ms, 1),
            "context_format": getattr(self.args, "context_format", "tags"),
            "context_units": max(0, int(getattr(self.args, "context_units", 2))),
            "mt_style": getattr(self.args, "mt_style", "natural"),
            "joint_refine": bool(getattr(self.args, "joint_refine", True)),
            "input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
            "draft_input_tokens": self.draft_input_tokens,
            "draft_output_tokens": self.draft_output_tokens,
            "vocabulary_terms": len(self.vocabulary),
            "hotwords": self.hotword_config.summary() if self.hotword_config else None,
        })


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    work_dir = Path(args.log_file).expanduser().parent if args.log_file else os.environ.get(
        "LIVE_INTERPRETER_WORK_DIR", ""
    )
    args.work_dir = Path(work_dir) if work_dir else None
    runtime_safety.install("qwen-asr", work_dir)
    handler = None
    if args.log_file:
        path = Path(args.log_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(path, maxBytes=2_000_000, backupCount=2, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(message)s"))
        LOGGER.addHandler(handler)
        LOGGER.setLevel(logging.INFO)
        LOGGER.propagate = False
    connection = None
    api_key = os.environ.get("DASHSCOPE_API_KEY", "").strip()
    try:
        if not api_key:
            emit({"event": "fatal_error", "message": "Missing DASHSCOPE_API_KEY."})
            return 2
        connection = QwenASRStreamConnection(args, api_key)
        connection.open()
        while not connection.failed.is_set() and not connection.mt_fatal.is_set() and not connection.finished.is_set():
            frame = sys.stdin.buffer.read(3200)
            if not frame:
                break
            connection.send_audio(frame)
    except KeyboardInterrupt:
        pass
    except hotwords.HotwordError as exc:
        message = str(exc).replace(api_key, "[redacted]") if api_key else str(exc)
        emit({"event": "fatal_error", "message": message})
        return 2
    except Exception as exc:
        message = str(exc).replace(api_key, "[redacted]") if api_key else str(exc)
        fatal = getattr(exc, "status_code", None) in {400, 401, 403, 404}
        emit({"event": "fatal_error" if fatal else "error", "message": message})
        return 1
    finally:
        if connection:
            connection.close()
        if handler:
            handler.close()
            LOGGER.removeHandler(handler)
    return 1 if connection and (connection.failed.is_set() or connection.mt_fatal.is_set()) else 0


if __name__ == "__main__":
    raise SystemExit(runtime_safety.guard("qwen-asr", main))
