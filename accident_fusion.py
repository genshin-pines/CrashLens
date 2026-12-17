"""Turn aligned Simple-TAD window scores into fixed and multi-view detections."""
from math import isfinite

ALGORITHM = "simpletad_consensus_v1"
DEFAULT_THRESHOLDS = {"fixed": .82, "multi": .83}
MATCH_TOLERANCE_S = 0.4
ISOLATED_DISCOUNT = 0.15
EPSILON = 1e-8
CANDIDATE_FIELDS = (
    "camera", "start_s", "end_s", "source_start_frame_id", "source_end_frame_id",
)


def from_pretrained(data, fps):
    """Use explicit source indices when present and adapt historical MVP windows."""
    series = {}
    for camera, rows in data["views"].items():
        windows = []
        for row in rows:
            start = row["window_start"]
            end = row["frame_id"]
            windows.append({
                "camera": camera,
                "start_s": row.get("start_s", row["time_s"] - (end - start) / fps),
                "end_s": row["time_s"],
                "source_start_frame_id": row.get("source_start_frame_id", start),
                "source_end_frame_id": row.get("source_end_frame_id", end),
                "score": row["score"],
            })
        series[camera] = windows
    return series


def valid_window(row, camera):
    return (
        row.get("camera") == camera
        and all(isinstance(row.get(k), (int, float)) and isfinite(row[k])
                for k in ("start_s", "end_s", "score"))
        and 0 <= row["score"] <= 1
        and row["start_s"] <= row["end_s"]
        and all(type(row.get(k)) is int and row[k] > 0
                for k in ("source_start_frame_id", "source_end_frame_id"))
        and row["source_start_frame_id"] <= row["source_end_frame_id"]
    )


def unavailable(threshold, reason):
    return dict(status="unavailable", detected=None, score=None,
                threshold=threshold, candidate=None, reason=reason)


def best_result(items, threshold):
    if threshold is None or not isfinite(threshold):
        return unavailable(None, "missing_threshold")
    window, score, support = max(items, key=lambda item: item[1])
    return dict(
        status="ok", detected=score >= threshold, score=score, threshold=threshold,
        candidate={key: window[key] for key in CANDIDATE_FIELDS},
        raw_score=window["score"], corroboration=support,
    )


def fuse_risks(series, baseline_camera, thresholds, *, isolated_discount=ISOLATED_DISCOUNT):
    """Fuse by common timestamps and preserve the winning camera's source frames.

    Missing supplements allow fixed-mode review. Available supplements contribute
    only inside the shared interval. A nearby window from another view softens
    the discount on an isolated peak.
    """
    if not 0 <= isolated_discount <= 1:
        raise ValueError("isolated_discount must be between zero and one")
    usable = {
        camera: [row for row in rows if valid_window(row, camera)]
        for camera, rows in series.items()
    }
    usable = {camera: rows for camera, rows in usable.items() if rows}
    modes = {
        mode: unavailable(thresholds.get(mode), "missing_baseline")
        for mode in ("fixed", "multi")
    }
    result = dict(schema_version=1, baseline_camera=baseline_camera,
                  algorithm=ALGORITHM, interval_s=None, modes=modes)
    if baseline_camera not in usable:
        return result

    first = max(min(row["start_s"] for row in rows) for rows in usable.values())
    last = min(max(row["end_s"] for row in rows) for rows in usable.values())
    paired = {
        camera: [row for row in rows if row["start_s"] >= first - EPSILON
                 and row["end_s"] <= last + EPSILON]
        for camera, rows in usable.items()
    }
    comparable = len(paired) > 1 and all(paired.values())
    fixed = paired[baseline_camera] if comparable else usable[baseline_camera]
    result["interval_s"] = [first, last] if comparable else [
        min(row["start_s"] for row in fixed), max(row["end_s"] for row in fixed),
    ]
    modes["fixed"] = best_result(
        [(row, row["score"], None) for row in fixed], thresholds.get("fixed"),
    )
    if not comparable:
        reason = "missing_supplemental_view" if len(usable) == 1 else "no_common_windows"
        modes["multi"] = unavailable(thresholds.get("multi"), reason)
        return result

    candidates = []
    for camera, rows in paired.items():
        for row in rows:
            support = max(
                (other["score"] for name, windows in paired.items() if name != camera
                 for other in windows
                 if abs(row["end_s"] - other["end_s"]) <= MATCH_TOLERANCE_S + EPSILON
                 and row["start_s"] <= other["end_s"] + EPSILON
                 and other["start_s"] <= row["end_s"] + EPSILON),
                default=0.0,
            )
            score = row["score"] * (1 - isolated_discount * (1 - support))
            candidates.append((row, score, support))
    modes["multi"] = best_result(candidates, thresholds.get("multi"))
    return result
