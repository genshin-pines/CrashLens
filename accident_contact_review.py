"""Prepare source-frame evidence for visually reviewing an accident candidate."""
import argparse
from collections import defaultdict
from itertools import combinations
from pathlib import Path
from shutil import copyfile
from time import perf_counter

import cv2
import numpy as np

from accident_events import geometry
from accident_fusion import from_pretrained, fuse_risks
from ingest import ROOT, read_json, save, synchronized
from track import track

REVIEW_RADIUS_S = .5
MIN_MOTION_CHANGE = .10


def foot(box):
    return np.array([(box[0]+box[2])/2, box[3]])


def approach_change(a, b, frame):
    """Compare relative image motion over a continuous four-frame interval."""
    timeline = range(frame-4, frame+1)
    if not all(k in a and k in b for k in timeline):
        return None
    before, middle, after = [foot(b[k])-foot(a[k]) for k in (frame-4, frame-2, frame)]
    size = max(12, min(a[frame][3]-a[frame][1], b[frame][3]-b[frame][1]))
    return min(1.0, float(np.linalg.norm(after-2*middle+before)/size))


def track_candidate(camera, tracks, windows, start, stop, minimum_overlap=.12):
    """Require near ground-level overlap of two persistent local track IDs."""
    histories = {int(key): {r["frame_id"]: r["bbox_xyxy"] for r in rows}
                 for key, rows in tracks.items() if key not in (None, "null")}
    present = defaultdict(list)
    for key, history in histories.items():
        for frame in history:
            present[frame].append(key)
    best = None
    for frame, vehicles in present.items():
        if not start <= frame <= stop:
            continue
        context = max((row["score"] for row in windows
                       if row["source_start_frame_id"] <= frame <= row["source_end_frame_id"]),
                      default=0.0)
        for left, right in combinations(sorted(vehicles), 2):
            a, b = histories[left], histories[right]
            change = approach_change(a, b, frame)
            if change is None or change < MIN_MOTION_CHANGE:
                continue
            overlap = geometry(np.asarray(a[frame]), np.asarray(b[frame]))
            if overlap < minimum_overlap:
                continue
            rank = overlap * (.4 + .6 * change) * (.25 + .75 * context)
            candidate = dict(camera=camera, source_frame_id=frame, rank=float(rank),
                             track_ids=[left, right], boxes=[a[frame], b[frame]],
                             overlap=float(overlap), relative_motion_change=change,
                             window_risk=context, basis="paired_tracks")
            if best is None or (rank, context) > (best["rank"], best["window_risk"]):
                best = candidate
    return best


def frame_sequence(camera, center, frames, radius, output):
    evidence = []
    for frame in frames:
        source_id = frame["frame_id"]
        if abs(source_id-center) > radius:
            continue
        source = frame["paths"][camera]
        path = output / camera / f"{source_id:06}.jpg"
        path.parent.mkdir(parents=True, exist_ok=True)
        copyfile(ROOT/source,path)
        evidence.append(dict(camera=camera, source_frame_id=source_id, time_s=frame["time_s"],
                             source=source, image_path=path.relative_to(output).as_posix()))
    return evidence


def compare(case, output, tracks_root=None):
    key = case["case_id"]
    first, last = case["common_frames"]
    settings = dict(fps=case["fps"], window=[first, last], imgsz=640, cpu_threads=3,
                    views={camera: dict(kind="fixed" if camera=="roadside" else "dashcam",
                                        path=f"data/input/{key}/{folder}/rgb")
                           for camera, folder in case["cameras"].items()})
    views, frames = synchronized(settings, "multi")
    if [frame["frame_id"] for frame in frames] != list(range(first, last+1)):
        raise ValueError(f"{key}: expected complete synchronized source frames")
    times = {frame["frame_id"]: frame["time_s"] for frame in frames}
    scores = read_json(ROOT/case["score_file"])
    risks = from_pretrained(scores, case["fps"])
    if set(risks) != set(views):
        raise ValueError(f"{key}: the score cameras differ from the input cameras")
    baseline = fuse_risks(risks, "roadside", dict(fixed=0.0, multi=0.0))["modes"]
    tracked_views = {}
    elapsed = {}
    for name in views:
        path = tracks_root/key/f"{name}.json" if tracks_root else None
        if path and path.is_file():
            payload = read_json(path)
        else:
            start = perf_counter()
            payload = dict(tracks=track(name,frames,settings), elapsed_s=perf_counter()-start)
            if path:
                save(path,payload)
        elapsed[name] = payload["elapsed_s"]
        tracked_views[name] = payload["tracks"]

    radius = max(1, round(case["fps"] * REVIEW_RADIUS_S))
    results = {}
    for mode, sources in (("fixed", ("roadside",)), ("multi", views)):
        raw = baseline[mode]["candidate"]
        center = raw["source_end_frame_id"]
        by_camera = {
            camera: track_candidate(camera, tracked_views[camera], risks[camera],
                                    center-radius, center+radius)
            for camera in sources
        }
        available = [item for item in by_camera.values() if item is not None]
        candidate = max(available, key=lambda item: item["rank"], default=None)
        if candidate is None:
            candidate = dict(camera=raw["camera"], source_frame_id=center,
                             basis="risk_window_only", track_ids=[], boxes=[])
        frame_id = candidate["source_frame_id"]
        result_output = output/mode
        results[mode] = dict(
            candidate=candidate, time_s=times[frame_id], contact="unknown",
            evidence=[item for camera in sources
                      for item in frame_sequence(camera,frame_id,frames,radius,result_output)],
            evidence_directory=mode, baseline_camera=raw["camera"],
            baseline_source_frame_id=center, track_candidates=by_camera,
        )
    result = dict(schema_version=1, case_id=key, source_frames=[first,last],
                  review_radius_s=REVIEW_RADIUS_S,camera_elapsed_s=elapsed,modes=results)
    save(output/"contact_review.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--tracks-cache", type=Path)
    parser.add_argument("cases", nargs="+")
    args = parser.parse_args()
    manifest = read_json(args.manifest)
    lookup = {row["case_id"]:row for row in manifest["cases"]}
    cv2.setNumThreads(1)
    for case in args.cases:
        result = compare(lookup[case], args.output/case, args.tracks_cache)
        print(case, [(mode, data["candidate"]["camera"], data["candidate"]["source_frame_id"],
                      data["candidate"]["basis"]) for mode, data in result["modes"].items()], flush=True)


if __name__ == "__main__":
    main()
