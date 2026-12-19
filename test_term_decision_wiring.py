"""Worker wiring: the judge verdict must actually gate the MT glossary.

``_apply_core_decision`` is the only place where the Decision API is consulted.
Its verdicts have to survive the trip to ``translate()``:

* a dropped tier-2 term (ガルパ / アワーノーツ / 爱音酱) must not be sent as an
  MT glossary term for that sentence;
* a filler-looking surface (あのんちゃん) is withheld by the rules and only
  comes back when the judge says "keep";
* a cached decision for a repeated sentence must still publish its verdicts,
  otherwise a second identical sentence silently loses the gate.

These use a fake decider, so they run on macOS without the API.
"""
import time
import unittest

import core_name_decision as core
import hotword_candidates
import hotwords
import name_decision
import qwen_asr_stream_worker as qwen


class ScriptedDecider:
    def __init__(self, verdicts):
        self.verdicts = verdicts
        self.calls = []

    def decide(self, source, context, spans, **kwargs):
        self.calls.append({"source": source, "spans": list(spans)})
        actions = []
        for span in spans:
            action = self.verdicts.get(span.canonical, "keep")
            # A proper-noun veto only applies when the judge is confident the
            # surface is an ordinary word, so the scripted answer says so.
            actions.append({"surface": span.surface, "canonical": span.canonical,
                            "action": action, "reason": "scripted",
                            "error_prob": 0.9 if action == "drop" else 0.1,
                            "kind_choice": "ordinary" if action == "drop" else "target",
                            "kind_confidence": 0.9 if action == "drop" else 0.9})
        return core.CoreDecision(actions=actions)


def make_connection(verdicts, argv=()):
    args = qwen.parse_args(["--no-asr-backup", "--core-name-decision",
                            "--term-decision-tier", "2", *argv])
    connection = qwen.QwenASRStreamConnection(args, "test-key")
    config = hotwords.load(hotwords.builtin_path())
    connection.hotword_config = config
    connection.core_candidate_index = hotword_candidates.build_index(config)
    connection.core_reading_table = {}
    connection.core_decider = ScriptedDecider(verdicts)
    connection.source_history = []
    connection.core_decision_cache = {}
    connection.term_blocked = {}
    connection.term_confirmed = {}
    connection.decision_client = None
    return connection


class TermVerdictTests(unittest.TestCase):
    def test_tier_two_terms_reach_the_judge(self):
        connection = make_connection({})
        connection._apply_core_decision("ガルパのガチャ引いた", "s1")
        spans = connection.core_decider.calls[0]["spans"]
        self.assertIn("少女乐团派对", [span.canonical for span in spans])
        span = next(item for item in spans if item.canonical == "少女乐团派对")
        self.assertEqual(span.kind, "game")
        self.assertEqual(span.tier, 2)

    def test_dropped_game_term_is_withheld_from_translation(self):
        connection = make_connection({"少女乐团派对": "drop"})
        connection._apply_core_decision("ガルパのガチャ引いた", "s1")
        translated_terms = connection.hotword_config.select_mt_terms(
            "ガルパのガチャ引いた")
        self.assertTrue(translated_terms)  # the rules alone would inject it
        blocked = connection.term_blocked.get("s1") or set()
        self.assertIn("少女乐团派对", blocked)

    def test_dropped_term_does_not_rewrite_the_source_text(self):
        connection = make_connection({"少女乐团派对": "drop"})
        text, info = connection._apply_core_decision("ガルパのガチャ引いた", "s1")
        self.assertEqual(text, "ガルパのガチャ引いた")
        self.assertEqual(info["drops"], [])

    def test_filler_surface_is_only_injected_when_the_judge_confirms(self):
        dropping = make_connection({"爱音酱": "drop"})
        dropping._apply_core_decision("あのんちゃんと、ちゃんと行く", "s1")
        self.assertFalse(dropping.term_confirmed.get("s1"))

        confirming = make_connection({"爱音酱": "keep"})
        confirming._apply_core_decision("あのんちゃんと、ちゃんと行く", "s1")
        self.assertIn("爱音酱", confirming.term_confirmed.get("s1") or set())
        terms = confirming.hotword_config.select_mt_terms(
            "あのんちゃんと、ちゃんと行く",
            confirmed=confirming.term_confirmed.get("s1"))
        self.assertEqual([term.target for term in terms], ["爱音酱"])

    def test_cached_decision_still_publishes_verdicts(self):
        connection = make_connection({"少女乐团派对": "drop"})
        connection._apply_core_decision("ガルパのガチャ引いた", "s1")
        calls = len(connection.core_decider.calls)
        connection._apply_core_decision("ガルパのガチャ引いた", "s2")
        self.assertEqual(len(connection.core_decider.calls), calls)  # cache hit
        self.assertIn("少女乐团派对", connection.term_blocked.get("s2") or set())

    def test_tier_one_drops_still_remove_bare_kana_from_the_source(self):
        connection = make_connection({"由乃": "drop"})
        text, info = connection._apply_core_decision("ゆのが来た", "s1")
        self.assertEqual(text, "が来た")
        self.assertEqual(info["drops"], ["ゆの"])

    def test_tier_two_drops_never_empower_text_deletion(self):
        connection = make_connection({"爱音酱": "drop"})
        text, info = connection._apply_core_decision("あのんちゃんと歩く", "s1")
        self.assertEqual(text, "あのんちゃんと歩く")
        self.assertEqual(info["drops"], [])

    def test_long_proper_noun_is_not_vetoed_on_a_soft_drop(self):
        connection = make_connection({})
        connection.core_decider = ScriptedDecider({})
        text, info = connection._apply_core_decision("アワーノーツのイベント", "s1")
        self.assertEqual(info["term_blocked"], [])

    def test_memory_skips_the_judge_for_a_known_entity(self):
        connection = make_connection({})
        connection._apply_core_decision("りつさん、こんにちは", "s1")
        calls = len(connection.core_decider.calls)
        self.assertEqual(calls, 1)
        self.assertIn("ritsu", connection.entity_memory)
        # Bare short kana is deliberately Decision-gated every time.
        text, info = connection._apply_core_decision("りつ、ありがとう", "s2")
        self.assertEqual(len(connection.core_decider.calls), calls + 1)
        self.assertIn("律", connection.term_confirmed.get("s2") or set())

    def test_memory_never_short_circuits_a_filler_hazard(self):
        connection = make_connection({"爱音酱": "keep"})
        connection._apply_core_decision("あのんちゃんが来た", "s1")
        calls = len(connection.core_decider.calls)
        self.assertIn("anon", connection.entity_memory)
        connection._apply_core_decision("あのんちゃんと行く", "s2")
        self.assertEqual(len(connection.core_decider.calls), calls + 1)

    def test_memory_can_be_disabled(self):
        connection = make_connection({}, argv=("--no-term-memory",))
        connection.core_decider = ScriptedDecider({})
        connection._apply_core_decision("りつさん", "s1")
        calls = len(connection.core_decider.calls)
        connection._apply_core_decision("りつ、ありがとう", "s2")
        self.assertEqual(len(connection.core_decider.calls), calls + 1)
        self.assertEqual(connection.entity_memory, set())

    def test_confident_keep_unlocks_a_kana_glued_core_name(self):
        # 「ゆのむれあ」 is a real 由乃 mention; the rules see a kana fragment.
        rules_only = hotwords.load(hotwords.builtin_path())
        self.assertEqual(rules_only.select_mt_terms("ゆのむれあの方、ありがとう"), [])
        terms = rules_only.select_mt_terms("ゆのむれあの方、ありがとう",
                                           confirmed_surfaces={"ゆの"})
        self.assertEqual([(term.source, term.target) for term in terms],
                         [("ゆの", "由乃")])

    def test_low_confidence_keep_does_not_unlock(self):
        connection = make_connection({})
        connection.core_decider = ScriptedDecider({})
        connection.core_decider.decide = lambda source, context, spans, **kw: \
            core.CoreDecision(actions=[
                {"surface": span.surface, "canonical": span.canonical,
                 "action": "keep", "identity_confidence": 0.3} for span in spans])
        connection._apply_core_decision("ゆのむれあの方", "s1")
        self.assertEqual(connection.term_forced.get("s1") or set(), set())

    def test_verdicts_survive_multiple_chunks_of_one_sentence(self):
        connection = make_connection({"少女乐团派对": "drop"})
        connection._apply_core_decision("ガルパのガチャ引いた", "s1")
        first = connection._term_verdicts("s1")
        second = connection._term_verdicts("s1")
        self.assertIn("少女乐团派对", first[0])
        self.assertIn("少女乐团派对", second[0])
        self.assertIn("少女乐团派对", connection.term_blocked.get("s1") or set())
        connection._clear_term_verdicts("s1")
        self.assertEqual(connection._term_verdicts("s1"), (set(), set(), set()))
        self.assertNotIn("s1", connection.term_blocked)

    def test_multiple_publish_calls_merge_and_expire(self):
        # Every stamp must live on the clock _publish_term_verdicts uses for
        # its retention cutoff.  Anchoring the fixture at 0.0 hid a mixed-axis
        # bug (time.monotonic() stamps vs a relative now-120 window) that
        # made production evict each sentence the instant it was published.
        now = time.monotonic()
        connection = make_connection({})
        connection._publish_term_verdicts("s1", {"term_blocked": ["少女乐团派对"]})
        connection._publish_term_verdicts("s1", {"term_confirmed": ["爱音酱"],
                                                 "term_forced_surfaces": ["あのん"]})
        blocked, confirmed, forced = connection._term_verdicts("s1")
        self.assertIn("少女乐团派对", blocked)
        self.assertIn("爱音酱", confirmed)
        self.assertIn("あのん", forced)
        connection.term_verdict_touched["s1"] = now - 600.0
        connection._publish_term_verdicts("s2", {"term_blocked": ["律"]})
        self.assertEqual(connection._term_verdicts("s1"), (set(), set(), set()))

    def test_verdicts_survive_the_publish_that_created_them(self):
        # Regression: a verdict published now must still be readable now, and
        # must survive a fresh publish for another sentence.
        connection = make_connection({})
        connection._publish_term_verdicts("s1", {"term_blocked": ["少女乐团派对"]})
        self.assertIn("少女乐团派对", connection._term_verdicts("s1")[0])
        connection._publish_term_verdicts("s2", {"term_blocked": ["律"]})
        self.assertIn("少女乐团派对", connection._term_verdicts("s1")[0])
        self.assertIn("律", connection._term_verdicts("s2")[0])

    def test_tier_flag_defaults_to_first_degree(self):
        args = qwen.parse_args(["--no-asr-backup"])
        self.assertEqual(args.term_decision_tier, 2)
        self.assertTrue(args.core_name_decision)
        self.assertTrue(args.chunk_commit)
        self.assertTrue(args.precision_hotwords)
        self.assertEqual(name_decision.DEFAULT_MODEL, "decision-model")


if __name__ == "__main__":
    unittest.main()
