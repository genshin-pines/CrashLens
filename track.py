from collections import defaultdict

import torch
from ultralytics import YOLO

from ingest import ROOT, image


def track(camera, frames, case):
    torch.set_num_threads(case.get("cpu_threads", 4))
    model = YOLO(str(ROOT / "weights" / "yolov8n.pt"))
    result = defaultdict(list)
    for frame in frames:
        prediction = model.track(image(ROOT / frame["paths"][camera]), persist=True,
                                 tracker="botsort.yaml", classes=[2, 3, 5, 7],
                                 imgsz=case.get("imgsz", 960), conf=case.get("conf", 0.18),
                                 verbose=False, device=0 if torch.cuda.is_available() else "cpu")[0]
        boxes = prediction.boxes
        ids = boxes.id.int().tolist() if boxes.id is not None else [None] * len(boxes)
        for local, bbox, label, score in zip(ids, boxes.xyxy.tolist(), boxes.cls.int().tolist(),
                                             boxes.conf.tolist()):
            row = dict(camera_id=camera, frame_id=frame["frame_id"], time_s=frame["time_s"],
                       local_id=local, bbox_xyxy=bbox, class_id=label, confidence=score)
            source = frame.get("sources", {}).get(camera)
            if source is not None:
                row["source_frame_id"] = source.get("source_frame_id")
                row["local_time_s"] = source.get("local_time_s")
            result[local].append(row)
    return result
