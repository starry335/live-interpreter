"""Generic Decision Graph for hotword candidate keep/drop decisions.

Implements the Utterance + Candidate layers from the design:
  * generic questions about the sentence (person reference, quotation, syntax,
    repetition, addressee, dual-ASR evidence, context support);
  * per-candidate questions about grammatical role, entity class, and whether
    reading it as an ordinary word is more natural.

The caller supplies candidate spans (from hotword_candidates).  The graph does
not contain any specific name or hard-coded term; questions are about span
properties, so unseen names/characters can be judged too.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Sequence

DEFAULT_MAX_QUESTIONS = 16

ROLE_CRITERIA = {
    "subject_topic": "主语/主题（は・が・も等）",
    "object": "宾语/对象（を・に・と等）",
    "vocative": "称呼/呼语",
    "modifier": "修饰语/定语",
    "predicate": "谓语或谓语的一部分",
    "word_part": "普通词的一部分/语气/重复",
}
ENTITY_CRITERIA = {
    "member_or_program_person": "节目成员/节目相关人员",
    "external_person_character": "外部人物或作品角色",
    "group_or_work": "组合/乐队/作品名",
    "ordinary_word": "普通词/同音词/语气词/重复",
    "unknown": "无法判断",
}
COMPLETE_CRITERIA = {
    "full_sentence": "有主谓/谓语的完整句",
    "fragment": "缺成分的片段",
    "filler_only": "只有语气词/填充词",
}
ADDRESSEE_CRITERIA = {
    "to_viewer": "面向观众/聊天室",
    "to_other_speaker": "面向另一个在场说话人",
    "self_talk": "自言自语",
    "unknown": "无法判断",
}


@dataclass(frozen=True)
class GraphCandidate:
    surface: str
    canonical: str = ""
    start: int = 0
    end: int = 0
    route: str = ""


@dataclass
class GraphAction:
    surface: str
    canonical: str
    action: str  # keep | drop | uncertain
    reason: str = ""
    role: str = ""
    entity: str = ""
    entity_conf: float = 0.0
    replace_prob: float = 0.0
    person_ref: float = 0.0
    context_support: float = 0.0
    dual: str = ""
    error_prob: float = 0.0

    def as_dict(self) -> dict:
        return {
            "surface": self.surface, "canonical": self.canonical,
            "action": self.action, "reason": self.reason,
            "role": self.role, "entity": self.entity,
            "entity_conf": self.entity_conf, "replace_prob": self.replace_prob,
            "person_ref": self.person_ref,
            "context_support": self.context_support, "dual": self.dual,
            "error_prob": self.error_prob,
        }


@dataclass
class GraphDecision:
    actions: List[GraphAction] = field(default_factory=list)
    latency_ms: float = 0.0
    error: str = ""


class NameDecisionGraph:
    def __init__(self, client, background: str = "", synopsis: str = "",
                 stream_mode: str = "unknown", stream_type: str = "unknown"):
        self.client = client
        self.background = str(background or "").strip()
        self.synopsis = str(synopsis or "").strip()
        self.stream_mode = stream_mode
        self.stream_type = stream_type

    # -- state / questions ---------------------------------------------------
    def build_state(self, source: str, context: Sequence[str],
                    candidates: Sequence[GraphCandidate],
                    secondary_text: str = "") -> str:
        lines: List[str] = []
        if self.synopsis or self.background:
            lines.append("【直播背景】" + self.synopsis[:300])
            if self.background:
                lines.append(self.background[:1000])
        lines.append(f"【场次】模式={self.stream_mode} 类型={self.stream_type}")
        if context:
            lines.append("【最近两句日文】")
            for index, text in enumerate(list(context)[-2:], 1):
                lines.append(f"[{index}] {str(text)[:160]}")
        lines.append("【当前句日文】" + source[:420])
        if secondary_text:
            lines.append("【无偏 ASR】" + secondary_text[:420])
        lines.append("【候选片段】")
        for index, candidate in enumerate(candidates[:3], 1):
            lines.append(f"{index}. 「{candidate.surface}」")
        return "\n".join(lines)

    def build_questions(self, candidates: Sequence[GraphCandidate],
                        secondary_text: str = "") -> Dict[str, dict]:
        selected = list(candidates[:3])
        count = len(selected)
        questions: Dict[str, dict] = {
            "U1_person_ref": {
                "type": "noul",
                "instructions": "当前句是否在称呼或指代某个具体人物/组合（包括节目成员、"
                                "嘉宾、作品角色），而不是泛指、语气词或普通名词？",
            },
            "U3_complete": {
                "type": "choice",
                "instructions": "当前句的句法完整度如何？",
                "criteria": COMPLETE_CRITERIA,
            },
            "U5_repeat": {
                "type": "noul",
                "instructions": "当前句是否有连续重复的音节、结巴、口癖或叠词"
                                "（如“でもでも”“X X”）？",
            },
            "U6_addressee": {
                "type": "choice",
                "instructions": "当前句主要在面向谁说话？",
                "criteria": ADDRESSEE_CRITERIA,
            },
        }
        optional = {
            "U2_quote": {
                "type": "noul",
                "instructions": "当前句是否在引述/复述台词、歌词、作品内容，或在扮演角色？",
            },
            "U4_proper": {
                "type": "noul",
                "instructions": "当前句里是否出现了可充当地名、人名、作品名或组合名的"
                                "专名片段（不论是否是本节目成员）？",
            },
            "U8_context": {
                "type": "noul",
                "instructions": "上一两句中是否有当前候选所指人物/组合的自然铺垫"
                                "（名字、昵称、相关话题）？",
            },
        }
        if secondary_text:
            optional["U7_dual"] = {
                "type": "choice",
                "instructions": "有偏/无偏两路 ASR 文本不同；哪一路更像真实的日语原话？",
                "criteria": {
                    "primary": "有偏/主路更像原话",
                    "secondary": "无偏/副路更像原话",
                    "both_ok": "两路都说得通",
                    "neither": "两路都不像",
                    "unsure": "无法判断",
                },
            }
        for key, question in optional.items():
            if len(questions) + 4 * count + 1 <= DEFAULT_MAX_QUESTIONS:
                questions[key] = question
        for index, candidate in enumerate(selected, 1):
            questions[f"C{index}_role"] = {
                "type": "choice",
                "instructions": f"片段「{candidate.surface}」在当前句里充当什么句法成分？",
                "criteria": ROLE_CRITERIA,
            }
            questions[f"C{index}_entity"] = {
                "type": "choice",
                "instructions": f"片段「{candidate.surface}」指哪一类实体？如果它只是普通词、"
                                "同音词、语气词或重复，请选 ordinary_word。",
                "criteria": ENTITY_CRITERIA,
            }
            questions[f"C{index}_replace"] = {
                "type": "noul",
                "instructions": f"若把「{candidate.surface}」当作普通词或另一同音词理解，"
                                "当前句是否仍然通顺并更符合上下文？",
            }
            questions[f"C{index}_error"] = {
                "type": "noul",
                "instructions": (
                    f"『{candidate.surface}』是否可能只是普通词/语气重复/别的词，"
                    "被带热词偏置的 ASR 错误地写成了这个名字？"
                    "例如句首孤立、重复填充、与上下文话题不符、或去掉后句子更自然。"),
            }
        # Hard cap; prefer to drop optional questions first.
        for key in ("U8_context", "U4_proper", "U2_quote", "U7_dual"):
            if len(questions) <= DEFAULT_MAX_QUESTIONS:
                break
            questions.pop(key, None)
        while len(questions) > DEFAULT_MAX_QUESTIONS:
            questions.popitem()
        return questions

    # -- call / fuse ---------------------------------------------------------
    def decide(self, source: str, context: Sequence[str],
               candidates: Sequence[GraphCandidate],
               secondary_text: str = "") -> GraphDecision:
        if not candidates:
            return GraphDecision()
        state = self.build_state(source, context, candidates, secondary_text)
        questions = self.build_questions(candidates, secondary_text)
        try:
            reply = self.client.ask(state, questions)
        except Exception as exc:  # noqa: BLE001 - best effort
            return GraphDecision(error=f"{type(exc).__name__}: {exc}"[:160])
        answers = reply.get("answers") or {}
        latency = float(reply.get("latency_ms") or 0.0)
        person_ref = float((answers.get("U1_person_ref") or {}).get("noul") or 0.0)
        repeat = float((answers.get("U5_repeat") or {}).get("noul") or 0.0)
        quote = float((answers.get("U2_quote") or {}).get("noul") or 0.0)
        context_prob = float((answers.get("U8_context") or {}).get("noul") or 0.0)
        dual = str((answers.get("U7_dual") or {}).get("choice") or "")
        actions: List[GraphAction] = []
        for index, candidate in enumerate(list(candidates[:3]), 1):
            role = str((answers.get(f"C{index}_role") or {}).get("choice") or "")
            entity = str((answers.get(f"C{index}_entity") or {}).get("choice") or "")
            entity_conf = float((answers.get(f"C{index}_entity") or {}).get("confidence") or 0.0)
            replace_prob = float((answers.get(f"C{index}_replace") or {}).get("noul") or 0.0)
            error_prob = float((answers.get(f"C{index}_error") or {}).get("noul") or 0.0)
            action, reason = self._fuse(
                role=role, entity=entity, entity_conf=entity_conf,
                replace_prob=replace_prob, person_ref=person_ref,
                repeat=repeat, quote=quote, context=context_prob, dual=dual,
                error_prob=error_prob)
            actions.append(GraphAction(
                surface=candidate.surface, canonical=candidate.canonical,
                action=action, reason=reason, role=role, entity=entity,
                entity_conf=entity_conf, replace_prob=replace_prob,
                person_ref=person_ref, context_support=context_prob, dual=dual,
                error_prob=error_prob))
        return GraphDecision(actions=actions, latency_ms=latency)

    @staticmethod
    def _fuse(*, role: str, entity: str, entity_conf: float,
              replace_prob: float, person_ref: float, repeat: float,
              quote: float, context: float, dual: str,
              error_prob: float = 0.0) -> tuple:
        if error_prob >= 0.65:
            return "drop", f"likely ASR error={error_prob:.2f}"
        if role in {"word_part", "filler"}:
            return "drop", f"role={role}"
        if entity == "ordinary_word" and entity_conf >= 0.55:
            return "drop", f"ordinary_word conf={entity_conf:.2f}"
        if replace_prob >= 0.75 and person_ref < 0.55:
            return "drop", f"ordinary explanation={replace_prob:.2f}"
        score = 0.0
        if role in {"subject_topic", "object", "vocative"}:
            score += 1.0
        elif role == "modifier":
            score += 0.3
        elif role == "predicate":
            score -= 0.2
        if entity == "member_or_program_person":
            score += 1.0 * max(0.5, entity_conf)
        elif entity in {"external_person_character", "group_or_work"}:
            score += 0.8 * max(0.5, entity_conf)
        elif entity == "unknown":
            score -= 0.2
        score += 0.6 * person_ref + 0.5 * context
        score -= 0.8 * repeat + 0.4 * quote + 1.0 * replace_prob
        if dual == "secondary" and score < 1.0:
            score -= 0.3
        if score >= 0.8:
            return "keep", f"score={score:.2f}"
        if score <= -0.3:
            return "drop", f"score={score:.2f}"
        return "uncertain", f"score={score:.2f}"
