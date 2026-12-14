"""Checks that do not require downloading raw media or the dashboard."""
import unittest

from evaluate_temporal_support import support
from ingest import ROOT, read_json


class DeliveryTest(unittest.TestCase):
    def test_support_is_local(self):
        result = dict(candidate=dict(end_s=2), corroboration=.2)
        windows = {"a": [dict(end_s=t, score=s) for t, s in
                         [(1.1, .99), (1.2, .6), (2, .95), (2.8, .5), (3, .98)]]}
        self.assertEqual(support(windows, result), .6)
        self.assertEqual(support({}, result), .2)

    def test_references_and_holdout(self):
        path = ROOT / "benchmarks/tangjiahao_expanded_manifest.json"
        manifest = read_json(path)
        refs = read_json(path.parent / manifest["reference_file"])
        self.assertEqual(set(refs), {r["case_id"] for r in manifest["cases"]})
        seen = set()
        holdout = set()
        for case in manifest["cases"]:
            (holdout if case["cohort"] == "test_02" else seen).add(case["scene"])
            ref = refs[case["case_id"]]
            loc = ref["localization"]
            if loc and loc["kind"] == "visible_event":
                self.assertTrue(ref["collision"])
                self.assertIn(loc["camera"], case["cameras"])
                first, last = case["common_frames"]
                frame = loc["source_frame_id"]
                self.assertTrue(first <= frame <= last)
                self.assertAlmostEqual(loc["time_s"], (frame-first)/case["fps"])
        self.assertTrue(holdout and holdout.isdisjoint(seen))
