"""Validate a temporal support rule without changing the deployed fusion defaults."""
from accident_benchmark import summary, with_error
from accident_fusion import from_pretrained
from ingest import ROOT, read_json, save


def support(windows, result):
    end = result["candidate"]["end_s"]
    nearby = [w["score"] for rows in windows.values() for w in rows
              if 0.4 < abs(w["end_s"] - end) <= 0.800001]
    return max([result["corroboration"] or 0, *nearby])


def experiment(rows, files, minimum):
    output = []
    for row in rows:
        key = row["case_id"]
        modes = row["consensus"]
        multi = modes["multi"]
        score = support(from_pretrained(read_json(ROOT / files[key]), row["fps"]), multi)
        reject = multi["detected"] and not modes["fixed"]["detected"] and score < minimum
        event = with_error(dict(multi, detected=multi["detected"] and not reject), row["reference"])
        output.append(dict(case_id=key, reference=row["reference"], support=score,
                           suppressed=reject, temporal=dict(multi=event)))
    return dict(metrics=summary(output, "temporal", "multi"),
                suppressed=[r["case_id"] for r in output if r["suppressed"]],
                cases=[dict(case_id=r["case_id"], support=r["support"],
                            detected=r["temporal"]["multi"]["detected"]) for r in output])


def run():
    folder = ROOT / "outputs/tangjiahao-expanded-benchmark"
    files = {r["case_id"]: r["score_file"] for r in
             read_json(ROOT / "benchmarks/tangjiahao_expanded_manifest.json")["cases"]}
    rows = read_json(folder / "benchmark.json")["cases"]
    val = [r for r in rows if r["cohort"] == "val_01"]
    test = [r for r in rows if r["cohort"] == "test_02"]
    assert len(val) == len(test) == 20
    assert not {r["scene"] for r in val}.intersection(r["scene"] for r in test)
    grid = [dict(minimum=t, **experiment(val, files, t)) for t in (0, .2, .4, .6, .8)]
    chosen = max(grid, key=lambda x: (x["metrics"]["accuracy"], x["metrics"]["recall"], -x["minimum"]))
    comparison = dict(validation=grid, chosen=chosen["minimum"],
                      test=experiment(test, files, chosen["minimum"]))
    save(folder / "temporal_check.json", comparison)
    for item in grid:
        print(item["minimum"], item["metrics"]["accuracy"], item["suppressed"])
    print("test", comparison["chosen"], comparison["test"]["metrics"], comparison["test"]["suppressed"])


if __name__ == "__main__":
    run()
