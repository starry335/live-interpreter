import unittest

import chunk_committer
import chunk_decision


class ChunkCommitterTests(unittest.TestCase):
    def test_prefix_growth_and_boundary_request(self):
        state = chunk_committer.ChunkCommitter(min_seconds=1.0, target_seconds=3.0,
                                               min_chars=4, check_interval=0.0,
                                               stable_seconds=0.2)
        state.reset("s", 0.0)
        self.assertIsNone(state.feed("今日は映画", 0.1))
        request = state.feed("今日は映画を見ます", 1.5)
        self.assertIsNotNone(request)
        self.assertEqual(request.source, "今日は映画")
        self.assertTrue(state.in_flight)
        self.assertIsNone(state.feed("今日は映画を見ますね", 2.0))
        chunk = state.resolve(True, translation="今天看电影")
        self.assertIsNotNone(chunk)
        self.assertEqual(chunk.index, 0)
        self.assertEqual(state.frozen_translations, ["今天看电影"])

    def test_revision_that_changes_prefix_does_not_commit_old_text(self):
        state = chunk_committer.ChunkCommitter(min_seconds=0.0, min_chars=2,
                                               check_interval=0.0, stable_seconds=0.0)
        state.reset("s", 0.0)
        # Latest revision changes the text; the second update only validates
        # あられが, and the repeated third update validates the full text.
        state.feed("あられが", 1.0)
        state.feed("あられが来た", 2.0)
        state.feed("あられが来た", 2.1)
        self.assertGreaterEqual(state.stable_end, 5)
        state.resolve(True, translation="阿拉蕾来了")
        self.assertEqual(state.frozen[0].source, "あられが来た")
        self.assertEqual(state.frozen_translations, ["阿拉蕾来了"])

    def test_draft_limit_and_reset_after_commit(self):
        state = chunk_committer.ChunkCommitter(min_seconds=0.0, min_chars=4,
                                               check_interval=0.0, stable_seconds=0.0,
                                               max_drafts=2)
        state.reset("s", 0.0)
        state.feed("これは長い", 0.0)
        state.feed("これは長い", 4.0)
        first = state.draft_request(4.0, min_chars=4)
        self.assertIsNotNone(first)
        self.assertIsNone(state.draft_request(5.0, min_chars=4))
        second = state.draft_request(8.0, min_chars=4)
        self.assertIsNotNone(second)
        self.assertEqual(second["count"], 2)
        self.assertIsNone(state.draft_request(12.0, min_chars=4))
        state.resolve(True, translation="这是很长的")
        self.assertIsNone(state.draft_request(13.0, min_chars=4))

    def test_tick_can_request_without_new_partial(self):
        state = chunk_committer.ChunkCommitter(min_seconds=0.0, min_chars=2,
                                               check_interval=1.0, stable_seconds=0.0)
        state.reset("s", 0.0)
        state.feed("これは", 0.0)
        state.feed("これは長い", 0.5)
        self.assertIsNone(state.tick(0.8))
        request = state.tick(1.6)
        self.assertIsNotNone(request)
        self.assertTrue(request.source)

    def test_flush_returns_remaining_tail(self):
        state = chunk_committer.ChunkCommitter(min_seconds=99, min_chars=8)
        state.reset("s", 0.0)
        state.feed("前半部分后面还有尾巴", 1.0)
        chunk = state.flush("前半部分后面还有尾巴", "前半部分，后面还有尾巴")
        self.assertIsNotNone(chunk)
        self.assertEqual(chunk.source, "前半部分后面还有尾巴")
        self.assertEqual(state.committed_end, len("前半部分后面还有尾巴"))


class FakeClient:
    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def ask(self, state, questions):
        self.calls.append((state, questions))
        return {"answers": self.answers}


class ChunkDecisionTests(unittest.TestCase):
    def test_boundary_commit(self):
        client = FakeClient({
            "B1_complete": {"noul": 0.9},
            "B2_suffix_modifies": {"noul": 0.1},
            "B3_commit": {"choice": "yes"},
        })
        decision = chunk_decision.ChunkDecision(client)
        commit, _, info = decision.judge_boundary("今日は映画を見ます", "明日は",
                                                  [{"source": "前", "translation": "前"}])
        self.assertTrue(commit)
        self.assertIn("B1_complete", client.calls[0][1])
        self.assertEqual(info["choice"], "yes")

    def test_boundary_wait(self):
        client = FakeClient({
            "B1_complete": {"noul": 0.2},
            "B2_suffix_modifies": {"noul": 0.9},
            "B3_commit": {"choice": "no"},
        })
        commit, _, _ = chunk_decision.ChunkDecision(client).judge_boundary(
            "まだ途中", "です", [])
        self.assertFalse(commit)

    def test_truncated_word_tail_blocks_commit(self):
        client = FakeClient({
            "B1_complete": {"noul": 0.9},
            "B2_suffix_modifies": {"noul": 0.2},
            "B4_truncated": {"noul": 0.9},
            "B3_commit": {"choice": "yes"},
        })
        commit, reason, _ = chunk_decision.ChunkDecision(client).judge_boundary(
            "それ知ってるって言って", "てもう", [])
        self.assertFalse(commit)
        self.assertIn("truncated", reason)

    def test_translation_review_requests_retry(self):
        client = FakeClient({
            "Q1_name_error": {"noul": 0.8},
            "Q2_meaning_error": {"noul": 0.2},
            "Q3_retranslate": {"choice": "yes"},
        })
        ok, _, info = chunk_decision.ChunkDecision(client).review_translation(
            "ゆの", "由乃", [], ["由乃=>由乃"])
        self.assertFalse(ok)
        self.assertIn("Q1_name_error", client.calls[0][1])
        self.assertEqual(info["choice"], "yes")


if __name__ == "__main__":
    unittest.main()
