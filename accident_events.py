"""Extract candidate accident events from RGB sequences, without reading reference labels."""
import argparse
from pathlib import Path
from collections import defaultdict
from itertools import combinations
from time import perf_counter

import cv2
import numpy as np

from ingest import ROOT, image, read_json, save, synchronized, write_image
from track import track

OWNERS = {"roadside": "infrastructure", "dash_a": "ego_vehicle_behind",
          "dash_b": "other_vehicle_behind"}


def impact_motion(earlier, later):
    points = cv2.goodFeaturesToTrack(earlier, maxCorners=180, qualityLevel=.025, minDistance=6)
    if points is None or len(points) < 9:
        return np.zeros(3), 0
    moved, status, _ = cv2.calcOpticalFlowPyrLK(earlier, later, points, None)
    if moved is None or status is None:
        return np.zeros(3), 0
    before = points[status.ravel() == 1].reshape(-1, 2)
    after = moved[status.ravel() == 1].reshape(-1, 2)
    if len(before) < 9:
        return np.zeros(3), 0
    affine, inliers = cv2.estimateAffinePartial2D(before, after, method=cv2.RANSAC,
                                                ransacReprojThreshold=2)
    if affine is None:
        return np.zeros(3), 0
    center = np.array([earlier.shape[1]/2, earlier.shape[0]/2, 1])
    movement = affine @ center - center[:2]
    angle = np.arctan2(affine[1, 0], affine[0, 0])
    return np.r_[movement, angle * earlier.shape[1]/2], float(inliers.mean())


def observations(rows, index):
    """Return normalized before-to-after velocity change for a continuous local track."""
    before, after = index - 2, index + 2
    if before < 0 or after >= len(rows):
        return 0.0
    section = rows[before:after+1]
    if any(b["frame_id"] - a["frame_id"] != 1 for a, b in zip(section, section[1:])):
        return 0.0
    boxes = np.array([item["bbox_xyxy"] for item in section])
    centers = (boxes[:, :2]+boxes[:, 2:])/2
    size = np.median(boxes[:, 3]-boxes[:, 1])
    if size < 16:
        return 0.0
    v1 = centers[2]-centers[0]
    v2 = centers[4]-centers[2]
    return min(1.0, float(np.linalg.norm(v1-v2) / max(12, size)))


def geometry(a, b):
    wa, ha = a[2:]-a[:2]
    wb, hb = b[2:]-b[:2]
    if min(wa, ha, wb, hb) < 12:
        return 0.0
    overlap = np.maximum(0, np.minimum(a[2:], b[2:])-np.maximum(a[:2], b[:2])).prod()
    x1, x2 = (a[0]+a[2])/2, (b[0]+b[2])/2
    # Require similar road-contact height as well as overlapping image boxes.
    lateral = abs(x1-x2)/(.5*(wa+wb))
    vertical = abs(a[3]-b[3])/max(ha, hb)
    foot_agreement = np.exp(-1.9*vertical) * max(0, 1.5-lateral)/1.5
    return float(foot_agreement * (overlap / min(wa*ha, wb*hb))**.5)


def score_camera(camera, frames, tracks):
    rows_by_frame = defaultdict(list)
    for local, rows in tracks.items():
        for i, row in enumerate(rows):
            shock = observations(rows, i) if local is not None else 0.0
            rows_by_frame[row["frame_id"]].append((row, shock))

    last_gray = None
    last_motion = np.zeros(3)
    last_area = 0
    result = []
    for f in frames:
        index = f["frame_id"]
        path = ROOT / f["paths"][camera]
        picture = image(path)
        gray = cv2.cvtColor(cv2.resize(picture, (320, 180)), cv2.COLOR_BGR2GRAY)
        largest_area, largest = 0.0, None
        pair_score, pair_members = 0.0, []
        for row, _ in rows_by_frame[index]:
            x, y, r, b = row["bbox_xyxy"]
            area = (r-x)*(b-y)/(picture.shape[0]*picture.shape[1])
            if area > largest_area:
                largest_area, largest = area, row
        for (a, sa), (b, sb) in combinations(rows_by_frame[index], 2):
            contact = geometry(np.array(a["bbox_xyxy"]), np.array(b["bbox_xyxy"]))
            score = contact * (max(sa, sb)**.5)
            if score > pair_score:
                pair_score, pair_members = score, [a, b]

        change = 0.0
        quality = 1.0
        if last_gray is not None:
            movement, quality = impact_motion(last_gray, gray)
            change = min(1.0, float(np.linalg.norm(movement-last_motion)/24))
            last_motion = movement
        approach = max(largest_area, last_area)
        # Camera movement is meaningful only on a vehicle and near a visible object.
        near_impact = min(1, approach/.22) * ((.65*change + .35*(1-quality)) if camera != "roadside" else 0)
        growth = (max(0.0, largest_area-last_area) * min(1, largest_area/.25)
                  if camera != "roadside" and last_gray is not None else 0)
        pair_tracks = [r["local_id"] for r in pair_members if r["local_id"] is not None]
        result.append({"camera": camera, "frame_id": index, "time_s": f["time_s"],
                       "pair": pair_score, "ego_impact": float(near_impact), "loom": float(growth),
                       "near_area": float(approach), "shake": change, "pair_ids": pair_tracks,
                       "pair_boxes": [r["bbox_xyxy"] for r in pair_members],
                       "near_box": largest["bbox_xyxy"] if largest else None})
        last_gray, last_area = gray, largest_area
    return result


def best_event(events):
    def risk(event):
        return max(event["pair"], .65*event["ego_impact"] + event["loom"])
    result = max(events, key=risk)
    return dict(result, score=risk(result), cue="vehicle_pair"
                if result["pair"] >= .65*result["ego_impact"] + result["loom"] else "onboard_approach")


def fused_event(series):
    """Prefer sustained close approach/impact and independent simultaneous support."""
    scored = {}
    for camera, events in series.items():
        values = []
        for i, event in enumerate(events):
            local = events[max(0,i-2):i+3]
            # A one-frame scale jump can be the first detection of a parked vehicle.
            motion = event["ego_impact"]
            growth = max(p["loom"] for p in local if p["frame_id"] > 1) if i > 0 else 0
            peak = max(p["shake"] for p in local)
            approach = max(p["near_area"] for p in local)
            onset = .8*motion + 1.1*growth + .30*peak*min(1, approach/.12) if camera != "roadside" else 0
            # In moving video, box overlap alone often comes from perspective.
            pair = event["pair"] if camera == "roadside" else event["pair"]*(.45+.45*peak)
            values.append(dict(event, score=max(pair, onset), cue="vehicle_pair"
                               if pair >= onset else "onboard_approach"))
        scored[camera] = values
    candidates = []
    for camera, events in scored.items():
        for i,event in enumerate(events):
            other_scores = [p["score"] for other, window in scored.items() if other != camera
                            for p in window[max(0,i-2):i+3]]
            extra = max(other_scores, default=0)
            candidates.append(dict(event, score=event["score"]+.30*min(extra,event["score"])))
    return max(candidates, key=lambda event: event["score"])


def extract(case_id, frame_count, output=ROOT/"outputs/accident_benchmark"):
    begin = perf_counter()
    case = {"fps": 10, "window": [1, frame_count],
            "imgsz": 640, "cpu_threads": 3, "conf": .18,
            "views": {camera: {"kind": "fixed" if camera == "roadside" else "dashcam",
                                "path": f"data/input/{case_id}/{owner}/Camera_Front/rgb"}
                      for camera, owner in OWNERS.items()}}
    views, frames = synchronized(case, "multi")
    if [f["frame_id"] for f in frames] != list(range(1, frame_count+1)):
        raise ValueError(f"{case_id}: expected a complete 1–{frame_count} paired RGB sequence")
    out = output / case_id
    events = {}
    durations = {}
    for camera in views:
        tic = perf_counter()
        rows = track(camera, frames, case)
        events[camera] = score_camera(camera, frames, rows)
        durations[camera] = round(perf_counter()-tic, 3)
    fixed = best_event(events["roadside"])
    multi = best_event([e for values in events.values() for e in values])
    table = [dict(frame_id=f["frame_id"], time_s=f["time_s"], paths=f["paths"]) for f in frames]
    save(out/"events.json", {"case_id": case_id, "events": events, "frame_map": table, "fixed": fixed,
                            "multi": multi, "elapsed_s": round(perf_counter()-begin, 3),
                            "camera_elapsed_s": durations})
    for mode, event in (("fixed", fixed), ("multi", multi)):
        n, camera = event["frame_id"], event["camera"]
        for f in frames[max(0, n-4):min(len(frames), n+3)]:
            for source in ["roadside"] if mode == "fixed" else views:
                picture = image(ROOT / f["paths"][source])
                if source == camera and f["frame_id"] == n:
                    boxes = event["pair_boxes"] if event["cue"] == "vehicle_pair" else [event["near_box"]]
                    for bbox in boxes:
                        if bbox:
                            x, y, r, b = map(int, bbox)
                            cv2.rectangle(picture, (x, y), (r,b), (0,190,255), 3)
                write_image(out / mode / source / f"{f['frame_id']:06}.jpg", picture)
    print(case_id, round(fixed["score"], 4), round(multi["score"], 4), multi["camera"],
          multi["frame_id"], round(perf_counter()-begin, 2), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("case_ids", nargs="+")
    p.add_argument("--manifest", default="accident_inputs.json")
    p.add_argument("--output", type=Path, default=ROOT/"outputs/accident_benchmark")
    opts = p.parse_args()
    manifest = read_json(ROOT / opts.manifest)
    cv2.setNumThreads(2)
    for case_id in opts.case_ids:
        extract(case_id, manifest[case_id], opts.output)
