"""Recompute the frozen benchmark and check the current dashboard."""
import json

from accident_fusion import from_pretrained, fuse_risks
from ingest import ROOT, read_json

BENCH = ROOT / "outputs/tangjiahao-expanded-benchmark"


def inventory():
    rows = read_json(BENCH / "benchmark.json")["cases"]
    cases = read_json(ROOT / "benchmarks/tangjiahao_expanded_manifest.json")["cases"]
    assert len(rows) == len(cases) == 80
    report = []
    for case, row in zip(cases, rows):
        key = case["case_id"]
        assert key == row["case_id"]
        scores = read_json(ROOT / case["score_file"])
        limits = {k: v["threshold"] for k, v in row["consensus"].items()}
        detection = fuse_risks(from_pretrained(scores, case["fps"]), "roadside", limits)
        detection["case_id"] = key
        for mode, result in detection["modes"].items():
            assert result == {k: v for k, v in row["consensus"][mode].items()
                              if k != "localization_error_s"}, key
        first, last = case["common_frames"]
        available = 0
        for camera in case["cameras"].values():
            folder = ROOT / "data/input" / key / camera / "rgb"
            for n in range(first, last+1):
                path = folder / f"{n:06}.jpg"
                if path.is_file() and path.stat().st_size:
                    available += 1
        expected = (last-first+1)*len(case["cameras"])
        ref = row["reference"].get("localization") or {}
        report.append(dict(case_id=key, archive=case["archive"], scene=case["scene"],
                           expected_rgb=expected, available_rgb=available, complete=available == expected,
                           reference=ref.get("kind"), score_match=True))
        report[-1]["detection"] = detection
    return report


def dashboard(report):
    from streamlit.testing.v1 import AppTest
    import dashboard_results as ui

    for item in report:
        key = item["case_id"]
        data = ui.case_data(key)
        assert ui.expanded_detection(ROOT, key)["modes"] == item["detection"]["modes"], key
        if data["provenance"].get("detection") != "团队输出":
            assert data["detection"]["modes"] == item["detection"]["modes"], key
        for row in ui.evidence_rows(data)[:2]:
            assert ui.evidence_index(data["frames"], row) is not None, key
    app = AppTest.from_file(str(ROOT / "dashboard.py"), default_timeout=30).run()
    assert not app.exception, app.exception
    assert app.selectbox[0].value == "case07"
    data = ui.case_data("case07")
    row = next(r for r in ui.evidence_rows(data) if r["id"] == "MULTI")
    index = ui.evidence_index(data["frames"], row)
    app.session_state["review_states"]["case07/multi/default"] = dict(
        camera=row["camera"], evidence="MULTI", index=index)
    app.run()
    assert not app.exception, app.exception
    preview = json.loads(app.get("component_instance")[0].proto.json_args)["payload"]
    assert preview["modes"] == data["detection"]["modes"]
    assert preview["active"] == "MULTI" and preview["camera"] == "dash_a"
    assert preview["frame"] == 72 and preview["time"] == 7.1
    assert len(preview["panels"]) == 3
    assert all(panel["image"] and panel["source"] == 72 for panel in preview["panels"].values())


if __name__ == "__main__":
    records = inventory()
    print("Complete RGB:", sum(r["complete"] for r in records))
    dashboard(records)
    print("Dashboard:", len(records), "matched, case07 evidence verified")
