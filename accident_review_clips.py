"""Export synchronized roadside and dashcam review clips from benchmark results."""
import argparse
from pathlib import Path
import shutil
import subprocess
import tempfile

import cv2
import imageio_ffmpeg
import numpy as np

from ingest import ROOT, image, read_json, save


def panel(source, label, frame, result, fps, first):
    picture = cv2.resize(image(source), (640, 360), interpolation=cv2.INTER_AREA)
    picture = cv2.copyMakeBorder(picture, 62, 0, 0, 0, cv2.BORDER_CONSTANT)
    candidate = result["candidate"]
    time_s = (frame-first)/fps
    in_window = candidate["start_s"]-1e-8 <= time_s <= candidate["end_s"]+1e-8
    status = "ALARM" if result["detected"] else "no alarm"
    flag = " | candidate window" if in_window else ""
    color = (74, 192, 255) if in_window and result["detected"] else (235, 235, 235)
    first_line = f"{label}  |  source frame {frame}  |  {time_s:.1f} s"
    second_line = f"{status}, {result['score']:.3f}/{result['threshold']:.3f} | {candidate['camera']}{flag}"
    cv2.putText(picture, first_line, (11, 22), cv2.FONT_HERSHEY_SIMPLEX, .58, color, 1, cv2.LINE_AA)
    cv2.putText(picture, second_line, (11, 48), cv2.FONT_HERSHEY_SIMPLEX, .52, color, 1, cv2.LINE_AA)
    return picture


def export(manifest, benchmark, cases, output):
    clips = {row["case_id"]: row for row in manifest["cases"]}
    evaluated = {row["case_id"]: row for row in benchmark["cases"]}
    output.mkdir(parents=True, exist_ok=True)
    index = []
    for case in cases:
        clip = clips[case]
        row = evaluated[case]
        fixed = row["consensus"]["fixed"]
        multi = row["consensus"]["multi"]
        camera = multi["candidate"]["camera"]
        if camera == "roadside":
            views = read_json(ROOT / clip["score_file"])["views"]
            camera = max((view for view in views if view != "roadside"),
                         key=lambda view: max(r["score"] for r in views[view]))
        first, last = clip["common_frames"]
        fps = clip["fps"]
        target = output / f"{case}.mp4"
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "review.mp4"
            h264 = Path(temp) / "review-h264.mp4"
            writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (1280, 422))
            if not writer.isOpened():
                raise RuntimeError("MP4 encoder failed")
            try:
                for frame in range(first, last+1):
                    panels = []
                    for view, label, result in (
                        ("roadside", "Fixed / roadside", fixed),
                        (camera, f"Multi / {camera}", multi),
                    ):
                        source = ROOT/"data/input"/case/clip["cameras"][view]/"rgb"/f"{frame:06}.jpg"
                        panels.append(panel(source, label, frame, result, fps, first))
                    writer.write(np.hstack(panels))
            finally:
                writer.release()
            subprocess.run([
                imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(path), "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-movflags", "+faststart", str(h264),
            ], check=True)
            shutil.copyfile(h264, target)
        index.append(dict(case_id=case, fixed=fixed["candidate"], multi=multi["candidate"],
                          displayed_dashcam=camera, video=target.name, frames=[first, last]))
        print(case, target, flush=True)
    save(output/"index.json", index)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--benchmark", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("cases", nargs="+")
    args = parser.parse_args()
    export(read_json(args.manifest), read_json(args.benchmark), args.cases, args.output)
