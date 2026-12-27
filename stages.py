"""Composable sentence stages: ASR -> decision -> glossary -> translation.

Why this module exists
----------------------
A sentence used to be handled by whichever worker produced it: the Qwen worker
translated inline, the Paraformer worker translated inline, and the decision
model lived only inside the Qwen worker while a second copy existed for the
others.  That couples a recogniser to a judge and a translator, so "local ASR +
remote decision + Qwen-MT" was not expressible even though nothing about those
three is mutually exclusive.

The stages below are the abstraction the pipeline is built from.  Each one is a
small object with one method and no knowledge of its neighbours:

    AsrStage        (already exists: every worker emits Sentence-shaped events)
    DecisionStage   sentence -> Verdict (optional)
    GlossaryStage   sentence + Verdict -> terms for the translator (optional)
    TranslationStage sentence + terms -> Chinese text

``pipeline.SentencePipeline`` wires them and owns the event contract, so a
worker only has to hand over recogniser results.  Any combination is legal:
decision off, translation off, a different recogniser, a different MT model.
"""
from __future__ import annotations

import collections
import json
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Set

import hotwords


def _ssl_context() -> ssl.SSLContext:
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


@dataclass(frozen=True)
class Sentence:
    """One recognised sentence, in the shape every worker already emits."""

    sentence_id: str
    source: str
    final: bool = True
    begin_ms: int = 0
    end_ms: int = 0


@dataclass
class Verdict:
    """What the judge decided for this sentence's glossary terms."""

    blocked: Set[str] = field(default_factory=set)
    confirmed: Set[str] = field(default_factory=set)
    forced_surfaces: Set[str] = field(default_factory=set)
    called: bool = False

    @classmethod
    def from_info(cls, info: Dict[str, object]) -> "Verdict":
        if not info:
            return cls()
        return cls(
            blocked={str(item) for item in (info.get("term_blocked") or ())},
            confirmed={str(item) for item in (info.get("term_confirmed") or ())},
            forced_surfaces={str(item) for item in (info.get("term_forced_surfaces") or ())},
            called=True,
        )


# -- decision ----------------------------------------------------------------
class DecisionStage:
    """Optional judge. ``None`` gate means "decision disabled"."""

    def __init__(self, gate=None) -> None:
        self.gate = gate

    @property
    def enabled(self) -> bool:
        return self.gate is not None

    def apply(self, sentence: Sentence, history: Sequence[str] = ()) -> Verdict:
        if self.gate is None or not sentence.source:
            return Verdict()
        info = self.gate.gate(sentence.source, sentence.sentence_id)
        verdict = Verdict.from_info(info)
        if sentence.final:
            self.gate.remember(sentence.source)
        return verdict


# -- glossary ----------------------------------------------------------------
class GlossaryStage:
    """Turns a sentence into the term list the translator should honour."""

    def __init__(self, config, *, correct_names: bool = False,
                 drop_aliases: bool = False, min_chars: int = 0,
                 precision_drop: Iterable[str] = ()) -> None:
        self.config = config
        self.correct_names = bool(correct_names)
        self.drop_aliases = bool(drop_aliases)
        self.min_chars = int(min_chars or 0)
        self.precision_drop = {str(item) for item in (precision_drop or ())}

    @property
    def enabled(self) -> bool:
        return self.config is not None

    def prepare(self, text: str) -> str:
        """Text handed to the translator (may be name-corrected for MT only)."""
        if self.correct_names and self.config is not None:
            return self.config.correct_kana_surfaces(text)
        return text

    def terms_for(self, text: str, verdict: Verdict,
                  history: Sequence[str] = ()) -> List[hotwords.Term]:
        if self.config is None:
            return []
        terms = self.config.select_mt_terms(
            text, history=list(history),
            confirmed=verdict.confirmed, confirmed_surfaces=verdict.forced_surfaces,
            blocked=verdict.blocked)
        if verdict.blocked:
            terms = [term for term in terms if term.target not in verdict.blocked]
        if terms and self.drop_aliases:
            alias_sources = {term.source for term in self.config.aliases}
            terms = [term for term in terms if term.source not in alias_sources]
        if terms and self.min_chars:
            terms = [term for term in terms if len(term.source) >= self.min_chars]
        if terms and self.precision_drop:
            terms = [term for term in terms if term.source not in self.precision_drop]
        return terms

    def postprocess(self, text: str, *, allow_hard_readings: bool = True) -> str:
        if self.config is None:
            return text
        return self.config.postprocess(text, allow_hard_readings=allow_hard_readings)


# -- translation -------------------------------------------------------------
class TranslationStage:
    """Qwen-MT / chat-model translator over the compatible-mode endpoint.

    ``enabled=False`` means the pipeline emits the source line as the subtitle
    and never calls out (the zero-cost mode).
    """

    def __init__(self, api_key: str, url: str, model: str = "qwen3.8-max",
                 mode: str = "reference", source_language: str = "ja",
                 target_language: str = "Chinese", timeout: float = 20.0,
                 enabled: bool = True, attempts: int = 3,
                 on_usage=None, on_error=None, context_turns: int = 0,
                 context_chars: int = 240) -> None:
        self.api_key = api_key
        self.url = url
        self.model = model
        self.mode = mode
        self.source_language = source_language
        self.target_language = target_language
        self.timeout = float(timeout)
        self.enabled = bool(enabled) and bool(api_key)
        self.attempts = max(1, int(attempts))
        # Hooks keep accounting and fatal-error policy with the worker without
        # leaking it into the wire format.
        self.on_usage = on_usage or (lambda usage: None)
        self.on_error = on_error or (lambda exc: None)
        #: previous subtitles (source + translation) for prompt-protocol models
        self.context: "deque" = collections.deque(
            maxlen=max(0, int(context_turns)))
        self.context_chars = max(1, int(context_chars))

    @property
    def uses_qwen_mt_protocol(self) -> bool:
        """Qwen-MT speaks ``translation_options``; chat models take a prompt.

        The wire protocol is a property of the MODEL, not of the worker that
        happens to run it -- that is why this lives here and not in a recogniser.
        """
        return str(self.model).startswith("qwen-mt-")

    def build_body(self, text: str, terms: Sequence[hotwords.Term],
                   context: Sequence[str] = ()) -> Dict[str, object]:
        if self.uses_qwen_mt_protocol:
            body: Dict[str, object] = {
                "model": self.model,
                "messages": [{"role": "user", "content": text}],
                "translation_options": {
                    "source_lang": self.source_language,
                    "target_lang": self.target_language,
                },
            }
            if terms:
                body["translation_options"]["terms"] = [
                    {"source": t.source, "target": t.target} for t in terms]
            return body
        system_prompt = hotwords.build_system_prompt(
            self.mode, list(terms),
            source_language=self.source_language, target_language=self.target_language)
        content: Dict[str, object] = {}
        if context:
            content["previous_subtitles"] = [
                item if isinstance(item, dict)
                else {"source": str(item)[:self.context_chars]}
                for item in context]
        content["current_text"] = text
        body = {
            "model": self.model,
            "enable_thinking": False,
            "temperature": 0.2,
            "max_tokens": 1024,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": json.dumps(content, ensure_ascii=False)},
            ],
        }
        if terms:
            payload = json.loads(str(body["messages"][1]["content"]))
            payload.setdefault("glossary", [
                {"source": t.source, "target": t.target} for t in terms])
            body["messages"][1]["content"] = json.dumps(payload, ensure_ascii=False)
        return body

    def translate(self, text: str, terms: Sequence[hotwords.Term],
                  context: Optional[Sequence[object]] = None) -> str:
        if not self.enabled:
            raise RuntimeError("translation disabled")
        used = list(self.context) if context is None else list(context)
        body = self.build_body(text, terms, used)
        response = self._post(body)
        try:
            choice = response["choices"][0]
        except (KeyError, IndexError, TypeError):
            return ""
        if str(choice.get("finish_reason") or "") == "length":
            # A truncated answer is not a translation: showing it as final hides
            # the truncation from the viewer and the operator.
            raise RuntimeError("translation truncated by the token limit")
        translated = str((choice.get("message") or {}).get("content") or "").strip()
        if translated and self.context.maxlen:
            self.context.append({"source": text[:self.context_chars],
                                 "translation": translated[:self.context_chars]})
        return translated

    def _post(self, body: Dict[str, object]) -> Dict[str, object]:
        """POST with bounded retries for transient failures."""
        import urllib.error

        last: Optional[Exception] = None
        for attempt in range(max(1, self.attempts)):
            request = urllib.request.Request(
                self.url, data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                headers={"Authorization": f"Bearer {self.api_key}",
                         "Content-Type": "application/json"}, method="POST")
            try:
                with urllib.request.urlopen(request, timeout=self.timeout, context=_ssl_context()) as response:
                    payload = json.loads(response.read() or b"{}")
                    self.on_usage(payload.get("usage") or {})
                    return payload
            except urllib.error.HTTPError as exc:
                last = exc
                self.on_error(exc)
                if exc.code in {400, 401, 403, 404}:
                    raise  # configuration problems do not improve on retry
            except Exception as exc:  # noqa: BLE001 - timeout/reset are worth a retry
                last = exc
            if attempt + 1 < max(1, self.attempts):
                time.sleep(min(2.0, 0.4 * (attempt + 1)))
        raise last if last is not None else RuntimeError("translation failed")


# -- helpers -----------------------------------------------------------------
def filler_surfaces(config) -> Set[str]:
    """Surfaces the rules never inject without the judge's confirmation."""
    if config is None:
        return set()
    return {term.source for term in config.pairs if hotwords.is_filler_homophone(term.source)}