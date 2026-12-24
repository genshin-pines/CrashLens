"""Encode silent H.264 previews only when playback is requested."""
from pathlib import Path
import subprocess
import tempfile

import imageio_ffmpeg

from dashboard_results import inside


def preview_bytes(path, images, fps):
    with tempfile.TemporaryDirectory() as folder:
        target = Path(folder) / "preview.mp4"
        source = ["-i", str(path)] if path else [
            "-f", "image2pipe", "-framerate", str(fps), "-vcodec", "mjpeg", "-i", "pipe:0"]
        args = [imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-loglevel", "error",
                "-threads", "2", *source, "-an", "-vf", "scale=min(960\\,iw):-2",
                "-c:v", "libx264", "-threads", "2", "-preset", "veryfast",
                "-crf", "21", "-pix_fmt", "yuv420p", "-g", str(max(1, round(fps))),
                "-movflags", "+faststart", str(target)]
        with subprocess.Popen(args, stdin=subprocess.PIPE) as proc:
            with proc.stdin:
                for image in images:
                    proc.stdin.write(image.read_bytes())
            if proc.wait():
                raise ValueError("视频预览编码失败")
        return target.read_bytes()


def prepare_playback(data, cameras):
    streams = {}
    for cam in cameras:
        video = data.get("videos", {}).get(cam)
        fps = video.fps if video else data["frame_map"]["fps"]
        images, mapping = [], []
        for i, frame in enumerate(data["frames"]):
            spot = frame["tracks"].get(cam)
            if not spot:
                continue
            source = spot.get("source_frame_id")
            if video:
                index = source - 1
            else:
                picture = inside(data["root"], spot.get("path"))
                if not picture:
                    continue
                index = len(images)
                images.append(picture)
            mapping.append([i, index, source, spot.get("local_time_s",
                index / fps if video else frame["time_s"])])
        if mapping:
            streams[cam] = (preview_bytes(video.path if video else None, images, fps),
                            dict(fps=fps, mapping=mapping))
    return streams
