"""Decision API prompts for clause-boundary commits and translation QA."""
from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple


def _context_lines(pairs: Sequence[dict], limit: int = 2) -> str:
    if not pairs:
        return "（无）"
    lines = []
    for pair in list(pairs)[-limit:]:
        source = str(pair.get("source") or "").strip()
        translation = str(pair.get("translation") or "").strip()
        if source:
            lines.append(f"日：{source[:160]}")
        if translation:
            lines.append(f"中：{translation[:160]}")
    return "\n".join(lines) if lines else "（无）"


class ChunkDecision:
    def __init__(self, client):
        self.client = client

    def judge_boundary(self, source: str, tail: str,
                       context: Sequence[dict]) -> Tuple[bool, str, dict]:
        state = (
            "【已经冻结的前文】\n" + _context_lines(context)
            + "\n\n【当前日文候选块】\n" + source[:500]
            + "\n\n【候选块后面还没稳定的日文】\n" + (tail[:300] or "（无）")
        )
        questions = {
            "B1_complete": {
                "type": "noul",
                "instructions": "候选块是否已经表达一个可以独立成立、不需要等后文才能理解的"
                                "完整概念或小句？",
            },
            "B2_suffix_modifies": {
                "type": "noul",
                "instructions": "后面的日文是否还可能反过来修饰、补充或改写候选块的意思"
                                "（尤其注意日语倒装、后置定语、引用/从句）？",
            },
            "B4_truncated": {
                "type": "noul",
                "instructions": "候选块末尾是否只是词/活用/助词的一部分（例如以「言って」「んか」"
                                "这类必须接后文才能成立的片段结尾），单独拿出来不像一句完整话？",
            },
            "B3_commit": {
                "type": "choice",
                "instructions": "现在是否应该把候选块翻译并冻结，后面的内容另起一块？",
                "criteria": {
                    "yes": "可以冻结",
                    "no": "继续等",
                    "unsure": "无法判断",
                },
            },
        }
        try:
            reply = self.client.ask(state, questions)
        except Exception as exc:  # noqa: BLE001
            return False, f"boundary error: {type(exc).__name__}", {}
        answers = reply.get("answers") or {}
        complete = float((answers.get("B1_complete") or {}).get("noul") or 0.0)
        modifies = float((answers.get("B2_suffix_modifies") or {}).get("noul") or 0.0)
        truncated = float((answers.get("B4_truncated") or {}).get("noul") or 0.0)
        choice = str((answers.get("B3_commit") or {}).get("choice") or "unsure")
        commit = (choice == "yes" or (choice != "no" and complete >= 0.72 and modifies <= 0.45)) and truncated < 0.55
        reason = (f"complete={complete:.2f} suffix_modifies={modifies:.2f} "
                  f"truncated={truncated:.2f} choice={choice}")
        return commit, reason, {"complete": complete, "suffix_modifies": modifies,
                                "truncated": truncated, "choice": choice}

    def review_translation(self, source: str, translation: str,
                           context: Sequence[dict],
                           hotword_terms: Sequence[str] = ()) -> Tuple[bool, str, dict]:
        terms = "、".join(str(term) for term in hotword_terms[:30]) or "（无）"
        state = (
            "【前文】\n" + _context_lines(context)
            + "\n\n【原日文块】\n" + source[:500]
            + "\n\n【中文译文】\n" + translation[:500]
            + "\n\n【本句热词】\n" + terms
        )
        questions = {
            "Q1_name_error": {
                "type": "noul",
                "instructions": "译文是否出现原文没有的人名/专有名词，或热词译名明显错误？",
            },
            "Q2_meaning_error": {
                "type": "noul",
                "instructions": "译文是否有明显漏译、加译、语义错误，或中文明显不通顺？",
            },
            "Q3_retranslate": {
                "type": "choice",
                "instructions": "是否需要重新翻译这一块？",
                "criteria": {
                    "yes": "需要重译",
                    "no": "可以接受",
                    "unsure": "无法判断",
                },
            },
        }
        try:
            reply = self.client.ask(state, questions)
        except Exception as exc:  # noqa: BLE001
            return True, f"review error: {type(exc).__name__}", {}
        answers = reply.get("answers") or {}
        name_error = float((answers.get("Q1_name_error") or {}).get("noul") or 0.0)
        meaning_error = float((answers.get("Q2_meaning_error") or {}).get("noul") or 0.0)
        choice = str((answers.get("Q3_retranslate") or {}).get("choice") or "no")
        retry = choice == "yes" or name_error >= 0.6 or meaning_error >= 0.7
        issue = f"name={name_error:.2f} meaning={meaning_error:.2f} choice={choice}"
        return not retry, issue, {"name_error": name_error,
                                  "meaning_error": meaning_error, "choice": choice}
