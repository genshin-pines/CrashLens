"""Prepare a blinded-input smoke run from locally downloaded case07 footage."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from dashboard_results import ROOT, case_data, inside


def save(path,obj):
    path.write_text(json.dumps(obj,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path)
    args=parser.parse_args()
    directory=args.directory.resolve()
    directory.mkdir(parents=True,exist_ok=True)
    data=case_data("case07")
    fps=data["frame_map"]["fps"]
    shifts={"roadside":0,"dash_a":5,"dash_b":8}
    for cam, cut in shifts.items():
        frames=[inside(ROOT,f["tracks"].get(cam,{}).get("path")) for f in data["frames"][cut:]]
        if not frames or any(p is None for p in frames):
            raise SystemExit(f"{cam} 素材未下载齐，请运行 case07 下载命令。")
        # Decode exactly the selected sequence; do not flatten skipped indices.
        import cv2
        import imageio_ffmpeg
        out=directory/f"{cam}.mp4"
        with subprocess.Popen([imageio_ffmpeg.get_ffmpeg_exe(),"-nostdin","-loglevel","error","-y",
             "-f","image2pipe","-framerate",str(fps),"-vcodec","mjpeg","-i","pipe:0",
             "-c:v","libx264","-vf","scale=1024:-2","-pix_fmt","yuv420p",str(out)],stdin=subprocess.PIPE) as proc:
            for path in frames:
                proc.stdin.write(path.read_bytes())
            proc.stdin.close()
            if proc.wait():
                raise RuntimeError(f"编码失败：{cam}")
        v=cv2.VideoCapture(str(out))
        try:
            if int(v.get(cv2.CAP_PROP_FRAME_COUNT))!=len(frames):
                raise RuntimeError(f"输出帧数不符：{cam}")
        finally:
            v.release()
    modes=data["detection"]["modes"]
    for mode in modes.values():
        c=mode["candidate"]
        for k in ("source_start_frame_id","source_end_frame_id"):
            if c.get(k) is not None:
                c[k]-=shifts[c["camera"]]
    views={cam:{"offset_s":cut/fps,"status":"reference" if cut==0 else "estimated"}
           for cam,cut in shifts.items()}
    save(directory/"assistance.json",dict(case_id="case07", origin="pilot_known_shift_not_algorithm",
            sync_log={"views":views},detection={"modes":modes}))
    save(directory/"manifest.json",dict(case_id="case07",kind="pilot",cache_state="warm",
            views={cam:f"{cam}.mp4" for cam in shifts},assistance="assistance.json",timeout_s=180))
    save(directory/"reference.json",{"case07":dict(offsets={k:v/fps for k,v in shifts.items() if v},
            offset_tolerance_s=.2,evidence={"dash_a":[65,69]})})
    print("生成试跑素材；不要将 reference.json 或 assistance.json 交给人工组。")


if __name__=="__main__":
    main()
