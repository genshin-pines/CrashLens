import csv
import json
from pathlib import Path
import tempfile
import unittest


from dashboard_results import case_data, evidence_index, evidence_rows, realign, report_routes
from review_experiment import append, comparable_groups, manifest_at, score_row


class OutputTest(unittest.TestCase):
    def test_case07_mvp_alarm_and_exact_frame(self):
        d=case_data("case07")
        alarm, baseline=evidence_rows(d)[:2]
        self.assertEqual((alarm["kind"], alarm["camera"],alarm["source_id"],alarm["start"],alarm["time"]),
                         ("alarm","dash_a",72,5.6,7.1))
        self.assertEqual(baseline["kind"],"clue")
        self.assertEqual(d["frames"][evidence_index(d["frames"],alarm)]["frame_id"],72)
        self.assertIsNone(evidence_index(d["frames"],dict(alarm, source_id=112)))

    def test_case05_real_vehicle_and_evidence(self):
        d=case_data("case05")
        self.assertIn("V02", {r["global_id"] for r in d["matches"]["matches"]})
        e=next(r for r in evidence_rows(d) if r["id"]=="E003")
        self.assertEqual((e["camera"],e["vehicles"]),("dash_b",["V02"]))
        self.assertEqual(d["frames"][evidence_index(d["frames"], e)]["frame_id"],37)
        self.assertIsInstance(d["report"],dict)

    def test_nested_team_variant_does_not_mix_reference_namespaces(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)
            parent=root/"outputs/team/case95/multi"
            for route in ("offline","deepseek_vision"):
                (parent/route).mkdir(parents=True)
                (parent/route/"report.json").write_text(json.dumps({
                    "schema_version":1,"route":route,"party_assessments":[{"party":"A","evidence_ids":["E001"]}]}))
            (parent/"offline"/"facts.json").write_text(json.dumps({
                "schema_version":1,"evidence":{"E001":{"camera":"dash_a","time_s":1.,"source_frame_id":4}}}))
            self.assertEqual(report_routes("case95","multi",root),["offline","deepseek_vision"])
            d=case_data("case95",root)
            self.assertEqual(d["report"]["route"],"offline")
            self.assertTrue(d["report_refs"])
            self.assertEqual(evidence_rows(d)[0]["source_id"],4)
            d=case_data("case95",root,route="deepseek_vision")
            self.assertFalse(d["report_refs"])
            self.assertFalse(evidence_rows(d))

    def test_external_detector_only_joins_compatible_source_frames(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)
            own=root/"outputs/case95/multi"
            own.mkdir(parents=True)
            (own/"frame_map.json").write_text(json.dumps({"fps":10,"frames":[
                {"frame_id":8,"time_s":.7,"paths":{"dash_a":"data/000008.jpg"}}]}))
            ext=root/"outputs/tangjiahao-benchmark/case95"
            ext.mkdir(parents=True)
            row={"case_id":"case95","schema_version":1,"modes":{"multi":{"status":"ok","candidate":{
                "camera":"dash_a","end_s":.7,"source_end_frame_id":8}}}}
            path=ext/"detection.json"
            path.write_text(json.dumps(row))
            self.assertTrue(case_data("case95",root)["detection"])
            row["modes"]["multi"]["candidate"]["source_end_frame_id"]=4
            path.write_text(json.dumps(row))
            self.assertFalse(case_data("case95",root)["detection"])

    def test_team_schema_and_manual_adjustment(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)
            base=root/"outputs/team/case91/multi"
            base.mkdir(parents=True)
            fixture = {"frame_map":{"fps":10,"frames":[{"frame_id":40,"time_s":3.9,
                          "paths":{"roadside":"tmp/r.jpg","dash_a":"tmp/a.jpg"},
                          "sources":{"roadside":{"source_frame_id":55,"local_time_s":3.9},
                                     "dash_a":{"source_frame_id":7,"local_time_s":.7}}}]},
                       "sync_log":{"views":{"dash_a":{"status":"estimated","offset_s":3.2}}},
                       "detection":{"modes":{"fixed":{"status":"unavailable"},
                         "multi":{"status":"ok","score":.99,"threshold":.9,"detected":True,
                                  "candidate":{"camera":"dash_a","end_s":3.9,"source_end_frame_id":7}}}}}
            for name,val in fixture.items():
                (base/f"{name}.json").write_text(json.dumps(dict(val,schema_version=1)))
            d=case_data("case91",root)
            self.assertEqual(evidence_index(d["frames"],evidence_rows(d)[0]),0)
            adj=realign(d,{"dash_a":2.0})
            self.assertEqual(adj["frames"][0]["time_s"],2.7)
            self.assertNotIn("roadside",adj["frames"][0]["tracks"])
            self.assertEqual(adj["frames"][0]["tracks"]["dash_a"]["source_frame_id"],7)
            self.assertFalse(adj["detection"])
            self.assertEqual(d["sync_log"]["views"]["dash_a"]["offset_s"],3.2)


class ScoreTest(unittest.TestCase):
    def test_failures_retained_and_comparison_matched(self):
        ref=dict(offsets={"dash_a":.5},offset_tolerance_s=.1,
                 matches=["dash_a:L1=roadside:L2"],evidence={"dash_a":[10,13]})
        row=dict(reviewer_id="SMOKE",case_id="case91",method="manual",input_mode="hidden_offset",
                 cache_state="warm",total_s=12,outcome="complete",phase="pilot",
                 offsets='{"dash_a":0.51}',matches='["dash_a:L1=roadside:L2"]',
                 selected_camera="dash_a",selected_source_frame_id=12)
        manual=score_row(row,ref)
        assist=score_row(dict(row, method="assisted", total_s=7),ref)
        fail=score_row(dict(row, method="assisted", outcome="timeout", total_s=20),ref)
        self.assertEqual((manual["quality_pass"],assist["quality_pass"],fail["quality_pass"]),(1,1,0))
        self.assertAlmostEqual(comparable_groups([manual,assist,fail])[0]["savings"],1-7/12)
        self.assertFalse(comparable_groups([manual,{**assist,"cache_state":"cold"}]))

    def test_scripted_runs_do_not_yield_savings_and_labels_are_symmetric(self):
        row=dict(case_id="case07",method="manual",input_mode="hidden_offset",cache_state="warm",
                 total_s=3.,phase="smoke",outcome="complete",selected_camera="dash_a",
                 selected_source_frame_id="67",offsets='{}',matches='["roadside:L2=dash_a:L1"]',
                 collision_assessment="unknown")
        ref={"evidence":{"dash_a":[65,69]},"matches":["dash_a:L1=roadside:L2"],"collision":"unknown"}
        result=score_row(row,ref)
        self.assertEqual(result["quality_pass"],1)
        self.assertEqual(score_row(row,dict(ref,collision="yes"))["quality_pass"],0)
        self.assertFalse(comparable_groups([result,dict(result,method="assisted",total_s=1.)]))

    def test_manifest_and_csv(self):
        with tempfile.TemporaryDirectory() as t:
            dest=Path(t)/"p.csv"
            append(dest, {"reviewer_id":"M01","outcome":"cancelled"})
            append(dest, {"reviewer_id":"M02","outcome":"timeout"})
            with dest.open(encoding="utf-8-sig") as f:
                self.assertEqual([r["outcome"] for r in csv.DictReader(f)],["cancelled","timeout"])
            spec=Path(t)/"manifest.json"
            spec.write_text('{"case_id":"case07","views":{"roadside":"r.mp4","dash_a":"a.mp4"}}')
            self.assertEqual(manifest_at(spec,"case07")[1],300)
            with self.assertRaises(ValueError):
                manifest_at(spec,"case08")


if __name__ == "__main__":
    unittest.main()
