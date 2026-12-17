import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from accident_fusion import DEFAULT_THRESHOLDS
from dashboard_video import Video, detect_upload
from dashboard_results import benchmark_frames, sources_of, evidence_index
from run import run_team


class IntegrationTests(unittest.TestCase):
    def test_offset_source_indices_and_missing_view(self):
        video = Video(Path("sample.mp4"), "roadside", 30, 200, 0.3)
        rows = {"roadside": [dict(camera="roadside", time_s=2., start_s=.5,
                                  frame_id=52, score=.92)]}
        with patch("dashboard_video.analyze", return_value=(rows, .5)):
            data = detect_upload(None, {"roadside": video}, .5, 2., DEFAULT_THRESHOLDS)
        self.assertEqual(data["modes"]["multi"]["status"], "unavailable")
        self.assertEqual(data["modes"]["fixed"]["candidate"]["source_start_frame_id"], 7)

    def test_nonzero_source_start(self):
        frames = benchmark_frames("case91", dict(common_frames=[33, 38], fps=10,
                                                 cameras={"dash_a": "cam"}))
        for frame in frames:
            frame["tracks"] = sources_of(frame, legacy=True)
        row = dict(camera="dash_a", source_id=36, time=.3)
        self.assertEqual(evidence_index(frames, row), 3)
        self.assertEqual(frames[3]["time_s"], .3)
        self.assertIsNone(evidence_index(frames, dict(row, source_id=4)))

    def test_failed_analysis_keeps_previous_result(self):
        def fail(manifest, output, *args):
            (output / "frame_map.json").write_text("incomplete")
            raise ValueError("invalid")

        with tempfile.TemporaryDirectory() as tmp, patch("run._build_team", side_effect=fail):
            folder = Path(tmp) / "multi"
            folder.mkdir()
            previous = folder / "frame_map.json"
            previous.write_text("complete")
            with self.assertRaises(ValueError):
                run_team({}, folder, False, False)
            self.assertEqual(previous.read_text(), "complete")
