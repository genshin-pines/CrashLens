import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import shutil
import tempfile
from time import perf_counter

import cv2

from decide import decide, make_report_model, make_vlm
from facts import collect
from ingest import ROOT, image, read_json, save, synchronized, write_image
from match import associate, describe
from track import track


def run(case_id, mode, use_models, reuse_tracks=False, text_only=False):
    start = perf_counter()
    case = read_json(ROOT / "cases.json")[case_id]
    views, frames = synchronized(case, mode)
    output = ROOT / "outputs" / case_id / mode
    output.mkdir(parents=True, exist_ok=True)
    frame_map = dict(schema_version=1, fps=case["fps"], frames=frames)
    tracks = {camera: defaultdict(list) for camera in views}
    track_path = output / "tracks.jsonl"
    if reuse_tracks:
        if not (output / "run_metrics.json").is_file() or dict({"schema_version": 1}, **read_json(output / "frame_map.json")) != frame_map:
            raise ValueError("Track reuse requires a completed run with the same input frame map")
        with track_path.open(encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line)
                tracks[row["camera_id"]][row["local_id"]].append(row)
    else:
        completed = output / "run_metrics.json"
        completed.unlink(missing_ok=True)
        save(output / "frame_map.json", frame_map)
        with track_path.open("w", encoding="utf-8") as stream:
            for camera in views:
                print(f"{case_id}/{mode}: tracking {camera} ({len(frames)} frames)", flush=True)
                tracks[camera] = track(camera, frames, case)
                for rows in tracks[camera].values():
                    for row in rows:
                        stream.write(json.dumps(row) + "\n")

    profiles = describe(tracks, frames, output) if mode == "multi" else {}
    params = case.get("match", {})
    ids, matches = associate(profiles, views, params.get("similarity", .75),
                             params.get("margin", .05), params.get("max_gap_frames", 10),
                             reconnect=params.get("reconnect", True),
                             reconnect_threshold=params.get("reconnect_threshold", .75),
                             reconnect_max_gap=params.get("reconnect_max_gap_frames"),
                             margin_fixed_dash=params.get("margin_fixed_dash", .13))
    save(output / "matches.json", matches)

    report, bundle = finish_analysis(case, views, frames, tracks, ids, output, use_models, text_only)
    counts = {camera: dict(rows=sum(map(len, items.values())), tracks=len(items)-(None in items),
                          missing_id=len(items.get(None, []))) for camera, items in tracks.items()}
    metrics = dict(case=case_id, mode=mode, shared_frames=len(frames), cameras=counts,
                   matched_groups=len(matches["matches"]), facts=len(bundle["facts"]),
                   report_status=report["status"], track_cache=reuse_tracks,
                   elapsed_s=round(perf_counter()-start, 2))
    save(output / "run_metrics.json", metrics)
    print(json.dumps(metrics, ensure_ascii=True))



def finish_analysis(case, views, frames, tracks, ids, output, use_models, text_only):
    indexed = defaultdict(list)
    for cam, items in tracks.items():
        for local, rows in items.items():
            for row in rows:
                indexed[cam, row["frame_id"]].append((local, row))

    source_ids = {f["frame_id"]: f.get("sources", {}) for f in frames}

    def annotate(camera, index, frame):
        for local, row in indexed[camera, index]:
            match = ids.get((camera, local))
            label = f"L{local}" if local is not None else "no track"
            color = (30,230,40) if match else (30,200,230)
            x1, y1, x2, y2 = map(int, row["bbox_xyxy"])
            cv2.rectangle(frame, (x1,y1), (x2,y2), color, 2)
            cv2.putText(frame, f"{label} {match or ''}", (x1,max(15,y1-5)),
                        cv2.FONT_HERSHEY_SIMPLEX, .55, color, 2)
        if views[camera]["kind"] == "fixed":
            for line in case.get("stop_lines", []):
                cv2.arrowedLine(frame, *map(tuple, line["points"]), (255,220,50), 2)
        source_id = source_ids[index].get(camera, {}).get("source_frame_id", index)
        cv2.putText(frame, f"{camera} | source frame {source_id}", (16,28),
                    cv2.FONT_HERSHEY_SIMPLEX, .75, (50,240,255), 2)
        return frame

    (output / "annotated").mkdir(exist_ok=True)
    for camera in views:
        first = image(ROOT / frames[0]["paths"][camera])
        height, width = first.shape[:2]
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp) / "video.mp4"
            writer = cv2.VideoWriter(str(temp), cv2.VideoWriter_fourcc(*"mp4v"),
                                     case["fps"], (width,height))
            if not writer.isOpened():
                writer.release()
                raise RuntimeError("Cannot create annotated MP4")
            try:
                last = frames[0]["frame_id"] - 1
                for f in frames:
                    n = f["frame_id"]
                    for missing in range(last + 1, n):
                        blank = first.copy()
                        blank[:] = 0
                        cv2.putText(blank, f"Missing shared source frame {missing}", (16,28),
                                    cv2.FONT_HERSHEY_SIMPLEX, .75, (50,240,255), 2)
                        writer.write(blank)
                    marked = annotate(camera, n, image(ROOT / f["paths"][camera]))
                    writer.write(marked)
                    last = n
                    if n == frames[0]["frame_id"] or n == frames[-1]["frame_id"] or n % 10 == 0:
                        write_image(output / "annotated" / camera / f"{n:06}.jpg", marked)
            finally:
                writer.release()
            shutil.copyfile(temp, output / "annotated" / f"{camera}.mp4")

    errors = []
    vlm = make_vlm(errors) if use_models and not text_only else None
    if not use_models:
        errors.append("VLM disabled for offline verification")
    bundle = collect(case, views, frames, tracks, ids, annotate, output, vlm)
    save(output / "facts.json", bundle)
    report_model, model_name = make_report_model(vlm, errors) if use_models else (None, None)
    report = decide(bundle, read_json(ROOT / "rules.json"), output, report_model, errors, model_name)
    save(output / "report.json", report)
    return report, bundle


def run_team(manifest, output, use_models, text_only):
    # Publish only after all stages succeed. Keep sibling report routes intact.
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".analysis-") as tmp:
        staging = Path(tmp)
        _build_team(manifest, staging, use_models, text_only)
        output.mkdir(exist_ok=True)
        for path in staging.iterdir():
            if path.is_dir():
                shutil.copytree(path, output / path.name, dirs_exist_ok=True)
            else:
                path.replace(output / path.name)


def _build_team(manifest, output, use_models, text_only):
    from sync_views import align
    from accident_fusion import DEFAULT_THRESHOLDS, fuse_risks
    from accident_pretrained import model, preprocess, risk_score

    if manifest["fps"] != 10:
        raise ValueError("Integrated Simple-TAD requires 10 Hz input")
    started = perf_counter()
    summary = align(manifest, output)
    frames = read_json(output / "frame_map.json")["frames"]
    cameras = summary["resolved_views"]
    if len(frames) < 16 or any(set(frame["paths"]) != set(cameras) for frame in frames):
        raise ValueError("Need at least 16 complete aligned frames")
    compiled = model()
    series = {}
    for camera in cameras:
        video = preprocess(image(ROOT / f["paths"][camera]) for f in frames)
        rows = []
        for end in sorted(set(range(16, len(frames)+1, 8)) | {len(frames)}):
            first, last = frames[end-16], frames[end-1]
            rows.append(dict(camera=camera, start_s=first["time_s"], end_s=last["time_s"],
                             source_start_frame_id=first["sources"][camera]["source_frame_id"],
                             source_end_frame_id=last["sources"][camera]["source_frame_id"],
                             score=risk_score(compiled, video[:, end-16:end])))
        series[camera] = rows
    limits = manifest.get("thresholds", DEFAULT_THRESHOLDS)
    detection = fuse_risks(series, manifest["baseline_camera"], limits)
    detection["case_id"] = manifest["case_id"]
    save(output / "detection.json", detection)
    tracks = {camera: defaultdict(list) for camera in cameras}
    with (output / "tracks.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            tracks[row["camera_id"]][row["local_id"]].append(row)
    matches = read_json(output / "matches.json")["matches"]
    ids = {(m["camera"], m["local_id"]): group["global_id"]
           for group in matches for m in group["members"]}
    views = {cam: manifest["views"][cam] for cam in cameras}
    # Absolute frame annotations only apply to the original synchronized clip.
    case = {"fps": 10}
    if manifest.get("mode") == "synchronized":
        case.update(read_json(ROOT / "cases.json").get(manifest["case_id"], {}))
    case.update(manifest.get("geometry", {}))
    report, bundle = finish_analysis(case, views, frames, tracks, ids, output, use_models, text_only)
    summary["sync_elapsed_s"] = summary["elapsed_s"]
    summary["elapsed_s"] = round(perf_counter() - started, 3)
    summary["facts"] = len(bundle["facts"])
    summary["report_status"] = report["status"]
    save(output / "run_metrics.json", summary)
    print(json.dumps(summary))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--case")
    inputs.add_argument("--team-manifest", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--mode", default="multi", choices=("fixed", "multi"))
    parser.add_argument("--no-vlm", action="store_true")
    parser.add_argument("--text-only", action="store_true", help="Use DeepSeek reports without sending any frames")
    parser.add_argument("--reuse-tracks", action="store_true")
    args = parser.parse_args()
    if args.team_manifest:
        manifest = read_json(args.team_manifest)
        if not re.fullmatch(r"case[0-9]+", manifest["case_id"]) or args.mode != "multi" or args.reuse_tracks:
            parser.error("Team analysis requires a neutral case ID, multi mode and fresh tracks")
        target = args.output or ROOT / "outputs/team" / manifest["case_id"] / "multi"
        run_team(manifest, target, not args.no_vlm, args.text_only)
        raise SystemExit
    if args.output:
        parser.error("--output requires --team-manifest")
    if not re.fullmatch(r"case\d+", args.case):
        parser.error("Expected a neutral case ID, such as case01")
    run(args.case, args.mode, not args.no_vlm, args.reuse_tracks, args.text_only)
