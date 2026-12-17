"""Run the official Simple-TAD video checkpoint on synchronized RGB input."""
import argparse
import importlib.util
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np
import openvino as ov
import torch

from accident_events import OWNERS
from ingest import ROOT, image, read_json, save

ALL_VIEWS = {**OWNERS, "dash_ego": "ego_vehicle", "dash_other": "other_vehicle"}


def model():
    weights = ROOT/"weights"
    xml = weights/"simpletad-dota-vit-s.xml"
    cores = ov.Core()
    if not xml.exists():
        script = weights/"simple-tad-code/run_inference_simple.py"
        spec = importlib.util.spec_from_file_location("simple_tad_upstream", script)
        upstream = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(upstream)
        model = upstream.get_video_vit_small(with_flash=False).eval()
        state = torch.load(weights/"simpletad-verified.pth", map_location="cpu", weights_only=True)
        model.load_state_dict(state)
        example = torch.zeros((1,3,16,224,224), dtype=torch.float32)
        with torch.inference_mode():
            converted = ov.convert_model(model, example_input=example)
        ov.save_model(converted, xml, compress_to_fp16=False)
    return cores.compile_model(xml, "CPU", {"INFERENCE_NUM_THREADS": 6})


def frames(case, owner, length):
    base = ROOT/f"data/input/{case}/{owner}/Camera_Front/rgb"
    return preprocess(image(base/f"{n:06}.jpg") for n in range(1, length+1))


def preprocess(pictures):
    mean = np.asarray([.485,.456,.406],dtype=np.float32)
    std = np.asarray([.229,.224,.225],dtype=np.float32)
    rgb = [cv2.resize(picture, (224,224), interpolation=cv2.INTER_CUBIC)[:,:,::-1]
           for picture in pictures]
    return ((np.array(rgb,dtype=np.float32)/255-mean)/std).transpose(3,0,1,2)


def infer(compiled, case, length, stride, views, output, filename="pretrained.json"):
    infer_frames(compiled, case, (1, length), 10, stride,
                 {camera:f"{owner}/Camera_Front" for camera, owner in views.items()},
                 output/case/filename)


def infer_frames(compiled, case, frame_range, fps, stride, views, path):
    first, last = frame_range
    if stride < 1 or fps <= 0 or last-first+1 < 16:
        raise ValueError(f"{case}: invalid stride, FPS or fewer than 16 frames")
    settings = dict(case_id=case, fps=fps, stride_frames=stride, window_frames=16,
                    common_frames=list(frame_range), cameras=views,
                    model="simpletad-dota-vit-s", schema_version=1)
    data = read_json(path) if path.exists() else {}
    if any(data.get(key) != value for key, value in settings.items()):
        data = dict(settings, views={}, seconds={})
    endpoints = sorted(set(range(first+15, last+1, stride)) | {last})
    data["endpoints"] = endpoints
    for camera, folder in views.items():
        if camera in data["views"]:
            continue
        begin = perf_counter()
        base = ROOT/"data"/"input"/case/folder/"rgb"
        video = preprocess(image(base/f"{n:06}.jpg") for n in range(first, last+1))
        rows = []
        for end in endpoints:
            start = end-15
            rows.append(dict(camera=camera, frame_id=end, time_s=(end-first)/fps,
                             window_start=start, start_s=(start-first)/fps,
                             source_start_frame_id=start, source_end_frame_id=end,
                             score=risk_score(compiled, video[:,start-first:end-first+1])))
        data["views"][camera] = rows
        data["seconds"][camera] = round(perf_counter()-begin,3)
        save(path, data)
        top = max(rows, key=lambda r:r["score"])
        print(case, camera, round(top["score"],4), top["frame_id"], data["seconds"][camera], flush=True)


def risk_score(compiled, normalized_window):
    tensor = np.ascontiguousarray(normalized_window[None])
    scores = compiled([tensor])[compiled.output(0)]
    return float(scores[0,1])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="*", help="Neutral case IDs")
    parser.add_argument("--stride", type=int, help="Defaults to the manifest value or 8 for legacy cases")
    parser.add_argument("--views", choices=("three","five","first-party"), default="three")
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not args.manifest and not args.cases:
        parser.error("provide case IDs or --manifest")
    torch.set_num_threads(6)
    cv2.setNumThreads(2)
    if args.manifest:
        rows = read_json(args.manifest)["cases"]
        selected = [row for row in rows if not args.cases or row["case_id"] in args.cases]
        if args.cases and set(args.cases) != {row["case_id"] for row in selected}:
            parser.error("unknown case ID in manifest")
        compiled = model()
        for row in selected:
            path = (args.output/row["case_id"]/"pretrained.json"
                    if args.output else ROOT/row["score_file"])
            infer_frames(compiled, row["case_id"], row["common_frames"], row["fps"],
                         row["stride_frames"] if args.stride is None else args.stride,
                         row["cameras"], path)
    else:
        views = {"three":OWNERS,"five":ALL_VIEWS,
                 "first-party":{k: ALL_VIEWS[k] for k in ("dash_ego","dash_other")}}[args.views]
        manifest = read_json(ROOT/"accident_inputs.json")
        compiled = model()
        for case in args.cases:
            infer(compiled, case, manifest[case], 8 if args.stride is None else args.stride, views,
                  args.output or ROOT/"outputs/accident_benchmark",
                  "pretrained_extra.json" if args.views == "first-party" else "pretrained.json")
