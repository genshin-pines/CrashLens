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
    path = output/case/filename
    data = read_json(path) if path.exists() else {"views": {}, "seconds": {}}
    endpoints = sorted(set(range(16,length+1,stride)) | {length})
    for camera, owner in views.items():
        if camera in data["views"] and data.get("endpoints")==endpoints:
            continue
        begin = perf_counter()
        video = frames(case, owner, length)
        rows = []
        for end in endpoints:
            rows.append({"camera":camera,"frame_id":end,"time_s":(end-1)/10,
                         "window_start":end-15,"score":risk_score(compiled,video[:,end-16:end])})
        if data.get("endpoints") != endpoints:
            data = {"views": {}, "seconds": {}}
        data["views"][camera] = rows
        data["seconds"][camera] = round(perf_counter()-begin,3)
        data["endpoints"] = endpoints
        save(path,data)
        top = max(rows,key=lambda r:r["score"])
        print(case,camera,round(top["score"],4),top["frame_id"],data["seconds"][camera],flush=True)


def risk_score(compiled, normalized_window):
    tensor = np.ascontiguousarray(normalized_window[None])
    scores = compiled([tensor])[compiled.output(0)]
    return float(scores[0,1])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="+", help="Neutral case IDs")
    parser.add_argument("--stride", type=int, default=8)
    parser.add_argument("--views", choices=("three","five","first-party"), default="three")
    args = parser.parse_args()
    views = {"three":OWNERS,"five":ALL_VIEWS,
             "first-party":{k: ALL_VIEWS[k] for k in ("dash_ego","dash_other")}}[args.views]
    torch.set_num_threads(6)
    cv2.setNumThreads(2)
    manifest = read_json(ROOT/"accident_inputs.json")
    compiled = model()
    for case in args.cases:
        infer(compiled, case, manifest[case], args.stride, views, ROOT/"outputs/accident_benchmark",
              "pretrained_extra.json" if args.views == "first-party" else "pretrained.json")
