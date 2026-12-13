"""Bench labels that were auto-built into a known wrong answer.

Two data-level defects were measured while testing the 「あのん」 feedback:

* ``name_lexicon.json`` listed the bare hesitation ``あのん`` as a valid write
  form of 千早愛音, so the auto mention builder labelled everyday
  「あの、んですか」 as an anon mention;
* ``v04/units.jsonl`` unit 377 therefore carried a false ``anon`` mention.

Both are corrected locally (see ``bench/dataset/CORRECTIONS.md``).  These
tests fail if a future data refresh silently reintroduces them, because the
scoring would then reward translating a filler as a person's name.
"""
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "bench" / "dataset" / "skill" / "data"


class AnonLabelTests(unittest.TestCase):
    def test_lexicon_has_no_bare_anon_writing(self):
        lexicon = json.loads((DATA / "name_lexicon.json").read_text(encoding="utf-8"))
        anon = lexicon["names"]["爱音"]
        self.assertNotIn("あのん", anon["ja"])
        self.assertNotIn("アノン", anon["ja"])
        # The honorific forms and the kanji full name stay available.
        self.assertIn("あのんちゃん", anon["ja"])
        self.assertIn("千早愛音", anon["ja"])

    def test_v04_filler_unit_is_not_labeled_as_anon(self):
        units = [json.loads(line) for line
                 in (DATA / "v04" / "units.jsonl").read_text(encoding="utf-8").splitlines()
                 if line.strip()]
        row = next(item for item in units if item["unit_id"] == 377)
        self.assertEqual(row["mentions"], [])
        self.assertIn("あの、んですか", row["ja_ref"] + row.get("note", "").replace(" ", ""))

    def test_filler_sentence_is_not_translated_as_anon(self):
        import hotwords
        config = hotwords.load(hotwords.builtin_path())
        text = next(json.loads(line)["ja_ref"] for line
                    in (DATA / "v04" / "units.jsonl").read_text(encoding="utf-8").splitlines()
                    if line.strip() and json.loads(line)["unit_id"] == 377)
        targets = [term.target for term in config.select_mt_terms(text)]
        self.assertNotIn("爱音", targets)
        self.assertNotIn("爱音酱", targets)


class NewGameTermTests(unittest.TestCase):
    def test_garupa_and_our_notes_exist_once_each(self):
        import hotwords
        config = hotwords.load(hotwords.builtin_path())
        pairs = {}
        for term in config.pairs:
            pairs.setdefault(term.source, set()).add(term.target)
        self.assertEqual(pairs.get("ガルパ"), {"少女乐团派对"})
        self.assertEqual(pairs.get("アワーノーツ"), {"Our Notes"})

    def test_our_notes_is_found_in_the_real_v04_transcript(self):
        import hotwords
        config = hotwords.load(hotwords.builtin_path())
        text = "現在無限代ミュタイプの アワーノーツでのイベントが開催中という"
        terms = [(term.source, term.target) for term in config.select_mt_terms(text)]
        self.assertIn(("アワーノーツ", "Our Notes"), terms)
        # 無限代ミュタイプ is also this band (kana reading route).
        self.assertIn(("ミュタイプ", "MewType"), terms)


if __name__ == "__main__":
    unittest.main()