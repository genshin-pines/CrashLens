"""Evaluate a paired Simple-TAD manifest with explicit calibration and references."""
import csv
from collections import Counter
from statistics import median
from time import perf_counter

import numpy as np

from accident_fusion import ISOLATED_DISCOUNT, MATCH_TOLERANCE_S, from_pretrained, fuse_risks
from ingest import ROOT, read_json, save

MODES = ("fixed", "multi")
POLICIES = ("consensus", "mv_max")
REFERENCE_KINDS = ("visible_event", "clip_end_proxy")


def score_case(case):
    start = perf_counter()
    data = read_json(ROOT / case["score_file"])
    series = from_pretrained(data, case["fps"])
    if set(series) != set(case["cameras"]):
        raise ValueError(f"{case['case_id']}: score views differ from the manifest")
    endpoints = data["endpoints"]
    first, last = case["common_frames"]
    if any([r["frame_id"] for r in rows] != endpoints for rows in data["views"].values()):
        raise ValueError(f"{case['case_id']}: incompatible model window schedules")
    if endpoints != sorted(set(range(first+15, last+1, case["stride_frames"])) | {last}):
        raise ValueError(f"{case['case_id']}: scores do not cover the declared interval")
    for key in ("fps", "stride_frames", "common_frames", "cameras"):
        if key in data and data[key] != case[key]:
            raise ValueError(f"{case['case_id']}: score metadata differs ({key})")
    ranked = fuse_risks(series, "roadside", dict(fixed=0.0, multi=0.0))
    if any(ranked["modes"][mode]["status"] != "ok" for mode in MODES):
        raise ValueError(f"{case['case_id']}: unavailable paired scores")
    max_view = max((row for windows in series.values() for row in windows),
                   key=lambda row: row["score"])
    return series, ranked, max_view, data["seconds"], perf_counter() - start


def export_csv(path, cases):
    fields = [
        "case_id", "scene", "cohort", "collision", "reference_kind", "reference_time_s",
        "policy", "mode", "detected", "score", "threshold", "camera", "start_s", "end_s",
        "source_start_frame_id", "source_end_frame_id", "localization_error_s", "inference_s",
    ]
    with path.open("w", newline="", encoding="utf-8-sig") as out:
        writer = csv.DictWriter(out, fieldnames=fields)
        writer.writeheader()
        for row in cases:
            reference = row["reference"].get("localization") or {}
            for policy in POLICIES:
                for mode, result in row[policy].items():
                    candidate = result["candidate"]
                    writer.writerow(dict(
                        case_id=row["case_id"], scene=row["scene"], cohort=row["cohort"],
                        collision=row["reference"]["collision"], reference_kind=reference.get("kind"),
                        reference_time_s=reference.get("time_s"), policy=policy, mode=mode,
                        detected=result["detected"], score=result["score"], threshold=result["threshold"],
                        localization_error_s=result["localization_error_s"],
                        inference_s=row["inference_s"][mode], **candidate,
                    ))


def summary(cases, policy, mode):
    counts = Counter()
    for row in cases:
        truth = row["reference"]["collision"]
        detected = row[policy][mode]["detected"]
        counts[("T" if truth == detected else "F") + ("P" if detected else "N")] += 1
    n = len(cases)
    positives = counts["TP"] + counts["FN"]
    positions = {}
    for kind in REFERENCE_KINDS:
        eligible = [row for row in cases if row["reference"]["collision"]
                    and (row["reference"].get("localization") or {}).get("kind") == kind]
        errors = [row[policy][mode]["localization_error_s"] for row in eligible
                  if row[policy][mode]["localization_error_s"] is not None]
        hits = sum(error <= 0.5 + 1e-8 for error in errors)
        positions[kind] = dict(
            hits_0_5s=hits, eligible=len(eligible), hit_rate=hits/len(eligible) if eligible else None,
            median_error_s=median(errors) if errors else None,
        )
    return dict(
        **{name: counts[name] for name in ("TP", "TN", "FP", "FN")}, n=n,
        accuracy=(counts["TP"]+counts["TN"])/n if n else None,
        recall=counts["TP"]/positives if positives else None, localization=positions,
    )


def with_error(result, ref):
    position = ref.get("localization")
    error = (abs(result["candidate"]["end_s"] - position["time_s"])
             if result["detected"] and ref["collision"] and position else None)
    return dict(result, localization_error_s=error)


def run_manifest(manifest_path, output, negative_quantile=None):
    manifest = read_json(manifest_path)
    references = read_json(manifest_path.parent / manifest["reference_file"])
    quantile = negative_quantile if negative_quantile is not None else manifest["negative_quantile"]
    inputs = manifest["cases"]
    cases = {case["case_id"]: case for case in inputs}
    if len(cases) != len(inputs) or set(cases) != set(references):
        raise ValueError("Case IDs must be unique and match the reference file")
    scored = {case_id: score_case(case) for case_id, case in cases.items()}
    rows = []
    for case_id, case in cases.items():
        ref = references[case_id]
        calibration = [other_id for other_id, other in cases.items()
                       if other["cohort"] == "mvp" and other["scene"] != case["scene"]
                       and not references[other_id]["collision"]]
        if not calibration:
            raise ValueError(f"{case_id}: no eligible calibration negatives")
        thresholds = {
            mode: float(np.quantile([scored[key][1]["modes"][mode]["score"] for key in calibration],
                                    quantile)) for mode in MODES
        }
        max_threshold = float(np.quantile([scored[key][2]["score"] for key in calibration], quantile))
        series, _, max_view, seconds, processing_s = scored[case_id]
        detection = fuse_risks(series, "roadside", thresholds)
        save(output/case_id/"detection.json", dict(detection, case_id=case_id))
        consensus = {mode: with_error(result, ref) for mode, result in detection["modes"].items()}
        max_score = max_view["score"]
        mv_max = dict(
            fixed=consensus["fixed"],
            multi=with_error(dict(status="ok", detected=max_score >= max_threshold,
                                  score=max_score, threshold=max_threshold,
                                  candidate={k: v for k, v in max_view.items() if k != "score"}), ref),
        )
        rows.append(dict(
            case_id=case_id, scene=case["scene"], cohort=case["cohort"], reference=ref,
            stride_frames=case["stride_frames"], window_frames=16, fps=case["fps"],
            common_frames=case["common_frames"], cameras=case["cameras"],
            calibration_cases=calibration, scoring_and_input_read_s=processing_s,
            camera_inference_s=seconds, inference_s=dict(fixed=seconds["roadside"], multi=sum(seconds.values())),
            consensus=consensus, mv_max=mv_max,
        ))
    groups = {"all": rows, **{cohort: [row for row in rows if row["cohort"] == cohort]
                            for cohort in sorted({row["cohort"] for row in rows})}}
    summaries = {}
    for group, members in groups.items():
        summaries[group] = {}
        for policy in POLICIES:
            outcome = {mode: summary(members, policy, mode) for mode in MODES}
            outcome["correctness_gains"] = []
            outcome["correctness_losses"] = []
            for row in members:
                truth = row["reference"]["collision"]
                fixed = row[policy]["fixed"]["detected"] == truth
                multi = row[policy]["multi"]["detected"] == truth
                if fixed != multi:
                    outcome["correctness_gains" if multi else "correctness_losses"].append(row["case_id"])
            summaries[group][policy] = outcome
    save(output/"benchmark.json", dict(
        schema_version=1, model="simpletad-dota-vit-s", negative_quantile=quantile,
        calibration="MVP negatives excluding the evaluated scene; per-method quantile",
        model_scores="See per-case score files in manifest",
        match_tolerance_s=MATCH_TOLERANCE_S, isolated_discount=ISOLATED_DISCOUNT,
        cases=rows, summaries=summaries,
    ))
    export_csv(output/"benchmark.csv", rows)
    return summaries
