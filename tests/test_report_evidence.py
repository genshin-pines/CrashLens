import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from compare_report_routes import KINDS, extract, replay, run
from decide import DEEPSEEK_URL, assess_parties, candidates, decide, json_completion, valid
from facts import SEQUENCE_PROMPT, collect, contribution_fact
from ingest import ROOT, read_json, save, write_image


def fact(fid, predicate, value, vehicle, when, evidence, **fields):
    return dict(fact_id=fid, predicate=predicate, value=value, vehicle_id=vehicle, time_s=when,
                evidence=evidence, status="supported", method="test", **fields)


class ReportEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.rules = read_json(ROOT / "rules.json")
        self.evidence = {
            "E1": {"time_s": 1, "camera": "roadside", "image_path": "E1.jpg"},
            "E2": {"time_s": 2, "camera": "roadside", "image_path": "E2.jpg"},
            "E3": {"time_s": 3, "camera": "roadside", "image_path": "E3.jpg"},
        }
        binding = dict(lane="approach", signal_id="head", time_interval_s=[1, 2])
        self.facts = [
            fact("F1", "stop_line_crossing", "entered", "V01", 1.5, ["E1", "E2"], **binding),
            fact("F2", "signal_state_at_entry", "red", "V01", 1.5, ["E1", "E2"],
                 direction="straight", exceptions_excluded=True, **binding),
            fact("F3", "collision_contact", "visible", None, 3, ["E3"],
                 candidate_vehicle_ids=["V01", "V02"]),
        ]
        self.sequence = dict(actor_id="V01", other_id="V02", mechanism="initiated_conflict",
                             refs=["E1", "E2", "E3"])

    def test_collect_visible_contact_does_not_shadow_rule_candidates(self):
        frames = [{"frame_id": n, "time_s": float(n), "paths": {"fixed": f"frames/{n}.jpg"}}
                  for n in range(1, 6)]
        tracks = {"fixed": {
            "L1": [
                {"local_id": "L1", "frame_id": 1, "time_s": 1.0, "bbox_xyxy": [9, 2, 11, 5]},
                {"local_id": "L1", "frame_id": 2, "time_s": 2.0, "bbox_xyxy": [-1, 2, 1, 5]},
            ],
            "L2": [{"local_id": "L2", "frame_id": 1, "time_s": 1.0, "bbox_xyxy": [9, 2, 11, 5]}],
        }}
        case = {
            "stop_lines": [{
                "id": "lane1", "points": [[5, 0], [5, 10]], "signal_id": "head1",
                "direction": "straight", "exceptions_excluded": True,
                "signal_regions": {"fixed": {"same_signal_head": True, "method": "hsv",
                                             "roi": [0, 0, 10, 10]}},
            }],
            "review_window": [1, 5],
        }
        ids = {("fixed", "L1"): "V01", ("fixed", "L2"): "V02"}
        causal_calls = []

        def vlm(prompt, payload, images):
            if "detection boxes" in prompt:
                return {"contact": "visible", "frame_id": 3, "cue": "new_deformation",
                        "vehicle_ids": ["V01", "V02"]}
            if prompt == SEQUENCE_PROMPT:
                causal_calls.append(payload["pair"])
            return {}

        with tempfile.TemporaryDirectory() as folder, \
                patch("facts.image", return_value=np.zeros((20, 20, 3), dtype=np.uint8)), \
                patch("facts.write_image"), \
                patch("facts.hsv_light", return_value="red"):
            bundle = collect(case, {"fixed": {"kind": "fixed"}}, frames, tracks, ids,
                             lambda camera, index, frame: frame, Path(folder), vlm)
        contacts = [f for f in bundle["facts"] if f["predicate"] == "collision_contact"]
        self.assertEqual(len(contacts), 1)
        self.assertEqual(contacts[0]["value"], "visible")
        self.assertEqual(contacts[0]["candidate_vehicle_ids"], ["V01", "V02"])
        self.assertEqual(causal_calls, [["V01", "V02"]])

    def test_model_narrative_is_replaced_with_backend_evidence_text(self):
        evidence = {"E1": {"time_s": 1, "camera": "roadside", "image_path": "E1.jpg"}}
        facts = [fact("F1", "signal_state_at_entry", "green", "V01", 1.5, ["E1"],
                      lane="approach", signal_id="head", time_interval_s=[1, 2],
                      direction="straight", exceptions_excluded=True)]
        fake = {
            "collision": "unknown",
            "participants": ["V01"],
            "timeline": [{
                "text": "MALICIOUS red-light impact story",
                "vehicle_id": "V01",
                "fact_ids": ["F1"],
                "evidence_ids": ["E1"],
                "rule_ids": [],
                "extra": "drop me",
            }],
            "findings": [],
            "apparent_fault": "unknown",
            "missing_information": ["MALICIOUS missing text"],
            "human_review_required": True,
            "extra_top_level": "drop me",
            "proposed_assessments": {"A": "undetermined", "B": "undetermined", "extra": "MALICIOUS"},
        }
        self.assertTrue(valid(fake, facts, evidence, self.rules, {"V01"}, candidates(facts)))
        bad_collision = {**fake, "collision": "visible"}
        self.assertFalse(valid(bad_collision, facts, evidence, self.rules, {"V01"}, candidates(facts)))
        with tempfile.TemporaryDirectory() as folder:
            report = decide(dict(facts=facts, evidence=evidence), self.rules, Path(folder),
                            lambda *args, **kwargs: copy.deepcopy(fake), [])
        self.assertEqual(report["status"], "model_validated")
        self.assertNotIn("MALICIOUS", str(report))
        self.assertIn("green", report["timeline"][0]["text"])
        self.assertNotIn("red", report["timeline"][0]["text"].lower())
        self.assertNotIn("impact", report["timeline"][0]["text"].lower())
        self.assertEqual(set(report["timeline"][0]),
                         {"text", "vehicle_id", "fact_ids", "evidence_ids", "rule_ids"})
        self.assertNotIn("extra_top_level", report)
        self.assertNotIn("proposed_assessments", report)
        self.assertNotIn("MALICIOUS", " ".join(report["missing_information"]))
        self.assertEqual([row["assessment"] for row in report["party_assessments"]],
                         ["undetermined", "undetermined"])

    def test_causation_requires_linked_sequence(self):
        self.assertEqual(len(candidates(self.facts)), 1)
        rows = assess_parties(self.facts, self.evidence, self.rules)
        self.assertEqual([row["assessment"] for row in rows], ["undetermined", "undetermined"])
        contribution = contribution_fact(self.facts, self.evidence, self.facts[2], self.sequence, self.evidence)
        rows = assess_parties([*self.facts, contribution], self.evidence, self.rules)
        self.assertEqual([row["assessment"] for row in rows], ["primary_candidate", "undetermined"])
        self.assertEqual(set(rows[0]["evidence_ids"]), {"E1", "E2", "E3"})
        for change in ({"other_id": "V03"}, {"refs": ["E2", "E1", "E3"]}, {"refs": ["E1", "E2", "E9"]}):
            with self.subTest(change=change):
                reply = {**self.sequence, **change}
                self.assertIsNone(contribution_fact(self.facts, self.evidence, self.facts[2], reply, self.evidence))
        self.evidence["E2"]["camera"] = "dash_b"
        self.assertIsNone(contribution_fact(self.facts, self.evidence, self.facts[2], self.sequence, self.evidence))

    def test_proxy_and_wrong_signal_do_not_create_rule_candidates(self):
        for field, bad_value in (("predicate", "intersection_entry"), ("signal_id", "other_head"),
                                  ("time_interval_s", [2, 3]), ("vehicle_id", "V05")):
            with self.subTest(field=field):
                facts = copy.deepcopy(self.facts)
                facts[0][field] = bad_value
                self.assertEqual(candidates(facts), [])

    def test_unbound_contact_and_signal_references_are_rejected(self):
        answer = {name: {"value": "unknown", "refs": []} for name in KINDS}
        answer["signal"] = {"value": "red", "refs": ["E1", "E2"]}
        answer["contact"] = {"value": "visible", "cue": "impact_and_deflection", "refs": ["E3", "E4"]}
        panels = {f"E{n}": dict(kind="context" if n < 3 else "review", camera="roadside",
                               frame_id=n, time_s=n) for n in range(1, 5)}
        data, issues = extract(answer, dict(evidence=panels, pair=[], vehicle="V01", crossed=True,
                                           lane={"id": "lane", "signal_id": "head"}))
        self.assertEqual(issues, ["invalid_evidence_reference:signal", "invalid_evidence_reference:contact"])
        self.assertTrue(all(f["status"] == "unknown" for f in data["facts"]))

    def test_direction_conflict_unknowns_rule_direction_and_blocks_red_light(self):
        evidence = {
            "E1": dict(kind="entry", camera="roadside", frame_id=1, time_s=1, source_frame_id=1),
            "E2": dict(kind="entry", camera="roadside", frame_id=2, time_s=2, source_frame_id=2),
            "E3": dict(kind="lamp", camera="roadside", frame_id=1, time_s=1, source_frame_id=1),
            "E4": dict(kind="lamp", camera="roadside", frame_id=2, time_s=2, source_frame_id=2),
        }
        lane = dict(id="lane1", signal_id="head1", direction="straight", exceptions_excluded=True)
        prepared = dict(vehicle="V01", pair=[], crossed=True, lane=lane, evidence=evidence)
        base = {name: {"value": "unknown", "refs": []} for name in KINDS}
        base.update(entry={"value": "stop_line", "refs": ["E1", "E2"]},
                    signal={"value": "red", "refs": ["E3", "E4"]})
        answer = {**base, "direction": {"value": "turn", "refs": ["E1", "E2"]}}
        data, issues = extract(answer, prepared)
        self.assertIn("direction_conflict", issues)
        direction = next(f for f in data["facts"] if f["question"] == "direction")
        self.assertEqual(direction["observed_value"], "turn")
        self.assertEqual(direction["status"], "supported")
        self.assertEqual([f["direction"] for f in data["facts"] if f["question"] in ("entry", "signal")],
                         ["unknown", "unknown"])
        self.assertEqual(candidates(data["facts"]), [])

        answer["direction"] = {"value": "straight", "refs": ["E1", "E2"]}
        data, issues = extract(answer, prepared)
        self.assertNotIn("direction_conflict", issues)
        self.assertEqual([f["direction"] for f in data["facts"] if f["question"] in ("entry", "signal")],
                         ["straight", "straight"])
        self.assertEqual(len(candidates(data["facts"])), 1)

    def test_zero_byte_prepare_and_batch_continues_with_summary(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            cases = {}
            specs = []
            for case_id, valid in (("case_bad", False), ("case_good", True)):
                img_dir = root / "data/input" / case_id
                img_dir.mkdir(parents=True)
                if valid:
                    write_image(img_dir / "000.jpg", np.zeros((80, 120, 3), dtype=np.uint8))
                else:
                    (img_dir / "000.jpg").write_bytes(b"")
                cases[case_id] = {
                    "stop_lines": [dict(id="lane1", points=[[0, 0], [10, 10]], direction="straight",
                                        signal_id="head1", exceptions_excluded=True)],
                    "context_signals": [],
                }
                for mode in ("fixed", "multi"):
                    legacy = root / "outputs" / case_id / mode
                    legacy.mkdir(parents=True)
                    save(legacy / "frame_map.json", {"frames": [dict(
                        frame_id=0, time_s=0.0,
                        paths={"roadside": f"data/input/{case_id}/000.jpg"},
                        sources={"roadside": {"source_frame_id": 1}})]})
                    (legacy / "tracks.jsonl").write_text("", encoding="utf-8")
                    save(legacy / "matches.json", {"matches": []})
                specs.append({"case_id": case_id, "lane": "lane1", "roadside_local_id": 1,
                              "entry_frames": [0], "review_frames": []})
            save(root / "cases.json", cases)
            save(root / "rules.json", {})
            save(root / "reference.json", {"case_good": {
                "fixed": {"facts": {}, "frames": {}, "parties": {}},
                "multi": {"facts": {}, "frames": {}, "parties": {}},
            }})
            save(root / "manifest.json", {"reference": "reference.json", "cases": specs})
            output = root / "output"
            data = dict(schema_version=1, facts=[], evidence={})
            report = {"status": "model_validated", "party_assessments": []}
            with patch("compare_report_routes.ROOT", root), \
                 patch("report_route_frames.ROOT", root), \
                 patch("compare_report_routes.decide",
                       side_effect=lambda *args, **kwargs: {"status": "draft", "party_assessments": []}), \
                 patch("compare_report_routes.compare", return_value=(data, report)):
                result = run(root / "manifest.json", "both", output)
            self.assertFalse(result)
            summary = read_json(output / "routes_both.json")
            self.assertEqual(len(summary), 8)
            bad = [row for row in summary if row["case_id"] == "case_bad"]
            good = [row for row in summary if row["case_id"] == "case_good"]
            self.assertTrue(bad and all(row["status"] == "failed" for row in bad))
            self.assertTrue(all("invalid_image" in row["error"] and "case_bad" in row["error"] for row in bad))
            self.assertTrue(good and all(row["status"] == "model_validated" for row in good))
            self.assertTrue((output / "scores_both.csv").is_file())

    def test_offline_replay_keeps_legacy_facts_and_two_parties(self):
        with tempfile.TemporaryDirectory() as folder:
            data, report = replay("case05", "multi", Path(folder), self.rules)
        self.assertEqual(report["status"], "offline_replay")
        self.assertEqual(len(report["party_assessments"]), 2)
        self.assertEqual(data["evidence"]["E003"]["source_frame_id"], 37)

    def test_api_failure_and_bad_image_have_distinct_errors(self):
        with tempfile.TemporaryDirectory() as folder:
            bad = Path(folder) / "bad.jpg"
            bad.write_text("invalid", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "invalid_image"):
                json_completion(DEEPSEEK_URL, "deepseek-flash", "JSON", {}, [bad], key="test")
        with self.assertRaisesRegex(ValueError, "missing_deepseek_key"):
            json_completion(DEEPSEEK_URL, "deepseek-flash", "JSON", {}, [])
        with patch("decide.requests.post") as post:
            post.return_value.status_code = 503
            with self.assertRaisesRegex(ValueError, "api_http_503"):
                json_completion(DEEPSEEK_URL, "deepseek-flash", "JSON", {}, [], key="test", attempts=1)

    def test_forged_model_report_falls_back(self):
        fake = {"collision": "visible", "participants": ["V01"], "apparent_fault": "V01",
                "timeline": [], "findings": [], "missing_information": [], "human_review_required": True}
        with tempfile.TemporaryDirectory() as folder:
            report = decide(dict(facts=self.facts, evidence=self.evidence), self.rules, Path(folder),
                            lambda *args, **kwargs: fake, [])
        self.assertEqual(report["status"], "model_failed")
        self.assertEqual(report["apparent_fault"], "unknown")
        self.assertFalse(valid(fake, self.facts, self.evidence, self.rules, {"V01"}, candidates(self.facts)))


if __name__ == "__main__":
    unittest.main()
