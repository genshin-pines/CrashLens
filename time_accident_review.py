"""Collect actual human review time on the same synchronized accident task."""
import argparse
import csv
import sys
from time import perf_counter

import cv2
import numpy as np

from ingest import ROOT, image, read_json


def review(case_id, method, reviewer, comparison):
    output = ROOT/"outputs/accident_benchmark"
    result = read_json(output/case_id/"events.json")
    frames = result["frame_map"]
    benchmark = read_json(output/comparison)
    row = next(r for r in benchmark["cases"] if r["case"] == case_id)
    candidate = row["multi"]["frame_id"]
    if benchmark["scoring"].startswith("pretrained5"):
        from accident_pretrained import ALL_VIEWS
        for frame in frames:
            for name in ("dash_ego","dash_other"):
                folder = ALL_VIEWS[name]
                frame["paths"][name] = f"data/input/{case_id}/{folder}/Camera_Front/rgb/{frame['frame_id']:06}.jpg"
    first, last = 0, len(frames)-1
    center = next(i for i,f in enumerate(frames) if f["frame_id"] == candidate)
    position = center if method == "assisted" and row["multi"]["collision"] else first
    visited = set()
    window = "Accident review: arrows or A/D, J/L x10, SPACE playback, ENTER submit, ESC cancel"
    playing = False
    started = perf_counter()
    try:
        while True:
            selected = frames[position]
            visited.add(selected["frame_id"])
            panels = []
            for camera, path in selected["paths"].items():
                view = cv2.resize(image(ROOT/path), (512,288))
                cv2.putText(view, f"{camera} | frame {selected['frame_id']}", (8,23),
                            cv2.FONT_HERSHEY_SIMPLEX, .55, (0,255,255), 2)
                panels.append(view)
            display = np.hstack(panels)
            status = "Space: play/pause | A/D: step | J/L: skip 10 | Enter: select frame | Esc: cancel"
            if method == "assisted":
                status += f" | candidate: {candidate}" if row["multi"]["collision"] else " | no machine alert"
            display = cv2.copyMakeBorder(display, 34,0,0,0,cv2.BORDER_CONSTANT)
            cv2.putText(display, status, (8,23), cv2.FONT_HERSHEY_SIMPLEX, .52, (240,240,240), 1)
            cv2.imshow(window, display)
            key = cv2.waitKeyEx(100 if playing else 0)
            if key == 27 or key == -1 and not playing:
                return
            if key in (10,13):
                break
            if key == 32:
                playing = not playing
            step = {ord("a"):-1, ord("d"):1, 2424832:-1, 2555904:1,
                    ord("j"):-10, ord("l"):10}.get(key, int(playing))
            position = min(last,max(first,position+step))
            if position == last:
                playing = False
    finally:
        cv2.destroyAllWindows()
    answer = input("是否发生事故（yes/no/unknown）: ").strip().lower()
    vehicles = input("参与车辆或其他交通参与者（按可见证据描述，未知填 unknown）: ").strip()
    source = input("最有用的相机（roadside / dash_a / dash_b / unknown）: ").strip()
    facts = input("用于判断的可观察证据（例如接触、急剧偏转或遮挡）: ").strip()
    elapsed = perf_counter()-started
    if answer not in ("yes","no","unknown") or source not in (*frames[0]["paths"],"unknown"):
        raise ValueError("Invalid structured response; timing not recorded")
    path = output/"human_review_sessions.csv"
    needs_header = not path.exists()
    with path.open("a", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        if needs_header:
            writer.writerow(("reviewer_id","case","method","human_s","machine_s","total_s",
                             "selected_frame","visited_frames","collision","participants","evidence_camera","evidence"))
        machine_s = row["elapsed_s"] if method == "assisted" else 0
        writer.writerow((reviewer,case_id,method,round(elapsed,3),machine_s,round(elapsed+machine_s,3),
                         selected["frame_id"],len(visited),answer,vehicles,source,facts))
    print(f"已记录实际复核时间 {elapsed:.2f}s。评分前请按独立参考确认所选影片和证据。")


def main():
    from pathlib import Path
    from review_experiment import review_async, score_sessions

    parser = argparse.ArgumentParser(description=__doc__)
    if sys.argv[1:2] == ["score"]:
        parser.add_argument("command", choices=["score"])
        parser.add_argument("sessions", type=Path)
        parser.add_argument("--reference", required=True, type=Path)
        parser.add_argument("--output", required=True, type=Path)
        parser.add_argument("--phase", choices=("smoke","pilot","formal"), default="pilot")
        args = parser.parse_args()
        score_sessions(args.sessions,args.reference,args.output,args.phase)
        return
    parser.add_argument("case")
    parser.add_argument("method", choices=("manual","assisted"))
    parser.add_argument("--reviewer", required=True, help="Anonymous reviewer ID")
    parser.add_argument("--comparison", default="comparison.json")
    parser.add_argument("--manifest", type=Path, help="Asynchronous clips and optional assistance")
    parser.add_argument("--output", type=Path, default=ROOT/"outputs/review/review_sessions.csv")
    parser.add_argument("--phase", choices=("smoke","pilot","formal"), default="pilot")
    args = parser.parse_args()
    if args.manifest:
        review_async(args.case,args.method,args.reviewer,args.manifest,args.output,args.phase)
    else:
        review(args.case,args.method,args.reviewer,args.comparison)


if __name__ == "__main__":
    main()
