"""Behaviour matrix: recogniser x judge x translator, on the shared pipeline.

Every silent failure this project hit lived at a seam between two of these:
translation switched off for the local engine, the judge never constructed because
it was built before the glossary loaded, the glossary dropped along with the ASR
vocabulary, the wire protocol re-derived per worker. A matrix makes those seams
visible in one place.
"""
import unittest
from unittest import mock

import decision_gate
import hotwords
import pipeline
import stages

GLOSSARY = "hotwords/yumemita_bangdream_strict.txt"


class RecordingTranslator:
    model = "recording"

    def __init__(self, answer="译文"):
        self.answer = answer
        self.calls = []

    def translate(self, text, terms, context=None):
        self.calls.append({"text": text,
                           "sources": [t.source for t in terms or ()],
                           "targets": [t.target for t in terms or ()]})
        return f"{self.answer}:{text}"


class StubGate:
    def __init__(self, verdict=None):
        self.verdict = verdict or {}
        self.seen = []

    def gate(self, text, sentence_id=""):
        self.seen.append(sentence_id)
        return self.verdict

    def remember(self, text):
        pass


def events_for(*, judge=None, glossary=True, translator=None):
    emitted = []
    pipe = pipeline.SentencePipeline(
        decision=stages.DecisionStage(judge),
        glossary=stages.GlossaryStage(hotwords.load(GLOSSARY)) if glossary else None,
        translation=translator,
        emit=emitted.append)
    pipe.handle(stages.Sentence("L1", "ゆのちと一緒にやる"))
    return emitted


class MatrixTests(unittest.TestCase):
    CASES = [
        # name,                  judge, glossary, translation
        ("no judge, no translation", False, False, False),
        ("no judge, translation", False, True, True),
        ("judge, no translation", True, False, False),
        ("judge, translation", True, True, True),
        ("judge + glossary, translation", True, True, True),
    ]

    def test_every_combination_produces_exactly_one_subtitle(self):
        for name, judge_on, glossary_on, translation_on in self.CASES:
            with self.subTest(name):
                translator = RecordingTranslator() if translation_on else (
                    stages.TranslationStage("k", "https://invalid",
                                            enabled=False))
                events = events_for(
                    judge=StubGate({"term_confirmed": ["由乃"]}) if judge_on else None,
                    glossary=glossary_on, translator=translator)
                results = [e for e in events if e["event"] == "result"]
                self.assertEqual(len(results), 1, f"{name}: {[e['event'] for e in events]}")
                self.assertEqual(results[0]["source"], "ゆのちと一緒にやる")

    def test_translation_disabled_is_explicit_not_silent(self):
        events = events_for(translator=stages.TranslationStage(
            "k", "https://invalid", enabled=False))
        result = [e for e in events if e["event"] == "result"][-1]
        self.assertTrue(result["translation_disabled"])
        self.assertNotIn("translation_started", [e["event"] for e in events])

    def test_the_judge_runs_before_the_glossary_decides(self):
        judge = StubGate({"term_blocked": ["由乃亲"]})
        translator = RecordingTranslator()
        events_for(judge=judge, translator=translator)
        self.assertEqual(judge.seen, ["L1"], "the judge must see every sentence")
        self.assertNotIn("由乃亲", translator.calls[0]["targets"])

    def test_a_confirmed_term_reaches_the_translator(self):
        translator = RecordingTranslator()
        events_for(judge=StubGate({"term_confirmed": ["由乃"]}), translator=translator)
        self.assertIn("由乃亲", translator.calls[0]["targets"])

    def test_the_glossary_is_optional_without_breaking_translation(self):
        translator = RecordingTranslator()
        events = events_for(glossary=False, translator=translator)
        self.assertEqual(translator.calls[0]["sources"], [])
        self.assertEqual(len([e for e in events if e["event"] == "result"]), 1)


class WorkerSeamTests(unittest.TestCase):
    """The seams that actually failed in real runs."""

    def test_local_worker_keeps_translation_and_the_glossary(self):
        import pathlib
        root = pathlib.Path(__file__).resolve().parent
        backend = (root / "live_interpreter.py").read_text(encoding="utf-8")
        start = backend.index('    if is_local_asr:\n        command.extend(["--max-end-silence"')
        end = backend.index("    elif is_qwen_live:", start)
        block = backend[start:end]
        # Translation settings travel with the local engine...
        self.assertIn("--mt-model", block, "translation is not engine specific")
        # ...and it is only disabled when translation was switched off, never
        # unconditionally (that bug left the overlay permanently blank).
        self.assertEqual(block.count("--no-translation"), 1)
        self.assertIn('if not bool(getattr(args, "translation_enabled", True)):', block)
        # The glossary still reaches the worker; only ASR-stage biasing is off.
        self.assertIn('command.extend(["--hotwords",', backend)
        self.assertIn('command.append("--hotwords-injection")', backend)
        self.assertIn('command.append("off")', backend)

    def test_paraformer_builds_its_stages_after_the_glossary(self):
        source = (__import__("pathlib").Path(__file__).with_name(
            "paraformer_mt_worker.py")).read_text(encoding="utf-8")
        build = source.index("self._build_stages(args)")
        load = source.index("self.hotword_config = (")
        self.assertLess(load, build,
                        "building stages before the glossary silently disables the judge")


if __name__ == "__main__":
    unittest.main()
