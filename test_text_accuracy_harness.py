"""The Mac-local accuracy harness must keep running without Windows or audio.

``bench/analysis/text_name_accuracy.py`` is the measurement tool the release
notes quote (recall / 虚警 per word).  It is easy to break silently — a renamed
data column, a changed guard signature, a history bug — and then the reported
numbers stop meaning anything.  These tests run the harness in its no-network
``rules`` mode over the shipped data and check the invariants we rely on:

* every dataset loader returns labelled rows with text;
* per-word aggregation keeps one row per gold name and per-word recall is
  within [0, 1];
* test-base negatives never produce a false trigger from the rule layer alone
  (the precision ceiling the judge must not lower);
* the credential resolver never raises when no credential is configured.
"""
import importlib.util
import os
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SCRIPT = ROOT / "bench" / "analysis" / "text_name_accuracy.py"


def load_harness():
    import sys
    name = "text_name_accuracy"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    module = importlib.util.module_from_spec(spec)
    # Python 3.9 dataclasses look the module up in sys.modules during exec.
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class HarnessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.harness = load_harness()
        cls.pipeline = cls.harness.build_pipeline(None, "", "", 2, "decision-model-preview")

    def test_datasets_load(self):
        for name in ("test-base", "dense20", "v04"):
            samples = self.harness.load_samples(name)
            self.assertTrue(samples, name)
            self.assertTrue(all(sample.text.strip() for sample in samples), name)

    def test_rules_mode_scores_test_base(self):
        samples = self.harness.load_samples("test-base")
        dump = []
        result = self.harness.score(samples, self.pipeline, False, 1, dump)
        self.assertEqual(len(dump), len(samples))
        self.assertGreater(result["pos"], 0)
        self.assertGreaterEqual(result["recall"], 0.0)
        self.assertLessEqual(result["recall"], 1.0)
        # Rule-layer precision on test-base must stay perfect: the guard is
        # what keeps 虚警 at zero, and no new reading may regress it.
        self.assertEqual(result["false"], 0, result["false_targets"])

    def test_per_word_table_covers_the_gold_names(self):
        dump = []
        self.harness.score(self.harness.load_samples("test-base"),
                           self.pipeline, False, 1, dump)
        table = self.harness.per_word(dump)
        targets = {row["target"] for row in table}
        for expected in ("由乃", "阿拉蕾", "Afterglow", "RAISE A SUILEN"):
            self.assertIn(expected, targets)
        for row in table:
            self.assertGreaterEqual(row["recall"], 0.0)
            self.assertLessEqual(row["recall"], 1.0)
            self.assertIn(row["kind"], {"person", "band", "work", "game", "song",
                                        "mascot", "company", "gag", "unknown"})

    def test_new_game_terms_are_measured(self):
        samples = self.harness.load_samples("v04")
        dump = []
        self.harness.score(samples, self.pipeline, False, 1, dump)
        probe = self.harness.new_term_probe(self.pipeline, samples, False,
                                            ["少女乐团派对", "Our Notes"])
        self.assertGreaterEqual(probe["counts"].get("Our Notes", 0), 1)

    def test_credential_candidates_never_raise(self):
        candidates = self.harness.candidate_credentials()
        self.assertIsInstance(candidates, list)
        for key, base, source in candidates:
            self.assertTrue(key)
            self.assertTrue(base)
            self.assertTrue(source)
            self.assertNotIn(key, source)  # never label a secret with itself

    def test_blank_env_does_not_break_resolution(self):
        previous = os.environ.pop("DASHSCOPE_API_KEY", None)
        try:
            self.assertIsInstance(self.harness.candidate_credentials(), list)
        finally:
            if previous is not None:
                os.environ["DASHSCOPE_API_KEY"] = previous


if __name__ == "__main__":
    unittest.main()