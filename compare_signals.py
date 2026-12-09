"""Score fixed and multi signal-color outputs against independent event labels."""
import argparse
from collections import Counter

from ingest import ROOT, read_json


def score(case_id, mode, expected):
    bundle = read_json(ROOT / "outputs" / case_id / mode / "facts.json")
    predictions = []
    for item in bundle["facts"]:
        if item["predicate"] != "signal_state_at_entry" or item["lane"] != expected["lane"]:
            continue
        source_interval = item["time_interval_s"]
        lo, hi = expected["time_interval_s"]
        if source_interval[0] <= hi and source_interval[1] >= lo:
            predictions.append(item)
    supported = {p["value"] for p in predictions if p["status"] == "supported"}
    if not supported:
        return "unknown", "unknown"
    if supported != {expected["color"]}:
        return "wrong", ",".join(sorted(supported))
    return "correct", expected["color"]


def compare(cases):
    totals = {mode: Counter() for mode in ("fixed", "multi")}
    print("case,lane,reference,fixed,fixed_status,multi,multi_status")
    for case_id in cases:
        reference = read_json(ROOT / "data" / "ground_truth" / f"{case_id}.json")
        for event in reference["signal_checks"]:
            fields = [case_id, event["lane"], event["color"]]
            for mode in totals:
                status, value = score(case_id, mode, event)
                totals[mode][status] += 1
                fields.extend((value, status))
            print(",".join(fields))
    for mode, result in totals.items():
        total = result.total()
        resolved = result["correct"] + result["wrong"]
        accuracy = f"{result['correct'] / total:.1%}" if total else "N/A"
        resolved_accuracy = f"{result['correct'] / resolved:.1%}" if resolved else "N/A"
        print(f"{mode}: n={total}, correct={result['correct']}, wrong={result['wrong']}, "
              f"unknown={result['unknown']}, correct/total={accuracy}, "
              f"correct/resolved={resolved_accuracy}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="+", choices=read_json(ROOT / "cases.json"))
    compare(parser.parse_args().cases)
