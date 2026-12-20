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

TARGET_HZ = 16000
BYTES_PER_SAMPLE = 2
FRAME_MS = 100
DEFAULT_MODEL_CANDIDATES = (
    "~/Library/Application Support/LiveInterpreter/models/haas-ja-ternary.safetensors",
    "~/Documents/livetrans/models/haas-ja-ternary.safetensors",
)
MODEL_FILENAME = "haas-ja-ternary.safetensors"


def emit(payload: Dict[str, object]) -> None:
    """Write one JSONL event (ASCII-safe, like every other worker)."""
    try:
        sys.stdout.write(json.dumps(payload, ensure_ascii=True) + "\n")
        sys.stdout.flush()
    except (BrokenPipeError, OSError):
        pass


def model_search_paths(explicit: str = "", env_dir: str = "") -> List[Path]:
    """Candidate locations, in priority order.

    Exposed as a function so the launcher and the tests agree on one list.
    """
    paths: List[Path] = []
    if explicit:
        paths.append(Path(explicit).expanduser())
    if env_dir:
        paths.append(Path(env_dir).expanduser() / MODEL_FILENAME)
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

    def __init__(self, threshold: float = 0.012, preroll_ms: int = 200,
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

    def push(self, samples, position_s: float) -> Optional[Dict[str, object]]:
        """Feed one hop.  ``samples`` is float32 in [-1, 1] or raw PCM16.

        Accepting PCM16 as well keeps the gate testable without numpy: the
        dependency only matters for the model, not for the segmentation maths.
        """
        loud = _rms(samples) > self.threshold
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


class SentenceTranslator:
    """Translate final sentences with the same glossary the cloud workers use.

    Localising the recogniser must not localise the rest of the pipeline: the MT
    step, the glossary terms and the hold/append behaviour stay identical.  This
    mirrors ``paraformer_mt_worker.translate`` -- same prompt builder, same
    ``translation_options``/glossary payload, same retry shape -- so a session
    behaves the same whichever ASR produced the sentence.
    """

    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.enabled = bool(getattr(args, "translation_enabled", True))
        self.config = None
        path = str(getattr(args, "hotwords", "") or "").strip()
        if path:
            try:
                import hotwords
                self.config = hotwords.load(path)
            except Exception as exc:  # a bad glossary must not kill the session
                emit({"event": "warning",
                      "message": f"glossary ignored: {type(exc).__name__}: {exc}"})
                self.config = None
        host = (f"{args.workspace_id}.cn-beijing.maas.aliyuncs.com"
                if getattr(args, "workspace_id", "") else "dashscope.aliyuncs.com")
        self.url = f"https://{host}/compatible-mode/v1/chat/completions"
        self.api_key = os.environ.get("DASHSCOPE_API_KEY", "").strip()
        self.history: List[str] = []
        self.stop = threading.Event()
        self.queue: "list[Dict[str, object]]" = []
        self.lock = threading.Lock()

    def submit(self, sentence_id: str, text: str) -> None:
        if not self.enabled:
            return
        if not self.api_key:
            emit({"event": "warning", "code": "no_api_key",
                  "message": "未配置 API Key，字幕只显示原文。"})
            self.enabled = False
            return
        with self.lock:
            self.queue.append({"sentence_id": sentence_id, "text": text})
        emit({"event": "translation_queued", "sentence_id": sentence_id})

    def run(self) -> None:
        while not self.stop.is_set():
            with self.lock:
                item = self.queue.pop(0) if self.queue else None
            if item is None:
                self.stop.wait(0.05)
                continue
            self._translate_item(item)

    def _translate_item(self, item: Dict[str, object]) -> None:
        import json as _json
        import urllib.error
        import urllib.request

        text = str(item["text"])
        sentence_id = str(item["sentence_id"])
        emit({"event": "translation_started", "sentence_id": sentence_id})
        terms = []
        if self.config is not None:
            import hotwords
            try:
                terms = self.config.select_mt_terms(text, history=self.history)
            except Exception:
                terms = []
            if terms:
                emit({"event": "hotword_hit", "sentence_id": sentence_id,
                      "source": text[:120],
                      "terms": [{"source": t.source, "target": t.target} for t in terms]})
        import hotwords
        body = {
            "model": self.args.mt_model,
            "enable_thinking": False,
            "temperature": 0.2,
            "max_tokens": 1024,
            "messages": [
                {"role": "system",
                 "content": hotwords.build_system_prompt(
                     self.args.mt_mode, terms,
                     source_language=self.args.source_language,
                     target_language=self.args.target_language)},
                {"role": "user", "content": _json.dumps(
                    {"current_text": text}, ensure_ascii=False)},
            ],
        }
        if terms:
            body["messages"][1]["content"] = _json.dumps(
                {"current_text": text,
                 "glossary": [{"source": t.source, "target": t.target} for t in terms]},
                ensure_ascii=False)
        request = urllib.request.Request(
            self.url, data=_json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Authorization": f"Bearer {self.api_key}",
                     "Content-Type": "application/json"}, method="POST")
        started = time.monotonic()
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                payload = _json.loads(response.read() or b"{}")
        except Exception as exc:  # keep subtitles flowing without translation
            emit({"event": "translation_failed", "sentence_id": sentence_id,
                  "reason": f"{type(exc).__name__}: {exc}"[:200], "fallback": True})
            emit({"event": "result", "sentence_id": sentence_id, "translation": text,
                  "translation_final": True, "fallback": True})
            return
        translated = ""
        try:
            translated = str(payload["choices"][0]["message"]["content"] or "").strip()
        except (KeyError, IndexError, TypeError):
            translated = ""
        usage = payload.get("usage") or {}
        emit({"event": "translation_usage", "model": self.args.mt_model,
              "usage": usage, "latency_ms": round((time.monotonic() - started) * 1000)})
        if self.config is not None:
            try:
                translated = self.config.postprocess(translated)
            except Exception:
                pass
        if not translated:
            emit({"event": "translation_failed", "sentence_id": sentence_id,
                  "reason": "empty translation", "fallback": True})
            translated = text
        self.history.append(text)
        self.history = self.history[-8:]
        emit({"event": "result", "sentence_id": sentence_id,
              "translation": translated, "translation_final": True})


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
    parser.add_argument("--vad-threshold", type=float, default=0.012)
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
    parser.add_argument("--mt-model", default="qwen3.8-max")
    parser.add_argument("--mt-mode", default="reference")
    parser.add_argument("--context-turns", type=int, default=0)
    parser.add_argument("--workspace-id", default="")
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

    emit({"event": "session_config", "model": model_path.name,
          "source_language": args.source_language, "target_language": args.target_language,
          "engine": "local-haas", "hotwords": "", "vad_threshold": args.vad_threshold,
          "max_end_silence": args.max_end_silence})
    emit({"event": "hotword_vocabulary", "asr_terms": 0, "mt_terms": 0,
          "note": "local engine has no ASR speech-biasing"})
    emit({"event": "ready"})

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
    queue: "list[Dict[str, object]]" = []
    queue_lock = threading.Lock()
    speaking: List[bool] = [False]

    def heartbeat() -> None:
        while not stop.wait(5.0):
            emit({"event": "heartbeat"})

    threading.Thread(target=heartbeat, name="local-asr-heartbeat", daemon=True).start()

    def transcribe_worker() -> None:
        nonlocal counter
        while not stop.is_set():
            with queue_lock:
                item = queue.pop(0) if queue else None
            if item is None:
                stop.wait(0.02)
                continue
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
                emit({"event": "result", "sentence_id": sentence_id,
                      "source": piece, "source_final": True,
                      "begin_time": round(line_begin * 1000),
                      "end_time": round(line_end * 1000),
                      "latency_ms": round(took * 1000)})
                translator.submit(sentence_id, piece)

    threading.Thread(target=transcribe_worker, name="local-asr-decode", daemon=True).start()

    translator = SentenceTranslator(args)
    threading.Thread(target=translator.run, name="local-asr-mt", daemon=True).start()

    stdin = sys.stdin.buffer
    position = 0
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
                speaking[0] = True
                piece = vad.push(samples, position)
                if piece is not None:
                    piece["tensor"] = torch.from_numpy(piece.pop("audio").astype(np.float32))
                    with queue_lock:
                        queue.append(piece)
    except (BrokenPipeError, KeyboardInterrupt):
        pass
    finally:
        # Let the decoder finish the queue before the process exits; decoding is
        # ~15x faster than real time, so this is a bounded, short wait.
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            with queue_lock:
                if not queue:
                    break
            time.sleep(0.02)
        stop.set()
        time.sleep(0.05)
        # Let queued translations finish so the last subtitle is not left
        # half-translated when the session stops.
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            with translator.lock:
                if not translator.queue:
                    break
            time.sleep(0.05)
        translator.stop.set()
    with buffer_lock:
        tail = vad.flush(position)
    if tail is not None:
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
    raise SystemExit(main())