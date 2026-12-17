import json
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent


def read_json(path):
    return path and json.loads(Path(path).read_text(encoding="utf-8-sig"))


def save(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def image(path):
    frame = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        raise ValueError(f"Cannot decode {path}")
    return frame


def write_image(path, frame):
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, encoded = cv2.imencode(path.suffix, frame)
    if not ok:
        raise ValueError(f"Cannot encode {path}")
    encoded.tofile(path)


def synchronized(case, mode):
    selected = {name: view for name, view in case["views"].items()
                if mode == "multi" or view["kind"] == "fixed"}
    maps = {}
    input_root = (ROOT / "data" / "input").resolve()
    for name, view in selected.items():
        folder = (ROOT / view["path"]).resolve()
        if not folder.is_relative_to(input_root):
            raise ValueError("Inference input must be inside data/input")
        maps[name] = {int(p.stem): p for p in folder.glob("*.jpg") if p.stem.isdecimal()}
    common = sorted(set.intersection(*(set(items) for items in maps.values())))
    if not common or case["fps"] <= 0:
        raise ValueError("No shared RGB frames or invalid frame rate")
    start = common[0]
    start_limit, end_limit = case.get("window", [start, common[-1]])
    frames = []
    for f in common:
        if not start_limit <= f <= end_limit:
            continue
        time_s = (f - start) / case["fps"]
        sources = {name: {"source_frame_id": f, "local_time_s": time_s}
                   for name in maps}
        frames.append({"frame_id": f, "time_s": time_s,
                       "paths": {name: paths[f].relative_to(ROOT).as_posix()
                                 for name, paths in maps.items()},
                       "sources": sources})
    if not frames:
        raise ValueError("No shared RGB frames in requested window")
    return selected, frames
