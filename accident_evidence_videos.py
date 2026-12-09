"""Render synchronized evidence for correctly located positive detections."""
import argparse
from pathlib import Path
import shutil
import tempfile

import cv2
import numpy as np

from accident_pretrained import ALL_VIEWS
from ingest import ROOT, image, read_json, save


def export(result, out):
    selected = []
    method = result["scoring"]
    if result.get("negative_quantile") is not None:
        method += f"_q{round(100*result['negative_quantile'])}"
    for row in result["cases"]:
        a, b = row["fixed"], row["multi"]
        error = b["terminal_frame_error_s"]
        fixed_error = a["terminal_frame_error_s"]
        if error is None or error > .5 or (fixed_error is not None and fixed_error <= .5):
            continue
        camera = b["camera"]
        if camera == "roadside":
            continue
        case = row["case"]
        mapping = read_json(out/case/"events.json")["frame_map"]
        end = b["frame_id"]
        frames = [f for f in mapping if end-23 <= f["frame_id"] <= end+7]
        target = out/f"{method}_{case}_evidence.mp4"
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/"video.mp4"
            writer = cv2.VideoWriter(str(path),cv2.VideoWriter_fourcc(*"mp4v"),10,(1280,400))
            if not writer.isOpened():
                raise RuntimeError("MP4 encoder failed")
            try:
                for frame in frames:
                    k = frame["frame_id"]
                    right = frame["paths"].get(camera,
                        f"data/input/{case}/{ALL_VIEWS[camera]}/Camera_Front/rgb/{k:06}.jpg")
                    panels = []
                    for label, source in (("Single fixed camera",frame["paths"]["roadside"]),
                                          (f"Multi-view evidence: {camera}",right)):
                        pic = cv2.resize(image(ROOT/source),(640,360))
                        pic = cv2.copyMakeBorder(pic,40,0,0,0,cv2.BORDER_CONSTANT)
                        text = f"{label} | frame {k}"
                        if k==end:
                            text += " | candidate"
                        cv2.putText(pic,text,(9,26),cv2.FONT_HERSHEY_SIMPLEX,.6,(90,230,255),2)
                        panels.append(pic)
                    writer.write(np.hstack(panels))
            finally:
                writer.release()
            shutil.copyfile(path,target)
        selected.append({"case":case,"camera":camera,"candidate_frame":end,"reference_terminal_frame":row["end_frame"],
                         "absolute_terminal_error_s":error,"video":target.name})
    save(out/f"{method}_evidence_index.json",selected)
    return selected


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("comparison")
    args=parser.parse_args()
    output=ROOT/"outputs/accident_benchmark"
    print(export(read_json(output/args.comparison),output))
