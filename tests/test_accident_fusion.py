"""Regression tests for the detection interface consumed by the dashboard."""
import unittest

from accident_fusion import from_pretrained, fuse_risks


def window(camera, start, end, raw_start, raw_end, score):
    return dict(camera=camera, start_s=start, end_s=end,
                source_start_frame_id=raw_start, source_end_frame_id=raw_end, score=score)


class FusionTest(unittest.TestCase):
    thresholds = {"fixed": .9, "multi": .9}

    def test_missing_supplement_preserves_fixed(self):
        roadside = window("roadside", 0, 1.5, 1, 16, .95)
        outcome = fuse_risks({"roadside": [roadside], "dash_a": []}, "roadside", self.thresholds)
        self.assertTrue(outcome["modes"]["fixed"]["detected"])
        self.assertEqual(outcome["modes"]["multi"]["status"], "unavailable")
        self.assertIsNone(outcome["modes"]["multi"]["detected"])

    def test_common_time_matches_different_source_indices(self):
        roadside = window("roadside", 1.0, 2.5, 11, 26, .89)
        dash = window("dash_a", 1.0, 2.5, 79, 94, .98)
        outcome = fuse_risks({"roadside": [roadside], "dash_a": [dash]}, "roadside", self.thresholds)
        self.assertEqual(outcome["interval_s"], [1.0, 2.5])
        self.assertFalse(outcome["modes"]["fixed"]["detected"])
        multi = outcome["modes"]["multi"]
        self.assertTrue(multi["detected"])
        self.assertEqual(multi["candidate"]["camera"], "dash_a")
        self.assertEqual(multi["candidate"]["source_end_frame_id"], 94)

    def test_disjoint_clips_cannot_be_compared(self):
        a = window("roadside", 0, 1.5, 1, 16, .75)
        b = window("dash_a", 2, 3.5, 1, 16, .95)
        outcome = fuse_risks({"roadside": [a], "dash_a": [b]}, "roadside", self.thresholds)
        self.assertEqual(outcome["modes"]["multi"]["reason"], "no_common_windows")
        self.assertFalse(outcome["modes"]["fixed"]["detected"])
        self.assertEqual(outcome["modes"]["fixed"]["candidate"]["source_end_frame_id"], 16)

    def test_fixed_and_multi_use_shared_interval(self):
        early = window("roadside", 0, 1.5, 1, 16, .99)
        shared = window("roadside", 1, 2.5, 11, 26, .3)
        dash = window("dash_a", 1, 2.5, 79, 94, .2)
        outcome = fuse_risks({"roadside": [early, shared], "dash_a": [dash]}, "roadside", self.thresholds)
        self.assertFalse(outcome["modes"]["fixed"]["detected"])
        self.assertEqual(outcome["modes"]["fixed"]["candidate"]["source_end_frame_id"], 26)

    def test_mvp_end_time_adapts_to_window(self):
        series = from_pretrained({"views": {"roadside": [
            dict(frame_id=24, window_start=9, time_s=2.3, score=.42),
        ]}}, 10)
        self.assertAlmostEqual(series["roadside"][0]["start_s"], .8)
        self.assertEqual(series["roadside"][0]["source_start_frame_id"], 9)
