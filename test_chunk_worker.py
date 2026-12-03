import queue
import threading
import types
import unittest
from unittest import mock

import chunk_committer
import qwen_asr_stream_worker as qwen


class FakeClient:
    def judge_boundary(self, source, tail, context):
        return True, "test", {}

    def review_translation(self, source, translation, context, terms):
        return True, "ok", {}


class ChunkWorkerTests(unittest.TestCase):
    def make_worker(self):
        worker = object.__new__(qwen.QwenASRStreamConnection)
        worker.args = types.SimpleNamespace(
            chunk_qa=False, chunk_max_retry=1, chunk_context_blocks=2,
            chunk_min_seconds=0.0, chunk_target_seconds=1.0,
            chunk_min_chars=2, chunk_check_interval=0.0,
            chunk_stable_seconds=0.0, chunk_max_drafts=2,
            chunk_draft_after=4.0, chunk_draft_interval=4.0,
            mt_honorific=True, mt_kana_min=4,
        )
        worker.chunk_decider = FakeClient()
        worker.chunk_states = {}
        worker.chunk_commits = 0
        worker.chunk_drafts = 0
        worker.chunk_retries = 0
        worker.chunk_errors = 0
        worker.chunk_queue = queue.PriorityQueue(maxsize=8)
        worker.chunk_seq = 0
        worker.source_history = []
        worker.translation_context = []
        worker.last_finalized = None
        worker.final_lock = threading.Lock()
        worker.finalized = set()
        worker.finalizing = set()
        worker.api_key = "test"
        worker.translate = lambda text, sid="", history=None, extra_instruction="", stream_override=None: "中" + text[-3:]
        worker.translate_draft = lambda text, sid="": "草" + text[-3:]
        return worker

    def test_boundary_then_flush_emits_chunk_events(self):
        worker = self.make_worker()
        state = chunk_committer.ChunkCommitter(
            min_seconds=0.0, min_chars=2, check_interval=0.0, stable_seconds=0.0)
        state.reset("s", 0.0)
        worker.chunk_states["s"] = state
        state.feed("これは", 0.0)
        request = state.feed("これは長い", 1.0)
        events = []
        with mock.patch.object(qwen, "emit", side_effect=events.append):
            worker._run_chunk_job({"kind": "boundary", "sentence_id": "s",
                                   "request": request})
            worker._run_chunk_job({"kind": "flush", "sentence_id": "s",
                                   "text": "これは長い文章です",
                                   "begin_time": 0, "end_time": 2})
        chunk_events = [e for e in events if e.get("event") == "chunk_result"]
        state_events = [e for e in events if e.get("event") == "sentence_state"]
        self.assertGreaterEqual(len(chunk_events), 2)
        self.assertTrue(chunk_events[0]["chunk_final"])
        self.assertTrue(chunk_events[-1]["chunk_final"])
        self.assertTrue(state_events)
        self.assertTrue(state_events[-1]["sentence_final"])
        self.assertIn("s", worker.finalized)

    def test_flush_without_partial_still_finalizes(self):
        worker = self.make_worker()
        state = chunk_committer.ChunkCommitter(min_seconds=99)
        state.reset("s", 0.0)
        worker.chunk_states["s"] = state
        with mock.patch.object(qwen, "emit", side_effect=lambda payload: None):
            worker._run_chunk_job({"kind": "flush", "sentence_id": "s",
                                   "text": "短い", "begin_time": 0, "end_time": 1})
        self.assertIn("s", worker.finalized)


if __name__ == "__main__":
    unittest.main()
