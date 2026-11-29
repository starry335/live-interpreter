"""Decision-model gating for cast-name output (between ASR and MT).

The Decision API (POST /compatible-mode/v1/systemone) answers typed yes/no
questions about a business state in one forward pass without generating text
(input 0.3 CNY/M tokens, ~50-150 ms server latency on the Beijing endpoint).
We use it to ask, for each candidate cast name, whether the *current ASR
sentence itself* explicitly mentions that person (name/nickname/recognisable
reading, including ASR mishearings).  The answer decides which glossary names
may appear in the Chinese translation.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

DEFAULT_MODEL = "decision-model"
DEFAULT_ALLOW = 0.70
DEFAULT_FORBID = 0.30

QUESTION_TEMPLATE = (
    "当前句原文里是否明确出现了成员{n}的姓名、昵称或可辨识读音？"
    "只判断当前句本身；上一句出现、靠上下文推断、或只是‘他/她’指代都不算。"
    "若 ASR 把读音写错但明显是指她/他也算出现。"
)


@dataclass
class NameProfile:
    """One candidate name and the surfaces/readings that can refer to it."""

    target: str
    surfaces: Tuple[str, ...] = ()
    description: str = ""

    def matches(self, text: str) -> bool:
        folded = (text or "").casefold()
        return any(surface.casefold() in folded for surface in self.surfaces if surface)


@dataclass
class Decision:
    allowed: List[str] = field(default_factory=list)
    forbidden: List[str] = field(default_factory=list)
    uncertain: List[str] = field(default_factory=list)
    probabilities: Dict[str, float] = field(default_factory=dict)
    latency_ms: float = 0.0
    error: str = ""


class NameDecisionClient:
    """Thin client with a small cache; failures never block translation."""

    def __init__(self, api_key: str, base_url: str, model: str = DEFAULT_MODEL,
                 timeout: float = 5.0, allow: float = DEFAULT_ALLOW,
                 forbid: float = DEFAULT_FORBID, transport=None):
        self.api_key = api_key
        self.url = base_url.rstrip("/") + "/compatible-mode/v1/systemone"
        self.model = model
        self.timeout = timeout
        self.allow = allow
        self.forbid = forbid
        self._transport = transport or self._post
        self._cache: Dict[Tuple[str, str, Tuple[str, ...]], Dict[str, float]] = {}
        self._lock = threading.Lock()

    def _post(self, body: dict) -> dict:
        request = urllib.request.Request(
            self.url,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Authorization": f"Bearer {self.api_key}",
                     "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            return json.loads(response.read())

    def build_state(self, synopsis: str, context: Sequence[dict], source: str,
                    profiles: Sequence[NameProfile]) -> str:
        lines: List[str] = []
        if synopsis.strip():
            lines.append("节目梗概：" + synopsis.strip())
        lines.append("热词属性：")
        for profile in profiles:
            surfaces = "、".join(profile.surfaces[:12])
            extra = f"（{profile.description}）" if profile.description else ""
            lines.append(f"- {profile.target}：写法/昵称/读音：{surfaces}{extra}")
        if context:
            lines.append("最近几句：")
            for index, item in enumerate(context[-2:], 1):
                lines.append(f"[{index}] 日文：{str(item.get('source', ''))[:160]}")
                lines.append(f"    中文：{str(item.get('translation', ''))[:160]}")
        lines.append("当前句日文：" + source)
        return "\n".join(lines)

    def ask(self, state: str, questions: dict) -> dict:
        """Raw typed-question call: returns the response JSON (or raises)."""
        body = {"model": self.model, "state": state, "questions": questions}
        return self._transport(body)

    def decide(self, synopsis: str, context: Sequence[dict], source: str,
               profiles: Sequence[NameProfile],
               span_surfaces: Optional[Dict[str, str]] = None) -> Decision:
        if not profiles:
            return Decision()
        span_surfaces = span_surfaces or {}
        context_signature = "|".join(
            f"{str(item.get('source', ''))[:80]}::{str(item.get('translation', ''))[:80]}"
            for item in context[-2:])
        span_signature = "|".join(f"{target}={span_surfaces.get(target, '')}"
                                  for target in sorted(span_surfaces))
        key = (synopsis.strip()[:240], source.strip(), context_signature,
               span_signature, tuple(p.target for p in profiles))
        with self._lock:
            cached = self._cache.get(key)
        if cached is not None:
            return self._decision_from_probs(cached, {})

        state = self.build_state(synopsis, context, source, profiles)
        questions = {}
        for profile in profiles:
            surface = span_surfaces.get(profile.target, "")
            if surface:
                instructions = (
                    f"当前句原文中出现的『{surface}』，是否指成员{profile.target}"
                    "（包括 ASR 把读音写错但明显是她/他的情况）？"
                    "如果它只是普通词、其他词或别的人，答否。")
            else:
                instructions = QUESTION_TEMPLATE.format(n=profile.target)
            questions[profile.target] = {"type": "noul", "instructions": instructions}
        body = {
            "model": self.model,
            "state": state,
            "questions": questions,
        }
        started = time.monotonic()
        try:
            reply = self._transport(body)
            answers = reply.get("answers") or {}
            probs = {name: float((answer or {}).get("noul") or 0.0)
                     for name, answer in answers.items()}
            latency = float(reply.get("latency_ms") or 0.0)
            with self._lock:
                if len(self._cache) > 512:
                    self._cache.clear()
                self._cache[key] = probs
            return self._decision_from_probs(probs, {"latency_ms": latency})
        except Exception as exc:  # noqa: BLE001 - best effort by design
            return Decision(error=f"{type(exc).__name__}: {exc}"[:160],
                            latency_ms=(time.monotonic() - started) * 1000.0)

    def _decision_from_probs(self, probs: Dict[str, float], extra: dict) -> Decision:
        allowed = [name for name, p in probs.items() if p >= self.allow]
        forbidden = [name for name, p in probs.items() if p <= self.forbid]
        uncertain = [name for name in probs if name not in allowed and name not in forbidden]
        return Decision(allowed=allowed, forbidden=forbidden, uncertain=uncertain,
                        probabilities=probs, latency_ms=float(extra.get("latency_ms") or 0.0))
