from collections import defaultdict
from itertools import combinations
import json
from pathlib import Path

import cv2
import numpy as np

from ingest import ROOT, image, save, write_image
from decide import candidates, sequence_covers_event


def source_frame_number(source):
    stem = Path(source).stem
    return int(stem) if stem.isascii() and stem.isdecimal() and int(stem) > 0 else None


SEQUENCE_PROMPT = (
    "Review this identified pair across time. Does the actor enter the other vehicle's occupied "
    "path and initiate the conflict, or visibly aggravate an already developing conflict? "
    "Overlap, a rule candidate or contact alone is insufficient. Return JSON with actor_id, "
    "other_id, mechanism (initiated_conflict, aggravated_conflict or unknown), and refs: "
    "evidence IDs showing the approach, interaction and impact, in order. Abstain when occluded.")


def contribution_fact(facts, evidence, contact, answer, permitted_refs):
    """Bind a visual sequence to one exact rule candidate and the observed pair."""
    if contact.get("status") != "supported" or contact.get("value") != "visible":
        return None
    actor, other = answer.get("actor_id"), answer.get("other_id")
    if not isinstance(actor, str) or not isinstance(other, str) or actor == other:
        return None
    if {actor, other} != set(contact.get("candidate_vehicle_ids", [])):
        return None
    refs = answer.get("refs")
    if (answer.get("mechanism") not in ("initiated_conflict", "aggravated_conflict")
            or not isinstance(refs, list) or len(refs) < 3 or
            not all(isinstance(e, str) and e in permitted_refs and e in evidence for e in refs)):
        return None
    index = {f["fact_id"]: f for f in facts}
    for check in candidates(facts):
        if (check["vehicle_id"] == actor and all(sequence_covers_event(refs, evidence, index[k]["time_s"], contact)
                                                 for k in check["fact_ids"])):
            return dict(fact_id=f"F{len(facts)+1:03}", vehicle_id=actor, predicate="collision_contribution",
                        value=answer["mechanism"], time_s=contact["time_s"], status="supported", method="reviewed_sequence",
                        evidence=refs, candidate_vehicle_ids=[actor, other],
                        basis_fact_ids=[*check["fact_ids"], contact["fact_id"]])
    return None


def crossing(before, after, a, b):
    a, b = np.asarray(a), np.asarray(b)
    edge = b - a
    squared = edge @ edge
    if squared == 0:
        raise ValueError("Stop line endpoints must differ")
    p, q = np.asarray(before)-a, np.asarray(after)-a
    first = edge[0]*p[1] - edge[1]*p[0]
    second = edge[0]*q[1] - edge[1]*q[0]
    if first >= 0 or second < 0:
        return None
    fraction = first/(first-second)
    point = p + fraction*(q-p)
    return float(fraction) if 0 <= (point @ edge)/squared <= 1 else None


def foot(row):
    x1, _, x2, y2 = row["bbox_xyxy"]
    return (x1 + x2)/2, y2


def hsv_light(crop, min_saturation=115):
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    hue, sat, bright = cv2.split(hsv)
    lit = (sat > min_saturation) & (bright > 135)
    counts = {
        "red": int((lit & ((hue <= 12) | (hue >= 165))).sum()),
        "yellow": int((lit & (hue >= 18) & (hue <= 35)).sum()),
        "green": int((lit & (hue >= 40) & (hue <= 95)).sum()),
    }
    ranked = sorted(counts, key=counts.get, reverse=True)
    first, second = ranked[:2]
    return first if counts[first] >= 4 and counts[first] > 2*counts[second] else "unknown"


def collect(case, views, frames, tracks, ids, annotate, output, vlm):
    by_frame = {f["frame_id"]: f for f in frames}
    evidence, facts = {}, []

    def capture(camera, index, *, marked=False, roi=None):
        key = f"E{len(evidence)+1:03}"
        path = f"evidence/{key}.jpg"
        source = by_frame[index]["paths"][camera]
        frame = image(ROOT / source)
        if marked:
            frame = annotate(camera, index, frame)
        if roi is not None:
            x1, y1, x2, y2 = roi
            h, w = frame.shape[:2]
            if not (0 <= x1 < x2 <= w and 0 <= y1 < y2 <= h):
                raise ValueError(f"Invalid signal ROI in {camera}: {roi}")
            frame = frame[y1:y2, x1:x2]
        write_image(output / path, frame)
        evidence[key] = dict(camera=camera, frame_id=index, time_s=by_frame[index]["time_s"],
                             source_frame_id=by_frame[index].get("sources", {}).get(camera, {}).get(
                                 "source_frame_id", source_frame_number(source)),
                             image_path=path, source=source, roi=roi, annotated=marked)
        return key

    def fact(predicate, value, vehicle, time, status, method, refs=(), **extra):
        facts.append(dict(fact_id=f"F{len(facts)+1:03}", predicate=predicate, value=value,
                          vehicle_id=vehicle, time_s=time, status=status, method=method,
                          evidence=list(refs), **extra))

    fixed = next(camera for camera, v in views.items() if v["kind"] == "fixed")
    for lane in case.get("stop_lines", []):
        for local, rows in tracks[fixed].items():
            if local is None:
                continue
            for before, after in zip(rows, rows[1:]):
                gap = after["frame_id"] - before["frame_id"]
                if gap > case.get("crossing_max_gap", 2):
                    continue
                fraction = crossing(foot(before), foot(after), *lane["points"])
                if fraction is None:
                    continue
                t = before["time_s"] + fraction*(after["time_s"]-before["time_s"])
                vehicle = ids.get((fixed, local), f"{fixed}:L{local}")
                refs = [capture(fixed, row["frame_id"], marked=True) for row in (before, after)]
                predicate = "intersection_entry" if lane.get("entry_proxy") else "stop_line_crossing"
                fact(predicate, "entered", vehicle, t, "supported", "directed_segment",
                     refs, lane=lane["id"], signal_id=lane["signal_id"],
                     time_interval_s=[before["time_s"], after["time_s"]])
                signal_votes, signal_refs, methods = [], [], set()
                for camera, region in lane.get("signal_regions", {}).items():
                    if camera not in views:
                        continue
                    # An adjacent dashcam's light is admissible only for an independently configured
                    # same signal head, not merely because the source camera can see a red light.
                    if region.get("same_signal_head") is not True:
                        continue
                    if region.get("requires_match"):
                        matched_rows = {r["frame_id"] for observed, points in tracks[camera].items()
                                        if ids.get((camera, observed)) == vehicle for r in points}
                        if not {before["frame_id"], after["frame_id"]} <= matched_rows:
                            continue
                    signal_ids = [capture(camera, row["frame_id"], roi=region["roi"])
                                  for row in (before, after)]
                    signal_refs.extend(signal_ids)
                    if region.get("method") == "hsv":
                        states = [hsv_light(image(output / evidence[k]["image_path"]),
                                            region.get("min_saturation", 115)) for k in signal_ids]
                        methods.add("hsv")
                    elif vlm:
                        answer = vlm("Inspect the same traffic signal at both times. Return JSON "
                                     '{"states":["red","red"]} with two states in frame order. '
                                     "Allowed: red, green, yellow, unknown. Use unknown when unclear.",
                                     {}, [output / evidence[k]["image_path"] for k in signal_ids])
                        states = answer.get("states", [])
                        methods.add("vlm")
                    else:
                        states = []
                    if isinstance(states, list) and len(states) == 2 and all(
                            state in ("red", "yellow", "green") for state in states):
                        signal_votes.extend(states)
                state = next(iter(set(signal_votes))) if len(set(signal_votes)) == 1 else "unknown"
                status = ("conflict" if len(set(signal_votes)) > 1 else
                          "supported" if state != "unknown" else "unknown")
                fact("signal_state_at_entry", state, vehicle, t, status, "+".join(sorted(methods)) or "unobserved",
                     signal_refs, lane=lane["id"], signal_id=lane["signal_id"],
                     time_interval_s=[before["time_s"], after["time_s"]],
                     direction=lane.get("direction", "unknown"),
                     exceptions_excluded=lane.get("exceptions_excluded", False))
                break

    for signal in case.get("context_signals", []):
        camera = signal["camera"]
        indices = signal["frames"]
        if camera not in views or not all(index in by_frame for index in indices):
            continue
        refs = [capture(camera, index, roi=signal["roi"]) for index in indices]
        states = [hsv_light(image(output / evidence[key]["image_path"])) for key in refs]
        state = states[0] if len(set(states)) == 1 else "unknown"
        fact("visible_signal_head", state, None, by_frame[indices[0]]["time_s"],
             "supported" if state != "unknown" else "unknown", "hsv_unbound_signal",
             refs, signal_id=signal["id"],
             time_interval_s=[by_frame[indices[0]]["time_s"], by_frame[indices[-1]]["time_s"]])

    # Image overlap generates review windows. It does not establish physical contact.
    overlap_candidates = []
    first_review, last_review = case.get("review_window", [frames[0]["frame_id"], frames[-1]["frame_id"]])
    for camera, items in tracks.items():
        observations = defaultdict(list)
        for local, rows in items.items():
            if local is not None:
                for row in rows:
                    observations[row["frame_id"]].append(row)
        for index, rows in observations.items():
            if not first_review <= index <= last_review:
                continue
            for a, b in combinations(rows, 2):
                aa, bb = np.array(a["bbox_xyxy"]), np.array(b["bbox_xyxy"])
                overlap = np.maximum(0, np.minimum(aa[2:], bb[2:])-np.maximum(aa[:2], bb[:2])).prod()
                if overlap:
                    score = overlap / min((aa[2:]-aa[:2]).prod(), (bb[2:]-bb[:2]).prod())
                    if score >= 0.12:
                        overlap_candidates.append((score, camera, index, a["local_id"], b["local_id"]))
    seen = set()
    reviews = []
    for score, camera, index, a, b in sorted(overlap_candidates, reverse=True):
        pair = sorted(ids.get((camera, n), f"{camera}:L{n}") for n in (a, b))
        key = tuple(pair)
        if key in seen or len(seen) >= 3:
            continue
        seen.add(key)
        nearby = (n for n, frame in by_frame.items() if camera in frame["paths"])
        indices = sorted(sorted(nearby, key=lambda n: abs(n-index))[:5])
        refs = [capture(camera, n, marked=True) for n in indices]
        value = "unknown"
        contact_index = index
        if vlm:
            answer = vlm("The detection boxes are overlays, not vehicle outlines. The two "
                         "vehicles may be at different depths or one may be occluded. Use "
                         "unknown unless the images visibly show new body deformation or an "
                         "unobstructed bumper-to-body impact with an immediate direction change. "
                         "Return JSON with contact (visible or unknown), frame_id (source frame "
                         "identifier from the supplied common frame order or null), cue (new_deformation, visible_impact_and_deflection, "
                         'or unknown), and vehicle_ids (the supplied two IDs in order). Example '
                         '{"contact":"unknown","frame_id":null,"cue":"unknown","vehicle_ids":'
                         f'{json.dumps(pair)}' + '}. ' + f"Displayed IDs in order: {pair}. Frame order: {indices}.",
                         {},
                         [output / evidence[k]["image_path"] for k in refs])
            reviews.append(dict(camera=camera, pair=pair, frames=indices, response=answer))
            reported = answer.get("frame_id")
            if (answer.get("contact") == "visible" and answer.get("vehicle_ids") == pair
                    and answer.get("cue") in ("new_deformation", "visible_impact_and_deflection")
                    and type(reported) is int and reported in indices):
                value = "visible"
                contact_index = reported
        fact("collision_contact", value, None, by_frame[contact_index]["time_s"],
             "supported" if value == "visible" else "unknown", "overlap_candidate_and_vlm",
             refs, candidate_vehicle_ids=pair, overlap_score=round(score, 3))
        contact = facts[-1]
        if value == "visible" and any(c["vehicle_id"] in pair for c in candidates(facts)):
            # Revisit the run-up to impact, including frames before the detection window.
            crosses = [f["time_s"] for f in facts if f["predicate"] == "stop_line_crossing"
                       and f["vehicle_id"] in pair and f["time_s"] < contact["time_s"]]
            if not crosses:
                continue
            before = [n for n in sorted(by_frame) if camera in by_frame[n]["paths"]
                      and min(crosses)-1 <= by_frame[n]["time_s"] < contact["time_s"]]
            if len(before) < 2:
                continue
            selected = [before[j] for j in np.linspace(0, len(before)-1, min(7,len(before)), dtype=int)]
            sequence = [capture(camera, n, marked=True) for n in selected] + [refs[indices.index(contact_index)]]
            result = vlm(SEQUENCE_PROMPT, {"pair": pair, "panels": sequence},
                         [output / evidence[e]["image_path"] for e in sequence])
            reviews.append(dict(pair=pair, sequence=sequence, response=result))
            causal = contribution_fact(facts, evidence, contact, result, sequence)
            if causal:
                facts.append(causal)
    if not seen:
        fact("collision_contact", "unknown", None, None, "unknown", "no_candidate_window")
    save(output / "visual_reviews.json", reviews)
    return {"schema_version": 1, "facts": facts, "evidence": evidence}
