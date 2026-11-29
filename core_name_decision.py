"""Core-cast decision questions (the allowed name-specific exception).

The user explicitly allows name-specific logic for the five Yumemita members
and MewType itself.  For these known names we can ask the Decision API a small
identity question ("which person/word is this span?") instead of asking it to
recognize an unseen name from a flat alias list.  All other hotwords continue to
use the generic graph.

This module only builds the state/questions and fuses answers; the transport is
injected, so it is testable without network access.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence

CORE_ENTITIES = {
    "阿拉蕾": {
        "label": "仲町阿拉蕾（あられ）",
        "surfaces": ("仲町あられ", "あられ", "アラレ", "あられちゃん", "Nakamachi Arale"),
    },
    "野乃花": {
        "label": "宫永野乃花（ののか）",
        "surfaces": ("宮永ののか", "ののか", "ノノカ", "ののちゃん", "Miyanaga Nonoka"),
    },
    "律": {
        "label": "峰月律（りつ）",
        "surfaces": ("峰月律", "りつ", "リツ", "りっちゃん", "Minetsuki Ritsu"),
    },
    "都子": {
        "label": "藤都子（みやこ）",
        "surfaces": ("藤都子", "みやこ", "ミヤコ", "みゃーこ", "Fuji Miyako"),
    },
    "由乃": {
        "label": "千石由乃（ゆの）",
        "surfaces": ("千石ユノ", "ゆの", "ユノ", "ゆのち", "ゆのちゃん", "Sengoku Yuno"),
    },
    "梦限大MewType": {
        "label": "梦限大MewType（ゆめみた）",
        "surfaces": ("夢限大みゅーたいぷ", "夢限大", "梦限大MewType", "MewType", "ゆめみた"),
    },
}
CORE_NAMES = tuple(CORE_ENTITIES)
IDENTITY_LABELS = {name: entity["label"] for name, entity in CORE_ENTITIES.items()}
OTHER = "other_person_character"
ORDINARY = "ordinary_word_or_asr_error"
UNCERTAIN = "uncertain"


@dataclass
class CoreSpan:
    surface: str
    canonical: str
    start: int = 0
    end: int = 0
    route: str = ""

    def as_dict(self) -> Dict[str, object]:
        return {"surface": self.surface, "canonical": self.canonical,
                "route": self.route, "start": self.start, "end": self.end}


@dataclass
class CoreDecision:
    actions: List[dict] = field(default_factory=list)
    latency_ms: float = 0.0
    error: str = ""

    def action_for(self, surface: str) -> str:
        for item in self.actions:
            if item.get("surface") == surface:
                return str(item.get("action") or "uncertain")
        return "uncertain"


class CoreNameDecider:
    def __init__(self, client, background: str = "",
                 synopsis: str = "", stream_mode: str = "unknown",
                 stream_type: str = "unknown"):
        self.client = client
        self.background = background.strip()
        self.synopsis = synopsis.strip()
        self.stream_mode = stream_mode
        self.stream_type = stream_type

    def build_state(self, source: str, context: Sequence[str],
                    spans: Sequence[CoreSpan], secondary_text: str = "",
                    primary_only: Sequence[str] = ()) -> str:
        lines: List[str] = []
        if self.synopsis or self.background:
            lines.append("【直播背景】" + (self.synopsis or "")[:300])
            if self.background:
                lines.append(self.background[:1200])
        lines.append(f"【场次】模式={self.stream_mode} 类型={self.stream_type}")
        if context:
            lines.append("【最近两句日文】")
            for index, text in enumerate(list(context)[-2:], 1):
                lines.append(f"[{index}] {str(text)[:160]}")
        lines.append("【当前句日文（主 ASR，带热词偏置）】" + source[:400])
        if secondary_text:
            lines.append("【无偏 ASR（同一段音频，不带热词/上下文偏置）】" + secondary_text[:400])
        if primary_only:
            lines.append("【双路冲突】" + "、".join(primary_only)[:200])
        lines.append("【候选片段】")
        for index, span in enumerate(spans, 1):
            lines.append(f"{index}. 「{span.surface}」")
        return "\n".join(lines)

    def build_questions(self, spans: Sequence[CoreSpan],
                        secondary_text: str = "",
                        primary_only: Sequence[str] = ()) -> Dict[str, dict]:
        questions: Dict[str, dict] = {}
        identity_criteria = {name: IDENTITY_LABELS[name] for name in CORE_NAMES}
        identity_criteria[OTHER] = "其他人物/作品角色（不是上述成员）"
        identity_criteria[ORDINARY] = "普通词、同音词、语气词，或 ASR 误识别（不是名字）"
        identity_criteria[UNCERTAIN] = "无法判断"
        questions["Q_quote"] = {
            "type": "noul",
            "instructions": "当前句是否在引述台词/歌词、扮演角色，或复述作品内容？",
        }
        if secondary_text:
            questions["Q_dual"] = {
                "type": "choice",
                "instructions": (
                    "主 ASR 带热词偏置，无偏 ASR 不带偏置，两路文本不同。"
                    "请只根据日语通顺度和上下文，判断哪一路更像真实原话。"),
                "criteria": {
                    "primary": "主 ASR 更像原话",
                    "secondary": "无偏 ASR 更像原话",
                    "both_ok": "两路都说得通",
                    "neither": "两路都不像",
                    "unsure": "无法判断",
                },
            }
        for index, span in enumerate(spans, 1):
            questions[f"Q{index}_identity"] = {
                "type": "choice",
                "instructions": (
                    f"当前句里的片段『{span.surface}』最可能是什么？"
                    "如果是某位成员/梦限大，选对应名字；如果其实是普通词、"
                    "同音误识别或别的作品角色，选对应类别。"),
                "criteria": identity_criteria,
            }
            questions[f"Q{index}_error"] = {
                "type": "noul",
                "instructions": (
                    f"『{span.surface}』是否可能只是普通词/语气重复/别的词，"
                    "被带热词偏置的 ASR 错误地写成了这个成员名？"
                    "例如句首重复、『の』连接的普通结构、与上下文话题不符、"
                    "或无偏 ASR 在同一位置听到别的内容。"),
            }
            questions[f"Q{index}_role"] = {
                "type": "choice",
                "instructions": f"片段『{span.surface}』在当前句里充当什么句法成分？",
                "criteria": {
                    "subject_topic": "主语/主题（は・が・も等）",
                    "object": "宾语/对象（を・に・と等）",
                    "vocative": "称呼/呼语",
                    "modifier": "修饰语/定语",
                    "predicate": "谓语或谓语一部分",
                    "word_part": "普通词的一部分/语气/重复",
                },
            }
            questions[f"Q{index}_context"] = {
                "type": "noul",
                "instructions": (
                    f"上一两句中是否有『{span.surface}』所指人物/组合的自然铺垫"
                    "（名字、昵称、相关话题）？"),
            }
        return questions

    def decide(self, source: str, context: Sequence[str],
               spans: Sequence[CoreSpan], secondary_text: str = "",
               primary_only: Sequence[str] = ()) -> CoreDecision:
        if not spans:
            return CoreDecision()
        state = self.build_state(source, context, spans, secondary_text, primary_only)
        questions = self.build_questions(spans, secondary_text, primary_only)
        try:
            reply = self.client.ask(state, questions)
        except Exception as exc:  # noqa: BLE001 - best effort
            return CoreDecision(error=f"{type(exc).__name__}: {exc}"[:160])
        answers = reply.get("answers") or {}
        latency = float(reply.get("latency_ms") or 0.0)
        quote = float((answers.get("Q_quote") or {}).get("noul") or 0.0)
        dual = str((answers.get("Q_dual") or {}).get("choice") or "")
        actions: List[dict] = []
        for index, span in enumerate(spans, 1):
            identity = answers.get(f"Q{index}_identity") or {}
            role = answers.get(f"Q{index}_role") or {}
            context_prob = float((answers.get(f"Q{index}_context") or {}).get("noul") or 0.0)
            error_prob = float((answers.get(f"Q{index}_error") or {}).get("noul") or 0.0)
            choice = str(identity.get("choice") or UNCERTAIN)
            confidence = float(identity.get("confidence") or 0.0)
            role_choice = str(role.get("choice") or "unknown")
            action, reason = self._fuse(span, choice, confidence, role_choice,
                                        context_prob, quote, error_prob, dual,
                                        span.surface in set(primary_only))
            actions.append({"surface": span.surface, "canonical": span.canonical,
                            "action": action, "reason": reason,
                            "identity": choice, "identity_confidence": confidence,
                            "error_prob": error_prob, "dual": dual,
                            "role": role_choice, "context_support": context_prob,
                            "quote": quote})
        return CoreDecision(actions=actions, latency_ms=latency)

    @staticmethod
    def _fuse(span: CoreSpan, identity: str, confidence: float, role: str,
              context_prob: float, quote: float, error_prob: float = 0.0,
              dual: str = "", primary_only: bool = False) -> tuple:
        if dual == "secondary" and primary_only:
            return "drop", "unbiased ASR contradicts primary-only span"
        if error_prob >= 0.65:
            return "drop", f"likely ASR bias insertion error={error_prob:.2f}"
        if identity in CORE_NAMES:
            if confidence >= 0.55 and error_prob <= 0.45:
                return "keep", f"identity={identity} conf={confidence:.2f}"
            if role in {"subject_topic", "object", "vocative"} and context_prob >= 0.5 \
                    and error_prob <= 0.5:
                return "keep", "weak identity but strong role/context"
            return "uncertain", "low identity confidence"
        if identity == ORDINARY:
            if confidence >= 0.6 or error_prob >= 0.65:
                return "drop", f"ordinary/asr-error conf={confidence:.2f}"
            return "uncertain", "ordinary hypothesis weak"
        if identity == OTHER:
            if confidence >= 0.6:
                return "drop", f"other person/work, not {span.canonical}"
            return "uncertain", "other-person hypothesis weak"
        if confidence >= 0.55:
            return "uncertain", "identity unknown"
        if role in {"word_part"} or quote >= 0.7:
            return "drop", "no identity and filler/quote"
        return "uncertain", "no reliable identity"
