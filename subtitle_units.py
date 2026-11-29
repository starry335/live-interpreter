"""Subtitle unit helpers: pause-split fragment joints and text probes.

The Qwen 3.1 worker splits one spoken sentence into two ASR sentences when the
speaker pauses before the verb.  Translating each fragment on its own mirrors
Japanese word order, so the worker re-translates a continuation pair together
and uses ``||`` to mark the fragment boundary in the Chinese output.
"""
from __future__ import annotations

import re
from typing import Optional, Tuple

# A source that ends with one of these is a clause fragment, not a full
# sentence: the predicate still lives in the next subtitle.
CONTINUATION_ENDINGS = (
    "て", "で", "けど", "けれど", "けれども", "から", "ので", "のに", "し",
    "が", "を", "に", "は", "も", "と", "ば", "ながら", "たり", "って",
    "なら", "たら", "の",
)
_TERMINAL_STRIP = "。、！？…‥!?,.\u3000 \t\n"
_JOINT_SEP_RE = re.compile(r"\s*[|｜‖]{1,2}\s*")
_KANA_RE = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff]")
MAX_JOINT_CHARS = 80
MAX_JOINT_GAP_MS = 1200


def strip_terminal(text: str) -> str:
    return (text or "").strip().rstrip(_TERMINAL_STRIP)


def is_continuation_source(text: str) -> bool:
    """True when a finalized ASR sentence is only the front half of a clause."""
    stripped = strip_terminal(text)
    if not stripped:
        return False
    return stripped.endswith(CONTINUATION_ENDINGS)


def should_joint_refine(
    previous_source: str,
    previous_end_ms: object,
    current_begin_ms: object,
    current_source: str,
    max_gap_ms: int = MAX_JOINT_GAP_MS,
    max_chars: int = MAX_JOINT_CHARS,
) -> bool:
    """Whether the two finalized fragments are one utterance split by a pause."""
    if not previous_source or not current_source:
        return False
    if not is_continuation_source(previous_source):
        return False
    if len(strip_terminal(previous_source)) + len(strip_terminal(current_source)) > max_chars:
        return False
    try:
        gap = float(current_begin_ms) - float(previous_end_ms)
    except (TypeError, ValueError):
        return False
    if gap < 0 or gap > float(max_gap_ms):
        return False
    return True


def parse_joint_output(text: str) -> Optional[Tuple[str, str]]:
    """Split ``<previous>||<current>`` into its two Chinese halves.

    Exactly one separator and two non-empty halves are required; anything else
    (no marker, extra markers, explanations) is rejected so the caller can fall
    back to independent translation.
    """
    if not text:
        return None
    parts = _JOINT_SEP_RE.split(text.strip().strip("`\"' "))
    if len(parts) != 2:
        return None
    left, right = parts[0].strip(), parts[1].strip()
    if not left or not right:
        return None
    if _JOINT_SEP_RE.search(left) or _JOINT_SEP_RE.search(right):
        return None
    return left, right


def contains_kana(text: str) -> bool:
    """True when a translation still carries Japanese kana (a leak)."""
    return bool(_KANA_RE.search(text or ""))


JOINT_INSTRUCTION = (
    "\nYour input has fragment_a and fragment_b: two consecutive Japanese fragments "
    "that were split by a short pause in the middle of ONE utterance. Translate them "
    "together into one fluent, natural Chinese utterance. Reorder the clauses the way "
    "a Chinese speaker would say it; never keep Japanese word order. Output exactly one "
    "line in the form <chinese of fragment_a>||<chinese of fragment_b>, with exactly one "
    "literal separator || placed at the semantic boundary; the text before || must "
    "correspond to fragment_a and the text after || to fragment_b. No explanation, no "
    "line breaks, no extra text."
)


def build_joint_system_prompt(base_prompt: str) -> str:
    return (base_prompt or "") + JOINT_INSTRUCTION


def build_joint_user_content(previous_source: str, current_source: str) -> str:
    import json

    return json.dumps(
        {"fragment_a": previous_source, "fragment_b": current_source},
        ensure_ascii=False,
    )


NO_KANA_INSTRUCTION = (
    "\nOnly Chinese characters are allowed in the output. Render Japanese proper "
    "nouns with their common Chinese name or a Chinese transliteration; never keep "
    "Japanese kana (hiragana/katakana) in the translation."
)

# Legacy short-context hint (kept for --context-units 0 behaviour).
SHORT_CONTEXT_SUFFIX = (
    "\n这是实时字幕里的短句。结合上一句译成自然中文；"
    "不要逐词直译，也不要重复上一句。只输出当前句译文。"
)

# --- context isolation / bleed guard ----------------------------------------
CONTEXT_TAG_INSTRUCTION = (
    "\n<context> 里是前几句字幕，只用于消歧名字/指代；<current> 里才是要翻译的当前句。"
    "只翻译 <current> 内的内容，绝不能复述、引用、合并、补全 <context> 里的任何内容；"
    "<context> 不改变当前句的主语/人称/事实。"
    "专有名词（人名/组合名）只有在 <current> 原文里出现时才能出现在译文中；"
    "<context> 里出现过、但 <current> 没出现的名字，本句译文绝对不能带出来。"
    "只输出当前句的中文译文。"
)


def build_tagged_user_content(context, current: str) -> str:
    """Tagged user message: isolated <context> block + <current> to translate."""
    lines = ["<context>"]
    for index, item in enumerate(context, 1):
        source = str(item.get("source", "")).strip()
        translation = str(item.get("translation", "")).strip()
        if not (source or translation):
            continue
        lines.append(f"[{index}] 日文：{source} / 中文：{translation}")
    lines.append("</context>")
    lines.append("<current>")
    lines.append(str(current))
    lines.append("</current>")
    return "\n".join(lines)


def longest_common_substring(first: str, second: str) -> int:
    """Longest common substring length (inputs are short subtitle lines)."""
    a = str(first or "")
    b = str(second or "")
    if not a or not b:
        return 0
    previous = [0] * (len(b) + 1)
    best = 0
    for ca in a:
        current = [0] * (len(b) + 1)
        for index, cb in enumerate(b, 1):
            if ca == cb:
                current[index] = previous[index - 1] + 1
                if current[index] > best:
                    best = current[index]
        previous = current
    return best


def context_bleed_reason(source: str, translated: str,
                         context_translations, lcs_threshold: int = 8,
                         ratio: float = 2.5) -> Optional[str]:
    """Return a reason when the output copied context or ballooned past the source.

    ``context_translations`` are the Chinese translations of the last N
    subtitles.  A long common substring means the model merged/repeated a
    previous line (the main meaning regression seen in the full v0.3 run);
    a grossly longer output points at added content.
    """
    text = str(translated or "").strip()
    if not text:
        return None
    for previous in context_translations or ():
        previous = str(previous or "").strip()
        if len(previous) < lcs_threshold:
            continue
        if longest_common_substring(text, previous) >= lcs_threshold:
            return "copied_context"
    source_length = max(1, len(str(source or "").strip()))
    if len(text) > max(ratio * source_length + 10, source_length + 40):
        return "added_content"
    return None

