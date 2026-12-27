"""Core-cast decision questions (the allowed name-specific exception).

The user explicitly allows name-specific logic for the five Yumemita members
and MewType itself.  For these known names we can ask the Decision API a small
identity question ("which person/word is this span?") instead of asking it to
recognize an unseen name from a flat alias list.  All other hotwords continue to
use the generic graph.

Since the glossary gained a taxonomy (``hotword_taxonomy``) the same machinery
also serves tier-2/3 terms.  Each candidate carries its ``kind`` (person /
band / work / game / song / ...) and ``tier`` (relationship distance); the
question set is specialised per kind:

* a person span is asked "which of the five members / other person / ordinary
  word is this?" (the original behaviour);
* a band/work/game/song span instead gets a kind question ("这句是在说这款
  游戏，还是普通词？"), because asking "which member is this" would be
  meaningless;
* spans whose surface is indistinguishable from a filler (あのん = あの+ん)
  get an extra filler question, and the fuse step drops them when the model
  says the filler reading dominates.

This module only builds the state/questions and fuses answers; the transport is
injected, so it is testable without network access.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence

import hotword_taxonomy as taxonomy

CORE_ENTITIES = {
    "阿拉蕾": {
        "label": "仲町阿拉蕾（あられ / あめち）",
        "surfaces": ("仲町あられ", "あられ", "アラレ", "あめち", "アメチ", "あられちゃん", "Nakamachi Arale"),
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
    tier: int = taxonomy.TIER_CORE
    kind: str = taxonomy.KIND_PERSON
    # Surface is indistinguishable from a filler reading (あのん = あの+ん).
    filler_hazard: bool = False
    # Span came from the recall-only [candidates] layer: ask for a POS check.
    candidate: bool = False

    @property
    def proper(self) -> bool:
        """Band / work / game / song / company: a proper noun, not a person."""
        return self.kind in taxonomy.PROPER_KINDS

    @property
    def uses_kind_question(self) -> bool:
        """Non-person entities judged by Q_kind instead of person identity."""
        return self.kind in (
            *taxonomy.PROPER_KINDS,
            taxonomy.KIND_MASCOT,
            taxonomy.KIND_GAG,
        )

    def as_dict(self) -> Dict[str, object]:
        return {"surface": self.surface, "canonical": self.canonical,
                "route": self.route, "start": self.start, "end": self.end,
                "tier": self.tier, "kind": self.kind,
                "filler_hazard": self.filler_hazard,
                "candidate": self.candidate}


# A proper-noun veto is only applied when the model is this sure the surface
# is an ordinary word.
VETO_MIN_KIND_CONFIDENCE = 0.75
# Minimum identity confidence for a judge "keep" to unlock a kana-glued core
# name.  Measured on the human dense-20 stream: 0.7 unlocked one borderline
# sentence in some runs (虚警 0/1/0 across three runs); 0.8 keeps the real
# mentions and stops the flip-flop.
UNLOCK_MIN_CONFIDENCE = 0.8


def veto_applies(span: "CoreSpan", action: Optional[dict] = None,
                 max_kana: int = 3) -> bool:
    """Whether a judge "drop" should actually withhold the glossary term.

    The judge is a second opinion for what the rules must *guess* about:
    tier-1 members (existing behaviour), filler look-alikes (あのん), and short
    kana forms that are also ordinary words.  Long, distinctive proper nouns
    (アフターグロー, アワーノーツ, MyGO) are already unambiguous to the rule
    layer — the 2026-12 test-base measurement showed vetoing them cost 2-3
    recall points and bought no precision, so their verdict is recorded but not
    applied.  A proper noun is still withheld when the model is very sure the
    surface is an ordinary word (VETO_MIN_KIND_CONFIDENCE).
    """
    if span.tier <= 1 and not span.proper and (
        span.canonical in CORE_NAMES or span.kind == taxonomy.KIND_PERSON
    ):
        # Tier-1 people keep the original behaviour (a bare ゆの/りつ may be
        # removed from the ASR source).  Tier-1 *band* names (梦限大/MewType)
        # are proper nouns and follow the proper-noun rule below.
        return True
    if span.filler_hazard:
        return True
    if span.uses_kind_question and action:
        if (str(action.get("kind_choice") or "") == "ordinary"
                and float(action.get("kind_confidence") or 0.0) >= VETO_MIN_KIND_CONFIDENCE):
            return True
    surface = str(span.surface or "").strip()
    if not surface or any("\u4e00" <= char <= "\u9fff" for char in surface):
        return False
    if surface.isascii():
        return False
    if span.proper:
        return False
    return len(surface.replace("ー", "")) <= max(1, int(max_kana))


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
                 stream_type: str = "unknown", asr_biased: bool = True,
                 ask_reading_question: bool = True):
        self.client = client
        self.background = background.strip()
        self.synopsis = synopsis.strip()
        self.stream_mode = stream_mode
        self.stream_type = stream_type
        self.asr_biased = bool(asr_biased)
        self.ask_reading_question = bool(ask_reading_question)

    def build_state(self, source: str, context: Sequence[str],
                    spans: Sequence[CoreSpan], secondary_text: str = "",
                    primary_only: Sequence[str] = (),
                    reading_evidence: Optional[Sequence[object]] = None,
                    history_pairs: Sequence[Sequence[str]] = (),
                    prior_verdicts: Sequence[Sequence[str]] = (),
                    confirmed_entities: Sequence[str] = ()) -> str:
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
        if history_pairs:
            # Full history: the previous sentences *with their Chinese output*.
            # Reading how a name was actually rendered is stronger evidence than
            # the Japanese alone (and costs only input tokens).
            lines.append("【最近两句（日文→上一版中文）】")
            for index, pair in enumerate(list(history_pairs)[-2:], 1):
                japanese = str(pair[0])[:140] if len(pair) > 0 else ""
                chinese = str(pair[1])[:120] if len(pair) > 1 else ""
                lines.append(f"[{index}] 日：{japanese}")
                if chinese:
                    lines.append(f"    中：{chinese}")
        if prior_verdicts:
            lines.append("【上一句的热词判定】")
            for index, row in enumerate(list(prior_verdicts)[-4:], 1):
                surface = str(row[0])[:24] if len(row) > 0 else ""
                verdict = str(row[1])[:12] if len(row) > 1 else ""
                detail = str(row[2])[:40] if len(row) > 2 else ""
                lines.append(f"[{index}] 「{surface}」→{verdict}" + (f"（{detail}）" if detail else ""))
        if confirmed_entities:
            lines.append("【本场已被确认的实体】" + "、".join(
                str(item)[:16] for item in list(confirmed_entities)[-8:]))
        if self.asr_biased:
            lines.append("【当前句日文（主 ASR，带热词偏置）】" + source[:400])
        else:
            lines.append("【当前句日文（主 ASR，无热词偏置）】" + source[:400])
        if secondary_text:
            lines.append("【无偏 ASR（同一段音频，不带热词/上下文偏置）】" + secondary_text[:400])
        if primary_only:
            lines.append("【双路冲突】" + "、".join(primary_only)[:200])
        lines.append("【候选片段】")
        for index, span in enumerate(spans, 1):
            profile = taxonomy.profile_for(span.canonical)
            kind = span.kind or profile.kind
            tier = span.tier if span.tier else profile.tier
            descriptor = taxonomy.KIND_LABELS.get(kind, taxonomy.KIND_LABELS[taxonomy.KIND_UNKNOWN])
            tier_label = taxonomy.TIER_LABELS.get(tier, str(tier))
            note_suffix = f"；{profile.note}" if profile.note else ""
            lines.append(f"{index}. 「{span.surface}」→「{span.canonical}」（{descriptor}；{tier_label}{note_suffix}）")
        if reading_evidence:
            evidence_lines = [
                f"{index}. " + item.as_state_line()
                for index, (span, item) in enumerate(zip(spans, reading_evidence), 1)
                if span.canonical in CORE_NAMES and not span.proper and getattr(item, "best_name", None)
            ]
            if evidence_lines:
                lines.append("【读音证据（文本假名距离，不是音频）】")
                lines.extend(evidence_lines)
        return "\n".join(lines)

    def build_questions(self, spans: Sequence[CoreSpan],
                        secondary_text: str = "",
                        primary_only: Sequence[str] = (),
                        reading_evidence: Optional[Sequence[object]] = None,
                        intra_cues: bool = False) -> Dict[str, dict]:
        questions: Dict[str, dict] = {}
        identity_criteria = {name: IDENTITY_LABELS[name] for name in CORE_NAMES}
        identity_criteria[OTHER] = "其他人物/作品角色（不是上述成员）"
        identity_criteria[ORDINARY] = "普通词、同音词、语气词，或 ASR 误识别（不是名字）"
        identity_criteria[UNCERTAIN] = "无法判断"
        questions["Q_quote"] = {
            "type": "noul",
            "instructions": "当前句是否在引述台词/歌词、扮演角色，或复述作品内容？",
        }
        # Sentence-level discriminators.  Q_discourse catches the filler case
        # ("あの、…" with no referent at all); Q_meta catches titles/event
        # names, which are evidence *for* a band/work/game/song hit.
        questions["Q_discourse"] = {
            "type": "noul",
            "instructions": (
                "当前句是否几乎只有口水词/语气填充（あの、あのー、えっと、"
                "まあ、なんか、こう、ね、うん），并没有真的在指称某个人或某个东西？"),
        }
        questions["Q_meta"] = {
            "type": "noul",
            "instructions": (
                "当前句是否主要在念标题/活动名/商品名/热词表/公告，"
                "而不是在聊在场的人或具体内容？"),
        }
        if intra_cues:
            questions["Q_negation"] = {
                "type": "noul",
                "instructions": (
                    "当前句是否包含否定结构（「Xじゃない」「不是X」），"
                    "且候选片段正好落在被否定/被排除的那一侧？"),
            }
            questions["Q_contrast"] = {
                "type": "noul",
                "instructions": (
                    "当前句是否存在对照结构（「不是A是B」「AじゃなくてB」），"
                    "把候选片段和另一个对象区分开？"),
            }
            questions["Q_self_explain"] = {
                "type": "noul",
                "instructions": (
                    "说话人是否正在解释自己/别人名字的写法或读音"
                    "（逐字说明汉字、假名读法、纠正别人叫错）？"),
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
            if span.uses_kind_question:
                # Band / work / game / song / company / mascot / gag: asking
                # "which member is this" would be meaningless, so the identity
                # slot becomes a kind question specialised for this entity class.
                kind_label = taxonomy.KIND_LABELS.get(span.kind, span.kind)
                questions[f"Q{index}_kind"] = {
                    "type": "choice",
                    "instructions": (
                        f"当前句里的『{span.surface}』指的是哪种情况？"
                        f"如果它在这里不是那个{kind_label}，而是普通词或另一种含义，"
                        "请选 ordinary；如果是同类别的另一个实体，选 other。"),
                    "criteria": {
                        "target": f"就是这个{kind_label}「{span.canonical}」",
                        "ordinary": taxonomy.KIND_NEGATIVES.get(span.kind, "普通词"),
                        "other": f"同类别别的实体（不是「{span.canonical}」）",
                        UNCERTAIN: "无法判断",
                    },
                }
            elif (span.canonical in CORE_NAMES
                  or (span.tier <= 1 and span.kind == taxonomy.KIND_PERSON
                      and taxonomy.entity_of(span.canonical) in {taxonomy.entity_of(n) for n in CORE_NAMES})):
                questions[f"Q{index}_identity"] = {
                    "type": "choice",
                    "instructions": (
                        f"当前句里的片段『{span.surface}』最可能是什么？"
                        "如果是某位成员/梦限大，选对应名字；如果其实是普通词、"
                        "同音误识别或别的作品角色，选对应类别。"),
                    "criteria": identity_criteria,
                }
            else:
                kind_noun = "人物" if span.kind == taxonomy.KIND_PERSON else "专名"
                own = {span.canonical: f"就是这个{kind_noun}「{span.canonical}」"}
                own["core_member"] = "梦限大五位成员之一（不是这个条目）"
                own[OTHER] = "其他人物/作品角色/实体"
                own[ORDINARY] = "普通词、同音词、语气词，或 ASR 误识别（不是专名）"
                own[UNCERTAIN] = "无法判断"
                questions[f"Q{index}_identity"] = {
                    "type": "choice",
                    "instructions": (
                        f"当前句里的片段『{span.surface}』最可能是什么？"
                        f"如果是「{span.canonical}」这个{kind_noun}，选第一项；"
                        "如果其实是普通词、同音误识别或别的对象，选对应类别。"),
                    "criteria": own,
                }
            if span.candidate:
                # Recall-only terms are exactly where common-word homophones
                # live (湯の=hot water, 無限大=infinity, 一家団欒=family
                # gathering).  Ask for the part-of-speech reading explicitly.
                questions[f"Q{index}_ordinary"] = {
                    "type": "noul",
                    "instructions": (
                        f"『{span.surface}』在当前句里是否主要作普通名词、动词活用、"
                        "形容词或语法成分，而不是在指某个人物/团体/专名？"
                        "如果它明确是在称呼/讨论该专名，请给低概率。"),
                }
            if not span.proper:
                # Person names really do collide with ordinary words, so the
                # ASR-error question stays — but phrased as a fact, not as a
                # possibility: "是否可能" made the model answer 0.7-0.8 even on
                # obviously correct mentions (measured on test-base).
                if self.asr_biased:
                    error_instructions = (
                        f"『{span.surface}』在这句话里实际是普通词、语气重复或别的词，"
                        "只是被带热词偏置的 ASR 写成了这个专名吗？"
                        "例如句首重复、『の』连接的普通结构、与上下文话题不符、"
                        "或无偏 ASR 在同一位置听到别的内容。"
                        "如果它确实在指这个名字/专名，请给低概率。")
                else:
                    error_instructions = (
                        f"『{span.surface}』在这句话里实际是普通词、语气重复或别的词，"
                        "而不是在指这个专名吗？"
                        "例如句首重复、『の』连接的普通结构、或与上下文话题不符。"
                        "如果它确实在指这个名字/专名，请给低概率。")
                questions[f"Q{index}_error"] = {
                    "type": "noul",
                    "instructions": error_instructions,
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
            if span.filler_hazard:
                questions[f"Q{index}_filler"] = {
                    "type": "noul",
                    "instructions": (
                        f"『{span.surface}』是否其实是口水词「あの」被连读或断词"
                        "写成了这个名字？（例如「あの、ちゃんと…」被写成"
                        "「あのんちゃんと…」，或者只是「あのー」的延长）"),
                }
            if (self.ask_reading_question
                    and reading_evidence is not None and index <= len(reading_evidence)
                    and not span.proper
                    and span.canonical in CORE_NAMES):
                evidence = reading_evidence[index - 1]
                options = {name: name for name in CORE_NAMES}
                options[OTHER] = "其他人物/作品角色"
                options[ORDINARY] = "普通词/同音词（不是名字）"
                options[UNCERTAIN] = "无法判断"
                questions[f"Q{index}_reading"] = {
                    "type": "choice",
                    "instructions": (
                        f"『{span.surface}』的读音最近的是{evidence.best_name or '（无）'}"
                        f"（距离 {evidence.best_distance if evidence.best_distance is not None else '-'}，"
                        f"次近距离 {evidence.second_distance if evidence.second_distance is not None else '-'}）。"
                        "只按读音相似度，它最像谁？"),
                    "criteria": options,
                }
        return questions

    def decide(self, source: str, context: Sequence[str],
               spans: Sequence[CoreSpan], secondary_text: str = "",
               primary_only: Sequence[str] = (),
               reading_evidence: Optional[Sequence[object]] = None,
               intra_cues: bool = False,
               history_pairs: Sequence[Sequence[str]] = (),
               prior_verdicts: Sequence[Sequence[str]] = (),
               confirmed_entities: Sequence[str] = ()) -> CoreDecision:
        if not spans:
            return CoreDecision()
        state = self.build_state(source, context, spans, secondary_text, primary_only,
                                 reading_evidence, history_pairs, prior_verdicts,
                                 confirmed_entities)
        questions = self.build_questions(spans, secondary_text, primary_only,
                                         reading_evidence, intra_cues)
        try:
            reply = self.client.ask(state, questions)
        except Exception as exc:  # noqa: BLE001 - best effort
            return CoreDecision(error=f"{type(exc).__name__}: {exc}"[:160])
        answers = reply.get("answers") or {}
        latency = float(reply.get("latency_ms") or 0.0)
        quote = float((answers.get("Q_quote") or {}).get("noul") or 0.0)
        dual = str((answers.get("Q_dual") or {}).get("choice") or "")
        negation = float((answers.get("Q_negation") or {}).get("noul") or 0.0)
        contrast = float((answers.get("Q_contrast") or {}).get("noul") or 0.0)
        explain = float((answers.get("Q_self_explain") or {}).get("noul") or 0.0)
        discourse = float((answers.get("Q_discourse") or {}).get("noul") or 0.0)
        meta = float((answers.get("Q_meta") or {}).get("noul") or 0.0)
        actions: List[dict] = []
        for index, span in enumerate(spans, 1):
            identity = answers.get(f"Q{index}_identity") or {}
            kind_answer = answers.get(f"Q{index}_kind") or {}
            role = answers.get(f"Q{index}_role") or {}
            context_prob = float((answers.get(f"Q{index}_context") or {}).get("noul") or 0.0)
            error_prob = float((answers.get(f"Q{index}_error") or {}).get("noul") or 0.0)
            filler = float((answers.get(f"Q{index}_filler") or {}).get("noul") or 0.0)
            ordinary = float((answers.get(f"Q{index}_ordinary") or {}).get("noul") or 0.0)
            reading_answer = answers.get(f"Q{index}_reading") or {}
            reading_choice = str(reading_answer.get("choice") or "")
            reading_conf = float(reading_answer.get("confidence") or 0.0)
            choice = str(identity.get("choice") or UNCERTAIN)
            confidence = float(identity.get("confidence") or 0.0)
            kind_choice = str(kind_answer.get("choice") or "")
            kind_conf = float(kind_answer.get("confidence") or 0.0)
            role_choice = str(role.get("choice") or "unknown")
            action, reason = self._fuse(span, choice, confidence, role_choice,
                                        context_prob, quote, error_prob, dual,
                                        span.surface in set(primary_only),
                                        negation=negation, contrast=contrast,
                                        explain=explain, kind_choice=kind_choice,
                                        kind_conf=kind_conf, filler=filler,
                                        discourse=discourse, meta=meta,
                                        ordinary=ordinary)
            actions.append({"surface": span.surface, "canonical": span.canonical,
                            "action": action, "reason": reason,
                            "identity": choice, "identity_confidence": confidence,
                            "kind_choice": kind_choice, "kind_confidence": kind_conf,
                            "error_prob": error_prob, "dual": dual,
                            "role": role_choice, "context_support": context_prob,
                            "quote": quote, "negation": negation,
                            "contrast": contrast, "self_explain": explain,
                            "filler": filler, "discourse": discourse,
                            "ordinary": ordinary,
                            "reading_choice": reading_choice,
                            "reading_confidence": reading_conf,
                            "meta": meta, "tier": span.tier, "kind": span.kind})
        return CoreDecision(actions=actions, latency_ms=latency)

    @staticmethod
    def _fuse(span: CoreSpan, identity: str, confidence: float, role: str,
              context_prob: float, quote: float, error_prob: float = 0.0,
              dual: str = "", primary_only: bool = False,
              negation: float = 0.0, contrast: float = 0.0,
              explain: float = 0.0, kind_choice: str = "", kind_conf: float = 0.0,
              filler: float = 0.0, discourse: float = 0.0,
              meta: float = 0.0, ordinary: float = 0.0) -> tuple:
        if dual == "secondary" and primary_only:
            return "drop", "unbiased ASR contradicts primary-only span"
        if span.candidate and ordinary >= 0.75 and context_prob < 0.6 and quote < 0.6:
            return "drop", f"ordinary POS/context dominates ordinary={ordinary:.2f}"
        if span.candidate and ordinary >= 0.5 and error_prob >= 0.4:
            return "drop", (f"ordinary POS + ASR error ordinary={ordinary:.2f} "
                            f"err={error_prob:.2f}")
        if error_prob >= 0.65:
            return "drop", f"likely ASR bias insertion error={error_prob:.2f}"
        if negation >= 0.6 and error_prob >= 0.45:
            return "drop", f"negated structure, error={error_prob:.2f} neg={negation:.2f}"
        if filler >= 0.6:
            # あのん = あの + ん: the model says the filler reading dominates.
            return "drop", f"filler reading dominates fill={filler:.2f}"
        if filler >= 0.45 and error_prob >= 0.45:
            return "drop", f"filler+asr-error fill={filler:.2f} err={error_prob:.2f}"
        if discourse >= 0.8 and error_prob >= 0.3:
            return "drop", f"filler-only sentence discourse={discourse:.2f}"
        if contrast >= 0.6 and identity == ORDINARY and confidence >= 0.5:
            return "drop", "contrast structure, ordinary word"
        if span.uses_kind_question:
            return CoreNameDecider._fuse_proper(
                span, kind_choice, kind_conf, role, context_prob,
                error_prob, meta, quote)
        span_entity = taxonomy.entity_of(span.canonical)
        identity_matches = (
            identity == span.canonical
            or (identity in CORE_NAMES and taxonomy.entity_of(identity) == span_entity)
        )
        if identity_matches:
            if explain >= 0.6:
                return "keep", f"speaker explains the name (explain={explain:.2f})"
            if confidence >= 0.55 and error_prob <= 0.45:
                return "keep", f"identity={identity} conf={confidence:.2f}"
            if role in {"subject_topic", "object", "vocative"} and context_prob >= 0.5 \
                    and error_prob <= 0.5:
                return "keep", "weak identity but strong role/context"
            return "uncertain", "low identity confidence"
        if identity in CORE_NAMES and taxonomy.entity_of(identity) != span_entity:
            if confidence >= 0.6:
                return "drop", f"different core member ({identity}), not {span.canonical}"
            return "uncertain", "different core member hypothesis weak"
        if identity == ORDINARY:
            if confidence >= 0.6 or error_prob >= 0.65:
                return "drop", f"ordinary/asr-error conf={confidence:.2f}"
            return "uncertain", "ordinary hypothesis weak"
        if identity == OTHER or identity == "core_member":
            if confidence >= 0.6:
                return "drop", f"other person/work, not {span.canonical}"
            return "uncertain", "other-person hypothesis weak"
        if confidence >= 0.55:
            return "uncertain", "identity unknown"
        if role in {"word_part"} or quote >= 0.7:
            return "drop", "no identity and filler/quote"
        return "uncertain", "no reliable identity"

    @staticmethod
    def _fuse_proper(span: CoreSpan, kind_choice: str, kind_conf: float,
                     role: str, context_prob: float, error_prob: float,
                     meta: float, quote: float) -> tuple:
        """Fuse for band / work / game / song / company candidates.

        These have no ordinary-word homophone, so the risk is the opposite of
        a person name: dropping a real title.  ``meta`` (the sentence is
        reading a title/announcement) and ``context`` therefore act as keep
        evidence instead of drop evidence.
        """
        if kind_choice == "target":
            if kind_conf >= 0.5:
                return "keep", f"kind={span.kind} target conf={kind_conf:.2f}"
            if meta >= 0.6 or context_prob >= 0.5:
                return "keep", f"kind={span.kind} supported by meta/context"
            return "uncertain", f"kind={span.kind} low kind confidence"
        if kind_choice == "ordinary":
            if kind_conf >= 0.5 or error_prob >= 0.6:
                return "drop", f"ordinary meaning, not {span.canonical}"
            return "uncertain", "ordinary hypothesis weak"
        if kind_choice == "other":
            if kind_conf >= 0.6:
                return "drop", f"another {span.kind}, not {span.canonical}"
            return "uncertain", "other-entity hypothesis weak"
        if meta >= 0.6 and context_prob >= 0.5:
            return "keep", f"title/announcement context for {span.canonical}"
        if role in {"subject_topic", "object"} and context_prob >= 0.6:
            return "keep", "strong role/context for proper noun"
        if error_prob >= 0.5 or quote >= 0.7:
            return "uncertain", f"kind={span.kind} unconfirmed"
        return "uncertain", f"kind={span.kind} no reliable kind answer"
