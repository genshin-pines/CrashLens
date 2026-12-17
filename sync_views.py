"""Estimate per-camera time offsets and build cross-camera vehicle matches."""
import argparse
from bisect import bisect_left
from collections import defaultdict
from itertools import combinations
import json
import math
from pathlib import Path
import tempfile
from time import perf_counter

import numpy as np

from ingest import ROOT, read_json, save
from match import associate, categories_compatible, describe
from track import track

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}
DEFAULT_TRACK = {"imgsz": 960, "conf": 0.18, "cpu_threads": 4}
DEFAULT_MATCH = {"similarity": 0.75, "margin": 0.05, "max_gap_frames": 10,
                 "reconnect": True, "reconnect_threshold": 0.75,
                 "reconnect_max_gap_frames": None, "margin_fixed_dash": 0.13}
DEFAULT_SYNC = {"anchor_similarity": 0.6, "min_event_score": 0.06,
                "cluster_tolerance_s": 0.15, "min_events": 1,
                "max_residual_s": 0.12, "min_peak_gap_s": 0.2, "min_common_s": 0.5}


def _manifest_path(text):
    path = Path(text)
    if not path.is_absolute():
        path = ROOT / path
    path = path.resolve()
    if not path.is_file():
        raise ValueError(f"Input manifest not found: {path}")
    return path


def _media_path(text):
    path = Path(text)
    if not path.is_absolute():
        path = ROOT / path
    path = path.resolve()
    try:
        relative = path.relative_to(ROOT.resolve()).as_posix()
    except ValueError as error:
        raise ValueError("Input media must be inside the repository so it can be "
                         f"referenced relative to the repository root: {path}") from error
    return path, relative


def _view_media(view, camera):
    value = view.get("path")
    if not value:
        raise ValueError(f"View {camera} is missing a path")
    folder, _ = _media_path(value)
    if not folder.is_dir():
        raise ValueError(f"View {camera} is not a directory: {folder}")
    files = sorted((path for path in folder.iterdir()
                    if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES
                    and path.stem.isdecimal()), key=lambda path: int(path.stem))
    if not files:
        raise ValueError(f"No numeric RGB frame files in {folder}")
    ids = [int(path.stem) for path in files]
    if len(ids) != len(set(ids)):
        raise ValueError(f"Duplicate frame ids in {folder}")
    relative = [path.relative_to(ROOT.resolve()).as_posix() for path in files]
    return ids, relative


def _local_frames(camera, ids, relative, fps):
    first = ids[0]
    frames = []
    for frame_id, path in zip(ids, relative):
        time_s = (frame_id - first) / fps
        frames.append({"frame_id": frame_id, "time_s": time_s, "paths": {camera: path},
                       "sources": {camera: {"source_frame_id": frame_id,
                                            "local_time_s": time_s}}})
    return frames


def _camera_type(manifest_views, camera, case_defaults):
    view = manifest_views[camera]
    kind = view.get("kind")
    if not kind:
        kind = case_defaults.get("views", {}).get(camera, {}).get("kind")
    if kind not in ("fixed", "dashcam"):
        kind = "fixed" if camera == "roadside" else "dashcam"
    return kind


def motion_change(rows, index):
    """Normalised before-to-after image displacement change for one local track."""
    before, after = index - 2, index + 2
    if before < 0 or after >= len(rows):
        return 0.0
    section = rows[before:after+1]
    if any(b["frame_id"] - a["frame_id"] != 1 for a, b in zip(section, section[1:])):
        return 0.0
    boxes = np.array([item["bbox_xyxy"] for item in section], dtype=float)
    centers = (boxes[:, :2] + boxes[:, 2:]) / 2
    size = float(np.median(boxes[:, 3] - boxes[:, 1]))
    if size < 16:
        return 0.0
    first_velocity = centers[2] - centers[0]
    second_velocity = centers[4] - centers[2]
    return min(1.0, float(np.linalg.norm(first_velocity - second_velocity) /
                          max(12.0, size)))


def contact_geometry(left, right):
    """Image-box contact with similar road-contact height and lateral position."""
    left = np.asarray(left, dtype=float)
    right = np.asarray(right, dtype=float)
    width_left, height_left = left[2:] - left[:2]
    width_right, height_right = right[2:] - right[:2]
    if min(width_left, height_left, width_right, height_right) < 12:
        return 0.0
    overlap = np.maximum(0, np.minimum(left[2:], right[2:]) -
                         np.maximum(left[:2], right[:2])).prod()
    center_left, center_right = (left[0] + left[2]) / 2, (right[0] + right[2]) / 2
    lateral = abs(center_left - center_right) / (0.5 * (width_left + width_right))
    vertical = abs(left[3] - right[3]) / max(height_left, height_right)
    foot_agreement = math.exp(-1.9 * vertical) * max(0.0, 1.5 - lateral) / 1.5
    return float(foot_agreement * (overlap / min(width_left * height_left,
                                                 width_right * height_right)) ** 0.5)


def contact_events(tracks, minimum_score):
    """Return one strongest contact event for every track pair in one camera."""
    tracks = {local_id: sorted(rows, key=lambda row: row["frame_id"])
              for local_id, rows in tracks.items() if local_id is not None}
    events = []
    for left_id, right_id in combinations(sorted(tracks), 2):
        left_rows, right_rows = tracks[left_id], tracks[right_id]
        left_index = {row["frame_id"]: (row, index) for index, row in enumerate(left_rows)}
        right_index = {row["frame_id"]: (row, index) for index, row in enumerate(right_rows)}
        best = None
        for frame_id in sorted(set(left_index) & set(right_index)):
            left_row, left_pos = left_index[frame_id]
            right_row, right_pos = right_index[frame_id]
            contact = contact_geometry(left_row["bbox_xyxy"], right_row["bbox_xyxy"])
            if contact <= 0:
                continue
            shock = max(motion_change(left_rows, left_pos), motion_change(right_rows, right_pos))
            score = contact * math.sqrt(max(0.0, shock))
            if score <= 0:
                continue
            if best is None or score > best["score"]:
                best = dict(frame_id=frame_id, time_s=left_row["time_s"],
                            pair=[left_id, right_id], score=float(score),
                            contact=float(contact), shock=float(shock))
        if best is not None and best["score"] >= minimum_score:
            events.append(best)
    return events


def _public_event(event):
    return dict(frame_id=event["frame_id"], time_s=round(float(event["time_s"]), 6),
                pair=list(event["pair"]), score=round(float(event["score"]), 6),
                contact=round(float(event["contact"]), 6), shock=round(float(event["shock"]), 6))


def _anchor_mapping(target_profiles, baseline_profiles, threshold):
    anchors = defaultdict(dict)
    for (camera, target_id), target_profile in target_profiles.items():
        for (base_camera, base_id), base_profile in baseline_profiles.items():
            if not categories_compatible(target_profile["category"],
                                         base_profile["category"]):
                continue
            similarity = float(target_profile["feature"] @ base_profile["feature"])
            if similarity >= threshold:
                anchors[target_id][base_id] = similarity
    return anchors


def _cluster_candidates(candidates, tolerance):
    clusters = []
    for candidate in sorted(candidates, key=lambda item: item["offset_s"]):
        if clusters and candidate["offset_s"] - clusters[-1]["members"][0]["offset_s"] <= tolerance:
            clusters[-1]["members"].append(candidate)
        else:
            clusters.append({"members": [candidate]})
    summaries = []
    for cluster in clusters:
        values = sorted(item["offset_s"] for item in cluster["members"])
        center = float(np.median(values))
        residual = float(np.mean([abs(value - center) for value in values]))
        summaries.append(dict(offset_s=round(center, 6), count=len(values),
                              residual_s=round(residual, 6),
                              support=round(max(item["support"] for item in cluster["members"]), 6),
                              members=cluster["members"]))
    summaries.sort(key=lambda item: (-item["count"], -item["support"], item["residual_s"]))
    return summaries


def estimate_offset(baseline_camera, baseline_tracks, baseline_profiles,
                    target_camera, target_tracks, target_profiles, target_range,
                    baseline_range, config, fps):
    start = perf_counter()
    baseline_events = contact_events(baseline_tracks, config["min_event_score"])
    target_events = contact_events(target_tracks, config["min_event_score"])
    anchors = _anchor_mapping({key: value for key, value in target_profiles.items()
                              if key[0] == target_camera},
                              {key: value for key, value in baseline_profiles.items()
                               if key[0] == baseline_camera},
                              config["anchor_similarity"])
    candidates = {}
    for target_index, target_event in enumerate(target_events):
        anchor_matches = []
        for local_id in target_event["pair"]:
            for baseline_id, similarity in anchors.get(local_id, {}).items():
                anchor_matches.append((local_id, baseline_id, similarity))
        if not anchor_matches:
            continue
        baseline_ids = {baseline_id for _local_id, baseline_id, _similarity in anchor_matches}
        for baseline_index, baseline_event in enumerate(baseline_events):
            if not baseline_ids.intersection(baseline_event["pair"]):
                continue
            applicable = [item for item in anchor_matches if item[1] in baseline_event["pair"]]
            if not applicable:
                continue
            key = (baseline_index, target_index)
            support = min(baseline_event["score"], target_event["score"])
            if key in candidates and support <= candidates[key]["support"]:
                continue
            offset_s = baseline_event["time_s"] - target_event["time_s"]
            candidates[key] = dict(
                offset_s=round(float(offset_s), 6), support=round(float(support), 6),
                anchor_similarity=round(max(item[2] for item in applicable), 5),
                anchor_matches=[dict(target_local_id=item[0], baseline_local_id=item[1],
                                     similarity=round(item[2], 5)) for item in applicable],
                target_event=_public_event(target_event),
                baseline_event=_public_event(baseline_event))
    candidate_list = sorted(candidates.values(), key=lambda item: item["offset_s"])
    clusters = _cluster_candidates(candidate_list, config["cluster_tolerance_s"])
    base_diagnostics = dict(
        method="reid_anchored_contact_event",
        evidence_count=len(candidate_list),
        baseline_event_count=len(baseline_events),
        target_event_count=len(target_events),
        anchor_pairs=sum(len(value) for value in anchors.values()),
        candidates=candidate_list,
        clusters=[{key: value for key, value in cluster.items() if key != "members"}
                  for cluster in clusters],
        thresholds={key: config[key] for key in (
            "anchor_similarity", "min_event_score", "cluster_tolerance_s", "min_events",
            "max_residual_s", "min_peak_gap_s", "min_common_s")},
        elapsed_s=round(perf_counter() - start, 3))
    if not candidate_list:
        return dict(base_diagnostics, status="unresolved", offset_s=None,
                    reason="no_anchored_contact_event", evidence_count=0,
                    residual_s=None, peak_gap_s=None, confidence=None, overlap_s=None)
    top = clusters[0]
    second = clusters[1] if len(clusters) > 1 else None
    peak_gap = None if second is None else abs(top["offset_s"] - second["offset_s"])
    residual = top["residual_s"]
    overlap_s = min(baseline_range[1], target_range[1] + top["offset_s"]) - \
        max(baseline_range[0], target_range[0] + top["offset_s"])
    details = dict(base_diagnostics, top_cluster_count=top["count"],
                   second_cluster_count=second["count"] if second else 0,
                   residual_s=residual, peak_gap_s=round(peak_gap, 6) if peak_gap is not None else None,
                   overlap_s=round(overlap_s, 6))
    reason = None
    if top["count"] < config["min_events"]:
        reason = "insufficient_common_events"
    elif residual > config["max_residual_s"]:
        reason = "event_residual_too_large"
    elif second is not None and second["count"] == top["count"] and \
            peak_gap is not None and peak_gap < config["min_peak_gap_s"]:
        reason = "ambiguous_offset_peaks"
    elif overlap_s < config["min_common_s"]:
        reason = "insufficient_common_time"
    if reason:
        return dict(details, status="unresolved", offset_s=None, reason=reason, confidence=None)
    confidence = "high" if top["count"] >= 2 and residual <= 0.05 and \
        (second is None or peak_gap >= config["min_peak_gap_s"]) else (
            "single_event" if top["count"] == 1 else "medium")
    return dict(details, status="estimated", offset_s=top["offset_s"],
                reason="anchored_contact_event_cluster", confidence=confidence)


def _nearest_frame(frames, target_time, tolerance):
    times = [frame["time_s"] for frame in frames]
    index = bisect_left(times, target_time)
    best = None
    for candidate in (index - 1, index):
        if 0 <= candidate < len(frames):
            difference = abs(times[candidate] - target_time)
            if best is None or difference < best[0]:
                best = (difference, candidate)
    if best is None or best[0] > tolerance:
        return None
    return frames[best[1]]


def align(manifest, output, *, on_tracks=None):
    start_all = perf_counter()
    fps = float(manifest["fps"])
    if fps <= 0:
        raise ValueError("fps must be positive")
    case_id = manifest["case_id"]
    sample_id = manifest.get("sample_id", case_id)
    baseline = manifest["baseline_camera"]
    views = manifest["views"]
    if baseline not in views:
        raise ValueError("baseline_camera must be one of views")
    case_path = ROOT / "cases.json"
    all_cases = read_json(case_path) if case_path.is_file() else {}
    case_defaults = all_cases.get(case_id, {})
    mode = manifest.get("mode", "auto")
    if mode not in ("auto", "synchronized", "manual"):
        raise ValueError("mode must be auto, synchronized or manual")

    track_config = dict(DEFAULT_TRACK)
    track_config.update({key: case_defaults[key] for key in DEFAULT_TRACK if key in case_defaults})
    track_config.update(manifest.get("track", {}))
    match_config = dict(DEFAULT_MATCH)
    match_config.update(case_defaults.get("match", {}))
    match_config.update(manifest.get("match", {}))
    sync_config = dict(DEFAULT_SYNC)
    sync_config.update(manifest.get("sync", {}))

    view_info = {}
    for camera, view in views.items():
        ids, relative = _view_media(view, camera)
        frames = _local_frames(camera, ids, relative, fps)
        view_info[camera] = dict(kind=_camera_type(views, camera, case_defaults),
                                 ids=ids, relative=relative, frames=frames,
                                 first_time=0.0, last_time=(ids[-1] - ids[0]) / fps)

    plans = {baseline: dict(status="reference", offset_s=0.0, method="baseline",
                            reason="baseline camera defines time zero")}
    for camera in views:
        if camera == baseline:
            continue
        view = views[camera]
        if "offset_s" in view and view["offset_s"] is not None:
            offset = float(view["offset_s"])
            if not math.isfinite(offset):
                raise ValueError(f"Invalid manual offset for {camera}")
            plans[camera] = dict(status="manual", offset_s=round(offset, 6), method="manual",
                                 reason="manual offset provided in input manifest",
                                 evidence_count=0)
        elif mode == "synchronized":
            offset = (view_info[camera]["ids"][0] - view_info[baseline]["ids"][0]) / fps
            plans[camera] = dict(status="reference", offset_s=round(offset, 6),
                                 method="official_synchronized",
                                 reason="shared official source frame indices",
                                 evidence_count=0)
        elif mode == "manual":
            raise ValueError(f"mode=manual requires offset_s for view {camera}")
        else:
            plans[camera] = dict(status="pending", offset_s=None,
                                 method="reid_anchored_contact_event", reason=None)

    local_tracks = {}
    for camera in views:
        local_tracks[camera] = track(camera, view_info[camera]["frames"],
                                     dict(fps=fps, **track_config))

    if on_tracks is not None:
        on_tracks(local_tracks)
    pending = [camera for camera in views if plans[camera]["status"] == "pending"]
    if pending:
        estimation_cameras = [baseline] + pending
        with tempfile.TemporaryDirectory() as temporary:
            profiles = describe({camera: local_tracks[camera] for camera in estimation_cameras},
                                {camera: view_info[camera]["frames"] for camera in estimation_cameras},
                                Path(temporary))
            baseline_range = [0.0, view_info[baseline]["last_time"]]
            for camera in pending:
                estimate = estimate_offset(
                    baseline, local_tracks[baseline], profiles, camera, local_tracks[camera],
                    profiles, [0.0, view_info[camera]["last_time"]], baseline_range,
                    sync_config, fps)
                plans[camera] = estimate
                plans[camera]["method"] = "reid_anchored_contact_event"

    resolved = [camera for camera in views
                if plans[camera]["status"] in ("reference", "estimated", "manual")
                and plans[camera]["offset_s"] is not None]
    unresolved = [camera for camera in views if camera not in resolved]

    ranges = {camera: (plans[camera]["offset_s"], plans[camera]["offset_s"] +
                       view_info[camera]["last_time"]) for camera in resolved}
    common_start = max(item[0] for item in ranges.values())
    common_end = min(item[1] for item in ranges.values())
    if common_start > common_end + 1e-9:
        common_start = common_end = None

    frame_map_frames = []
    local_to_common = {camera: {} for camera in resolved}
    common_time = {}
    if common_start is not None:
        for baseline_frame in view_info[baseline]["frames"]:
            time_s = baseline_frame["time_s"]
            if time_s < common_start - 1e-9 or time_s > common_end + 1e-9:
                continue
            frame_id = len(frame_map_frames) + 1
            common_time[frame_id] = time_s
            paths, sources = {}, {}
            for camera in resolved:
                offset = plans[camera]["offset_s"]
                local = _nearest_frame(view_info[camera]["frames"], time_s - offset, 0.5 / fps + 1e-6)
                if local is None:
                    continue
                paths[camera] = local["paths"][camera]
                sources[camera] = {"source_frame_id": local["frame_id"],
                                   "local_time_s": round(local["time_s"], 6)}
                local_to_common[camera][local["frame_id"]] = frame_id
            frame_map_frames.append({"frame_id": frame_id, "time_s": round(time_s, 6),
                                     "paths": paths, "sources": sources})

    local_time_lookup = {camera: {frame["frame_id"]: frame["time_s"]
                                  for frame in view_info[camera]["frames"]}
                         for camera in resolved}
    common_tracks = {}
    for camera in resolved:
        per_local = defaultdict(list)
        for local_id, rows in local_tracks[camera].items():
            for row in rows:
                unified = local_to_common[camera].get(row["frame_id"])
                if unified is None:
                    continue
                item = dict(row)
                item["frame_id"] = unified
                item["time_s"] = common_time[unified]
                item["source_frame_id"] = row["frame_id"]
                item["local_time_s"] = local_time_lookup[camera][row["frame_id"]]
                per_local[local_id].append(item)
        for local_id in per_local:
            per_local[local_id].sort(key=lambda item: item["frame_id"])
        common_tracks[camera] = per_local

    output.mkdir(parents=True, exist_ok=True)
    if len(resolved) >= 2:
        profiles = describe(common_tracks, frame_map_frames, output)
        ids, matches = associate(
            profiles, {camera: views[camera] for camera in resolved},
            match_config["similarity"], match_config["margin"], match_config["max_gap_frames"],
            reconnect=match_config.get("reconnect", True),
            reconnect_threshold=match_config.get("reconnect_threshold", 0.75),
            reconnect_max_gap=match_config.get("reconnect_max_gap_frames"),
            margin_fixed_dash=match_config.get("margin_fixed_dash", 0.13))
    else:
        matches = dict(schema_version=1, matches=[], candidates=[], unmatched=[],
                       fragment_groups=[], fragment_pairs=[],
                       params=dict(similarity=match_config["similarity"],
                                   margin=match_config["margin"],
                                   max_gap_frames=match_config["max_gap_frames"],
                                   reconnect=match_config.get("reconnect", True),
                                   reconnect_threshold=match_config.get("reconnect_threshold", 0.75),
                                   reconnect_max_gap_frames=match_config.get("reconnect_max_gap_frames"),
                                   margin_fixed_dash=match_config.get("margin_fixed_dash", 0.13)),
                       note="fewer than two resolved views")

    log_views = {}
    for camera in views:
        plan = plans[camera]
        entry = dict(offset_s=plan["offset_s"], method=plan["method"], status=plan["status"],
                     reason=plan.get("reason"))
        for key in ("evidence_count", "baseline_event_count", "target_event_count",
                    "anchor_pairs", "candidates", "clusters", "thresholds", "elapsed_s",
                    "top_cluster_count", "second_cluster_count", "residual_s", "peak_gap_s",
                    "overlap_s", "confidence"):
            if key in plan:
                entry[key] = plan[key]
        log_views[camera] = entry
    sync_log = dict(
        schema_version=1, case_id=case_id, sample_id=sample_id, baseline_camera=baseline,
        fps=fps, mode=mode,
        time_origin="baseline camera first local frame",
        offset_sign="time_s = local_time_s + offset_s",
        views=log_views,
        resolved_views=resolved, unresolved_views=unresolved,
        common_time_range_s=(None if common_start is None else
                             [round(common_start, 6), round(common_end, 6)]),
        common_frames=len(frame_map_frames),
        thresholds=sync_config)
    frame_map = dict(schema_version=1, fps=fps, frames=frame_map_frames)
    output.mkdir(parents=True, exist_ok=True)
    save(output / "frame_map.json", frame_map)
    save(output / "sync_log.json", sync_log)
    save(output / "matches.json", matches)
    with (output / "tracks.jsonl").open("w", encoding="utf-8") as stream:
        for camera in resolved:
            for local_id, rows in sorted(common_tracks[camera].items(),
                                          key=lambda item: (camera, -1 if item[0] is None
                                                            else item[0])):
                for row in rows:
                    stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    summary = dict(case_id=case_id, sample_id=sample_id, mode=mode, baseline_camera=baseline,
                   views={camera: dict(status=log_views[camera]["status"],
                                       offset_s=log_views[camera]["offset_s"],
                                       reason=log_views[camera]["reason"])
                          for camera in views},
                   common_frames=len(frame_map_frames),
                   resolved_views=resolved, unresolved_views=unresolved,
                   matched_groups=len(matches.get("matches", [])),
                   elapsed_s=round(perf_counter() - start_all, 3))
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="Input manifest JSON")
    parser.add_argument("--output", required=True, help="Output directory")
    args = parser.parse_args()
    manifest = read_json(_manifest_path(args.input))
    output = Path(args.output)
    if not output.is_absolute():
        output = ROOT / output
    output = output.resolve()
    summary = align(manifest, output)
    print(json.dumps(summary, ensure_ascii=True))


if __name__ == "__main__":
    main()
