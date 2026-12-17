"""Compare sync_views offsets with hidden-reference offsets."""
import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from time import perf_counter

from ingest import ROOT


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def frame_map_check(output, log, fps):
    path = output / "frame_map.json"
    if not path.is_file():
        return dict(frames=0, sources=0, time_consistent=False, unresolved_in_map=[], warnings=["frame_map.json missing"])
    frame_map = read_json(path)
    warnings = []
    checked = 0
    inconsistent = 0
    unresolved_in_map = set()
    for frame in frame_map.get("frames", []):
        for camera, source in frame.get("sources", {}).items():
            view = log.get("views", {}).get(camera)
            offset = None if view is None else view.get("offset_s")
            if offset is None:
                unresolved_in_map.add(camera)
                continue
            checked += 1
            if abs(source["local_time_s"] + offset - frame["time_s"]) > 0.5 / fps + 1e-6:
                inconsistent += 1
    if inconsistent:
        warnings.append(f"{inconsistent} source timestamps do not match local_time_s + offset_s")
    if unresolved_in_map:
        warnings.append("unresolved views found in frame_map: " + ", ".join(sorted(unresolved_in_map)))
    return dict(frames=len(frame_map.get("frames", [])), sources=checked,
                time_consistent=inconsistent == 0,
                unresolved_in_map=sorted(unresolved_in_map), warnings=warnings)


def evaluate_sample(reference_path, output, reference=None):
    is_batch = reference is not None
    reference = reference if reference is not None else read_json(reference_path)
    output = Path(output)
    log = read_json(output / "sync_log.json")
    fps = reference["fps"]
    rows = []
    statuses = Counter()
    for camera, true_offset in reference["true_offset_s"].items():
        view = log.get("views", {}).get(camera)
        status = "missing" if view is None else view.get("status", "missing")
        estimated = None if view is None else view.get("offset_s")
        error = None if estimated is None else estimated - true_offset
        error_frames = None if error is None else abs(error) * fps
        within = None if error_frames is None else error_frames <= 2 + 1e-6
        statuses[status] += 1
        rows.append(dict(
            sample_id=reference["sample_id"], camera=camera,
            true_offset_s=round(float(true_offset), 6),
            true_offset_frames=reference.get("true_offset_frames", {}).get(camera),
            estimated_offset_s=None if estimated is None else round(float(estimated), 6),
            status=status,
            method=None if view is None else view.get("method"),
            reason=None if view is None else view.get("reason"),
            error_s=None if error is None else round(float(error), 6),
            error_frames=None if error_frames is None else round(float(error_frames), 6),
            within_2_frames=within,
            evidence_count=None if view is None else view.get("evidence_count")))
    warnings = []
    frame_check = frame_map_check(output, log, fps)
    if frame_check["time_consistent"] is False:
        warnings.extend(frame_check["warnings"])
    auto_status = [row for row in rows if row["status"] == "estimated"]
    auto_correct = [row for row in auto_status if row["within_2_frames"]]
    summary = dict(
        reference=statuses.get("reference", 0),
        auto_estimated=len(auto_status),
        auto_within_2_frames=len(auto_correct),
        unresolved=statuses.get("unresolved", 0),
        manual=statuses.get("manual", 0),
        missing=statuses.get("missing", 0),
        sample_has_auto_positive=bool(auto_correct),
        sample_all_resolved=statuses.get("unresolved", 0) == 0 and statuses.get("missing", 0) == 0)
    try:
        output_label = output.resolve().relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        output_label = str(output)
    return dict(
        sample_id=reference["sample_id"],
        case_id=reference.get("source_case"),
        profile=reference.get("profile"),
        reference=reference_path.name if reference_path else None,
        output=output_label,
        fps=fps,
        views=rows,
        summary=summary,
        frame_map=frame_check,
        warnings=warnings)


def write_report(report, json_path, csv_path):
    json_path = Path(json_path)
    csv_path = Path(csv_path)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    rows = report["views"] if isinstance(report, dict) and "views" in report else [
        row for sample in report["samples"] for row in sample["views"]]
    fields = ["sample_id", "camera", "true_offset_s", "true_offset_frames", "estimated_offset_s",
              "status", "method", "reason", "error_s", "error_frames", "within_2_frames",
              "evidence_count"]
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    return json_path, csv_path


def batch(reference_dir, outputs_root, report_path=None):
    paths = sorted(Path(reference_dir).glob("*.json"))
    samples = []
    for path in paths:
        reference = read_json(path)
        subdir = reference.get("output_subdir", reference["sample_id"])
        output = Path(outputs_root) / reference["source_case"] / subdir
        samples.append(evaluate_sample(path, output, reference))
    totals = Counter()
    for sample in samples:
        for key in ("auto_estimated", "auto_within_2_frames", "unresolved", "manual", "reference"):
            totals[key] += sample["summary"].get(key, 0)
    report = dict(samples=samples,
                  summary=dict(samples=len(samples), **totals,
                               samples_with_auto_positive=sum(
                                   1 for sample in samples
                                   if sample["summary"]["sample_has_auto_positive"]),
                               samples_all_resolved=sum(
                                   1 for sample in samples
                                   if sample["summary"]["sample_all_resolved"])))
    if report_path is None:
        report_path = Path(outputs_root) / "sync_eval.json"
    json_path, csv_path = write_report(report, report_path,
                                       Path(report_path).with_suffix(".csv"))
    return report, json_path, csv_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", help="Single reference JSON")
    parser.add_argument("--output", help="Sync output directory for a single reference")
    parser.add_argument("--samples", help="Directory with reference JSON files for batch mode")
    parser.add_argument("--outputs-root", default=str(ROOT / "outputs" / "team"),
                        help="Root containing <case_id>/<output_subdir> for batch mode")
    parser.add_argument("--report", help="JSON report path (batch default: <outputs-root>/sync_eval.json)")
    args = parser.parse_args()
    report_arg = args.report
    if report_arg and not Path(report_arg).is_absolute():
        report_arg = str(ROOT / report_arg)
    if args.reference:
        if not args.output:
            parser.error("--output is required with --reference")
        reference_path = Path(args.reference)
        if not reference_path.is_absolute():
            reference_path = ROOT / reference_path
        output = Path(args.output)
        if not output.is_absolute():
            output = ROOT / output
        result = evaluate_sample(reference_path, output)
        if report_arg:
            write_report(result, report_arg, Path(report_arg).with_suffix(".csv"))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    if args.samples:
        samples_dir = Path(args.samples)
        if not samples_dir.is_absolute():
            samples_dir = ROOT / samples_dir
        outputs_root = Path(args.outputs_root)
        if not outputs_root.is_absolute():
            outputs_root = ROOT / outputs_root
        report, json_path, csv_path = batch(samples_dir, outputs_root, report_arg)
        print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
        print(f"wrote {json_path}")
        print(f"wrote {csv_path}")
        return
    parser.error("Use --reference with --output, or --samples for batch mode")


if __name__ == "__main__":
    main()
