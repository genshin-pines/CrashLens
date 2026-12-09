"""Compare the same visible cue using a fixed frame and fixed plus dashcam frames."""
import argparse
from collections import Counter
from pathlib import Path
import shutil
import tempfile

import cv2
import numpy as np
import torch
from ultralytics import YOLO

from decide import make_vlm
from ingest import ROOT, image, read_json, save

STOP_MARKING = "Transcribe any clearly readable white word painted on the roadway."
CASES = {
    "case06": ("ego_vehicle_behind", 33, (17, 51),
               "Can you see a person riding a yellow motorcycle in the opposing lane in the near "
               "foreground? A distant or stationary object does not qualify."),
    "case07": ("ego_vehicle_behind", 70, (40, 74),
               "Is a large red van visible very close to the camera in the left foreground? "
               "A small or distant red vehicle does not qualify."),
    "case08": ("other_vehicle_behind", 37, (23, 55), STOP_MARKING),
    "case09": ("ego_vehicle_behind", 33, (17, 49), STOP_MARKING),
    "case10": ("ego_vehicle_behind", 65, (41, 77),
               "Can you directly read the white word STOP on a red octagonal roadside sign? "
               "Do not use pavement markings or traffic lights as evidence."),
}
OCR_PROMPT = (
    STOP_MARKING + ' Return JSON with a "word" field, using the exact visible word if you can '
    'read it, or "unknown". Ignore signs on poles, store names and banners.'
)
DETECTION = {
    "case06": (3, (18, 35), 0.12, 0.005),
    "case07": (7, (165, 12), 0.30, 0.04),
    "case10": (11, None, 0, 0.002),
}


def source_frame(case, source, n):
    return ROOT / "data" / "input" / case / source / "Camera_Front" / "rgb" / f"{n:06}.jpg"


def write_video(case, camera, target, limits, output):
    """Use original synchronized frame indices and mark the model's probe frame."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "pair.mp4"
        writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 10, (1280, 402))
        if not writer.isOpened():
            raise RuntimeError("Could not open video encoder")
        try:
            for n in range(limits[0], limits[1]+1):
                panels = []
                for label, source in (("Fixed camera", "infrastructure"), ("Added dashcam", camera)):
                    frame = cv2.resize(image(source_frame(case, source, n)), (640, 360))
                    panel = cv2.copyMakeBorder(frame, 42, 0, 0, 0, cv2.BORDER_CONSTANT)
                    tag = " | model input" if n == target else ""
                    cv2.putText(panel, f"{label} | frame {n}{tag}", (10, 27),
                                cv2.FONT_HERSHEY_SIMPLEX, .61, (90, 220, 255), 2)
                    panels.append(panel)
                writer.write(np.hstack(panels))
        finally:
            writer.release()
        shutil.copyfile(path, output)


def detect(model, case, path):
    category, hue_range, color_min, area_min = DETECTION[case]
    im = image(path)
    result = model.predict(im, conf=.30, imgsz=960, classes=[category], verbose=False, device="cpu")[0]
    boxes = []
    for box, conf in zip(result.boxes.xyxy.tolist(), result.boxes.conf.tolist()):
        x, y, r, b = map(int, box)
        area = (r-x)*(b-y)/(im.shape[0]*im.shape[1])
        color_fraction = None
        if hue_range is not None and r > x and b > y:
            h, s, v = cv2.split(cv2.cvtColor(im[y:b, x:r], cv2.COLOR_BGR2HSV))
            low, high = hue_range
            hue = ((h >= low) & (h <= high)) if low <= high else ((h >= low) | (h <= high))
            color_fraction = float(np.mean(hue & (s > 110) & (v > 80)))
        accepted = area >= area_min and (hue_range is None or
                     (color_fraction is not None and color_fraction >= color_min
                      and (x+r)/2 < im.shape[1]/2))
        boxes.append({"bbox_xyxy": box, "confidence": conf, "box_area_fraction": area,
                      "color_fraction": color_fraction, "accepted": accepted})
    return {"answer": "yes" if any(b["accepted"] for b in boxes) else "unknown", "detections": boxes}


def execute(output, cases):
    errors = []
    needs_ocr = any(case not in DETECTION for case in cases)
    ask = make_vlm(errors) if needs_ocr else None
    if needs_ocr and not ask:
        raise RuntimeError(f"Visual API unavailable: {errors}")
    torch.set_num_threads(4)
    detector = YOLO(str(ROOT / "weights" / "yolov8n.pt")) if any(c in DETECTION for c in cases) else None
    for case in cases:
        camera, n, limits, question = CASES[case]
        paths = [source_frame(case, source, n) for source in ("infrastructure", camera)]
        observations = []
        for index, path in enumerate(paths, start=1):
            print(f"{case} view {index}, source frame {n}", flush=True)
            if case in DETECTION:
                observation = detect(detector, case, path)
            else:
                result = ask(OCR_PROMPT, {}, [path])
                word = result.get("word")
                answer = ("yes" if word.upper().strip() == "STOP" else
                          "unknown" if word.lower().strip() == "unknown" else
                          "other_word") if isinstance(word, str) else "invalid"
                observation = {"answer": answer, "response": result}
            observations.append(observation)
        write_video(case, camera, n, limits, output / f"{case}.mp4")
        save(output / f"{case}.json",
             {"frame_id": n, "question": question, "method": "YOLOv8n" if case in DETECTION else "Qwen OCR",
              "sources": [p.relative_to(ROOT).as_posix() for p in paths],
              "observations": observations, "errors": errors.copy()})


def score(output, cases):
    reference = read_json(ROOT / "data" / "ground_truth" / "cue_checks.json")
    counts = {mode: Counter() for mode in ("fixed", "multi")}
    print("case,fixed,multi")
    for case in cases:
        observations = read_json(output / f"{case}.json")["observations"]
        statuses = []
        for mode in counts:
            limit = 1 if mode == "fixed" else 2
            answers = [item.get("answer") for item in observations[:limit]]
            cited = {index for index, answer in enumerate(answers, start=1) if answer == "yes"}
            if cited - set(reference[case]) or "other_word" in answers:
                status = "wrong"
            elif cited:
                status = "correct"
            elif all(answer == "unknown" for answer in answers):
                status = "unknown"
            else:
                status = "invalid"
            counts[mode][status] += 1
            statuses.append(status)
        print(case + "," + ",".join(statuses))
    for mode, values in counts.items():
        print(mode, dict(values), f"correct/total={values['correct']}/{len(cases)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--score-only", action="store_true")
    parser.add_argument("--case", nargs="+", choices=CASES, default=list(CASES))
    args = parser.parse_args()
    directory = ROOT / "outputs" / "video_cue_comparison"
    directory.mkdir(parents=True, exist_ok=True)
    if not args.score_only:
        execute(directory, args.case)
    score(directory, args.case)
