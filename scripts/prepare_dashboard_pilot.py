"""Prepare blinded review clips from locally downloaded CARLA samples."""
import argparse
from collections import defaultdict
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from dashboard_results import ROOT, case_data, inside


def save(path,obj):
    path.write_text(json.dumps(obj,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")


CASES = {
    "case05":(0, 3, 7),
    "case07":(0, 5, 8),
    "case08":(0, 9, 4),
}
CAMERAS = ("roadside","dash_a","dash_b")


def clip_tracks(case, shifts, dimensions):
    path = ROOT / "outputs" / case / "multi" / "tracks.jsonl"
    index = defaultdict(lambda:defaultdict(list))
    if not path.is_file():
        return {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        item=json.loads(line)
        camera=item.get("camera_id")
        if camera not in shifts or item.get("local_id") is None:
            continue
        number=item["frame_id"]-shifts[camera]
        if number<1:
            continue
        w,h=dimensions[camera]
        box=[v/(w if i%2==0 else h) for i,v in enumerate(item["bbox_xyxy"])]
        index[camera][str(number)].append({"id":str(item["local_id"]),"box":box})
    return index


def prepare(case, directory):
    import cv2
    import imageio_ffmpeg
    import numpy as np

    directory.mkdir(parents=True,exist_ok=True)
    data=case_data(case)
    fps=data["frame_map"]["fps"]
    shifts=dict(zip(CAMERAS,CASES[case]))
    sizes={}
    for cam, cut in shifts.items():
        frames=[inside(ROOT,f["tracks"].get(cam,{}).get("path")) for f in data["frames"][cut:]]
        if not frames or any(p is None for p in frames):
            raise SystemExit(f"{case} / {cam} 素材未下载齐。")
        pic = cv2.imdecode(np.frombuffer(frames[0].read_bytes(),dtype="uint8"),cv2.IMREAD_COLOR)
        sizes[cam]=(pic.shape[1],pic.shape[0])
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
    modes=deepcopy(data["detection"].get("modes",{}))
    for mode in modes.values():
        c=mode.get("candidate") or {}
        for k in ("source_start_frame_id","source_end_frame_id"):
            if c.get(k) is not None and c["camera"] in shifts:
                c[k]=max(1,c[k]-shifts[c["camera"]])
    views={cam:{"offset_s":cut/fps,"status":"reference" if cut==0 else "estimated"}
           for cam,cut in shifts.items()}
    save(directory/"assistance.json",dict(case_id=case,origin="pilot_known_shift_not_algorithm",
            sync_log={"views":views},detection={"modes":modes},matches=data["matches"]))
    tracks=clip_tracks(case,shifts,sizes)
    manifest=dict(case_id=case,kind="pilot",cache_state="warm",
                  views={cam:f"{cam}.mp4" for cam in shifts},assistance="assistance.json",timeout_s=180)
    if tracks:
        save(directory/"observations.json",tracks)
        manifest["observations"]="observations.json"
    save(directory/"manifest.json",manifest)
    ref={"offsets":{k:v/fps for k,v in shifts.items() if v},"offset_tolerance_s":.2}
    # The executable smoke check has deliberately broad frame tolerance.
    # It is not an independent contact or responsibility annotation.
    if case=="case07":
        ref["evidence"]={"dash_a":[65,69]}
        ref["status"]="smoke_fixture"
    elif case=="case05":
        ref["evidence"]={"dash_b":[34,35]}
        ref["status"]="pending_independent_review"
    else:
        ref["evidence"]={}
        ref["status"]="pending_independent_review"
    save(directory/"reference.json",{case:ref})
    save(directory/"checksums.json",{name:sha256((directory/name).read_bytes()).hexdigest()
                                     for name in manifest["views"].values()})
    print(f"{case} 已生成；参考答案和辅助文件仅由试验主持人保管。")


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory",type=Path)
    p.add_argument("--case",choices=(*CASES,"all"),default="case07")
    args=p.parse_args()
    if args.case=="all":
        for case in CASES:
            prepare(case,args.directory.resolve()/case)
    else:
        prepare(args.case,args.directory.resolve())


if __name__=="__main__":
    main()
