import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import core_name_decision
import decision_gate
import hotword_candidates
import hotword_tagger
import hotword_taxonomy as taxonomy
import hotwords
import pronunciation_evidence
import session_supervisor


class HotwordOnboardingAndTaxonomyTests(unittest.TestCase):
    def tearDown(self):
        taxonomy.set_custom_path(None)

    def test_amechi_is_onboarded_across_glossary_decision_and_readings(self):
        cfg = hotwords.load(hotwords.builtin_path())
        pair_map = {term.source: term.target for term in cfg.pairs}
        self.assertEqual(pair_map.get("あめち"), "阿拉蕾")
        self.assertEqual(pair_map.get("アメチ"), "阿拉蕾")

        # Pronunciation reading table & Decision core entities must recognize あめち.
        self.assertIn("あめち", core_name_decision.CORE_ENTITIES["阿拉蕾"]["surfaces"])
        table = pronunciation_evidence.build_reading_table(entities=core_name_decision.CORE_ENTITIES)
        ev = pronunciation_evidence.evidence_for("あめち", table)
        self.assertEqual(ev.best_name, "阿拉蕾")
        self.assertEqual(ev.best_distance, 0)
        self.assertTrue(ev.in_own_readings)

        # Candidate selection & Decision question routing for あめち.
        idx = hotword_candidates.build_index(cfg)
        hits = decision_gate.select_candidates(idx, "あめちの歌めっちゃよかった！", max_tier=2)
        self.assertTrue(any(h.surface == "あめち" and h.canonical == "阿拉蕾" for h in hits), hits)
        spans = decision_gate.build_spans(hits, cfg)
        questions = core_name_decision.CoreNameDecider(None).build_questions(spans)
        self.assertIn("Q1_identity", questions)
        self.assertIn("あめち", questions["Q1_identity"]["criteria"]["阿拉蕾"])

    def test_custom_taxonomy_persists_and_drives_decision_questions(self):
        with tempfile.TemporaryDirectory() as tmp:
            tax_file = Path(tmp) / taxonomy.CUSTOM_FILENAME
            taxonomy.set_custom_path(tax_file)
            taxonomy.merge_custom_entries(tax_file, [
                {
                    "source": "エルデンリング",
                    "target": "艾尔登法环",
                    "kind": "game",
                    "tier": 3,
                    "group": "family",
                    "entity": "elden_ring",
                    "note": "FromSoftware 动作角色扮演游戏《艾尔登法环》",
                },
                {
                    "source": "まるくん",
                    "target": "丸君",
                    "kind": "mascot",
                    "tier": 3,
                    "group": "family",
                    "entity": "marukun",
                    "note": "藤都子的戏偶吉祥物",
                },
            ])
            prof = taxonomy.profile_for("艾尔登法环")
            self.assertEqual(prof.kind, taxonomy.KIND_GAME)
            self.assertEqual(prof.tier, taxonomy.TIER_DISTANT)
            self.assertTrue(prof.custom)
            self.assertEqual(taxonomy.entity_of("艾尔登法环"), "elden_ring")

            # Custom tier-3 game must STILL enter Decision even with default max_tier=2!
            hw_path = Path(tmp) / "custom.txt"
            hw_path.write_text(
                "[hotwords]\nエルデンリング => 艾尔登法环\nまるくん => 丸君\n",
                encoding="utf-8",
            )
            cfg = hotwords.load(hw_path)
            idx = hotword_candidates.build_index(cfg)
            hits = decision_gate.select_candidates(idx, "今日はエルデンリングやるよ", max_tier=2)
            self.assertEqual(len(hits), 1)
            spans = decision_gate.build_spans(hits, cfg)
            decider = core_name_decision.CoreNameDecider(None)
            state = decider.build_state("今日はエルデンリングやるよ", [], spans)
            self.assertIn("FromSoftware 动作角色扮演游戏", state)
            questions = decider.build_questions(spans)
            self.assertIn("Q1_kind", questions)
            self.assertIn("游戏", questions["Q1_kind"]["criteria"]["target"])

            # Mascot must also use Q_kind rather than person identity!
            m_hits = decision_gate.select_candidates(idx, "まるくんかわいいね", max_tier=2)
            m_spans = decision_gate.build_spans(m_hits, cfg)
            self.assertTrue(m_spans[0].uses_kind_question)
            m_questions = decider.build_questions(m_spans)
            self.assertIn("Q1_kind", m_questions)
            self.assertIn("吉祥物", m_questions["Q1_kind"]["criteria"]["target"])

    def test_hotword_tagger_enforces_guardrails_and_anchors_existing_entities(self):
        def fake_transport(_url, _key, body, _timeout):
            prompt = body["messages"][1]["content"]
            if "エルデンリング" in prompt:
                content = json.dumps({
                    "source": "エルデンリング",
                    "target": "艾尔登法环",
                    "extra_surfaces": ["Elden Ring"],
                    "kind": "game",
                    "tier": 3,
                    "group": "family",
                    "entity": "elden_ring",
                    "section": "hotwords",
                    "is_nickname": False,
                    "homophone_risk": "low",
                    "note": "FromSoftware 开放世界动作游戏",
                }, ensure_ascii=False)
            else:
                content = json.dumps({
                    "source": "あのん",
                    "target": "爱音",
                    "extra_surfaces": [],
                    "kind": "person",
                    "tier": 2,
                    "group": "bangdream",
                    "entity": "anon",
                    "section": "hotwords",
                    "is_nickname": True,
                    "homophone_risk": "low",
                    "note": "千早爱音简称",
                }, ensure_ascii=False)
            return {
                "choices": [{"message": {"content": content}}],
                "search_info": {"search_results": [{"title": "Wikipedia"}]},
            }

        res = hotword_tagger.analyze_terms(
            "エルデンリング\nあのん => 爱音",
            api_key="test-key",
            transport=fake_transport,
        )
        self.assertEqual(len(res["items"]), 2)
        elden = next(i for i in res["items"] if i["source"] == "エルデンリング")
        anon = next(i for i in res["items"] if i["source"] == "あのん")
        self.assertEqual(elden["kind"], "game")
        self.assertEqual(elden["section"], "hotwords")
        self.assertIn("Q_kind", elden["decision_preview"])
        # あのん is a filler homophone: guardrail MUST route it to candidates!
        self.assertEqual(anon["section"], "candidates")
        self.assertTrue(anon["warnings"])
        self.assertIn("Q_filler", anon["decision_preview"])

    def test_supervisor_commit_writes_hotwords_taxonomy_and_publishes_reload(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            hw_file = tmp_path / "hotwords_custom.txt"
            work_dir = tmp_path / "runtime"
            saved_settings = {"work_dir": str(work_dir), "hotwords": ""}

            class _FakeRunningSession:
                running = True
                port = "8765"

            sup = session_supervisor.Supervisor(
                settings_loader=lambda: dict(saved_settings),
                settings_saver=lambda d: saved_settings.update(d) or dict(saved_settings),
                api_key_loader=lambda: "test-key",
                api_key_status_fn=lambda: {"configured": True, "storage": "dpapi"},
                require_api_key=False,
                appearance_file=tmp_path / "subtitle-appearance.json",
                custom_hotwords_file=hw_file,
            )
            sup.session = _FakeRunningSession()  # type: ignore[assignment]

            payload = sup.commit_hotwords([
                {
                    "source": "エルデンリング",
                    "target": "艾尔登法环",
                    "extra_surfaces": ["Elden Ring"],
                    "include_extra_surfaces": True,
                    "kind": "game",
                    "tier": 3,
                    "group": "family",
                    "entity": "elden_ring",
                    "section": "hotwords",
                    "note": "FromSoftware 动作游戏",
                }
            ])
            self.assertTrue(payload["reloaded"])
            self.assertEqual(payload["added"], 2)
            self.assertTrue(hw_file.is_file())
            self.assertIn("エルデンリング => 艾尔登法环", hw_file.read_text(encoding="utf-8"))
            self.assertIn("Elden Ring => 艾尔登法环", hw_file.read_text(encoding="utf-8"))

            # Verify visual entries include the newly committed game tag!
            entries = payload["entries"]
            elden_entry = next(e for e in entries if e["source"] == "エルデンリング")
            self.assertEqual(elden_entry["kind"], "game")
            self.assertTrue(elden_entry["custom_taxonomy"])

            # Verify live hotword_reload.json was published!
            reload_json = work_dir / session_supervisor.HOTWORD_RELOAD_FILENAME
            self.assertTrue(reload_json.is_file())
            reload_data = json.loads(reload_json.read_text(encoding="utf-8"))
            self.assertEqual(reload_data["revision"], 1)
            self.assertEqual(reload_data["hotwords"], str(hw_file))


if __name__ == "__main__":
    unittest.main()
