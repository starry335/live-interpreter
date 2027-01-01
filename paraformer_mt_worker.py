from __future__ import annotations

import argparse
from collections import deque
import datetime as dt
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
from typing import Dict, List, Optional

from gummy_realtime_worker import GummyConnection
import decision_gate
import pipeline
import stages
import hotwords
import runtime_safety


ASR_MODEL = "paraformer-realtime-v2"
MT_MODEL = "qwen-mt-lite"
TRANSIENT_HTTP = {408, 425, 429, 500, 502, 503, 504}
MT_ATTEMPTS = 3
MT_TIMEOUT = 10
MT_MODELS = (
    "qwen-mt-lite", "qwen-mt-flash", "qwen-mt-plus",
    "qwen3.8-flash", "qwen3.8-max", "deepseek-v4.1-flash-1214",
)
LOGGER = logging.getLogger("paraformer-mt")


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


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Paraformer realtime ASR + selectable text translation model.")
    parser.add_argument("--source-language", choices=["auto", "ja", "zh", "en", "yue", "ko", "de", "fr", "ru"], default="ja")
    parser.add_argument("--target-language", default="zh")
    parser.add_argument("--mt-model", choices=MT_MODELS, default=MT_MODEL)
    parser.add_argument("--max-end-silence", type=int, default=500)
    parser.add_argument("--no-translation", dest="translation_enabled", action="store_false")
    parser.add_argument("--workspace-id", default=os.environ.get("DASHSCOPE_WORKSPACE_ID", ""))
    parser.add_argument("--region", choices=["beijing"], default="beijing")
    parser.add_argument("--log-file", default="")
    parser.add_argument("--hotwords", "--hotwords-file", dest="hotwords", default="", help="Hotword glossary file (.txt or JSON).")
    parser.add_argument("--mt-mode", choices=["force", "reference"], default="reference",
                        help="force: always use the glossary target; reference: use it only when "
                             "the name is actually spoken.")
    parser.add_argument("--mt-min-chars", type=int, default=0)
    parser.add_argument("--mt-drop-aliases", action="store_true")
    parser.add_argument("--mt-honorific", action=argparse.BooleanOptionalAction, default=True,
                        help="Kana-only short terms are only injected with a strong name context.")
    parser.add_argument("--mt-kana-min", type=int, default=4)
    parser.add_argument("--context-turns", type=int, default=0,
                        help="Previous subtitles sent as context; 0 disables it (default).")
    parser.add_argument("--correct-names", action="store_true",
                        help="Snap near-miss kana name spellings onto known readings before MT (subtitle text unchanged).")
    parser.add_argument("--vocabulary-file", default="",
                        help="Optional {term: weight 1..50} JSON overriding the ASR vocabulary weights.")
    parser.add_argument("--vocabulary-weight", type=int, default=0,
                        help="Give every ASR term this weight (0 keeps the built-in default).")
    parser.add_argument("--core-name-decision", action=argparse.BooleanOptionalAction,
                        default=False,
                        help="Ask the decision model whether a glossary term applies "
                             "to this sentence (same gate the Qwen3.1 worker uses).")
    parser.add_argument("--term-decision-tier", type=int, default=2,
                        help="Deepest glossary tier the judge may rule on.")
    parser.add_argument("--decision-model", default="decision-model")
    parser.add_argument("--decision-timeout", type=float, default=5.0)
    parser.add_argument("--term-memory", action=argparse.BooleanOptionalAction, default=True,
                        help="Skip the judge for entities already confirmed this session.")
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
    if not args.target_language.strip() or args.target_language == "auto":
        parser.error("An explicit translation target language is required.")
    return args


class ParaformerMTConnection(GummyConnection):
    engine_name = "Paraformer + Qwen-MT-Lite"

    def __init__(self, args: argparse.Namespace, api_key: str) -> None:
        super().__init__(args, api_key)
        self.engine_name = f"Paraformer + {args.mt_model}"
        self.translation_context = deque(maxlen=max(0, int(getattr(args, "context_turns", 0))))
        self.source_history: deque = deque(maxlen=8)
        host = f"{args.workspace_id}.cn-beijing.maas.aliyuncs.com" if args.workspace_id else "dashscope.aliyuncs.com"
        self.websocket_url = f"wss://{host}/api-ws/v1/inference"
        self.translation_url = f"https://{host}/compatible-mode/v1/chat/completions"
        self.ssl_context = ssl.create_default_context(cafile=self.certifi.where())
        self.pending: queue.Queue = queue.Queue(maxsize=24)
        self.translation_queued = 0
        self.translation_fallbacks = 0
        self.mt_thread: Optional[threading.Thread] = None
        self.mt_stop = threading.Event()
        self.mt_fatal = threading.Event()
        self.seen_sentences = set()
        self.audio_bytes = 0
        self.fallback_bytes = 0
        self.asr_duration = 0.0
        self.mt_requests = 0
        self.mt_failures = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.hotword_config = (
            hotwords.load(args.hotwords) if str(getattr(args, "hotwords", "")).strip() else None
        )
        self.vocabulary_id = ""
        for warning in self.hotword_config.warnings if self.hotword_config else []:
            LOGGER.warning(warning)
            emit({"event": "warning", "message": warning})
        self._build_stages(args)

    def _build_stages(self, args: argparse.Namespace) -> None:
        """Build the pipeline stages once the glossary is loaded.

        They must be created after ``hotword_config``: the glossary stage and
        the decision gate both read it, and building them earlier silently
        produced a disabled gate (caught by the hotword tests).
        """
        self.decision_gate = decision_gate.DecisionGate.from_args(
            args, self.hotword_config, self.api_key,
            self.translation_url.rsplit("/compatible-mode", 1)[0], emit=emit)
        # Decision, glossary and translation are independent stages: this
        # worker only supplies the recogniser.
        self.decision_stage = stages.DecisionStage(self.decision_gate)
        self.glossary_stage = stages.GlossaryStage(
            self.hotword_config,
            correct_names=bool(getattr(args, "correct_names", False)),
            drop_aliases=bool(getattr(args, "mt_drop_aliases", False)),
            min_chars=int(getattr(args, "mt_min_chars", 0) or 0))
        self.translation_stage = stages.TranslationStage(
            self.api_key, self.translation_url,
            model=str(getattr(args, "mt_model", "qwen3.8-max")),
            mode=str(getattr(args, "mt_mode", "force")),
            source_language=str(getattr(args, "source_language", "ja")),
            target_language=str(getattr(args, "target_language", "zh")),
            enabled=bool(getattr(args, "translation_enabled", True)),
            attempts=int(getattr(args, "mt_attempts", 3) or 3),
            on_usage=self._record_translation_usage,
            on_error=self._record_translation_error,
            context_turns=max(0, int(getattr(args, "context_turns", 0) or 0)))
        # Compatibility: the context window lives in the stage now.
        self.translation_context = self.translation_stage.context
        self.pipeline = pipeline.SentencePipeline(
            decision=self.decision_stage, glossary=self.glossary_stage,
            translation=self.translation_stage, emit=emit)

    def task_request(self) -> Dict[str, object]:
        parameters = {
            "format": "pcm", "sample_rate": 16000,
            "semantic_punctuation_enabled": False,
            "max_sentence_silence": max(200, min(6000, self.args.max_end_silence)),
            "multi_threshold_mode_enabled": True,
            "heartbeat": True,
        }
        if self.args.source_language != "auto":
            parameters["language_hints"] = [self.args.source_language]
        if self.vocabulary_id:
            parameters["vocabulary_id"] = self.vocabulary_id
        return {
            "header": {"action": "run-task", "task_id": self.task_id, "streaming": "duplex"},
            "payload": {
                "task_group": "audio", "task": "asr", "function": "recognition",
                "model": ASR_MODEL, "parameters": parameters, "input": {},
            },
        }

    def prepare_hotwords(self) -> None:
        """Register the ASR vocabulary; never fail the session on API errors."""
        if not self.hotword_config or not self.hotword_config.asr_terms():
            return
        try:
            default_weight = (int(self.args.vocabulary_weight)
                              if getattr(self.args, "vocabulary_weight", 0)
                              else hotwords.DEFAULT_WEIGHT)
            weights = self.hotword_config.asr_weights(default_weight, include_warm=True)
            if getattr(self.args, "vocabulary_file", ""):
                document = json.loads(Path(self.args.vocabulary_file).read_text(encoding="utf-8"))
                if isinstance(document, dict):
                    weights.update({str(k): int(v) for k, v in document.items()})
            self.vocabulary_id = hotwords.ensure_vocabulary(
                self.api_key,
                self.args.workspace_id,
                self.hotword_config.asr_terms(),
                target_model=ASR_MODEL,
                ssl_context=self.ssl_context,
                weights=weights,
            )
            emit({
                "event": "hotword_vocabulary",
                "vocabulary_id": self.vocabulary_id,
                "asr_terms": len(self.hotword_config.asr_terms()),
                "mt_terms": len(self.hotword_config.mt_terms()),
                "asr_term_list": self.hotword_config.asr_terms()[:300],
                "mt_term_list": [term.source for term in self.hotword_config.mt_terms()][:300],
                "weights": sorted(set(weights.values())) if weights else [hotwords.DEFAULT_WEIGHT],
            })
        except Exception as exc:
            # Translation-side terms still apply; only recognition loses the
            # vocabulary. Never fail the whole session for this.
            message = f"ASR hotwords disabled: {str(exc).replace(self.api_key, '[redacted]')}"
            LOGGER.warning(message)
            emit({"event": "warning", "message": message})

    def open(self) -> None:
        self.pipeline.start("paraformer-pipeline")
        self.prepare_hotwords()
        super().open()

    def send_audio(self, data: bytes) -> None:
        if len(data) % 2:
            raise ValueError("PCM16 audio must contain complete 2-byte samples.")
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

    def _emit_result(self, message: Dict[str, object]) -> None:
        payload = message.get("payload") or {}
        output = payload.get("output") or {}
        usage = payload.get("usage") or output.get("usage") or {}
        self.asr_duration = max(self.asr_duration, float(usage.get("duration") or 0))
        sentence = output.get("sentence") or {}
        text = str(sentence.get("text") or "").strip()
        if sentence.get("heartbeat") or not text:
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
        if sentence_id in self.seen_sentences:
            return
        final = bool(sentence.get("sentence_end"))
        history = list(self.source_history) if final else []
        if final:
            self.source_history.append(text)
        result = {
            "event": "result", "sentence_id": sentence_id, "source": text,
            "source_final": final, "begin_time": sentence.get("begin_time"),
            "end_time": sentence.get("end_time"),
        }
        emit(result)
        if final:
            self.seen_sentences.add(sentence_id)
            if self.args.translation_enabled:
                self.pipeline.submit(stages.Sentence(
                    sentence_id=sentence_id, source=text, final=True,
                    begin_ms=int(sentence.get("begin_time") or 0),
                    end_ms=int(sentence.get("end_time") or 0)))

    def translate(self, text: str, sentence_id: str = "",
                  history: Optional[List[str]] = None) -> str:
        """Translate one sentence through the shared stages.

        Kept as a method because the fallback path and the tests drive it
        directly; the behaviour is the pipeline's, not a second implementation.
        """
        sentence = stages.Sentence(sentence_id=sentence_id or "manual", source=text)
        verdict = self.decision_stage.apply(sentence)
        prepared = self.glossary_stage.prepare(text)
        recent = list(history) if history is not None else list(self.source_history)
        terms = self.glossary_stage.terms_for(prepared, verdict, recent)
        if terms:
            emit({"event": "hotword_hit", "sentence_id": sentence.sentence_id,
                  "source": prepared[:120],
                  "terms": [{"source": t.source, "target": t.target} for t in terms]})
        # The stage owns the rolling context window; postprocess enforces the
        # glossary's forbidden-output rules.
        translated = self.translation_stage.translate(prepared, terms, None)
        return self.glossary_stage.postprocess(translated) or translated

    def _record_translation_usage(self, usage: dict) -> None:
        try:
            self.input_tokens += int((usage or {}).get("prompt_tokens") or 0)
            self.output_tokens += int((usage or {}).get("completion_tokens") or 0)
        except (TypeError, ValueError):
            pass

    def _record_translation_error(self, exc: Exception) -> None:
        """An auth/config failure is fatal: retrying only burns quota."""
        code = getattr(exc, "code", None)
        if code in {400, 401, 403, 404} and not self.mt_fatal.is_set():
            self.mt_fatal.set()
            reason = f"HTTP {code}: {str(exc)[:200]}"
            emit({"event": "fatal_error",
                  "message": (f"{self.args.mt_model} configuration or authorization "
                              "failed; stopping to avoid ongoing ASR charges."),
                  "reason": reason})

    def _translation_failed(self, result: Dict[str, object], reason: str) -> None:
        self.mt_failures += 1
        self.translation_fallbacks += 1
        reason = str(reason).replace(self.api_key, "[redacted]")[:300]
        emit({"event": "warning", "message": f"{self.args.mt_model}: {reason}",
              "sentence_id": result["sentence_id"]})
        emit({"event": "translation_failed", "sentence_id": result["sentence_id"],
              "reason": reason, "fallback": True})
        emit({"event": "result", "sentence_id": result["sentence_id"],
              "translation": result["source"], "translation_final": True,
              "fallback": True})

    def _translate_loop(self) -> None:
        while not self.mt_stop.is_set() or not self.pending.empty():
            try:
                result = self.pending.get(timeout=0.1)
            except queue.Empty:
                continue
            sentence_id = result["sentence_id"]
            emit({"event": "translation_started", "sentence_id": sentence_id})
            attempt = 0
            try:
                while attempt < MT_ATTEMPTS:
                    attempt += 1
                    try:
                        translated = self.translate(
                            str(result["source"]), str(sentence_id),
                            list(result.get("_history") or []))
                        emit({"event": "result", "sentence_id": sentence_id,
                              "translation": translated, "translation_final": True})
                        break
                    except urllib.error.HTTPError as exc:
                        reason = f"HTTP {exc.code}: {exc.read(2048).decode('utf-8', errors='replace')}"
                        if exc.code in {400, 401, 403, 404}:
                            self._translation_failed(result, reason)
                            self.error = (
                                f"{self.args.mt_model} configuration or authorization failed; "
                                "stopping to avoid ongoing ASR charges."
                            )
                            self.mt_fatal.set()
                            emit({"event": "fatal_error", "message": self.error})
                            return
                        if exc.code not in TRANSIENT_HTTP or attempt >= MT_ATTEMPTS:
                            self._translation_failed(result, reason)
                            break
                        time.sleep(0.25 * attempt)
                    except TimeoutError as exc:
                        self._translation_failed(result, f"MT timeout after {MT_TIMEOUT}s: {exc}")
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
        super().close()
        self.mt_stop.set()
        if self.mt_thread:
            self.mt_thread.join(timeout=10)
        pipeline_obj = getattr(self, "pipeline", None)
        if pipeline_obj is not None:
            pipeline_obj.stop_after_drain(10.0)
        translated = getattr(pipeline_obj, "translated", 0) if pipeline_obj is not None else 0
        failed = getattr(pipeline_obj, "failed", 0) if pipeline_obj is not None else 0
        dropped = getattr(pipeline_obj, "dropped", 0) if pipeline_obj is not None else 0
        pending_q = (pipeline_obj.queue.qsize() if pipeline_obj is not None and hasattr(pipeline_obj, "queue") else 0)
        emit({
            "event": "usage_summary", "task_id": self.task_id,
            "asr_model": ASR_MODEL, "translation_model": self.args.mt_model,
            "audio_sent_seconds": round(self.audio_bytes / 32000, 3),
            "fallback_audio_seconds": round(self.fallback_bytes / 32000, 3),
            "fallback_active": bool(self.fallback and self.fallback.active),
            "asr_billed_seconds": self.asr_duration,
            "translation_requests": self.mt_requests or (translated + failed),
            "translation_failures": self.mt_failures or failed,
            "translation_queued": self.translation_queued or (translated + failed + dropped),
            "translation_fallbacks": self.translation_fallbacks or failed,
            "input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
            "translation_pending": self.pending.qsize() + pending_q + (1 if self.mt_thread and self.mt_thread.is_alive() else 0),
            "hotwords": self.hotword_config.summary() if self.hotword_config else None,
            "vocabulary_id": self.vocabulary_id,
        })


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    work_dir = Path(args.log_file).expanduser().parent if args.log_file else os.environ.get(
        "LIVE_INTERPRETER_WORK_DIR", ""
    )
    args.work_dir = Path(work_dir) if work_dir else None
    runtime_safety.install("paraformer-mt", work_dir)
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
        connection = ParaformerMTConnection(args, api_key)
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
    raise SystemExit(runtime_safety.guard("paraformer-mt", main))
