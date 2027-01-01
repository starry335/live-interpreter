#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Local Japanese recogniser worker (Haas-ja v1.5 quantised).

Why this exists
---------------
Cloud ASR costs money per audio hour and adds the network round trip to every
subtitle.  ``Haas-ja v1.5`` (Studio Yebisu's ternary reduce, 176 MB) runs on
CPU at ~15x real time on an M5 and never leaves the machine, so it can serve as

* the **main** engine for a zero-cost session, or
* the **backup** that takes over when a cloud engine stalls -- the job the
  public Paraformer backup does today, but without a second websocket.

Note what this engine is *not*: it has no hotword/speech-biasing input at all
(only an optional speaker FiLM adapter).  The launcher therefore disables ASR
glossary injection whenever this engine is the main one, and never offers it
twice (main + backup).  MT-side glossary injection is unaffected.

Protocol (identical to every other worker)
------------------------------------------
stdin  : raw 16 kHz mono PCM16 bytes, exactly as the capture path produces.
stdout : one JSON object per line; ``result`` events carry ``sentence_id``,
         ``source``, ``source_final`` -- the contract ``handle_cloud_output``
         already consumes.

Segmentation is a small energy VAD: this model emits no sentence boundaries,
so without one a 20 s monologue would become a single unreadable line.  Measured
cost of the VAD is ~12 us per 100 ms frame, i.e. nothing next to a decode.
"""
from __future__ import annotations

import argparse
import gc
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional

# The packaged runtime (torch and friends) lives in the app's data directory.
# It must be on sys.path *before* these imports, or the module looks broken
# while a perfectly good isolated environment sits next to it.
try:
    import local_runtime

    local_runtime.ensure_path()
except Exception:  # a source checkout without the runtime is still importable
    pass

try:  # optional deps are reported through a typed error, never a traceback
    import numpy as np
except ImportError:  # pragma: no cover - environment dependent
    np = None

try:  # the parent process may already have put the model dir on sys.path
    import torch
except ImportError:  # pragma: no cover - environment dependent
    torch = None

import stages

TARGET_HZ = 16000
BYTES_PER_SAMPLE = 2
FRAME_MS = 100
DEFAULT_MODEL_CANDIDATES = (
    "~/Library/Application Support/LiveInterpreter/models/haas-ja-ternary.safetensors",
    "~/Documents/livetrans/models/haas-ja-ternary.safetensors",
)
MODEL_FILENAME = "haas-ja-ternary.safetensors"


_EMIT_LOCK = threading.Lock()


try:
    import runtime_safety as _runtime_safety
except Exception:  # pragma: no cover - optional standalone invocation
    _runtime_safety = None


def emit(payload: Dict[str, object]) -> None:
    """Write one JSONL event (ASCII-safe, thread-safe, and persisted to daily logs)."""
    if _runtime_safety is not None:
        _runtime_safety.write_json(payload)
        return
    try:
        line = json.dumps(payload, ensure_ascii=True) + "\n"
        with _EMIT_LOCK:
            sys.stdout.write(line)
            sys.stdout.flush()
    except (BrokenPipeError, OSError):
        pass


def model_search_paths(explicit: str = "", env_dir: str = "") -> List[Path]:
    """Candidate locations, in priority order.

    Exposed as a function so the launcher and the tests agree on one list.
    An explicit ``--model`` overrides all defaults so a bad path reports
    ``local_model_missing`` instead of silently loading a different archive.
    """
    if explicit:
        return [Path(explicit).expanduser()]
    paths: List[Path] = []
    if env_dir:
        paths.append(Path(env_dir).expanduser() / MODEL_FILENAME)
    try:
        import launcher_settings
        paths.append(launcher_settings.app_data_dir() / "models" / MODEL_FILENAME)
    except Exception:
        pass
    for candidate in DEFAULT_MODEL_CANDIDATES:
        paths.append(Path(candidate).expanduser())
    return paths


def resolve_model(arguments: argparse.Namespace) -> Optional[Path]:
    for path in model_search_paths(arguments.model, arguments.model_dir):
        if path.is_file():
            return path
    return None


def read_haas(args: argparse.Namespace):
    """Import the Haas reference implementation and load the archive.

    The inference code ships with the weights under ``output/``; it is small
    Python (no compilation), so we add its directory to ``sys.path`` instead of
    vendoring it.  Missing dependencies raise ImportError with the module name
    so the launcher can show an actionable message.
    """
    # The packaged runtime (torch + friends, plus the inference code) lives in
    # the app's data directory.  It is put first on sys.path and never installed
    # into this interpreter's site-packages, so a torch that already exists on
    # the machine is left untouched.
    runtime_repo = None
    try:
        import local_runtime
        runtime_repo = local_runtime.ensure_path()
    except Exception:
        runtime_repo = None
    repo_arg = str(getattr(args, "haas_repo", "") or "")
    repo = Path(repo_arg).expanduser().resolve() if repo_arg else Path()
    if not repo_arg or not (repo / "haas.py").is_file():
        if runtime_repo is not None and (runtime_repo / "haas.py").is_file():
            repo = runtime_repo
        else:
            raise ImportError(f"haas.py not found under {repo_arg or 'the runtime directory'}")
    if torch is None:
        raise ImportError("torch")
    if str(repo) not in sys.path:
        sys.path.insert(0, str(repo))
    import haas  # noqa: WPS433 - local module, resolved from HAAS_REPO

    dtype = torch.bfloat16 if args.bf16 else torch.float32
    model = haas.Haas.load(str(args.model_path), "cpu", dtype)
    # safe_open() holds the archive open()ed for the whole read and only closes
    # it on garbage collection.  Collecting here keeps the file replaceable --
    # an in-app re-download can swap it while a worker is alive -- and releases
    # the mapping during a 2.7 GB load.
    gc.collect()
    return haas, model


def _rms(samples) -> float:
    """RMS amplitude in [0, 1] for float32 samples or raw PCM16 bytes/array."""
    if isinstance(samples, (bytes, bytearray)):
        values = [int.from_bytes(bytes(samples[i:i + 2]), "little", signed=True) / 32768.0
                  for i in range(0, len(samples), 2)]
        values = values or [0.0]
        return (sum(value * value for value in values) / len(values)) ** 0.5
    if np is not None:
        return float(np.std(samples))
    values = [float(value) for value in samples]
    return (sum(value * value for value in values) / max(1, len(values))) ** 0.5


class EnergyVad:
    """PCM16 stream -> utterance pieces, mirroring the reference ``live.py``.

    ``threshold`` is an RMS amplitude in [-1, 1]; 0.012 tracks the upstream
    default and the launcher exposes it as an advanced option.
    """

    def __init__(self, threshold: float = 0.0015, preroll_ms: int = 200,
                 end_silence_ms: int = 420, min_voiced_ms: int = 300,
                 max_sentence_s: float = 20.0) -> None:
        self.threshold = float(threshold)
        self.preroll_hops = max(1, int(round(preroll_ms / 30.0)))
        self.end_hops = max(1, int(round(end_silence_ms / 30.0)))
        self.min_voiced = max(1, int(round(min_voiced_ms / 30.0)))
        self.max_samples = int(max_sentence_s * TARGET_HZ)
        self.reset()

    def reset(self) -> None:
        self.current: List[np.ndarray] = []
        self.preroll: List[np.ndarray] = []
        self.quiet = 0
        self.voiced = 0
        self.active = False
        self.started_at = 0.0
        self._noise_floor = 0.0

    def push(self, samples, position_s: float) -> Optional[Dict[str, object]]:
        """Feed one hop.  ``samples`` is float32 in [-1, 1] or raw PCM16.

        Accepting PCM16 as well keeps the gate testable without numpy: the
        dependency only matters for the model, not for the segmentation maths.
        """
        rms = _rms(samples)
        effective_threshold = max(self.threshold, self._noise_floor * 2.2)
        loud = rms > effective_threshold
        if rms < self._noise_floor:
            self._noise_floor = 0.8 * self._noise_floor + 0.2 * rms
        elif not self.active and not loud:
            self._noise_floor = min(0.015, 0.95 * self._noise_floor + 0.05 * rms)
        if not self.active:
            if not loud:
                self.preroll.append(samples)
                self.preroll = self.preroll[-self.preroll_hops:]
                return None
            self.current = list(self.preroll)
            self.preroll = []
            self.active = True
            self.started_at = max(0.0, position_s - len(self.current) * 0.03)
        self.current.append(samples)
        self.quiet = 0 if loud else self.quiet + 1
        self.voiced += int(loud)
        length = sum(len(part) for part in self.current)
        if self.quiet >= self.end_hops or length >= self.max_samples:
            return self.flush(position_s)
        return None

    @staticmethod
    def _concat(pieces):
        """Join hops.  Raw PCM16 frames stay bytes; float hops go through numpy."""
        if pieces and isinstance(pieces[0], (bytes, bytearray)):
            return b"".join(pieces)
        return np.concatenate(pieces)

    def flush(self, position_s: float) -> Optional[Dict[str, object]]:
        pieces, self.current = self.current, []
        voiced, self.voiced = self.voiced, 0
        self.quiet = 0
        self.active = False
        self.preroll = []
        if not voiced or voiced < self.min_voiced or not pieces:
            return None
        audio = self._concat(pieces)
        return {"audio": audio, "begin_s": self.started_at, "end_s": position_s}


def split_text(text: str, max_chars: int = 42) -> List[str]:
    """Cut a recogniser run into subtitle-sized sentences.

    Prefer a punctuation boundary (。？！、) inside the budget; fall back to a
    hard cut so a line can never exceed the subtitle width.
    """
    text = (text or "").strip()
    if len(text) <= max_chars:
        return [text] if text else []
    out: List[str] = []
    rest = text
    marks = ("。", "？", "！", "?", "!", "、", "，", "…")
    while len(rest) > max_chars:
        cut = -1
        for mark in marks:
            found = rest.rfind(mark, 0, max_chars)
            if found > cut:
                cut = found
        if cut <= 0:
            cut = max_chars - 1
        out.append(rest[:cut + 1].strip())
        rest = rest[cut + 1:].lstrip()
    if rest:
        out.append(rest)
    return [piece for piece in out if piece]


def build_pipeline(args: argparse.Namespace):
    """Assemble the shared sentence pipeline for this worker.

    The worker's job is the recogniser; decision, glossary and translation are
    independent stages, so this reads the same way for every engine.  Returning
    ``None`` pieces is legal -- the pipeline handles a disabled stage.
    """
    import decision_gate
    import hotword_groups  # noqa: F401  (kept importable for configs)
    import pipeline
    import stages

    config = None
    path = str(getattr(args, "hotwords", "") or getattr(args, "hotwords_file", "") or "").strip()
    if path:
        try:
            import hotwords
            config = hotwords.load(path)
        except Exception as exc:  # a bad glossary must not kill the session
            emit({"event": "warning",
                  "message": f"glossary ignored: {type(exc).__name__}: {exc}"})

    region = str(getattr(args, "region", "beijing") or "beijing").strip().lower()
    raw_workspace = str(getattr(args, "workspace_id", "") or "").strip()
    try:
        import hotwords as _hw
        workspace = _hw.normalize_workspace_id(raw_workspace)
    except Exception:
        workspace = raw_workspace
    if workspace:
        region_slug = "ap-southeast-1" if region == "singapore" else "cn-beijing"
        host = f"{workspace}.{region_slug}.maas.aliyuncs.com"
    else:
        host = "dashscope-intl.aliyuncs.com" if region == "singapore" else "dashscope.aliyuncs.com"
    url = f"https://{host}/compatible-mode/v1/chat/completions"
    api_key = os.environ.get("DASHSCOPE_API_KEY", "").strip()

    gate = decision_gate.DecisionGate.from_args(
        args, config, api_key, url.rsplit("/compatible-mode", 1)[0], emit=emit,
        asr_biased=False)
    translation = stages.TranslationStage(
        api_key, url, model=getattr(args, "mt_model", "qwen3.8-max"),
        mode=getattr(args, "mt_mode", "reference"),
        source_language=getattr(args, "source_language", "ja"),
        target_language=getattr(args, "target_language", "zh"),
        context_turns=max(0, int(getattr(args, "context_turns", 0) or 0)),
        enabled=bool(getattr(args, "translation_enabled", True)))
    return pipeline.SentencePipeline(
        decision=stages.DecisionStage(gate),
        glossary=stages.GlossaryStage(config),
        translation=translation, emit=emit)


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Local Haas-ja ASR worker.")
    parser.add_argument("--source-language", default="ja")
    parser.add_argument("--target-language", default="zh")
    # Translation defaults on: localising the recogniser must not localise the
    # pipeline (the MT step and the glossary stay in place).
    parser.add_argument("--no-translation", dest="translation_enabled",
                        action="store_false")
    parser.set_defaults(translation_enabled=True)
    parser.add_argument("--model", default="", help="Path to haas-ja-*.safetensors")
    parser.add_argument("--model-dir", default=os.environ.get("LIVE_INTERPRETER_LOCAL_ASR_DIR", ""),
                        help="Directory searched for " + MODEL_FILENAME)
    parser.add_argument("--haas-repo", default=os.environ.get("HAAS_REPO", ""),
                        help="Directory holding haas.py/packing.py")
    parser.add_argument("--threads", type=int, default=0,
                        help="torch intra-op threads; 0 = all physical cores")
    parser.add_argument("--bf16", action="store_true",
                        help="Run the encoder in bfloat16 (slower on Apple Silicon, matches the card)")
    parser.add_argument("--vad-threshold", type=float, default=0.0015)
    parser.add_argument("--max-end-silence", type=int, default=600,
                        help="Silence (ms) that ends a subtitle sentence")
    parser.add_argument("--min-voiced-ms", type=int, default=300)
    parser.add_argument("--max-sentence-s", type=float, default=20.0)
    parser.add_argument("--max-line-chars", type=int, default=42)
    parser.add_argument("--asr-backup", action=argparse.BooleanOptionalAction, default=False,
                        help=argparse.SUPPRESS)  # accepted so shared arg lists do not break
    parser.add_argument("--hotwords", default="", help="Glossary file (MT terms).")
    parser.add_argument("--hotwords-file", default="", help=argparse.SUPPRESS)
    parser.add_argument("--hotwords-injection", default="auto",
                        help="'off' skips the ASR vocabulary; MT terms still apply.")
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
    parser.add_argument("--mt-model", default="qwen3.8-max")
    parser.add_argument("--mt-mode", default="reference")
    parser.add_argument("--context-turns", type=int, default=0)
    parser.add_argument("--workspace-id", default=os.environ.get("DASHSCOPE_WORKSPACE_ID", ""))
    parser.add_argument("--region", default="beijing")
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    if np is None or torch is None:
        missing = "numpy" if np is None else "torch"
        emit({"event": "error", "code": "local_dependency_missing",
              "message": f"Local ASR needs {missing}; re-run the installer to add it."})
        return 3
    model_path = resolve_model(args)
    if model_path is None:
        emit({"event": "error", "code": "local_model_missing",
              "message": "Local ASR model not found. Put haas-ja-ternary.safetensors in the "
                         "local-asr model directory and restart."})
        return 2
    args.model_path = model_path
    if not args.haas_repo:
        args.haas_repo = str(model_path.parent)
    if args.threads > 0 and torch is not None:
        torch.set_num_threads(args.threads)
    elif args.threads <= 0 and torch is not None:
        physical = getattr(os, "cpu_count", lambda: None)() or 4
        half = int(os.environ.get("LIVE_INTERPRETER_LOCAL_ASR_THREADS", "0") or 0)
        torch.set_num_threads(max(1, half or (int(physical) - 2)))
    try:
        haas, model = read_haas(args)
    except ImportError as exc:
        emit({"event": "error", "code": "local_dependency_missing",
              "message": f"Local ASR needs a dependency that is not installed: {exc}. "
                         f"Re-run the installer to add torch/sentencepiece."})
        return 3
    except (OSError, RuntimeError) as exc:
        emit({"event": "fatal_error", "code": "local_model_load_failed",
              "message": f"Local ASR model load failed: {type(exc).__name__}: {exc}"[:300]})
        return 2

    pipeline = build_pipeline(args)
    glossary_config = getattr(pipeline.glossary, "config", None) if pipeline.glossary is not None else None
    mt_terms_count = len(glossary_config.mt_terms()) if glossary_config is not None else 0
    emit({"event": "session_config", "model": model_path.name,
          "source_language": args.source_language, "target_language": args.target_language,
          "engine": "local-haas", "hotwords": "", "mt_mode": args.mt_mode,
          "vad_threshold": args.vad_threshold,
          "max_end_silence": args.max_end_silence})
    emit({"event": "hotword_vocabulary", "asr_terms": 0, "mt_terms": mt_terms_count,
          "note": "local engine has no ASR speech-biasing"})
    emit({"event": "ready"})

    import queue as _queue

    vad = EnergyVad(threshold=args.vad_threshold, end_silence_ms=args.max_end_silence,
                    min_voiced_ms=args.min_voiced_ms, max_sentence_s=args.max_sentence_s)
    # 30 ms hops, matching the reference live.py.  The hop must be the unit the
    # VAD counts in: 100 ms frames made "300 ms voiced" mean 3 s of speech and
    # silently rejected whole utterances.
    frame_bytes = int(TARGET_HZ * BYTES_PER_SAMPLE * 30 / 1000)
    stop = threading.Event()
    counter = 0
    total = 0
    pending = bytearray()
    buffer_lock = threading.RLock()
    decode_queue: "_queue.Queue[object]" = _queue.Queue(maxsize=16)
    _DONE = object()

    def enqueue_piece(item_obj: object) -> None:
        try:
            decode_queue.put_nowait(item_obj)
        except _queue.Full:
            try:
                decode_queue.get_nowait()
            except _queue.Empty:
                pass
            emit({"event": "warning", "code": "local_queue_drop",
                  "message": "local decode backlog full; dropped oldest audio segment"})
            try:
                decode_queue.put_nowait(item_obj)
            except _queue.Full:
                pass

    def heartbeat() -> None:
        while not stop.wait(5.0):
            emit({"event": "heartbeat"})

    threading.Thread(target=heartbeat, name="local-asr-heartbeat", daemon=True).start()

    def transcribe_worker() -> None:
        nonlocal counter
        while True:
            item = decode_queue.get()
            if item is _DONE:
                return
            assert isinstance(item, dict)
            began = time.monotonic()
            try:
                with torch.inference_mode():
                    text = model.transcribe([item["tensor"]])[0]
            except Exception as exc:  # keep the stream alive on a bad piece
                emit({"event": "warning", "code": "local_decode_failed",
                      "message": f"local decode failed: {type(exc).__name__}: {exc}"[:300]})
                continue
            lines = split_text(text, args.max_line_chars)
            span = max(1e-3, float(item["end_s"]) - float(item["begin_s"]))
            took = time.monotonic() - began
            if took > span:
                emit({"event": "warning", "code": "local_behind",
                      "message": f"local decode took {took:.2f}s for {span:.2f}s of audio"})
            # One utterance can become several subtitle lines.  Give each line
            # its own share of the span: reusing the whole span made every line
            # of a split report the same begin/end and broke the overlay order.
            begin = float(item["begin_s"])
            end = float(item["end_s"])
            per_line = (end - begin) / max(1, len(lines))
            for index, piece in enumerate(lines):
                counter += 1
                line_begin = begin + per_line * index
                line_end = begin + per_line * (index + 1)
                sentence_id = f"L{counter}"
                pipeline.submit(stages.Sentence(
                    sentence_id=sentence_id, source=piece, final=True,
                    begin_ms=round(line_begin * 1000), end_ms=round(line_end * 1000)))

    pipeline.start("local-asr-pipeline")
    decode_thread = threading.Thread(target=transcribe_worker, name="local-asr-decode", daemon=True)
    decode_thread.start()

    stdin = sys.stdin.buffer
    position = 0.0
    try:
        while True:
            data = stdin.read1(frame_bytes or 1) if hasattr(stdin, "read1") else stdin.read(frame_bytes)
            if not data:
                break
            pending.extend(data)
            while len(pending) >= frame_bytes:
                frame = bytes(pending[:frame_bytes])
                del pending[:frame_bytes]
                samples = np.frombuffer(frame, dtype="<i2").astype(np.float32) / 32768.0
                position += 30 / 1000.0
                total += len(frame)
                piece = vad.push(samples, position)
                if piece is not None:
                    piece["tensor"] = torch.from_numpy(piece.pop("audio").astype(np.float32))
                    enqueue_piece(piece)
    except (BrokenPipeError, KeyboardInterrupt):
        pass
    finally:
        with buffer_lock:
            tail = vad.flush(position)
        if tail is not None:
            tail["tensor"] = torch.from_numpy(tail.pop("audio").astype(np.float32))
            enqueue_piece(tail)
        try:
            decode_queue.put(_DONE, timeout=2.0)
        except _queue.Full:
            try:
                decode_queue.get_nowait()
            except _queue.Empty:
                pass
            decode_queue.put_nowait(_DONE)
        decode_thread.join(timeout=30.0)
        stop.set()
        # Let queued sentences and any in-flight translation/fallback finish.
        pipeline.stop_after_drain(15.0)
    emit({"event": "usage_summary", "engine": "local-haas",
          "audio_seconds": round(total / (TARGET_HZ * BYTES_PER_SAMPLE), 2),
          "sentences": counter})
    emit({"event": "finished"})
    return 0


if __name__ == "__main__":
    if np is None:
        emit({"event": "error", "code": "local_dependency_missing",
              "message": "Local ASR needs numpy; re-run the installer to add it."})
        raise SystemExit(3)
    import runtime_safety
    raise SystemExit(runtime_safety.guard("local-asr", main))