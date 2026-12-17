from collections import Counter
from collections.abc import Mapping
from itertools import combinations

import cv2
import numpy as np
from openvino import Core
from scipy.optimize import linear_sum_assignment

from ingest import ROOT, image, write_image


def unit(vector):
    norm = np.linalg.norm(vector)
    if not np.isfinite(norm) or norm == 0:
        raise ValueError("Invalid ReID descriptor")
    return vector / norm


def encode(compiled, crop):
    rgb = cv2.cvtColor(cv2.resize(crop, (208, 208)), cv2.COLOR_BGR2RGB)
    # The OMZ export embeds input scaling. The ONNX input is RGB float32.
    tensor = np.ascontiguousarray(rgb.transpose(2, 0, 1)[None], dtype=np.float32)
    descriptor = compiled([tensor])[compiled.output(0)].reshape(-1)
    if descriptor.size != 512:
        raise ValueError("Expected 512 ReID features")
    return unit(descriptor)


def categories_compatible(left, right):
    return left == right or {left, right} <= {2, 7}


def describe(tracks, frames, output, camera_frames=None):
    compiled = Core().compile_model(str(ROOT / "weights" / "vehicle-reid.onnx"), "CPU",
                                    {"INFERENCE_NUM_THREADS": 4})
    if camera_frames is None:
        if isinstance(frames, Mapping):
            camera_frames = frames
        else:
            camera_frames = {camera: frames for camera in tracks}
    lookups = {camera: {frame["frame_id"]: frame for frame in items}
               for camera, items in camera_frames.items()}
    profiles = {}
    for camera, items in tracks.items():
        by_frame = lookups.get(camera, {})
        for local, source_rows in items.items():
            if local is None or len(source_rows) < 3:
                continue
            rows = sorted(source_rows, key=lambda row: row["frame_id"])
            areas = [(r["bbox_xyxy"][2]-r["bbox_xyxy"][0]) *
                     (r["bbox_xyxy"][3]-r["bbox_xyxy"][1]) for r in rows]
            # Choose the largest confident crop from each temporal segment.
            groups = np.array_split(np.arange(len(rows)), min(5, len(rows)))
            indices = [max(group, key=lambda i: areas[i] * rows[i]["confidence"]) for group in groups]
            crops, vectors = [], []
            for i in indices:
                row = rows[i]
                frame = by_frame.get(row["frame_id"])
                if frame is None:
                    continue
                frame_id = row["frame_id"]
                x1, y1, x2, y2 = map(int, row["bbox_xyxy"])
                if min(x2-x1, y2-y1) < 18:
                    continue
                source = image(ROOT / frame["paths"][camera])
                crop = source[max(0,y1):y2, max(0,x1):x2]
                if crop.size:
                    name = f"crops/{camera}/{local}_{frame_id}.jpg"
                    write_image(output / name, crop)
                    crops.append(name)
                    vectors.append(encode(compiled, crop))
            if vectors:
                profiles[camera, local] = dict(
                    feature=unit(np.mean(vectors, axis=0)), crops=crops,
                    category=Counter(r["class_id"] for r in rows).most_common(1)[0][0],
                    frames=[rows[0]["frame_id"], rows[-1]["frame_id"]],
                    time_range_s=[min(r.get("time_s", 0.0) for r in rows),
                                  max(r.get("time_s", 0.0) for r in rows)],
                    rows=len(rows))
    return profiles


def _camera_names(cameras):
    return sorted(list(cameras))


def _camera_kind(cameras, name):
    if isinstance(cameras, Mapping):
        view = cameras.get(name)
        if isinstance(view, Mapping) and view.get("kind") in ("fixed", "dashcam"):
            return view["kind"]
    return "fixed" if name == "roadside" else "dashcam"


def _time_range(profile):
    times = profile.get("time_range_s")
    if times:
        return times
    return [float(profile["frames"][0]), float(profile["frames"][1])]


def _cluster_similarity(profiles, left, right):
    """Return the best pair among all members and among category-compatible members."""
    all_pairs = []
    compatible = []
    for left_key in left["members"]:
        for right_key in right["members"]:
            similarity = float(profiles[left_key]["feature"] @ profiles[right_key]["feature"])
            pair = (similarity, left_key, right_key)
            all_pairs.append(pair)
            if categories_compatible(profiles[left_key]["category"],
                                     profiles[right_key]["category"]):
                compatible.append(pair)
    return (max(all_pairs) if all_pairs else None,
            max(compatible) if compatible else None)


def _fragment_clusters(profiles, reconnect, reconnect_threshold, reconnect_max_gap):
    """Normalise non-overlapping same-camera fragments before cross-camera matching."""
    cameras = sorted({key[0] for key in profiles})
    clusters = [dict(camera=key[0], members=[key], categories={profile["category"]},
                     frames=list(profile["frames"]), time_range_s=_time_range(profile))
                for key, profile in sorted(profiles.items(),
                                           key=lambda item: (item[0][0], item[0][1]))]
    if not reconnect or not clusters:
        for index, cluster in enumerate(clusters):
            cluster["index"] = index
        return clusters

    parent = list(range(len(clusters)))
    position = {key: index for index, cluster in enumerate(clusters) for key in cluster["members"]}

    def root(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    candidates = []
    for camera in cameras:
        keys = [key for key in profiles if key[0] == camera]
        for left_key, right_key in combinations(keys, 2):
            left_profile, right_profile = profiles[left_key], profiles[right_key]
            if not categories_compatible(left_profile["category"], right_profile["category"]):
                continue
            gap = max(left_profile["frames"][0], right_profile["frames"][0]) - \
                min(left_profile["frames"][1], right_profile["frames"][1])
            if gap <= 0 or gap > reconnect_max_gap:
                continue
            similarity = float(left_profile["feature"] @ right_profile["feature"])
            if similarity >= reconnect_threshold:
                candidates.append((similarity, gap, left_key, right_key))
    candidates.sort(key=lambda item: (-item[0], item[2], item[3]))

    def mergeable(left_index, right_index):
        for left_key in clusters[left_index]["members"]:
            for right_key in clusters[right_index]["members"]:
                left_frames = profiles[left_key]["frames"]
                right_frames = profiles[right_key]["frames"]
                gap = max(left_frames[0], right_frames[0]) - min(left_frames[1], right_frames[1])
                if gap <= 0 or gap > reconnect_max_gap:
                    return False
                if not categories_compatible(profiles[left_key]["category"],
                                             profiles[right_key]["category"]):
                    return False
        return True

    for _similarity, _gap, left_key, right_key in candidates:
        left_root, right_root = root(position[left_key]), root(position[right_key])
        if left_root == right_root:
            continue
        if not mergeable(left_root, right_root):
            continue
        parent[right_root] = left_root
        for key in clusters[right_root]["members"]:
            position[key] = left_root
        clusters[left_root]["members"] = sorted(clusters[left_root]["members"] +
                                                clusters[right_root]["members"])
        clusters[left_root]["categories"] |= clusters[right_root]["categories"]
        clusters[left_root]["frames"] = [
            min(clusters[left_root]["frames"][0], clusters[right_root]["frames"][0]),
            max(clusters[left_root]["frames"][1], clusters[right_root]["frames"][1])]
        clusters[left_root]["time_range_s"] = [
            min(clusters[left_root]["time_range_s"][0], clusters[right_root]["time_range_s"][0]),
            max(clusters[left_root]["time_range_s"][1], clusters[right_root]["time_range_s"][1])]
        clusters[right_root]["members"] = []
        clusters[right_root]["frames"] = []
        clusters[right_root]["time_range_s"] = []

    merged = []
    for cluster in clusters:
        if not cluster["members"]:
            continue
        members = sorted(cluster["members"])
        categories = Counter(profiles[key]["category"] for key in members)
        merged.append(dict(camera=cluster["camera"], members=members,
                           categories=[key for key, _count in categories.most_common()],
                           frames=list(cluster["frames"]), time_range_s=list(cluster["time_range_s"])))
    merged.sort(key=lambda cluster: (cluster["camera"], tuple(cluster["members"])))
    for index, cluster in enumerate(merged):
        cluster["index"] = index
    return merged


def _fragment_record(profiles, clusters, reconnect_threshold):
    """Record accepted fragment groups and high-similarity same-camera rejections."""
    groups, pairs = [], []
    for cluster in clusters:
        if len(cluster["members"]) < 2:
            continue
        pair_records = []
        for left_key, right_key in combinations(cluster["members"], 2):
            similarity = float(profiles[left_key]["feature"] @ profiles[right_key]["feature"])
            gap = max(profiles[left_key]["frames"][0], profiles[right_key]["frames"][0]) - \
                min(profiles[left_key]["frames"][1], profiles[right_key]["frames"][1])
            pair_records.append(dict(left_local_id=left_key[1], right_local_id=right_key[1],
                                     similarity=round(similarity, 5), gap_frames=gap))
        groups.append(dict(
            camera=cluster["camera"], local_ids=[key[1] for key in cluster["members"]],
            frames=cluster["frames"], time_range_s=cluster["time_range_s"],
            members=[dict(local_id=key[1], frames=profiles[key]["frames"],
                          time_range_s=_time_range(profiles[key]))
                     for key in cluster["members"]],
            pairs=pair_records, method="same_camera_non_overlap_fragment"))
    # Expose same-camera high-similarity attempts that were not merged.
    for camera in sorted({key[0] for key in profiles}):
        keys = [key for key in profiles if key[0] == camera]
        for left_key, right_key in combinations(keys, 2):
            similarity = float(profiles[left_key]["feature"] @ profiles[right_key]["feature"])
            if similarity < reconnect_threshold:
                continue
            left_frames, right_frames = profiles[left_key]["frames"], profiles[right_key]["frames"]
            gap = max(left_frames[0], right_frames[0]) - min(left_frames[1], right_frames[1])
            merged = any(left_key in cluster["members"] and right_key in cluster["members"]
                         for cluster in clusters)
            if merged:
                continue
            if gap <= 0:
                status, reason = "rejected_overlap", "same_camera_overlap"
            else:
                status, reason = "rejected_other", "not_merged"
            pairs.append(dict(camera=camera, left=[camera, left_key[1]],
                              right=[camera, right_key[1]], similarity=round(similarity, 5),
                              gap_frames=gap, status=status, reason=reason))
    return groups, pairs


def associate(profiles, cameras, threshold, margin, max_gap, reconnect=True,
              reconnect_threshold=0.75, reconnect_max_gap=None,
              margin_fixed_dash=0.13):
    """Match tracks across cameras.

    Non-overlapping same-camera fragments are first normalised into one
    trajectory when their multi-crop appearance is close enough. Cross-camera
    matching uses the best member pair of each normalised trajectory, a
    uniqueness margin and a fixed/dashcam specific margin requirement.
    """
    if reconnect_max_gap is None:
        reconnect_max_gap = 2 * max_gap
    camera_names = _camera_names(cameras)
    clusters = _fragment_clusters(profiles, reconnect, reconnect_threshold, reconnect_max_gap)
    fragment_groups, fragment_pairs = _fragment_record(profiles, clusters, reconnect_threshold)
    by_camera = {camera: [cluster for cluster in clusters if cluster["camera"] == camera]
                 for camera in camera_names}

    attempts = []
    for left_name, right_name in combinations(camera_names, 2):
        left_clusters = by_camera.get(left_name, [])
        right_clusters = by_camera.get(right_name, [])
        if not left_clusters or not right_clusters:
            continue
        fixed_dash = {_camera_kind(cameras, left_name),
                      _camera_kind(cameras, right_name)} == {"fixed", "dashcam"}
        required_margin = max(margin, margin_fixed_dash) if fixed_dash else margin
        left_count, right_count = len(left_clusters), len(right_clusters)
        scores = np.full((left_count, right_count), -np.inf)
        records = {}
        for i, left_cluster in enumerate(left_clusters):
            for j, right_cluster in enumerate(right_clusters):
                raw_pair, compatible_pair = _cluster_similarity(profiles, left_cluster,
                                                                right_cluster)
                record = dict(raw_pair=raw_pair, best=compatible_pair, margin=None,
                              status="not_eligible", reason="category_mismatch")
                if compatible_pair is not None:
                    gap = max(left_cluster["frames"][0], right_cluster["frames"][0]) - \
                        min(left_cluster["frames"][1], right_cluster["frames"][1])
                    if gap > max_gap:
                        record.update(status="not_eligible", reason="time_gap")
                    else:
                        scores[i, j] = compatible_pair[0]
                        record.update(status="scored", reason=None)
                records[i, j] = record
        eligible = np.zeros(scores.shape, dtype=bool)
        for i, j in zip(*np.where(np.isfinite(scores))):
            score = scores[i, j]
            alternative = max(np.delete(scores[i], j).max(initial=-np.inf),
                              np.delete(scores[:, j], i).max(initial=-np.inf))
            margin_value = score - alternative if np.isfinite(alternative) else None
            records[i, j]["margin"] = margin_value
            if score < threshold:
                records[i, j].update(status="below_threshold",
                                     reason="similarity_below_threshold")
            elif margin_value is not None and margin_value < required_margin:
                records[i, j].update(
                    status="ambiguous",
                    reason=("margin_below_fixed_dash_threshold" if fixed_dash
                            else "margin_below_threshold"))
            else:
                records[i, j].update(status="eligible", reason=None)
                eligible[i, j] = True
        selected = set()
        if eligible.any():
            # Dummy columns allow any trajectory to remain unmatched.
            utility = np.column_stack((np.where(eligible, 2 + scores, -100),
                                       np.zeros((left_count, left_count))))
            rows, cols = linear_sum_assignment(utility, maximize=True)
            selected = {(rows[index], cols[index]) for index in range(len(rows))
                        if cols[index] < right_count and eligible[rows[index], cols[index]]}
        for i, left_cluster in enumerate(left_clusters):
            for j, right_cluster in enumerate(right_clusters):
                record = records[i, j]
                best = record["best"]
                if best is None:
                    # Keep a category-mismatch clue only when appearance is close.
                    raw_pair = record["raw_pair"]
                    if record["reason"] != "category_mismatch" or raw_pair is None or \
                            raw_pair[0] < threshold:
                        continue
                    best = raw_pair
                status, reason = record["status"], record["reason"]
                if status == "eligible":
                    if (i, j) in selected:
                        status, reason = "assigned", None
                    else:
                        status, reason = "assignment_rejected", "assignment_rejected"
                _similarity, left_key, right_key = best
                attempts.append(dict(
                    left=list(left_key), right=list(right_key),
                    left_members=[list(key) for key in left_cluster["members"]],
                    right_members=[list(key) for key in right_cluster["members"]],
                    similarity=round(float(best[0]), 5),
                    margin=(None if record["margin"] is None else
                            round(float(record["margin"]), 5)),
                    required_margin=(round(float(required_margin), 5)
                                     if record["status"] not in ("not_eligible",) else None),
                    status=status, reason=reason,
                    cluster_pair=[left_cluster["index"], right_cluster["index"]]))

    group_of = {cluster["index"]: cluster["index"] for cluster in clusters}
    groups = {cluster["index"]: {cluster["index"]} for cluster in clusters}

    def group_root(index):
        while group_of[index] != index:
            group_of[index] = group_of[group_of[index]]
            index = group_of[index]
        return index

    for item in sorted((item for item in attempts if item["status"] == "assigned"),
                       key=lambda item: (-item["similarity"], item["cluster_pair"])):
        left_root, right_root = item["cluster_pair"]
        left_root, right_root = group_root(left_root), group_root(right_root)
        if left_root == right_root:
            item["status"], item["reason"] = "matched", None
            continue
        union = groups[left_root] | groups[right_root]
        if len({clusters[index]["camera"] for index in union}) != len(union):
            item["status"], item["reason"] = "camera_conflict", "camera_conflict"
            continue
        group_of[right_root] = left_root
        groups[left_root] = union
        groups[right_root] = set()
        item["status"], item["reason"] = "matched", None

    ids, matches = {}, []
    matched_groups = []
    for cluster_indices in groups.values():
        if len(cluster_indices) < 2:
            continue
        if len({clusters[index]["camera"] for index in cluster_indices}) < 2:
            continue
        matched_groups.append(sorted(cluster_indices))
    matched_groups.sort()
    for cluster_indices in matched_groups:
        group_keys = sorted({key for index in cluster_indices
                             for key in clusters[index]["members"]})
        global_id = f"V{len(matches)+1:02d}"
        for key in group_keys:
            ids[key] = global_id
        member_list = []
        for key in group_keys:
            profile = profiles[key]
            member_list.append(dict(camera=key[0], local_id=key[1], frames=profile["frames"],
                                    time_range_s=_time_range(profile), crops=profile["crops"]))
        matches.append(dict(global_id=global_id, method="appearance_reid", status="matched",
                            members=member_list))

    unmatched = [list(key) for key in sorted(profiles) if key not in ids]
    return ids, dict(
        schema_version=1, matches=matches, candidates=attempts, unmatched=unmatched,
        fragment_groups=fragment_groups, fragment_pairs=fragment_pairs,
        params=dict(similarity=threshold, margin=margin, max_gap_frames=max_gap,
                    reconnect=reconnect, reconnect_threshold=reconnect_threshold,
                    reconnect_max_gap_frames=reconnect_max_gap,
                    margin_fixed_dash=margin_fixed_dash))
