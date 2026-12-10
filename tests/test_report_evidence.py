import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from compare_report_routes import KINDS, extract, replay
from decide import DEEPSEEK_URL, assess_parties, candidates, decide, json_completion, valid
from facts import contribution_fact
from ingest import ROOT, read_json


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
