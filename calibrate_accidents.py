"""Calibrate Simple-TAD thresholds on DeepAccident validation scenes."""
import argparse
import csv
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from accident_benchmark import MODES, score_case, summary, with_error
from accident_fusion import ISOLATED_DISCOUNT, fuse_risks
from ingest import read_json, save

DISCOUNTS = (ISOLATED_DISCOUNT, 0.0, 0.3, 0.5)
VALIDATION = "val_01"
TEST = "test_02"


def operating_point(scores, labels, preferred):
    """Choose a threshold by balanced accuracy, then specificity."""
    values = sorted(set(scores))
    thresholds = [values[0], *((a + b) / 2 for a, b in zip(values, values[1:])),
                  float(np.nextafter(values[-1], np.inf)), preferred]
    positives = sum(labels)
    negatives = len(labels) - positives
    if not positives or not negatives:
        raise ValueError("Calibration needs both accident and normal cases")

    def quality(threshold):
        recall = sum(label and value >= threshold for value, label in zip(scores, labels)) / positives
        specificity = sum(not label and value < threshold for value, label in zip(scores, labels)) / negatives
        return (recall + specificity) / 2, specificity, -abs(threshold - preferred)

    threshold = max(thresholds, key=quality)
    balanced, specificity, _ = quality(threshold)
    return threshold, balanced, specificity


def calibrate(series, labels, frozen):
    candidates = []
    for discount in DISCOUNTS:
        scores = [fuse_risks(windows, "roadside", dict.fromkeys(MODES, 0.0),
                             isolated_discount=discount)["modes"] for windows in series]
        fits = {mode: operating_point([row[mode]["score"] for row in scores], labels, frozen[mode])
                for mode in MODES}
        candidates.append(dict(
            isolated_discount=discount,
            thresholds={mode: fits[mode][0] for mode in MODES},
            validation_balanced_accuracy={mode: fits[mode][1] for mode in MODES},
            validation_specificity={mode: fits[mode][2] for mode in MODES},
        ))
    selected = max(candidates, key=lambda row: (
        row["validation_balanced_accuracy"]["multi"], row["validation_specificity"]["multi"],
        -abs(row["isolated_discount"] - ISOLATED_DISCOUNT),
    ))
    return selected, candidates


def agreement_features(windows, ranked):
    times = {}
    for items in windows.values():
        for row in items:
            times.setdefault(round(row["end_s"], 6), []).append(row["score"])
    simultaneous_peak = max(sorted(scores)[-2] for scores in times.values() if len(scores) > 1)
    return [ranked["fixed"]["score"], ranked["multi"]["raw_score"],
            ranked["multi"]["score"], simultaneous_peak]


def train_agreement_model(cases, references):
    features = []
    labels = []
    for case in cases:
        windows, ranked, _, _, _ = score_case(case)
        features.append(agreement_features(windows, ranked["modes"]))
        labels.append(references[case["case_id"]]["collision"])
    model = make_pipeline(StandardScaler(), LogisticRegression(class_weight="balanced", C=1.0))
    return model.fit(features, labels)


def run(manifest_path, out):
    manifest = read_json(manifest_path)
    references = read_json(manifest_path.parent / manifest["reference_file"])
    cohorts = {key: [case for case in manifest["cases"] if case["cohort"] == key]
               for key in ("mvp", VALIDATION, TEST)}
    if not all(cohorts.values()):
        raise ValueError("The manifest needs MVP, val_01 and test_02 cases")
    scenes = {key: {case["scene"] for case in cases} for key, cases in cohorts.items()}
    if scenes[VALIDATION] & (scenes[TEST] | scenes["mvp"]) or scenes[TEST] & scenes["mvp"]:
        raise ValueError("The calibration and test scenario IDs must be distinct")
    historical = [score_case(case)[1]["modes"] for case in cohorts["mvp"]
                  if not references[case["case_id"]]["collision"]]
    frozen = {mode: float(np.quantile([row[mode]["score"] for row in historical],
                                      manifest["negative_quantile"])) for mode in MODES}

    validation = cohorts[VALIDATION]
    validation_series = [score_case(case)[0] for case in validation]
    selected, candidates = calibrate(
        validation_series, [references[case["case_id"]]["collision"] for case in validation], frozen,
    )
    settings = {"frozen": dict(thresholds=frozen, isolated_discount=ISOLATED_DISCOUNT),
                "calibrated": selected}
    development = [case for case in manifest["cases"] if case["cohort"] in ("mvp", "test_01", VALIDATION)]
    if any(case["scene"] in scenes[TEST] for case in development):
        raise ValueError("The agreement model excludes all test_02 scenario IDs")
    agreement = train_agreement_model(development, references)
    settings["learned"] = dict(
        thresholds=dict(fixed=selected["thresholds"]["fixed"], multi=0.5),
        training_cohorts=["mvp", "test_01", VALIDATION],
        training_case_ids=[case["case_id"] for case in development],
        features=["roadside_peak", "winner_raw_score", "winner_consensus_score", "simultaneous_second_peak"],
        coefficients=agreement[-1].coef_[0].tolist(),
        intercept=float(agreement[-1].intercept_[0]),
        feature_means=agreement[0].mean_.tolist(),
        feature_scales=agreement[0].scale_.tolist(),
    )
    metrics = {}
    records = []
    for cohort, cases, series in (
        (VALIDATION, validation, validation_series),
        (TEST, cohorts[TEST], None),
    ):
        if series is None:
            series = [score_case(case)[0] for case in cases]
        results = []
        for case, windows in zip(cases, series):
            case_id = case["case_id"]
            ref = references[case_id]
            row = dict(case_id=case_id, scene=case["scene"], cohort=cohort, reference=ref)
            for policy in ("frozen", "calibrated"):
                config = settings[policy]
                raw = fuse_risks(windows, "roadside", config["thresholds"],
                                 isolated_discount=config["isolated_discount"])
                row[policy] = {mode: with_error(item, ref) for mode, item in raw["modes"].items()}
            if cohort == TEST:
                ranked = row["calibrated"]
                probability = float(agreement.predict_proba([agreement_features(windows, ranked)])[0, 1])
                multi = dict(ranked["multi"], score=probability, threshold=0.5,
                             detected=probability >= 0.5)
                row["learned"] = dict(fixed=ranked["fixed"], multi=with_error(multi, ref))
            results.append(row)
        metrics[cohort] = {policy: {mode: summary(results, policy, mode) for mode in MODES}
                           for policy in results[0] if policy in settings}
        records.extend(results)
    save(out/"calibration.json", dict(
        schema_version=1, validation_cohort=VALIDATION, test_cohort=TEST,
        criterion="balanced accuracy, then specificity on validation clips",
        settings=settings, candidates=candidates, metrics=metrics, cases=records,
    ))
    with (out/"calibration.csv").open("w", encoding="utf-8-sig", newline="") as file:
        columns = ["case_id", "scene", "cohort", "collision", "policy", "mode", "detected",
                   "score", "threshold", "camera", "source_start_frame_id", "source_end_frame_id"]
        writer = csv.DictWriter(file, fieldnames=columns)
        writer.writeheader()
        for row in records:
            for policy in (key for key in settings if key in row):
                for mode in MODES:
                    result = row[policy][mode]
                    candidate = result["candidate"]
                    writer.writerow(dict(
                        case_id=row["case_id"], scene=row["scene"], cohort=row["cohort"],
                        collision=row["reference"]["collision"], policy=policy, mode=mode,
                        detected=result["detected"], score=result["score"], threshold=result["threshold"],
                        camera=candidate["camera"], source_start_frame_id=candidate["source_start_frame_id"],
                        source_end_frame_id=candidate["source_end_frame_id"],
                    ))
    return metrics


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(run(args.manifest, args.output))
