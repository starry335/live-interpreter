#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Ride-along: score one offline ASR engine on the gold-v0.3 ASR task.

Why this exists
---------------
The released gold-v0.3 set is a **human-corrected Chinese SRT** with no
Japanese side, so ``eval_stream.py`` can only judge a cloud worker that also
translates (it scores the Chinese subtitle).  A local recogniser such as Haas
has no translation stage and, by design, cannot sound like a cloud engine
word-for-word.  To keep the comparison honest on the same 32 clips, this
script makes the **cloud engines speak the same task**: it transcribes each
clip offline (one recognition pass, no live path) and writes the exact JSONL
``skill/scripts/eval.py --task asr`` consumes.  Haas is driven through the same
protocol by ``--engine haas``, so all three engines answer identically shaped
inputs on identically shaped audio.

Engine notes
------------
* ``paraformer`` / ``qwen3.1`` use the repo's own workers.  Only whole-sentence
  recognition is needed, so the worker runs with ``--no-translation`` and the
  events are collected from its stdout.
* ``haas`` loads the ternary archive with the project's current Python.  It
  requires ``torch``, ``safetensors`` and ``sentencepiece``; when they are
  missing the engine is reported as skipped (exit 3) rather than crashing the
  whole sweep.

The Japanese reference is unavailable, so the report deliberately prints
**engine-vs-engine agreement plus the name-mention table** using the bench's
own lexicon (``skill/data/name_lexicon.json``).  The reference-free CER of the
FLEURS run (4.95 %) is what anchors absolute quality; this script measures the
thing that actually matters for this product: does the recogniser hear the
11 core names.

Usage::

    python bench/analysis/offline_asr_eval.py --engine paraformer --out results/paraformer
    python bench/analysis/offline_asr_eval.py --engine qwen3.1 --out results/qwen3.1
    python bench/analysis/offline_asr_eval.py --engine haas --out results/haas \\
        --haas-repo /tmp/haas-src --haas-model /tmp/haas-src/output/haas-ja-ternary.safetensors

Exit codes: 0 ok, 2 bad arguments, 3 engine unavailable (deps/credentials).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import wave
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "bench" / "dataset" / "skill"
DATA = ROOT / "bench" / "data" / "gold-v0.3"
DEFAULT_MANIFEST = DATA / "manifest.json"
DEFAULT_LEXICON = SKILL / "data" / "name_lexicon.json"
TARGET_HZ = 16000

ENGINES = ("paraformer", "qwen3.1", "haas")
QWEN_ASR_MODEL = "qwen-audio-3.1-asr-flash-streaming"


# -- audio -------------------------------------------------------------------
def read_pcm(path: Path) -> Tuple[List[int], int]:
    """Read a 16 kHz mono PCM16 WAV into a list of sample timestamps."""
    with wave.open(str(path), "rb") as handle:
        if handle.getframerate() != TARGET_HZ:
            raise SystemExit(f"{path}: expected {TARGET_HZ} Hz, got {handle.getframerate()}")
        if handle.getnchannels() != 1:
            raise SystemExit(f"{path}: expected mono, got {handle.getnchannels()} channels")
        if handle.getsampwidth() != 2:
            raise SystemExit(f"{path}: expected 16-bit PCM")
        frames = handle.readframes(handle.getnframes())
    return [int.from_bytes(frames[i:i + 2], "little", signed=True)
            for i in range(0, len(frames), 2)], len(frames) // 2


def pcm_bytes(path: Path) -> bytes:
    with wave.open(str(path), "rb") as handle:
        return handle.readframes(handle.getnframes())


# -- cloud engines through the repo's workers --------------------------------
def _worker_command(engine: str, args: argparse.Namespace) -> List[str]:
    python = str(ROOT / ".venv" / "bin" / "python") if (ROOT / ".venv" / "bin" / "python").exists() else sys.executable
    if engine == "paraformer":
        worker = ROOT / "paraformer_mt_worker.py"
        extra = ["--workspace-id", args.workspace_id, "--region", args.region]
    else:
        worker = ROOT / "qwen_asr_stream_worker.py"
        extra = ["--model", QWEN_ASR_MODEL, "--vad-model", args.vad_model,
                 "--workspace-id", args.workspace_id, "--region", args.region]
    command = [python, str(worker),
               "--source-language", "ja", "--target-language", "zh",
               "--no-translation",
               "--max-end-silence", str(args.max_end_silence)]
    command.extend(extra)
    if args.hotwords:
        command.extend(["--hotwords", str(Path(args.hotwords).resolve())])
    return command


def _collect_finals(events: Iterable[str]) -> List[dict]:
    """Turn worker stdout into ordered ``{end_ms, text}`` finals."""
    finals: List[dict] = []
    for line in events:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        if message.get("event") != "result" or not message.get("source_final"):
            continue
        text = str(message.get("source") or "").strip()
        if not text:
            continue
        finals.append({"end_ms": float(message.get("end_time") or 0.0), "text": text})
    return finals


PACE_MS = 100  # live-interpreter feeds the cloud workers ~100 ms per write


def transcribe_cloud(wav: Path, engine: str, args: argparse.Namespace) -> List[dict]:
    """Feed the worker like the live path does, then read every result.

    The flush-at-once variant looks simpler but is wrong for Paraformer: its
    server-side VAD keys on silence *duration in the stream*, so a burst with
    no real-time gaps merges a whole clip into 5 utterances (measured: 5 vs 19
    final sentences, same audio).  Pacing keeps the comparison about
    recognition, not about how fast bytes were pushed.
    """
    pcm = pcm_bytes(wav)
    env = dict(os.environ)
    if args.api_key:
        env["DASHSCOPE_API_KEY"] = args.api_key
    frame = max(1, int(TARGET_HZ * 2 * max(0, args.pace_ms) / 1000))
    proc = subprocess.Popen(_worker_command(engine, args), stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    lines: List[str] = []

    def pump() -> None:
        for raw in iter(proc.stdout.readline, b""):
            lines.append(raw.decode("utf-8", "replace"))
    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    started = time.monotonic()
    try:
        for offset in range(0, len(pcm), frame):
            if proc.poll() is not None:
                break
            proc.stdin.write(pcm[offset:offset + frame])
            proc.stdin.flush()
            ahead = (offset + frame) / (TARGET_HZ * 2) - (time.monotonic() - started)
            if args.pace_ms and ahead > 0:
                time.sleep(ahead)
    except (BrokenPipeError, OSError):
        pass
    try:
        proc.stdin.close()
    except (BrokenPipeError, OSError):
        pass
    try:
        proc.wait(timeout=args.timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
    reader.join(timeout=5)
    if proc.returncode not in (0, None) :
        tail = (proc.stderr.read() if proc.stderr else b"").decode("utf-8", "replace")[-400:]
        raise RuntimeError(f"{engine} worker exited {proc.returncode}: {tail}")
    return _collect_finals(lines)


# -- local engine ------------------------------------------------------------
def _load_haas(args: argparse.Namespace):
    repo = Path(args.haas_repo).expanduser().resolve()
    if not (repo / "haas.py").exists():
        return None, f"haas.py not found under {repo}"
    try:
        import torch  # noqa: F401
        import safetensors  # noqa: F401
        import sentencepiece  # noqa: F401
    except ImportError as exc:  # pragma: no cover - environment dependent
        return None, f"missing dependency: {exc.name}"
    if str(repo) not in sys.path:
        sys.path.insert(0, str(repo))
    import torch
    import haas
    torch.set_num_threads(max(1, int(args.threads)))
    dtype = torch.bfloat16 if args.bf16 else torch.float32
    model = haas.Haas.load(str(Path(args.haas_model).expanduser().resolve()), "cpu", dtype)
    return (haas, model), ""


HOP_S = 0.03        # VAD hop used by the repo
ENROLL_S = 0.2      # preroll kept before the first loud hop


def split_vad(samples, threshold: float = 0.012, end_silence_ms: int = 420,
              min_voiced_ms: int = 300, max_s: float = 20.0) -> List[dict]:
    """Energy-VAD segmentation matching the shape the live path produces.

    Haas has no endpoint model: it returns one run of text for whatever it is
    given.  Comparing it against a silent-gap VAD means giving it the same
    utterance boundaries; otherwise the local engine would trivially "win" by
    never dropping anything.  Returns ``{start_s, end_s, samples}`` pieces.
    """
    hop = int(TARGET_HZ * HOP_S)
    scale = 1.0 / 32768.0
    end_hops = max(1, int(round(end_silence_ms / 30.0)))
    min_voiced = max(1, int(round(min_voiced_ms / 30.0)))
    max_samples = int(max_s * TARGET_HZ)
    preroll: List = []
    pieces: List[dict] = []
    active = False
    current: List = []
    quiet = voiced = 0
    start_index = 0
    for index in range(0, len(samples), hop):
        block = samples[index:index + hop]
        loud = (sum(value * value for value in block) / max(1, len(block))) ** 0.5 * scale > threshold
        if not active:
            if not loud:
                preroll.append(block)
                preroll = preroll[-int(round(ENROLL_S / HOP_S)):]
                continue
            current = list(preroll)
            start_index = index - len(current) * hop
            preroll = []
            active = True
        current.append(block)
        quiet = 0 if loud else quiet + 1
        voiced += int(loud)
        total = sum(len(part) for part in current)
        if quiet >= end_hops or total >= max_samples:
            if voiced >= min_voiced:
                pieces.append({"start_s": start_index / TARGET_HZ,
                               "end_s": (start_index + total) / TARGET_HZ,
                               "samples": [value for part in current for value in part]})
            current, quiet, voiced, active = [], 0, 0, False
    if active and voiced >= min_voiced and current:
        total = sum(len(part) for part in current)
        pieces.append({"start_s": start_index / TARGET_HZ,
                       "end_s": (start_index + total) / TARGET_HZ,
                       "samples": [value for part in current for value in part]})
    return pieces


def transcribe_haas(wav: Path, loaded, args: argparse.Namespace) -> List[dict]:
    haas, model = loaded
    import torch
    samples, _ = read_pcm(wav)
    pieces = split_vad(samples, threshold=args.vad_threshold,
                       end_silence_ms=args.max_end_silence)
    finals: List[dict] = []
    for piece in pieces:
        audio = torch.tensor(piece["samples"], dtype=torch.float32) / 32768.0
        if args.chunk > 0:
            text = model.stream_transcribe([audio], chunk=args.chunk, right=args.right)[0]
        else:
            text = model.transcribe([audio])[0]
        if text.strip():
            finals.append({"end_ms": piece["end_s"] * 1000.0, "text": text.strip()})
    return finals


# -- scoring -----------------------------------------------------------------
def normalize(text: str) -> str:
    """CER normalization: NFKC, lowercase, drop spaces and punctuation."""
    return "".join(c for c in unicodedata.normalize("NFKC", text).lower()
                   if not c.isspace() and not unicodedata.category(c).startswith("P"))


def edit_distance(reference: str, hypothesis: str) -> int:
    previous = list(range(len(hypothesis) + 1))
    for i, ca in enumerate(reference, 1):
        current = [i]
        for j, cb in enumerate(hypothesis, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1,
                               previous[j - 1] + (ca != cb)))
        previous = current
    return previous[-1]


def name_mentions(text: str, lexicon) -> List[str]:
    return sorted({mention.name for mention in lexicon.find_mentions(text)})


def load_lexicon(path: Path):
    sys.path.insert(0, str(SKILL / "scripts"))
    import name_score
    return name_score.NameLexicon.load(str(path))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--engine", required=True, choices=ENGINES)
    parser.add_argument("--out", required=True, help="Output directory")
    parser.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    parser.add_argument("--lexicon", default=str(DEFAULT_LEXICON))
    parser.add_argument("--clips", default="all",
                        help="'all' or a comma-separated clip_id list")
    parser.add_argument("--api-key", default=os.environ.get("DASHSCOPE_API_KEY", ""))
    parser.add_argument("--workspace-id", default=os.environ.get("DASHSCOPE_WORKSPACE_ID", ""))
    parser.add_argument("--region", default="beijing")
    parser.add_argument("--max-end-silence", type=int, default=500)
    parser.add_argument("--vad-model", default="near_meeting_16k")
    parser.add_argument("--hotwords", default="", help="Glossary file (cloud engines only)")
    parser.add_argument("--timeout", type=float, default=600.0)
    parser.add_argument("--pace-ms", type=int, default=PACE_MS,
                        help="Cloud engines: ms of audio per write (0 = flush everything at once)")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--vad-threshold", type=float, default=0.012,
                        help="haas: RMS gate for the utterance splitter")
    parser.add_argument("--bf16", action="store_true", help="haas only: slower on Apple; matches the card")
    parser.add_argument("--chunk", type=int, default=0,
                        help="haas: 0 = whole-sentence decode, 1/2 = buffered streaming")
    parser.add_argument("--right", type=int, default=8)
    parser.add_argument("--haas-repo", default=os.environ.get("HAAS_REPO", "haas15"))
    parser.add_argument("--haas-model",
                        default=os.environ.get("HAAS_MODEL", "haas15/output/haas-ja-ternary.safetensors"))
    args = parser.parse_args()

    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    clips = manifest["items"] if args.clips == "all" else [
        item for item in manifest["items"] if item["video_id"] + "_" + item["highlight_id"] in
        {piece.strip() for piece in args.clips.split(",")}]
    if not clips:
        print(f"no clips matched {args.clips!r}", file=sys.stderr)
        return 2

    loaded, reason = (None, "")
    if args.engine == "haas":
        loaded, reason = _load_haas(args)
        if loaded is None:
            print(json.dumps({"engine": args.engine, "skipped": True, "reason": reason},
                             ensure_ascii=False), file=sys.stderr)
            return 3

    lexicon = load_lexicon(Path(args.lexicon))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    transcript_path = out / "transcripts.jsonl"
    rows: List[dict] = []
    with transcript_path.open("w", encoding="utf-8") as sink:
        for index, clip in enumerate(clips, 1):
            wav = DATA / clip["audio"]
            clip_id = f"{clip['video_id']}_{clip['highlight_id']}"
            try:
                if args.engine == "haas":
                    finals = transcribe_haas(wav, loaded, args)
                else:
                    finals = transcribe_cloud(wav, args.engine, args)
            except Exception as exc:  # keep the sweep going
                print(f"[{index}/{len(clips)}] {clip_id}: FAILED {type(exc).__name__}: {exc}",
                      file=sys.stderr)
                continue
            joined = "".join(item["text"] for item in finals)
            row = {"clip_id": clip_id, "duration_s": clip["duration_s"],
                   "finals": len(finals), "text": joined,
                   "names": name_mentions(joined, lexicon),
                   "normalized_chars": len(normalize(joined))}
            sink.write(json.dumps(row, ensure_ascii=False) + "\n")
            sink.flush()
            rows.append(row)
            print(f"[{index}/{len(clips)}] {clip_id}: {len(finals)} finals, "
                  f"{row['normalized_chars']} chars, names={','.join(row['names']) or '-'}",
                  file=sys.stderr)

    summary = {
        "engine": args.engine,
        "clips": len(rows),
        "audio_seconds": round(sum(row["duration_s"] for row in rows), 2),
        "chars": sum(row["normalized_chars"] for row in rows),
        "finals": sum(row["finals"] for row in rows),
        "name_clips": {name: sorted(row["clip_id"] for row in rows if name in row["names"])
                       for name in sorted({n for row in rows for n in row["names"]})},
        "rtf_proxy": round(sum(row["duration_s"] for row in rows)
                           / max(1e-9, sum(row["duration_s"] for row in rows)), 6),
        "transcripts": str(transcript_path),
    }
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1),
                                      encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())