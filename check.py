import argparse
from itertools import combinations

from decide import candidates, valid
from ingest import ROOT, read_json


def pair(a, b):
    return tuple(sorted((tuple(a), tuple(b))))


def evaluate(case_id):
    case = read_json(ROOT / "cases.json")[case_id]
    reference_path = ROOT / "data" / "ground_truth" / f"{case_id}.json"
    output = ROOT / "outputs" / case_id
    if not reference_path.exists():
        print(f"{case_id}: independent reference unavailable")
    else:
        reference = read_json(reference_path)
        evaluate_matches(case_id, case, reference, output)
    for mode in ("fixed", "multi"):
        mode_dir = output / mode
        if not (mode_dir / "facts.json").exists():
            print(f"{mode}: missing outputs")
            continue
        data = read_json(mode_dir / "facts.json")
        report = read_json(mode_dir / "report.json")
        facts, evidence = data["facts"], data["evidence"]
        frame_map = {f["frame_id"]: f for f in read_json(mode_dir / "frame_map.json")["frames"]}
        for item in evidence.values():
            frame = frame_map[item["frame_id"]]
            assert frame["paths"][item["camera"]] == item["source"]
            assert frame["time_s"] == item["time_s"]
            assert (mode_dir / item["image_path"]).is_file() and (ROOT / item["source"]).is_file()
            if mode == "fixed":
                assert case["views"][item["camera"]]["kind"] == "fixed"
        if report["status"] == "model_validated":
            possible = {f["vehicle_id"] for f in facts if f["vehicle_id"]} | {
                v for f in facts for v in f.get("candidate_vehicle_ids", [])}
            assert valid(report, facts, evidence, read_json(ROOT / "rules.json"), possible,
                         candidates(facts)), "Report does not pass the current schema and evidence checks"
        print(f"{mode}: {report['status']}; {len(facts)} facts; {len(evidence)} evidence images")


def evaluate_matches(case_id, case, reference, output):
    expected = {pair(*item) for item in reference["pairs"]}
    excluded = {pair(*item) for item in reference.get("excluded_pairs", [])}
    result = read_json(output / "multi" / "matches.json")
    predicted = set()
    for group in result["matches"]:
        keys = [(m["camera"], m["local_id"]) for m in group["members"]]
        predicted |= {pair(a, b) for a, b in combinations(keys, 2) if a[0] != b[0]}
    for kinds in (("dashcam", "fixed"), ("dashcam", "dashcam")):
        def relevant(item):
            return tuple(sorted(case["views"][k[0]]["kind"] for k in item)) == kinds
        gt, negative, found = [set(filter(relevant, items)) for items in (expected, excluded, predicted)]
        tp, fp, fn = len(gt & found), len(negative & found), len(gt - found)
        unknown = len(found - gt - negative)
        if reference.get("exhaustive"):
            fp += unknown
            unknown = 0
        print(f"{case_id} {kinds}: TP={tp} FP={fp} FN={fn} unreviewed={unknown}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", required=True, choices=read_json(ROOT / "cases.json"))
    evaluate(parser.parse_args().case)
