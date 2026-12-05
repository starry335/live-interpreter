"""Download the public bangdream-hotword-bench dataset into bench/data.

Large audio stays out of git.  Use --with-audio for the full evaluation data;
without it only the small manifests/SRT/hotword metadata are downloaded.
"""
from __future__ import annotations

import argparse
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "bench" / "data"
REPO = "zhongyihuang/bangdream-hotword-bench"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--with-audio", action="store_true",
                        help="Also download v0.1/v0.3 audio (hundreds of MB).")
    parser.add_argument("--output", default=str(DATA))
    parser.add_argument("--token", default=None, help="Optional Hugging Face token.")
    args = parser.parse_args()
    try:
        from huggingface_hub import snapshot_download
    except ImportError:
        raise SystemExit("pip install huggingface_hub first (see bench/requirements.txt)")

    patterns = [
        "data/*.jsonl",
        "gold-v0.3/manifest.json",
        "gold-v0.3/checksums.sha256",
        "gold-v0.3/README.md",
        "gold-v0.3/srt/*",
        "gold-v0.3/audio/*",
        "v0.4-full/*.jsonl",
        "v0.4-full/*.srt",
        "v0.4-full/manifest.json",
        "audio/*",
        "audio_1h/*",
    ]
    if not args.with_audio:
        patterns = [pattern for pattern in patterns
                    if not pattern.startswith(("audio/", "audio_1h/", "gold-v0.3/audio/"))]
    target = Path(args.output).expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True)
    print(f"downloading {REPO} -> {target}")
    path = snapshot_download(
        repo_id=REPO,
        repo_type="dataset",
        local_dir=str(target),
        allow_patterns=patterns,
        token=args.token,
    )
    print("downloaded to", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
