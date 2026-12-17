"""Prepare identical, traceable image panels for both report routes."""
from collections import defaultdict
import hashlib
import json

import cv2
import numpy as np

from facts import crossing, source_frame_number
from ingest import ROOT, image, read_json, write_image


def report_image(path):
    try:
        frame = image(path)
    except (cv2.error, ValueError) as exc:
        raise ValueError(f"invalid_image: {path}") from exc
    if frame is None:
        raise ValueError(f"invalid_image: {path}")
    return frame


def prepare(spec, mode, folder):
    case_id = spec["case_id"]
    config = read_json(ROOT / "cases.json")[case_id]
    legacy = ROOT / "outputs" / case_id / mode
    lane = next(item for item in config["stop_lines"] if item["id"] == spec["lane"])
    frames = {f["frame_id"]: f for f in read_json(legacy / "frame_map.json")["frames"]}
    tracks = defaultdict(dict)
    with (legacy / "tracks.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            tracks[row["camera_id"], row["frame_id"]][row["local_id"]] = row["bbox_xyxy"]
    local = {"roadside": spec["roadside_local_id"]}
    other = {"roadside": spec["other_roadside_local_id"]} if "other_roadside_local_id" in spec else {}
    vehicle = f"roadside:L{local['roadside']}"
    other_vehicle = f"roadside:L{other['roadside']}" if other else None
    if mode == "multi":
        for group in read_json(legacy / "matches.json")["matches"]:
            if any(m["camera"] == "roadside" and m["local_id"] == local["roadside"] for m in group["members"]):
                vehicle = group["global_id"]
                local.update({m["camera"]: m["local_id"] for m in group["members"]})
            if other and any(m["camera"] == "roadside" and m["local_id"] == other["roadside"] for m in group["members"]):
                other_vehicle = group["global_id"]
                other.update({m["camera"]: m["local_id"] for m in group["members"]})
    media = folder / "media"
    media.mkdir(parents=True, exist_ok=True)
    evidence, tiles = {}, []

    def panel(camera, index, kind, roi=None):
        frame = frames[index]
        source = frame["paths"][camera]
        path = ROOT / source
        if not path.resolve().is_relative_to((ROOT / "data/input" / case_id).resolve()):
            raise ValueError("unexpected_frame_path")
        if not path.is_file():
            raise ValueError(f"missing_image: {source}")
        im = report_image(path)
        labeled = []
        if roi:
            x1, y1, x2, y2 = map(int, roi)
            if not (0 <= x1 < x2 <= im.shape[1] and 0 <= y1 < y2 <= im.shape[0]):
                raise ValueError("invalid_image_crop")
            im = im[y1:y2, x1:x2]
        elif kind == "entry":
            a, b = lane["points"]
            cv2.line(im, tuple(a), tuple(b), (0, 180, 255), 3)
            box = tracks[camera, index].get(local[camera])
            if box:
                x1, y1, x2, y2 = map(int, box)
                cv2.rectangle(im, (x1, y1), (x2, y2), (255, 180, 0), 3)
        elif kind == "review" and other:
            for names, identity in ((local, vehicle), (other, other_vehicle)):
                box = tracks[camera, index].get(names[camera]) if camera in names else None
                if box:
                    x1, y1, x2, y2 = map(int, box)
                    cv2.rectangle(im, (x1, y1), (x2, y2), (255,180,0), 3)
                    cv2.putText(im, identity, (x1, max(20,y1-3)), cv2.FONT_HERSHEY_SIMPLEX,
                                .8, (255,180,0), 2)
                    labeled.append(identity)
        eid = f"E{len(tiles)+1:02}"
        write_image(media / f"{eid}.jpg", im)
        number = frame.get("sources", {}).get(camera, {}).get("source_frame_id", source_frame_number(source))
        evidence[eid] = dict(camera=camera, frame_id=index, source_frame_id=number, time_s=frame["time_s"],
                             source=source, image_path=f"../media/{eid}.jpg", kind=kind, roi=roi)
        if labeled:
            evidence[eid]["track_ids"] = labeled
        tile = np.zeros((142, 288, 3), dtype=np.uint8)
        scale = min(288 / im.shape[1], 122 / im.shape[0])
        w, h = max(1, round(im.shape[1]*scale)), max(1, round(im.shape[0]*scale))
        tile[20:20+h, :w] = cv2.resize(im, (w, h), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_NEAREST)
        cv2.putText(tile, f"{eid} {camera} #{number} {kind}", (2, 14), cv2.FONT_HERSHEY_SIMPLEX,
                    .42, (255, 255, 255), 1, cv2.LINE_AA)
        tiles.append(tile)

    cameras = list(frames[spec["entry_frames"][0]]["paths"]) if mode == "multi" else ["roadside"]
    for n in spec["entry_frames"]:
        panel("roadside", n, "entry")
        for cam in cameras:
            box = tracks[cam, n].get(local.get(cam)) if cam in local else None
            if box:
                panel(cam, n, "vehicle", box)
            region = lane.get("signal_regions", {}).get(cam, {})
            if region.get("same_signal_head") and (not region.get("requires_match") or box):
                panel(cam, n, "lamp", region["roi"])
    for n in spec["review_frames"]:
        for cam in cameras:
            if cam in frames[n]["paths"]:
                panel(cam, n, "review")
    # Show a separately configured lamp only as context. It may face a different approach.
    for signal in config.get("context_signals", []):
        if signal["camera"] in cameras:
            panel(signal["camera"], signal["frames"][0], "context", signal["roi"])
    tiles += [np.zeros_like(tiles[0])] * (-len(tiles) % 3)
    sheet = media / "keyframes.jpg"
    write_image(sheet, np.vstack([np.hstack(tiles[n:n+3]) for n in range(0, len(tiles), 3)]))
    feet = []
    for n in spec["entry_frames"]:
        box = tracks["roadside", n].get(local["roadside"])
        if box:
            feet.append(((box[0]+box[2])/2, box[3]))
    crossed = len(feet) == len(spec["entry_frames"]) and any(
        crossing(p, q, *lane["points"]) is not None for p, q in zip(feet, feet[1:]))
    return dict(vehicle=vehicle, pair=[vehicle, other_vehicle] if other_vehicle else [], crossed=crossed,
                lane=lane, evidence=evidence, sheet=sheet,
                sha256=hashlib.sha256(sheet.read_bytes()).hexdigest())
