"""Score paired single/multi-view collision detection using held-out scene groups."""
import argparse
import csv
from collections import Counter
from itertools import product
from pathlib import Path
from statistics import mean, median

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from accident_events import fused_event
from ingest import ROOT, image, read_json, save, write_image

MODES = ("fixed", "multi")


def reference():
    path = ROOT/"data/ground_truth/official_accident_metadata.json"
    if not path.is_file():
        benchmark = read_json(ROOT/"benchmarks/comparison_pretrained3_q90.json")
        fields = ("scene", "collision", "end_frame", "official_agents", "actor_ids", "actor_types")
        return {row["case"]: {field:row[field] for field in fields} for row in benchmark["cases"]}
    meta = read_json(path)
    rows = {}
    for row in meta:
        lines = row["raw"].splitlines()
        fields = lines[0].split()
        present = int(fields[1]) >= 0 and int(fields[3]) >= 0
        rows[row["case"]] = {
            "scene": row["scenario"], "collision": present,
            "end_frame": int(fields[-1])-10,
            "official_agents": lines[1].partition(":")[2].split(),
            "actor_ids": [int(fields[1]), int(fields[3])],
            "actor_types": [fields[2], fields[4]],
        }
    return rows


def confusion(rows, mode, threshold=None):
    counts = Counter()
    for row in rows:
        prediction = row[mode]["collision"] if threshold is None else row[mode]["score"] >= threshold
        counts[("T" if prediction == row["collision"] else "F") + ("P" if prediction else "N")] += 1
    return counts


def metrics(c):
    def ratio(n, d):
        return n/d if d else None
    return dict(accuracy=ratio(c["TP"]+c["TN"], c.total()),
                precision=ratio(c["TP"], c["TP"]+c["FP"]),
                recall=ratio(c["TP"], c["TP"]+c["FN"]),
                specificity=ratio(c["TN"], c["TN"]+c["FP"]),
                f1=ratio(2*c["TP"], 2*c["TP"]+c["FP"]+c["FN"]))


def calibrate(rows, modes=MODES):
    """Choose a common operating point without seeing the test scene's variant labels."""
    candidates = sorted({r[m]["score"] for r in rows for m in modes})
    thresholds = [(a+b)/2 for a,b in zip(candidates,candidates[1:])] + [0, candidates[-1]+1e-6]
    def quality(t):
        measures = [metrics(confusion(rows, mode, t)) for mode in modes]
        balanced = mean((m["recall"]+m["specificity"])/2 for m in measures)
        return balanced, min(m["specificity"] for m in measures), t
    return max(thresholds, key=quality)


def auc(rows, mode):
    positive = [r[mode]["score"] for r in rows if r["collision"]]
    negative = [r[mode]["score"] for r in rows if not r["collision"]]
    return mean(1 if a>b else .5 if a==b else 0 for a,b in product(positive,negative))


def temporal_features(events):
    result = []
    for i,event in enumerate(events):
        if i < 4:
            continue
        neighborhood = events[max(1,i-3):i+3]
        earlier = events[max(1,i-13):max(2,i-3)]
        pair, impact, loom, shake, area = (max(e[k] for e in neighborhood)
                                          for k in ("pair","ego_impact","loom","shake","near_area"))
        typical = median(e["shake"] for e in earlier)
        novelty = max(0, shake-typical)
        values = [pair, impact, loom, shake, area, novelty, area*novelty,
                  pair*novelty, typical, float(event["camera"]=="roadside")]
        result.append((event, values))
    return result


def fit_windows(rows, features):
    x, y, weights = [], [], []
    for row in rows:
        by_camera = features[row["case"]]
        for cam, sequence in by_camera.items():
            owner = {"dash_a":"ego_behind", "dash_b":"other_behind"}.get(cam)
            for e,v in sequence:
                delta = row["end_frame"] - e["frame_id"]
                if row["collision"] and 5 <= delta <= 9:
                    continue
                target = int(row["collision"] and 0 <= delta < 5)
                x.append(v)
                y.append(target)
                weights.append(2.0 if target and owner in row["official_agents"] else 1.0)
    fitted = make_pipeline(StandardScaler(), LogisticRegression(C=.2,class_weight="balanced",max_iter=400))
    return fitted.fit(np.array(x),np.array(y),logisticregression__sample_weight=weights)


def window_winners(model, by_camera):
    winners = {}
    for camera, items in by_camera.items():
        probabilities = model.predict_proba([v for _,v in items])[:,1]
        i = int(np.argmax(probabilities))
        event = items[i][0]
        winners[camera] = dict(event, score=float(probabilities[i]),
                               cue="vehicle_pair" if event["pair"] > event["ego_impact"] else "onboard_approach")
    return {"fixed":winners["roadside"],"multi":max(winners.values(),key=lambda e:e["score"])}


def pretrained_winners(by_camera, use_temporal):
    series = {}
    for camera, events in by_camera.items():
        series[camera] = []
        for i, event in enumerate(events):
            raw = event["score"]
            if use_temporal:
                preceding = events[max(0,i-4):i]
                normal = median(e["score"] for e in preceding) if preceding else raw
                rise = max(0, raw-normal)
                score = raw*(.42 + .58*rise)
            else:
                score = raw
            series[camera].append(dict(event, raw_score=raw, score=score))
    fixed = max(series["roadside"],key=lambda row:row["score"])
    candidates = []
    for cam, events in series.items():
        for i, event in enumerate(events):
            second = max((rows[i]["score"] for other,rows in series.items() if other != cam), default=0)
            candidates.append(dict(event,score=event["score"] +
                                   (.30*min(second,event["score"]) if use_temporal else 0)))
    return fixed, max(candidates,key=lambda row:row["score"])


def run(output, subset=None, scoring="fused", negative_quantile=None):
    rows = []
    features = {}
    refs = reference()
    for key in subset or sorted(refs):
        path = output/key/("pretrained.json" if scoring.startswith("pretrained") else "events.json")
        if not path.is_file():
            raise FileNotFoundError(path)
        e = read_json(path)
        if scoring.startswith("pretrained"):
            allowed = ["roadside","dash_a","dash_b"]
            if scoring.startswith("pretrained5"):
                allowed.extend(("dash_ego","dash_other"))
                extra_path = output/key/"pretrained_extra.json"
                if extra_path.is_file():
                    extra = read_json(extra_path)
                    if extra["endpoints"] != e["endpoints"]:
                        raise ValueError(f"{key}: inconsistent pretrained window schedule")
                    e["views"].update(extra["views"])
                    e["seconds"].update(extra["seconds"])
            fixed, multi = pretrained_winners({camera:e["views"][camera] for camera in allowed},
                                             scoring.endswith("temporal"))
            rows.append(dict(case=key, **refs[key],fixed=fixed,multi=multi,
                         elapsed_s=sum(e["seconds"][camera] for camera in allowed),
                         camera_elapsed_s=e["seconds"]))
            continue
        if scoring == "learned":
            features[key] = {cam:temporal_features(events) for cam,events in e["events"].items()}
        fixed = fused_event({"roadside":e["events"]["roadside"]}) if scoring == "fused" else e["fixed"]
        multi = fused_event(e["events"]) if scoring == "fused" else e["multi"]
        rows.append(dict(case=key, **refs[key], fixed=fixed, multi=multi,
                         elapsed_s=e["elapsed_s"], camera_elapsed_s=e["camera_elapsed_s"]))
    thresholds = {}
    groups = set(row["scene"] for row in rows)
    for group in sorted(groups):
        train = [r for r in rows if r["scene"] != group]
        if scoring == "learned":
            model = fit_windows(train, features)
            calibrated = [dict(r, **window_winners(model,features[r["case"]])) for r in train]
            thresholds[group] = {m:calibrate(calibrated,(m,)) for m in MODES}
            for row in rows:
                if row["scene"] == group:
                    row.update(window_winners(model, features[row["case"]]))
        else:
            thresholds[group] = {m:calibrate(train,(m,)) for m in MODES}
            if negative_quantile is not None:
                thresholds[group] = {
                    mode:float(np.quantile([r[mode]["score"] for r in train if not r["collision"]],
                                           negative_quantile)) for mode in MODES
                }
    for row in rows:
        row["threshold"] = thresholds[row["scene"]]
        for mode in MODES:
            event = row[mode]
            event["collision"] = event["score"] >= row["threshold"][mode]
            event["terminal_frame_error_s"] = (
                abs(event["frame_id"]-row["end_frame"])/10
                if row["collision"] and event["collision"] else None)
    result = {}
    for mode in MODES:
        c = confusion(rows, mode)
        errors = [r[mode]["terminal_frame_error_s"] for r in rows
                  if r[mode]["terminal_frame_error_s"] is not None]
        result[mode] = {**c, **metrics(c), "auc": auc(rows, mode),
                        "localization_hits_0_5s": sum(e <= .5 for e in errors),
                        "localization_positive_total": sum(r["collision"] for r in rows),
                        "median_terminal_error_s": median(errors) if errors else None}
    gains = sum((r["fixed"]["collision"] != r["collision"]) and (r["multi"]["collision"] == r["collision"]) for r in rows)
    losses = sum((r["fixed"]["collision"] == r["collision"]) and (r["multi"]["collision"] != r["collision"]) for r in rows)
    suffix = "" if scoring == "learned" else f"_{scoring}"
    if negative_quantile is not None:
        suffix += f"_q{round(100*negative_quantile)}"
    save(output/f"comparison{suffix}.json", {"scoring": scoring, "n": len(rows), "scenes": len(groups), "summary": result,
         "negative_quantile":negative_quantile, "correctness_gains": gains, "correctness_losses": losses, "cases": rows})
    fields = ("case", "scene", "collision", "end_frame", "threshold",
              "fixed_pred", "fixed_score", "fixed_frame", "multi_pred", "multi_score",
              "multi_frame", "multi_camera", "fixed_terminal_error_s", "multi_terminal_error_s")
    with (output/f"comparison{suffix}.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(fields)
        for r in rows:
            a,b = r["fixed"],r["multi"]
            writer.writerow([r[k] for k in fields[:5]]+[a["collision"], round(a["score"],6),
              a["frame_id"],b["collision"],round(b["score"],6),b["frame_id"],b["camera"],
              a["terminal_frame_error_s"],b["terminal_frame_error_s"]])
    if scoring == "learned":
        for row in rows:
            path = output / row["case"]
            events = read_json(path/"events.json")
            for mode in MODES:
                event = row[mode]
                for f in events["frame_map"]:
                    if abs(f["frame_id"]-event["frame_id"]) > 3:
                        continue
                    for camera, source in f["paths"].items():
                        if mode == "fixed" and camera != "roadside":
                            continue
                        write_image(path/"candidate"/mode/camera/f"{f['frame_id']:06}.jpg", image(ROOT/source))
    print(result)
    print(f"correctness gains={gains}, losses={losses}, n={len(rows)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="*")
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--output", default="outputs/accident_benchmark")
    parser.add_argument("--scoring", choices=("initial","fused","learned","pretrained3","pretrained5",
                                             "pretrained3temporal","pretrained5temporal"),
                        default="learned")
    parser.add_argument("--negative-quantile", type=float, choices=[.75,.8,.85,.9,.95])
    args = parser.parse_args()
    if args.manifest:
        if args.cases:
            parser.error("select cases in the manifest")
        from accident_benchmark import run_manifest
        print(run_manifest(args.manifest, ROOT/args.output, args.negative_quantile))
        raise SystemExit
    if args.negative_quantile is not None and args.scoring == "learned":
        parser.error("negative-quantile requires a fixed scoring method")
    run(ROOT/args.output, args.cases or None, args.scoring, args.negative_quantile)
