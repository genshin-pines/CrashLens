"""Audit the frozen 80 clips and test the dashboard branch in a temporary directory."""
import csv
import json
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from accident_fusion import from_pretrained, fuse_risks
from ingest import ROOT, read_json, save

UI = "e55f88992f36817d89992fe1f3fb3dc346ee59f3"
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
        save(BENCH / key / "detection.json", detection)
    with (BENCH / "availability.csv").open("w", newline="", encoding="utf-8-sig") as out:
        writer = csv.DictWriter(out, fieldnames=list(report[0]))
        writer.writeheader()
        writer.writerows(report)
    return report


def dashboard(folder, report):
    from streamlit.testing.v1 import AppTest
    archive = folder / "dashboard.zip"
    subprocess.run(["git", "archive", "-o", str(archive), UI, "dashboard_results.py",
                    "dashboard.py", "dashboard_video.py", "dashboard_ui"], cwd=ROOT, check=True)
    with ZipFile(archive) as snapshot:
        snapshot.extractall(folder)
    sys.path.insert(0, str(folder))
    import dashboard_results as ui
    for row in report:
        key = row["case_id"]
        source = BENCH / key / "detection.json"
        dest = folder / "outputs/tangjiahao-benchmark" / key / source.name
        dest.parent.mkdir(parents=True)
        shutil.copyfile(source, dest)
    events = Path("outputs/accident_benchmark/case07/events.json")
    (folder / events).parent.mkdir(parents=True)
    shutil.copyfile(ROOT / events, folder / events)
    for frame in read_json(ROOT / events)["frame_map"]:
        for path in frame["paths"].values():
            target = (folder / path).resolve()
            assert target.is_relative_to(folder)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / path, target)
    assert len(ui.inventory()) == len(report)
    for key in ui.inventory():
        data = ui.case_data(key)
        assert data["detection"] == read_json(BENCH / key / "detection.json"), key
        assert len(ui.evidence_rows(data)) == 2
    app = AppTest.from_file(str(folder / "dashboard.py"), default_timeout=30).run()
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
    save(BENCH / "dashboard_check.json", dict(
        dashboard_commit=UI, matching_cases=len(report), case_id="case07",
        selected=row, modes=preview["modes"], image_panels=list(preview["panels"]),
        source_frame_id=preview["frame"], scope="Streamlit AppTest, component payload only"))


if __name__ == "__main__":
    records = inventory()
    print("Complete RGB:", sum(r["complete"] for r in records))
    with TemporaryDirectory() as tmp:
        dashboard(Path(tmp).resolve(), records)
    print("Dashboard:", len(records), "matched, case07 evidence verified")
