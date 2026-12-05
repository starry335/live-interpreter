"""Mention-level name scoring for gold-v0.3 / laundry streaming runs.

The scorer answers three questions separately:

* recall   - did the system output the names that the human gold mentions?
* precision- is every output name justified by gold or by strong source evidence?
* FA/hour  - how many unjustified name mentions per audio hour?

A "mention" is an occurrence, not a cue: two 小夜 in one cue are two false
alarms.  Weak source surfaces (そよ as an interjection, たき as "want to",
夢見た as "dreamed", 国王 as "king") never justify a name unless an honorific
or a full name is present.  This is the precision-first rule from the plan.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

HONORIFICS = ("ちゃん", "さん", "くん", "様", "さま", "ちん", "たん", "氏")
NAME_PARTICLES = set("はがをにでとも のねよかへや")
KANA_RE = re.compile(r"[\u3040-\u30ffー]")
KANJI_RE = re.compile(r"[\u4e00-\u9fff]")
ASCII_WORD_RE = re.compile(r"[A-Za-z0-9]")


def kata_to_hira(text: str) -> str:
    out = []
    for ch in text:
        code = ord(ch)
        if 0x30A1 <= code <= 0x30F6:
            out.append(chr(code - 0x60))
        else:
            out.append(ch)
    return "".join(out)


@dataclass(frozen=True)
class Mention:
    start: int
    end: int
    surface: str
    name: str
    wrong: bool


class NameLexicon:
    def __init__(self, document: dict) -> None:
        self.groups: Dict[str, dict] = document.get("names") or {}
        self.protected: List[str] = []
        for phrases in (document.get("protected") or {}).values():
            self.protected.extend(phrases)
        self.protected.sort(key=len, reverse=True)
        aliases: List[Tuple[str, str, bool]] = []
        for name, entry in self.groups.items():
            for surface in entry.get("zh") or []:
                aliases.append((str(surface), name, False))
            for surface in entry.get("wrong") or []:
                aliases.append((str(surface), name, True))
        # Longest first so 千石由乃 wins over 由乃, 小泷 wins over 泷.
        aliases.sort(key=lambda item: (-len(item[0]), item[1], item[0]))
        self.aliases = [(surface, surface.casefold(), name, wrong)
                        for surface, name, wrong in aliases]
        self.weak_ja = {
            name: {kata_to_hira(str(s)).casefold() for s in (entry.get("weak_ja") or [])}
            for name, entry in self.groups.items()
        }

    @classmethod
    def load(cls, path: str | Path) -> "NameLexicon":
        return cls(json.loads(Path(path).read_text(encoding="utf-8-sig")))

    def _mask_protected(self, text: str) -> str:
        masked = text
        for phrase in self.protected:
            if phrase and phrase in masked:
                masked = masked.replace(phrase, "\u3000" * len(phrase))
        return masked

    @staticmethod
    def _ascii_boundary(text: str, start: int, end: int) -> bool:
        before = text[start - 1] if start > 0 else ""
        after = text[end] if end < len(text) else ""
        if ASCII_WORD_RE.fullmatch(before or " ") or ASCII_WORD_RE.fullmatch(after or " "):
            return False
        return True

    def find_mentions(self, text: str) -> List[Mention]:
        if not text:
            return []
        masked = self._mask_protected(text)
        folded = masked.casefold()
        found: List[Mention] = []
        index = 0
        while index < len(folded):
            for surface, surface_fold, name, wrong in self.aliases:
                if not surface_fold or not folded.startswith(surface_fold, index):
                    continue
                end = index + len(surface_fold)
                if surface.isascii() and not self._ascii_boundary(masked, index, end):
                    continue
                found.append(Mention(index, end, masked[index:end], name, wrong))
                index = end
                break
            else:
                index += 1
        return found

    def source_evidence(self, text: str) -> Dict[str, str]:
        """Return name -> 'strong' for names with strong source support.

        A name absent from the result has no usable source evidence.  A weak
        occurrence is deliberately not recorded: callers only need to know
        whether a name is justified.
        """
        if not text:
            return {}
        norm = kata_to_hira(text).casefold()
        strong: Dict[str, str] = {}
        for name, entry in self.groups.items():
            if name in strong:
                continue
            weak_surfaces = self.weak_ja.get(name) or set()
            for alias in entry.get("ja") or []:
                alias_text = str(alias).strip()
                if not alias_text:
                    continue
                alias_norm = kata_to_hira(alias_text).casefold()
                if not alias_norm:
                    continue
                start = 0
                while True:
                    index = norm.find(alias_norm, start)
                    if index < 0:
                        break
                    end = index + len(alias_norm)
                    start = index + 1
                    if alias_norm in weak_surfaces:
                        continue
                    if self._strong_evidence(norm, alias_text, alias_norm, index, end, bool(entry.get("core"))):
                        strong[name] = alias_text
                        break
                if name in strong:
                    break
        return strong

    @staticmethod
    def _strong_evidence(
        text: str, surface: str, surface_norm: str, start: int, end: int, core: bool,
    ) -> bool:
        # Honorific directly after the surface: ゆのちゃん, そよさん.
        if any(text.startswith(honorific, end) for honorific in HONORIFICS):
            return True
        # A full name written with kanji is unambiguous.
        if KANJI_RE.search(surface):
            return True
        # ASCII band/name surfaces of at least four characters.
        if surface.isascii() and (len(surface) >= 4 or " " in surface):
            return True
        # Long kana readings are unambiguous enough.
        if len(surface_norm) >= 4:
            return True
        # Core cast bare names are the stream's subject; a bare ゆの/りつ is
        # strong even when the ASR fragment ends right after it.  Non-core
        # short names still require an honorific or a full name.
        if core:
            return True
        return False


def load_lexicon(path: str | Path) -> NameLexicon:
    return NameLexicon.load(path)


def _count_names(mentions: Iterable[Mention], include_wrong: bool = True) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for mention in mentions:
        if mention.wrong and not include_wrong:
            continue
        counts[mention.name] = counts.get(mention.name, 0) + 1
    return counts


def score_rows(rows: Sequence[dict], lexicon: NameLexicon, audio_hours: float) -> dict:
    """Score eval_stream rows (each with cue text, machine text and sources)."""
    per_name: Dict[str, dict] = {}
    tp = fn = supported_extra = false_alarms = wrong_forms = 0
    strict_tp = strict_den = 0
    top_fp: List[dict] = []

    def bucket(name: str) -> dict:
        return per_name.setdefault(name, {
            "gold": 0, "tp": 0, "fn": 0, "output": 0,
            "supported_extra": 0, "fp": 0, "wrong": 0,
        })

    for row in rows:
        if not row.get("matched"):
            continue
        gold = str((row.get("cue") or {}).get("text") or "")
        machine = str(row.get("machine") or "")
        source = str(row.get("source_text") or "")
        gold_mentions = lexicon.find_mentions(gold)
        output_mentions = lexicon.find_mentions(machine)
        gold_counts: Dict[str, int] = {}
        for mention in gold_mentions:
            gold_counts[mention.name] = gold_counts.get(mention.name, 0) + 1
        output_correct: Dict[str, int] = {}
        output_wrong: Dict[str, int] = {}
        for mention in output_mentions:
            target = output_wrong if mention.wrong else output_correct
            target[mention.name] = target.get(mention.name, 0) + 1
        strong = lexicon.source_evidence(source)

        for name, gold_count in gold_counts.items():
            state = bucket(name)
            state["gold"] += gold_count
            correct = output_correct.get(name, 0)
            hit = min(gold_count, correct)
            state["tp"] += hit
            state["fn"] += gold_count - hit
            tp += hit
            fn += gold_count - hit
            extra = max(0, correct - hit)
            if extra:
                state["output"] += extra
                state["supported_extra"] += extra
                supported_extra += extra

        for name, count in output_correct.items():
            if name in gold_counts:
                continue
            state = bucket(name)
            state["output"] += count
            if name in strong:
                state["supported_extra"] += count
                supported_extra += count
            else:
                state["fp"] += count
                false_alarms += count
                top_fp.append({
                    "name": name, "count": count, "type": "unsupported",
                    "gold": gold[:120], "machine": machine[:160], "source": source[:160],
                })

        for name, count in output_wrong.items():
            state = bucket(name)
            state["output"] += count
            state["wrong"] += count
            state["fp"] += count
            false_alarms += count
            wrong_forms += count
            top_fp.append({
                "name": name, "count": count, "type": "wrong_form",
                "gold": gold[:120], "machine": machine[:160], "source": source[:160],
            })

    # Names that gold expects but the system never outputs still need a row.
    for name, state in per_name.items():
        state["recall"] = round(state["tp"] / state["gold"], 4) if state["gold"] else None

    justified = tp + supported_extra
    precision = justified / (justified + false_alarms) if justified + false_alarms else 1.0
    strict_precision = tp / (tp + supported_extra + false_alarms) if tp + supported_extra + false_alarms else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    hours = max(1e-9, float(audio_hours))
    return {
        "tp": tp,
        "fn": fn,
        "supported_extra": supported_extra,
        "false_alarms": false_alarms,
        "wrong_forms": wrong_forms,
        "recall": round(recall, 4),
        "precision": round(precision, 4),
        "strict_precision": round(strict_precision, 4),
        "fa_per_hour": round(false_alarms / hours, 2),
        "audio_hours": round(hours, 4),
        "per_name": per_name,
        "top_fp": top_fp[:30],
    }


def format_table(result: dict) -> str:
    lines = [
        "| name | gold | TP | FN | supported extra | FP | wrong | recall |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, state in sorted(result.get("per_name", {}).items(),
                              key=lambda item: (-item[1]["gold"], item[0])):
        recall = "n/a" if state.get("recall") is None else f"{state['recall']:.1%}"
        lines.append(
            f"| {name} | {state['gold']} | {state['tp']} | {state['fn']} | "
            f"{state['supported_extra']} | {state['fp']} | {state['wrong']} | {recall} |"
        )
    return "\n".join(lines)
