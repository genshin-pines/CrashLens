from collections import Counter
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


def describe(tracks, frames, output):
    compiled = Core().compile_model(str(ROOT / "weights" / "vehicle-reid.onnx"), "CPU",
                                    {"INFERENCE_NUM_THREADS": 4})
    by_frame = {f["frame_id"]: f for f in frames}
    profiles = {}
    for camera, items in tracks.items():
        for local, rows in items.items():
            if local is None or len(rows) < 3:
                continue
            areas = [(r["bbox_xyxy"][2]-r["bbox_xyxy"][0]) *
                     (r["bbox_xyxy"][3]-r["bbox_xyxy"][1]) for r in rows]
            # Choose the largest confident crop from each temporal segment.
            groups = np.array_split(np.arange(len(rows)), min(5, len(rows)))
            indices = [max(group, key=lambda i: areas[i] * rows[i]["confidence"]) for group in groups]
            crops, vectors = [], []
            for i in indices:
                row = rows[i]
                frame_id = row["frame_id"]
                x1, y1, x2, y2 = map(int, row["bbox_xyxy"])
                if min(x2-x1, y2-y1) < 18:
                    continue
                source = image(ROOT / by_frame[frame_id]["paths"][camera])
                crop = source[max(0,y1):y2, max(0,x1):x2]
                if crop.size:
                    name = f"crops/{camera}/{local}_{frame_id}.jpg"
                    write_image(output / name, crop)
                    crops.append(name)
                    vectors.append(encode(compiled, crop))
            if vectors:
                profiles[camera, local] = dict(feature=unit(np.mean(vectors, axis=0)), crops=crops,
                    category=Counter(r["class_id"] for r in rows).most_common(1)[0][0],
                    frames=[rows[0]["frame_id"], rows[-1]["frame_id"]])
    return profiles


def associate(profiles, cameras, threshold, margin, max_gap):
    attempts = []
    groups = {key: {key} for key in profiles}
    for left, right in combinations(cameras, 2):
        a = [k for k in profiles if k[0] == left]
        b = [k for k in profiles if k[0] == right]
        scores = np.full((len(a), len(b)), -np.inf)
        for i, first in enumerate(a):
            for j, second in enumerate(b):
                p, q = profiles[first], profiles[second]
                gap = max(p["frames"][0], q["frames"][0]) - min(p["frames"][1], q["frames"][1])
                if gap <= max_gap and (p["category"] == q["category"]
                                       or {p["category"], q["category"]} <= {2, 7}):
                    scores[i, j] = p["feature"] @ q["feature"]
        eligible = np.zeros(scores.shape, dtype=bool)
        for i, j in zip(*np.where(np.isfinite(scores))):
            score = scores[i, j]
            alternative = max(np.delete(scores[i], j).max(initial=-np.inf),
                              np.delete(scores[:, j], i).max(initial=-np.inf))
            status = "below_threshold" if score < threshold else "ambiguous"
            if score >= threshold and score - alternative >= margin:
                status = "eligible"
                eligible[i, j] = True
            attempts.append(dict(left=list(a[i]), right=list(b[j]), similarity=round(float(score), 5),
                                 margin=round(float(score-alternative), 5) if np.isfinite(alternative)
                                 else None, status=status))
        if a and b:
            # Dummy columns allow any track to remain unmatched.
            utility = np.column_stack((np.where(eligible, 2 + scores, -100), np.zeros((len(a), len(a)))))
            rows, cols = linear_sum_assignment(utility, maximize=True)
            selected = {(a[i], b[j]) for i, j in zip(rows, cols) if j < len(b) and eligible[i, j]}
            for item in attempts:
                if item["status"] == "eligible" and (tuple(item["left"]), tuple(item["right"])) in selected:
                    item["status"] = "assigned"
                elif item["status"] == "eligible":
                    item["status"] = "assignment_rejected"
    for item in sorted(attempts, key=lambda item: -item["similarity"]):
        if item["status"] != "assigned":
            continue
        a, b = tuple(item["left"]), tuple(item["right"])
        union = groups[a] | groups[b]
        if len({c for c, _ in union}) != len(union):
            item["status"] = "camera_conflict"
            continue
        for key in union:
            groups[key] = union
        item["status"] = "matched"
    ids, matches = {}, []
    for key in sorted(groups):
        members = sorted(groups[key])
        if len(members) < 2 or key in ids:
            continue
        global_id = f"V{len(matches)+1:02d}"
        for member in members:
            ids[member] = global_id
        matches.append(dict(global_id=global_id, method="appearance_reid", status="matched",
                            members=[dict(camera=c, local_id=n, frames=profiles[c,n]["frames"],
                                          crops=profiles[c,n]["crops"]) for c,n in members]))
    return ids, dict(matches=matches, candidates=attempts,
                     unmatched=[list(k) for k in sorted(profiles) if k not in ids])
