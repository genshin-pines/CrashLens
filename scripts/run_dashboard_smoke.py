"""Drive the real OpenCV GUI in an isolated X display; not a human review."""
import argparse
import csv
import json
import os
from pathlib import Path
import select
import subprocess
import sys
from time import monotonic, sleep

ROOT=Path(__file__).resolve().parents[1]


def smoke(xdotool, manifest, output, method, label, keys, lines=""):
    proc=subprocess.Popen([sys.executable,str(ROOT/"time_accident_review.py"),"case07",method,
        "--reviewer","AUTO-"+label,"--manifest",str(manifest),"--output",str(output),"--phase","smoke"],
        cwd=ROOT,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
        env={**os.environ,"PYTHONUNBUFFERED":"1"})
    try:
        log=b""
        if keys:
            deadline=monotonic()+12
            window=""
            while monotonic()<deadline and proc.poll() is None:
                found=subprocess.run([xdotool,"search","--onlyvisible","--name","CrashLens review"],
                                     capture_output=True,text=True)
                if found.returncode==0 and found.stdout.strip():
                    window=found.stdout.splitlines()[-1]
                    break
                sleep(.10)
            if not window:
                raise RuntimeError("OpenCV 审查窗口未出现")
            subprocess.run([xdotool,"windowfocus",window],check=True)
            sleep(.70)
            if lines:
                deadline=monotonic()+4
                while monotonic()<deadline:
                    subprocess.run([xdotool,"key","o"],check=True)
                    until=monotonic()+.60
                    while monotonic()<until:
                        if select.select([proc.stdout],[],[],.12)[0]:
                            log+=os.read(proc.stdout.fileno(),8192)
                        if "共同秒偏移".encode() in log:
                            break
                    if "共同秒偏移".encode() in log:
                        break
                else:
                    raise RuntimeError("偏移确认提示未出现："+log.decode(errors="replace"))
                proc.stdin.write(lines.encode())
                proc.stdin.flush()
                sleep(.22)
                keys=keys[1:]
            subprocess.run([xdotool,"key","--clearmodifiers","--delay","170",*keys],check=True)
        status=proc.wait(timeout=28)
        log+=proc.stdout.read()
        if status:
            raise RuntimeError(log.decode(errors="replace"))
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=6)
        if proc.stdin:
            proc.stdin.close()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("pilot_dir",type=Path)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--xdotool",default="xdotool")
    args=p.parse_args()
    if not os.environ.get("DISPLAY"):
        p.error("请在单独的 Xvfb 显示器中运行；脚本会发送按键")
    pilot=args.pilot_dir.resolve()
    base=pilot/"manifest.json"
    output=args.output.resolve()
    if output.exists():
        p.error("请指定新的 CSV，避免覆盖已有试跑记录")
    timeout_manifest=pilot/"smoke-timeout.json"
    raw=json.loads(base.read_text(encoding="utf-8-sig"))
    raw["timeout_s"]=2
    timeout_manifest.write_text(json.dumps(raw,ensure_ascii=False),encoding="utf-8")
    try:
        smoke(args.xdotool,base,output,"manual","MANUAL",
              ["o","2",*["l"]*6,*["d"]*6,"Return"],".5\n.8\n")
        smoke(args.xdotool,base,output,"assisted","ASSISTED",["o","Return"],".51\n\n")
        smoke(args.xdotool,base,output,"manual","CANCEL",["Escape"])
        smoke(args.xdotool,timeout_manifest,output,"assisted","TIMEOUT",[])
    finally:
        timeout_manifest.unlink(missing_ok=True)
    with output.open(encoding="utf-8-sig",newline="") as f:
        rows=list(csv.DictReader(f))
    assert [row["outcome"] for row in rows]==["complete","complete","cancelled","timeout"],rows
    assert all(row["selected_camera"]=="dash_a" and 65<=int(row["selected_source_frame_id"])<=69
               for row in rows[:2]), rows[:2]
    assert all(row["phase"]=="smoke" for row in rows)
    assert rows[1]["manual_correction"]=="1"
    print("通过：真实 GUI 手工模式、辅助模式与纠偏、取消与超时；均非人工试验。")


if __name__=="__main__":
    main()
