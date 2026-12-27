"""Lightweight Qwen3.8-Max + Web Search hotword onboarding tagger.

Executes the repository's ``hotword-onboarding`` Skill protocol in the background
using the user's configured DashScope API key (``qwen3.8-max`` with
``enable_search=True`` and ``enable_thinking=False``):

1. Parses one or more raw terms (plain words or ``source => target`` hints).
2. Researches each term in parallel via DashScope web search.
3. Classifies ``kind`` (person/band/work/game/song/mascot/company/gag),
   ``tier`` (1/2/3), ``group``, ``entity``, ``section``, and background ``note``.
4. Enforces local ASR/Decision guardrails (short kana <=2 / filler homophones
   never blindly enter ``[hotwords]``) and previews the exact Decision question.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import re
import ssl
import time
import urllib.error
import urllib.request
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

import core_name_decision
import hotword_taxonomy as taxonomy
import hotwords

DEFAULT_MODEL = "qwen3.8-max"
DEFAULT_CONTEXT = "梦限大MewType / BanG Dream! 日语直播"
VALID_SECTIONS = ("hotwords", "candidates", "aliases", "asr", "asr-warm", "forbidden")
_KANA_ONLY_RE = re.compile(r"^[\u3040-\u30ffー\s]+$")
_SLUG_RE = re.compile(r"[^a-z0-9_]+")

SKILL_SYSTEM_PROMPT = """你是 Live Interpreter（日语直播实时同传系统）的热词词性标注助手。
你的任务是严格遵循本项目的 `hotword-onboarding` Skill 流程，借助联网搜索调研用户提交的词条，输出结构化 JSON，供 Decision 判定层在线上动态提问使用。

## 项目背景
- 主播核心团：BanG Dream! 旗下 VTuber 乐队「梦限大MewType（夢限大みゅーたいぷ / ゆめみた）」，5 位核心成员：
  1. 仲町あられ（阿拉蕾，entity=arare，常见爱称：あられ、あめち、ちやん、arl）
  2. 宮永ののか（野乃花，entity=nonoka，常见爱称：ののか、ののちゃん）
  3. 峰月律（律，entity=ritsu，常见爱称：りつ、りっちゃん、リッシー）
  4. 藤都子（都子，entity=miyako，常见爱称：みやこ、みゃーこ、みあちゃん）
  5. 千石ユノ（由乃，entity=yuno，常见爱称：ゆの、ユノ、ゆのち）
- 一度关联（tier=2, group=bangdream）：BanG Dream! 企划内其他乐队（MyGO、Ave Mujica、Poppin'Party、Afterglow、Pastel*Palettes、Roselia、Hello, Happy World!、Morfonica、RAISE A SUILEN、millsage、一家Dumb Rock）、成员、官游（少女乐团派对/ガルパ、Our Notes/アワーノーツ）与武士道。
- 更远关系（tier=3, group=family）：联动游戏、外部 VTuber/歌手/声优、动画作品、曲名、家人称呼、直播梗、第三方公司/吉祥物等。

## 允许的词性（kind，严格八选一）
- `person`: 人物（成员、角色、声优、VTuber、人名或昵称）
- `band`: 乐队/组合/团体
- `work`: 作品/动画/企划
- `game`: 游戏
- `song`: 歌曲/曲名
- `mascot`: 吉祥物/玩偶/宠物
- `company`: 公司/品牌/企业
- `gag`: 梗/固定玩笑称呼/粉丝称呼

## 分区路由规则（section）
- `hotwords`: 原文 => 译文（进 ASR 与翻译），适合汉字、英文、或 ≥3 假名且不易与日常词混淆的专名/确认昵称。
- `candidates`: 原文 => 译文（不进 ASR，仅召回并交 Decision 做词性判定），适合 ≤2 纯假名、或易与日语普通词/口水词撞车的词（如 夢見た、湯の、あのん）。
- `aliases`: 原文 => 译文（只改译文，不进 ASR），适合 ASR 常见同音误写。
- `asr` / `asr-warm`: 仅识别提示（无需译名时）。
- `forbidden`: 错写译文 => 正确译文。

## 输出要求
1. 务必结合联网搜索结果核实该词真实指向，切勿张冠李戴；如果用户已提供 `=> 译名` 提示，优先尊重用户指定的中文译名。
2. 仅输出**一个合法 JSON 对象**，不要输出任何额外说明或 Markdown 之外的废话，字段如下：
{
  "source": "日语/外文原文（保留最标准 Spoken 写法）",
  "target": "标准中文译名（或保留英文专名）",
  "extra_surfaces": ["可选的其他常见片假名/平假名/英文写法，最多2个，没有则空数组"],
  "kind": "person|band|work|game|song|mascot|company|gag",
  "tier": 1 | 2 | 3,
  "group": "mewtype|bangdream|family",
  "entity": "英文小写或简短实体ID（如 arare / elden_ring）",
  "section": "hotwords|candidates|aliases|asr|asr-warm|forbidden",
  "is_nickname": true | false,
  "homophone_risk": "low|medium|high",
  "note": "一句话中文背景说明（≤45字，供 Decision 判定层与用户审阅）"
}
"""


def _ssl_context() -> ssl.SSLContext:
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def dashscope_chat_url(workspace_id: str = "", region: str = "beijing") -> str:
    ws = hotwords.normalize_workspace_id(workspace_id or "")
    reg = str(region or "beijing").strip().lower()
    if ws:
        if reg == "singapore":
            return f"https://{ws}.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1/chat/completions"
        return f"https://{ws}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/chat/completions"
    if reg == "singapore":
        return "https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions"
    return "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"


def parse_raw_term_inputs(raw_terms: Sequence[str] | str) -> List[Tuple[str, str, str]]:
    """Split user input into ``(raw_line, source, target_hint)`` tuples."""
    if isinstance(raw_terms, str):
        lines = re.split(r"[\r\n,，;；]+", raw_terms)
    else:
        lines = []
        for entry in raw_terms:
            lines.extend(re.split(r"[\r\n]+", str(entry or "")))
    parsed: List[Tuple[str, str, str]] = []
    seen = set()
    for line in lines:
        cleaned = str(line or "").strip()
        if not cleaned or cleaned.startswith("#"):
            continue
        source = cleaned
        target_hint = ""
        for sep in ("=>", "->", "→", "＝＞"):
            if sep in cleaned:
                left, right = cleaned.split(sep, 1)
                source = left.strip().lstrip("~!")
                target_hint = right.strip()
                break
        if not source:
            continue
        key = (source.casefold(), target_hint.casefold())
        if key in seen:
            continue
        seen.add(key)
        parsed.append((cleaned, source, target_hint))
    return parsed


def _extract_json_object(text: str) -> Dict[str, object]:
    cleaned = str(text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj
    except ValueError:
        pass
    match = re.search(r"\{[\s\S]*\}", cleaned)
    if match:
        try:
            obj = json.loads(match.group(0))
            if isinstance(obj, dict):
                return obj
        except ValueError:
            pass
    return {}


def _is_short_kana(surface: str) -> bool:
    text = str(surface or "").strip()
    if not text or not _KANA_ONLY_RE.match(text):
        return False
    return len(text.replace("ー", "").strip()) <= 2


def _slugify_entity(raw: str, fallback: str) -> str:
    candidate = str(raw or "").strip().lower()
    slug = _SLUG_RE.sub("_", candidate).strip("_")
    if slug:
        return slug[:48]
    return str(fallback or "").strip()[:48]


def _decision_preview_for(source: str, target: str, kind: str, tier: int,
                          section: str) -> str:
    if section in {"asr", "asr-warm", "forbidden"} or not target:
        return "仅作识别/输出改写，不触发 Decision 判定"
    span = core_name_decision.CoreSpan(
        surface=source,
        canonical=target,
        tier=tier,
        kind=kind,
        filler_hazard=hotwords.is_filler_homophone(source),
        candidate=(section == "candidates"),
    )
    decider = core_name_decision.CoreNameDecider(None)
    questions = decider.build_questions([span])
    if "Q1_kind" in questions:
        crit = questions["Q1_kind"].get("criteria") or {}
        parts = [f"Q_kind: {crit.get('target', target)} vs {crit.get('ordinary', '普通词')}"]
    elif "Q1_identity" in questions:
        if target in core_name_decision.CORE_NAMES:
            parts = [f"Q_identity: 核心成员识别（{target} / 其他人 / 普通词）"]
        else:
            parts = [f"Q_identity: 是「{target}」还是普通词/别人"]
    else:
        parts = ["常规术语匹配"]
    if "Q1_ordinary" in questions:
        parts.append("Q_ordinary(防普通词误触)")
    if "Q1_filler" in questions:
        parts.append("Q_filler(防口水词误触)")
    return " + ".join(parts)


def _post_dashscope(url: str, api_key: str, body: Dict[str, object],
                    timeout: float = 25.0) -> Dict[str, object]:
    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace") or "{}")


def _validate_and_enrich(raw_line: str, source_in: str, target_hint: str,
                         model_obj: Dict[str, object],
                         sources_cited: Sequence[str] = ()) -> Dict[str, object]:
    source = str(model_obj.get("source") or source_in).strip() or source_in
    target = str(target_hint or model_obj.get("target") or "").strip()
    if not target and str(model_obj.get("section") or "") not in {"asr", "asr-warm"}:
        target = source

    # Anchor to existing built-in/custom taxonomy when target already exists!
    existing_prof = None
    if target and (target in taxonomy.TARGETS or taxonomy.is_custom_target(target)):
        existing_prof = taxonomy.profile_for(target)

    kind = str(model_obj.get("kind") or "").strip().lower()
    if kind not in taxonomy.KINDS:
        kind = existing_prof.kind if (existing_prof and existing_prof.kind in taxonomy.KINDS) else taxonomy.KIND_PERSON

    try:
        tier = int(model_obj.get("tier", existing_prof.tier if existing_prof else taxonomy.TIER_DISTANT))
    except (TypeError, ValueError):
        tier = existing_prof.tier if existing_prof else taxonomy.TIER_DISTANT
    if tier not in taxonomy.TIERS:
        tier = taxonomy.TIER_DISTANT

    if existing_prof is not None and existing_prof.kind != taxonomy.KIND_UNKNOWN:
        # Preserve canonical tier/kind/entity for already-classified entities
        # (e.g. a new nickname for 阿拉蕾 automatically stays tier=1, person, arare).
        kind = existing_prof.kind
        tier = existing_prof.tier

    group = str(model_obj.get("group") or taxonomy.GROUP_BY_TIER.get(tier, taxonomy.DEFAULT_GROUP)).strip()
    if group not in {"mewtype", "bangdream", "family"}:
        group = taxonomy.GROUP_BY_TIER.get(tier, taxonomy.DEFAULT_GROUP)
    if existing_prof is not None:
        group = existing_prof.group

    entity = (
        existing_prof.entity_id
        if (existing_prof and existing_prof.entity_id)
        else _slugify_entity(str(model_obj.get("entity") or ""), target or source)
    )

    section = str(model_obj.get("section") or "hotwords").strip().lower()
    if section not in VALID_SECTIONS:
        section = "hotwords"

    homophone_risk = str(model_obj.get("homophone_risk") or "low").strip().lower()
    if homophone_risk not in {"low", "medium", "high"}:
        homophone_risk = "low"

    warnings: List[str] = []
    if section == "hotwords":
        if hotwords.is_filler_homophone(source):
            section = "candidates"
            homophone_risk = "high"
            warnings.append("口水词近音风险，已自动归入「候选」由 Decision 判定")
        elif _is_short_kana(source) and target not in taxonomy.BARE_CORE_TARGETS:
            section = "candidates"
            homophone_risk = "high"
            warnings.append("≤2 字纯假名易拉偏 ASR，已自动归入「候选」由 Decision 判定")
        elif homophone_risk == "high":
            section = "candidates"
            warnings.append("易与日常词同音碰撞，已自动归入「候选」由 Decision 判定")

    raw_extras = model_obj.get("extra_surfaces")
    extra_surfaces: List[str] = []
    if isinstance(raw_extras, list):
        for item in raw_extras:
            clean = str(item or "").strip()
            if clean and clean.casefold() != source.casefold() and clean not in extra_surfaces:
                extra_surfaces.append(clean)
            if len(extra_surfaces) >= 2:
                break

    note = str(model_obj.get("note") or (existing_prof.note if existing_prof else "")).strip()[:120]
    is_nickname = bool(model_obj.get("is_nickname", False))
    decision_preview = _decision_preview_for(source, target, kind, tier, section)

    return {
        "input": raw_line,
        "source": source,
        "target": target,
        "extra_surfaces": extra_surfaces,
        "kind": kind,
        "kind_label": taxonomy.KIND_LABELS.get(kind, kind),
        "tier": tier,
        "tier_label": taxonomy.TIER_LABELS.get(tier, str(tier)),
        "group": group,
        "entity": entity,
        "section": section,
        "is_nickname": is_nickname,
        "homophone_risk": homophone_risk,
        "note": note,
        "warnings": warnings,
        "decision_preview": decision_preview,
        "web_sources": list(sources_cited)[:3],
    }


def _analyze_one(
    item: Tuple[str, str, str],
    *,
    url: str,
    api_key: str,
    model: str,
    context_hint: str,
    timeout: float,
    transport: Callable[[str, str, Dict[str, object], float], Dict[str, object]],
) -> Dict[str, object]:
    raw_line, source_in, target_hint = item
    user_parts = [f"待标注热词原文：{source_in}"]
    if target_hint:
        user_parts.append(f"用户提示的目标译名：{target_hint}")
    user_parts.append(f"当前直播/领域上下文：{context_hint or DEFAULT_CONTEXT}")
    user_parts.append("请联网检索该词条背景，并按系统要求输出单个 JSON 对象。")
    body: Dict[str, object] = {
        "model": model,
        "enable_thinking": False,
        "enable_search": True,
        "search_options": {"enable_source": True},
        "temperature": 0.1,
        "max_tokens": 700,
        "messages": [
            {"role": "system", "content": SKILL_SYSTEM_PROMPT},
            {"role": "user", "content": "\n".join(user_parts)},
        ],
    }
    try:
        reply = transport(url, api_key, body, timeout)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:200]
        except Exception:
            pass
        # If workspace/model rejects search_options, retry once with plain enable_search.
        if exc.code == 400 and "search_options" in body:
            fallback_body = dict(body)
            fallback_body.pop("search_options", None)
            try:
                reply = transport(url, api_key, fallback_body, timeout)
            except Exception as retry_exc:
                raise RuntimeError(f"Qwen3.8-Max 标注失败（HTTP {exc.code}）：{detail or retry_exc}") from retry_exc
        else:
            raise RuntimeError(f"Qwen3.8-Max 标注失败（HTTP {exc.code}）：{detail}") from exc
    except Exception as exc:
        raise RuntimeError(f"联网标注请求失败：{type(exc).__name__}: {exc}") from exc

    content = ""
    choices = reply.get("choices")
    if isinstance(choices, list) and choices:
        msg = (choices[0] or {}).get("message") or {}
        content = str(msg.get("content") or "")
    search_info = reply.get("search_info") or {}
    cited: List[str] = []
    if isinstance(search_info, dict):
        for res in search_info.get("search_results") or []:
            if isinstance(res, dict):
                title = str(res.get("title") or res.get("site_name") or "").strip()
                if title:
                    cited.append(title[:60])
    parsed_obj = _extract_json_object(content)
    return _validate_and_enrich(raw_line, source_in, target_hint, parsed_obj, sources_cited=cited)


def analyze_terms(
    raw_terms: Sequence[str] | str,
    *,
    api_key: str,
    workspace_id: str = "",
    region: str = "beijing",
    context_hint: str = DEFAULT_CONTEXT,
    model: str = DEFAULT_MODEL,
    timeout: float = 25.0,
    max_workers: int = 4,
    transport: Optional[Callable[[str, str, Dict[str, object], float], Dict[str, object]]] = None,
) -> Dict[str, object]:
    """Run the hotword-onboarding Skill in parallel across all input terms."""
    parsed = parse_raw_term_inputs(raw_terms)
    if not parsed:
        raise ValueError("请先输入至少一个需要标注的热词。")
    if len(parsed) > 30:
        raise ValueError("单次最多批量标注 30 个热词，请分批添加。")
    if not str(api_key or "").strip() and transport is None:
        raise ValueError("请先在「音频与引擎」中填写阿里云百炼 API Key，再使用联网词性标注。")

    url = dashscope_chat_url(workspace_id=workspace_id, region=region)
    post_fn = transport or _post_dashscope
    started = time.monotonic()

    if len(parsed) == 1 or max_workers <= 1:
        items = [
            _analyze_one(
                entry, url=url, api_key=api_key, model=model,
                context_hint=context_hint, timeout=timeout, transport=post_fn,
            )
            for entry in parsed
        ]
    else:
        workers = min(max(1, int(max_workers)), len(parsed))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [
                pool.submit(
                    _analyze_one,
                    entry,
                    url=url,
                    api_key=api_key,
                    model=model,
                    context_hint=context_hint,
                    timeout=timeout,
                    transport=post_fn,
                )
                for entry in parsed
            ]
            items = [fut.result() for fut in futures]

    return {
        "model": model,
        "elapsed_ms": round((time.monotonic() - started) * 1000.0, 1),
        "items": items,
    }
