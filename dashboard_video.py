"""Read local videos on a shared timeline and invoke the existing accident model."""
from collections import deque
from dataclasses import dataclass
import math
from pathlib import Path
from time import perf_counter

import cv2
import imageio_ffmpeg
import numpy as np


FPS = 10
WINDOW = 16
STRIDE = 8


@dataclass(frozen=True)
class Video:
    path: Path
    label: str
    fps: float
    count: int
    offset_s: float

    @property
    def last_s(self):
        return self.offset_s + (self.count - 1)/self.fps

    def frame_at(self, shared_time):
        return min(self.count-1, max(0, round((shared_time-self.offset_s)*self.fps)))


def open_video(path, label, offset_s=0.0):
    capture = cv2.VideoCapture(str(path))
    try:
        fps = capture.get(cv2.CAP_PROP_FPS)
        count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        if not capture.isOpened() or not math.isfinite(fps) or fps <= 0 or count < 1:
            raise ValueError(f"无法读取「{label}」的帧率和时长，请使用可解码的视频文件。")
        return Video(path, label, fps, count, offset_s)
    finally:
        capture.release()


def shared_range(videos):
    start = max(v.offset_s for v in videos.values())
    stop = min(v.last_s for v in videos.values())
    return start, stop


def snapshot(video, shared_time):
    capture = cv2.VideoCapture(str(video.path))
    try:
        capture.set(cv2.CAP_PROP_POS_FRAMES, video.frame_at(shared_time))
        ok, frame = capture.read()
        if not ok:
            raise ValueError(f"无法读取「{video.label}」在 {shared_time:.2f} 秒的画面。")
        return frame
    finally:
        capture.release()


def analyze(compiled, videos, start, stop, progress=lambda message: None):
    from accident_pretrained import preprocess, risk_score

    begin = perf_counter()
    count = math.floor((stop-start)*FPS + 1e-6)+1
    if count < WINDOW:
        raise ValueError("共同时间段需要至少 16 个采样帧，约 1.5 秒。")
    endpoints = set(range(WINDOW-1, count, STRIDE)) | {count-1}
    results = {}
    for camera, video in videos.items():
        progress(f"正在分析 {video.label}")
        capture = cv2.VideoCapture(str(video.path))
        index = video.frame_at(start)
        capture.set(cv2.CAP_PROP_POS_FRAMES, index)
        last = None
        buffer = deque(maxlen=WINDOW)
        series = []
        try:
            for tick in range(count):
                now = start + tick/FPS
                want = video.frame_at(now)
                if last is None or want >= index:
                    while index < want:
                        if not capture.grab():
                            raise ValueError(f"「{video.label}」在 {now:.2f} 秒读取中断。")
                        index += 1
                    ok, frame = capture.read()
                    if not ok:
                        raise ValueError(f"「{video.label}」在 {now:.2f} 秒读取中断。")
                    last = cv2.resize(frame, (224,224), interpolation=cv2.INTER_CUBIC)
                    index += 1
                buffer.append(last)
                if tick in endpoints:
                    series.append({"camera":camera, "time_s":now,
                                   "start_s":start+(tick-WINDOW+1)/FPS,
                                   "frame_id":want+1, "score":risk_score(compiled, preprocess(buffer))})
        finally:
            capture.release()
        results[camera] = series
    return results, perf_counter()-begin


def render_preview(videos, start, stop, path):
    width, height = 384, 240
    count = math.floor((stop-start)*FPS + 1e-6)+1
    writer = imageio_ffmpeg.write_frames(str(path), (width*len(videos),height), fps=FPS,
                                         codec="libx264", output_params=["-movflags","+faststart"],
                                         macro_block_size=1)
    writer.send(None)
    try:
        for tick in range(count):
            now = start + tick/FPS
            panels = []
            for i, video in enumerate(videos.values(),1):
                frame = snapshot(video, now)
                scale = min(width/frame.shape[1], (height-24)/frame.shape[0])
                small = cv2.resize(frame, (round(frame.shape[1]*scale), round(frame.shape[0]*scale)))
                panel = np.zeros((height,width,3), dtype=np.uint8)
                y = 24+(height-24-small.shape[0])//2
                x = (width-small.shape[1])//2
                panel[y:y+small.shape[0],x:x+small.shape[1]] = small
                cv2.putText(panel,f"View {i} | {now:.2f} s", (8,17),cv2.FONT_HERSHEY_SIMPLEX,
                            .47,(232,232,232),1)
                panels.append(panel)
            writer.send(cv2.cvtColor(np.hstack(panels),cv2.COLOR_BGR2RGB))
    finally:
        writer.close()


def align_uploads(videos, output, automatic, *, on_tracks=None):
    """Sample each video independently before estimating offsets and identities."""
    from ingest import ROOT, read_json, write_image
    from sync_views import align

    views = {}
    for camera, video in videos.items():
        folder = output / camera
        folder.mkdir(parents=True, exist_ok=True)
        view = {"kind": "fixed" if camera == "roadside" else "dashcam",
                "path": folder.relative_to(ROOT).as_posix()}
        if not automatic:
            view["offset_s"] = video.offset_s
        views[camera] = view
        capture = cv2.VideoCapture(str(video.path))
        try:
            tick = 0
            for index in range(video.count):
                if not capture.grab():
                    raise ValueError(f"{camera} 第 {index+1} 帧读取失败")
                while round(tick * video.fps / FPS) == index:
                    ok, picture = capture.retrieve()
                    if not ok:
                        raise ValueError(f"{camera} 第 {index+1} 帧解码失败")
                    tick += 1
                    write_image(folder / f"{tick:06}.jpg", picture)
        finally:
            capture.release()
    align({"case_id": "upload", "fps": FPS, "baseline_camera": "roadside",
           "mode": "auto" if automatic else "manual", "views": views,
           "sync": {"min_events": 2}}, output, on_tracks=on_tracks)
    log = read_json(output / "sync_log.json")
    matches = read_json(output / "matches.json")
    # The alignment workspace is temporary. Export native source indices
    # alongside the common 10 Hz indices, without dead thumbnail links.
    for group in matches["matches"]:
        for member in group["members"]:
            member.pop("crops", None)
            cam = member["camera"]
            offset = log["views"][cam]["offset_s"]
            if offset is not None:
                video = videos[cam]
                member["source_frames"] = [
                    video.frame_at(t - offset + video.offset_s) + 1
                    for t in member["time_range_s"]]
    return log, matches


def detect_upload(compiled, videos, start, stop, limits):
    from accident_fusion import fuse_risks

    series, elapsed = analyze(compiled, videos, start, stop)
    prepared = {cam: [dict(x, end_s=x["time_s"], source_end_frame_id=x["frame_id"],
                          source_start_frame_id=videos[cam].frame_at(x["start_s"])+1)
                      for x in rows] for cam, rows in series.items()}
    result = fuse_risks(prepared, "roadside", limits)
    return dict(result, interval_s=[start, stop], elapsed_s=elapsed, risk_windows=series)
