"""The stages compose freely: any recogniser with any judge and any translator.

The system ships three recognisers, a decision model and several translation
models across two frontends.  Nothing about them is mutually exclusive, so the
pipeline must accept every combination without the caller knowing which stage
implementations were chosen.  These cases pin that property.
"""
import unittest
from unittest import mock

import decision_gate
import hotwords
import pipeline
import stages


class RecordingTranslator:
    model = "recording"

    def __init__(self, answer="译文", fail=False):
        self.answer = answer
        self.fail = fail
        self.calls = []

    def translate(self, text, terms, context=None):
        self.calls.append((text, list(terms or ()), context))
        if self.fail:
            raise RuntimeError("boom")
        return f"{self.answer}:{text}"


class StubGate:
    def __init__(self, verdict=None):
        self.verdict = verdict or {}
        self.remembered = []

    def gate(self, text, sentence_id=""):
        return self.verdict

    def remember(self, text):
        self.remembered.append(text)


def glossary():
    return stages.GlossaryStage(hotwords.load("hotwords/yumemita_bangdream_strict.txt"))


class CompositionTests(unittest.TestCase):
    def collect(self, **kwargs):
        events = []
        pipe = pipeline.SentencePipeline(emit=events.append, **kwargs)
        return pipe, events

    def test_asr_only_when_translation_is_off(self):
        events = []
        pipe = pipeline.SentencePipeline(
            glossary=glossary(), translation=stages.TranslationStage(
                "key", "http://invalid", enabled=False), emit=events.append)
        pipe.handle(stages.Sentence("s1", "ゆのちと一緒にやる"))
        results = [e for e in events if e["event"] == "result"]
        self.assertEqual(len(results), 1)
        self.assertNotIn("translation_started", [e["event"] for e in events])
        self.assertTrue(results[0]["translation_disabled"])
        self.assertEqual(results[0]["source"], "ゆのちと一緒にやる")

    def test_judge_without_a_trilingual_glossary_still_translates(self):
        # No glossary configured, judge on: the translator still runs.
        trans = RecordingTranslator()
        pipe = pipeline.SentencePipeline(
            decision=stages.DecisionStage(StubGate({"term_confirmed": ["由乃"]})),
            glossary=None, translation=trans, emit=lambda e: None)
        self.assertEqual(pipe.handle(stages.Sentence("s1", "ゆのち")), "译文:ゆのち")
        self.assertEqual(trans.calls[0][1], [])

    def test_glossary_without_a_judge_uses_the_rules_alone(self):
        trans = RecordingTranslator()
        pipe = pipeline.SentencePipeline(
            decision=stages.DecisionStage(None), glossary=glossary(),
            translation=trans, emit=lambda e: None)
        pipe.handle(stages.Sentence("s1", "ゆのちと一緒にやる"))
        self.assertIn("由乃亲", [term.target for term in trans.calls[0][1]])

    def test_a_verdict_filters_the_terms_sent_to_the_translator(self):
        trans = RecordingTranslator()
        judge = stages.DecisionStage(StubGate({"term_blocked": ["由乃亲"]}))
        pipe = pipeline.SentencePipeline(
            decision=judge, glossary=glossary(), translation=trans, emit=lambda e: None)
        pipe.handle(stages.Sentence("s1", "ゆのちと一緒にやる"))
        self.assertNotIn("由乃亲", [term.target for term in trans.calls[0][1]])

    def test_translation_failure_falls_back_to_the_source(self):
        events = []
        pipe = pipeline.SentencePipeline(
            translation=RecordingTranslator(fail=True), emit=events.append)
        pipe.handle(stages.Sentence("s1", "ありがとう"))
        kinds = [e["event"] for e in events]
        self.assertIn("translation_failed", kinds)
        result = [e for e in events if e["event"] == "result"][-1]
        self.assertTrue(result["fallback"])
        self.assertEqual(result["translation"], "ありがとう")

    def test_the_pipeline_never_knows_which_recogniser_sent_the_sentence(self):
        # A cloud-shaped sentence and a local-shaped one are identical to it.
        trans = RecordingTranslator()
        pipe = pipeline.SentencePipeline(glossary=glossary(), translation=trans,
                                         emit=lambda e: None)
        cloud = stages.Sentence("L1", "ゆのちと一緒にやる", begin_ms=0, end_ms=1200)
        local = stages.Sentence("L2", "ゆのちと一緒にやる", begin_ms=5000, end_ms=6200)
        self.assertEqual(pipe.handle(cloud), pipe.handle(local))

    def test_asr_timestamps_survive_the_pipeline(self):
        events = []
        pipe = pipeline.SentencePipeline(
            translation=RecordingTranslator(), emit=events.append)
        pipe.handle(stages.Sentence("s1", "あ", begin_ms=100, end_ms=900))
        result = [e for e in events if e["event"] == "result"][-1]
        self.assertEqual((result["begin_time"], result["end_time"]), (100, 900))


class ProtocolTests(unittest.TestCase):
    def test_the_wire_protocol_follows_the_model_not_the_worker(self):
        mt = stages.TranslationStage("k", "u", model="qwen-mt-lite")
        chat = stages.TranslationStage("k", "u", model="qwen3.8-flash")
        self.assertTrue(mt.uses_qwen_mt_protocol)
        self.assertFalse(chat.uses_qwen_mt_protocol)
        self.assertIn("translation_options", mt.build_body("あ", [], ()))
        self.assertNotIn("translation_options", chat.build_body("あ", [], ()))

    def test_a_truncated_answer_is_an_error_not_a_subtitle(self):
        stage = stages.TranslationStage("k", "u", model="qwen-mt-lite")
        payload = {"choices": [{"message": {"content": "半句"},
                                "finish_reason": "length"}]}
        with mock.patch.object(stage, "_post", return_value=payload):
            with self.assertRaisesRegex(RuntimeError, "truncated"):
                stage.translate("あ", [])

    def test_auth_failures_are_not_retried(self):
        import io
        import urllib.error
        stage = stages.TranslationStage("k", "https://example.invalid/v1/chat/completions",
                                        model="qwen-mt-lite", attempts=3)
        error = urllib.error.HTTPError("https://example.invalid", 401,
                                       "Unauthorized", {},
                                       io.BytesIO(b"invalid key"))
        with mock.patch.object(stages.urllib.request, "urlopen", side_effect=error) as post:
            with self.assertRaises(urllib.error.HTTPError):
                stage.translate("あ", [])
        self.assertEqual(post.call_count, 1)


if __name__ == "__main__":
    unittest.main()
