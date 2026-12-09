"""Local accident detection and synchronized evidence dashboard."""
import json
from pathlib import Path
import tempfile
import threading

import cv2
import pandas as pd
import streamlit as st

from accident_pretrained import model
from dashboard_video import analyze, open_video, render_preview, shared_range, snapshot
from ingest import ROOT, image, read_json

BENCH = ROOT/"outputs/accident_benchmark"
COMPARISON = "comparison_pretrained3_q90.json"
NAMES = {"roadside":"固定监控", "dash_a":"车载 A", "dash_b":"车载 B"}


@st.cache_resource
def engine():
    return model(), threading.Lock()


def highest(series):
    return max((entry for entries in series.values() for entry in entries), key=lambda entry: entry["score"])


def decisions(fixed, multi, thresholds):
    return {mode: {**event, "threshold":thresholds[mode], "detected":event["score"] >= thresholds[mode]}
            for mode,event in (("fixed",fixed),("multi",multi))}


def scorecards(result, baseline="单固定监控"):
    for mode, column, title in zip(("fixed","multi"), st.columns(2), (baseline,"多视角")):
        event = result[mode]
        with column:
            with st.container(border=True):
                st.caption(title)
                st.subheader("检出疑似事故" if event["detected"] else "未触发事故报警")
                st.metric("最高异常分数", f"{event['score']:.3f}")
                left = event.get("start_s", (event.get("window_start", 1)-1)/10)
                st.caption(f"阈值 {event['threshold']:.3f} · {NAMES.get(event['camera'], event['camera'])} · "
                           f"{left:.2f}–{event['time_s']:.2f} 秒")


def timeline(series):
    st.subheader("各视角异常分数")
    table = pd.DataFrame([{"共同时间（秒）":row["time_s"], "异常分数":row["score"],
                           "视角":NAMES.get(cam,cam)} for cam, rows in series.items() for row in rows])
    st.line_chart(table, x="共同时间（秒）", y="异常分数", color="视角")
    with st.expander("全部检测窗口"):
        display = table.sort_values(["共同时间（秒）","视角"])
        display["异常分数"] = display["异常分数"].round(4)
        st.dataframe(display, hide_index=True)


def download(result, filename):
    st.download_button("导出分析 JSON", json.dumps(result, ensure_ascii=False, indent=2),
                       file_name=filename, mime="application/json")


def local_cases():
    path = BENCH/COMPARISON
    if not path.is_file():
        path = ROOT/"benchmarks"/COMPARISON
    benchmark = read_json(path) if path.is_file() else {"cases":[]}
    available = []
    for row in benchmark["cases"]:
        directory = BENCH/row["case"]
        frames = directory/"events.json"
        if frames.is_file() and (directory/"pretrained.json").is_file():
            mapping = read_json(frames)["frame_map"]
            if mapping and all((ROOT/file).is_file() for f in mapping for file in f["paths"].values()):
                available.append(row["case"])
    return benchmark, available


def case_view(benchmark, available):
    cases = {row["case"]:row for row in benchmark["cases"]}
    choices = sorted(available, key=lambda k: (k not in ("case07","case10"),k))
    key = st.sidebar.selectbox("案例", choices)
    row = cases[key]
    directory = BENCH/key
    st.caption(f"数据来源 · DeepAccident Mini / CARLA 仿真  |  场景 {key}")
    result = decisions(row["fixed"],row["multi"],row["threshold"])
    scorecards(result)
    st.caption(f"官方碰撞参考 · {'登记碰撞' if row['collision'] else '无登记碰撞'}"
               f"  |  两种模式采用同一事故检测模型。")

    frames = read_json(directory/"events.json")["frame_map"]
    preferred = result["multi"]["frame_id"]
    st.subheader("同步取帧")
    frame_id = st.slider("共同帧号", frames[0]["frame_id"], frames[-1]["frame_id"],
                         value=preferred, key=f"preview-{key}")
    mapped = next(frame for frame in frames if frame["frame_id"] == frame_id)
    st.caption(f"片内 {mapped['time_s']:.2f} 秒 · 模型最高分窗口截止于第 {preferred} 帧")
    for (cam, relative), col in zip(mapped["paths"].items(), st.columns(len(mapped["paths"]))):
        with col:
            st.markdown(f"**{NAMES[cam]}**")
            pic = image(ROOT/relative)
            st.image(pic, channels="BGR", width="stretch")
    example = BENCH/f"pretrained3_q90_{key}_evidence_h264.mp4"
    if example.is_file():
        with st.expander("播放并排证据视频"):
            st.video(str(example))

    series = read_json(directory/"pretrained.json")["views"]
    timeline(series)
    facts = ROOT/"outputs"/key/"multi"/"facts.json"
    report = ROOT/"outputs"/key/"multi"/"report.json"
    facts_data = read_json(facts) if facts.is_file() else None
    report_data = read_json(report) if report.is_file() else None
    if facts_data:
        with st.expander("已有的辅助观察和报告"):
            st.caption("来自此前的专项感知分析。")
            st.dataframe([{k:f.get(k) for k in ("fact_id","predicate","vehicle_id","value","time_s","status")}
                          for f in facts_data["facts"]], hide_index=True)
            if report_data:
                st.json(report_data, expanded=False)
    with st.expander("20 段案例的基准实测"):
        labels = {"accuracy":"事故判别正确率", "recall":"事故召回率",
                  "specificity":"无事故识别率", "localization_hits_0_5s":"定位在参考末帧 ±0.5 秒内"}
        summary = benchmark["summary"]
        st.dataframe([{"指标":label, **{mode:(f"{summary[mode][metric]:.1%}" if metric !=
                      "localization_hits_0_5s" else
                      f"{summary[mode][metric]}/{summary[mode]['localization_positive_total']}")
                      for mode in ("fixed","multi")}} for metric,label in labels.items()],
                     hide_index=True, column_config={"fixed":"单固定监控","multi":"多视角"})
    download({"case":key, "footage":"CARLA simulation", "decision":result, "risk_windows":series,
              "facts":facts_data,"report":report_data}, f"{key}_分析.json")


def review_uploaded(run):
    videos, series = run["videos"], run["scores"]
    best = highest(series)
    camera, scores = next(iter(series.items()))
    first = {camera:scores}
    thresholds = run["thresholds"]
    result = decisions(highest(first),best,thresholds)
    st.caption(f"最近一次完成的导入 · {run['source']}  |  实际计算耗时 {run['elapsed']:.1f} 秒")
    if len(videos) > 1:
        scorecards(result, baseline="基准单视角")
    else:
        st.metric("单视角结果", "检出疑似事故" if result["fixed"]["detected"] else "未触发事故报警")
        st.caption(f"最高分 {result['fixed']['score']:.3f} · 阈值 {thresholds['fixed']:.3f}")
    st.caption("导入结果使用本地检测模型及所设阈值。异常分数用于筛选复核片段。")
    st.subheader("同步取帧")
    at = st.slider("共同时间（秒）", min_value=run["start"], max_value=run["stop"],
                   value=min(run["stop"],max(run["start"],best["time_s"])), step=.05,
                   key=f"upload-preview-{run['temp'].name}")
    for (_, video), col in zip(videos.items(), st.columns(len(videos))):
        with col:
            st.text(video.label)
            st.caption(f"帧 {video.frame_at(at)+1} · {video.fps:.2f} FPS · 偏移 {video.offset_s:+.2f} 秒")
            try:
                st.image(snapshot(video,at), channels="BGR", width="stretch")
            except ValueError as exc:
                st.warning(str(exc))
    if "preview" not in run and st.button("生成同步回放"):
        target = Path(run["temp"].name)/"evidence-preview.mp4"
        try:
            with st.spinner("正在生成各路同期画面"):
                render_preview(videos, max(run["start"],best["start_s"]-.5),
                               min(run["stop"],best["time_s"]+1),target)
            run["preview"] = target
        except (ValueError, OSError, RuntimeError) as exc:
            st.warning(f"回放生成失败。{exc}")
    if "preview" in run:
        st.subheader("同步回放")
        st.video(str(run["preview"]))
    with st.expander("原视频独立播放"):
        for video in videos.values():
            st.caption(video.label)
            st.video(str(video.path))
    timeline(series)
    download({"footage":run["source"], "decision":result if len(videos)>1 else {"fixed":result["fixed"]},
              "sources":[{"label":v.label,"fps":v.fps,"frames":v.count,"offset_s":v.offset_s}
                         for v in videos.values()],
              "interval_s":[run["start"],run["stop"]], "elapsed_s":run["elapsed"],
              "risk_windows":series}, "导入视频_分析.json")


def upload_view():
    st.caption("第一路用于单视角基线。选择同一事件的视频后，可为各路填写时间偏移。")
    first = st.file_uploader("基准视角视频", type=["mp4","mov","avi","mkv","webm"], key="primary")
    others = st.file_uploader("其他视角视频", type=["mp4","mov","avi","mkv","webm"],
                              accept_multiple_files=True, key="other")
    source = st.selectbox("录像来源", ("来源未核实","真实录像","仿真录像"))
    slots = [first, *others] if first else []
    offsets = []
    if slots:
        with st.expander("对齐和检测设置", expanded=True):
            st.caption("共同时间 = 视频本地时间 + 偏移。其他视角晚 1.2 秒开始录制时，填写 +1.2。")
            offsets = [0.] + [st.number_input(f"{i+1}. {f.name} 时间偏移（秒）",
                       value=0., step=.1, key=f"offset-{i}-{f.file_id}") for i,f in enumerate(others,1)]
            columns = st.columns(2)
            start_requested = columns[0].number_input("分析起点（共同秒）", value=0., step=.1)
            end_requested = columns[1].number_input("分析终点（0 表示共同片段结束）", value=0., step=.1,
                                                   help="长录像可填写明确的起止时间，以减少 CPU 计算。")
            thresholds = {"fixed":columns[0].number_input("单监控阈值",0.,1.,.82,.01),
                          "multi":columns[1].number_input("多视角阈值",0.,1.,.92,.01)}
            st.caption("初始阈值参考仿真案例。真实录像需要单独验证阈值表现。")
        if st.button("开始分析", type="primary"):
            staging = tempfile.TemporaryDirectory(prefix="accident-dashboard-")
            with st.status("读取视频", expanded=True) as status:
                try:
                    videos = {}
                    for i, (upload,offset) in enumerate(zip(slots,offsets)):
                        path = Path(staging.name)/f"view_{i}{Path(upload.name).suffix.lower()}"
                        path.write_bytes(upload.getbuffer())
                        camera = ("roadside","dash_a","dash_b")[i] if i<3 else f"视角 {i+1}"
                        videos[camera] = open_video(path, upload.name, offset)
                    lo, hi = shared_range(videos)
                    start = max(lo,start_requested)
                    stop = min(hi,end_requested) if end_requested else hi
                    if stop-start < 1.5:
                        raise ValueError("共同时间段不足 1.5 秒，请检查偏移或扩大分析区间。")
                    compiled, lock = engine()
                    with lock:
                        scores, elapsed = analyze(compiled,videos,start,stop,
                                                  lambda text: status.update(label=text))
                    st.session_state["upload_run"] = dict(temp=staging, videos=videos, source=source,
                         scores=scores, elapsed=elapsed, start=start,stop=stop,thresholds=thresholds)
                    status.update(label="检测完成", state="complete", expanded=False)
                except (ValueError, OSError, RuntimeError, cv2.error) as exc:
                    staging.cleanup()
                    status.update(label="分析失败", state="error")
                    st.error(str(exc))
    if "upload_run" in st.session_state:
        review_uploaded(st.session_state["upload_run"])


st.set_page_config(page_title="多视角事故检测", layout="wide")
st.title("多视角事故检测")
benchmark, available = local_cases()
pages = ("选择现有案例","导入本地视频") if available else ("导入本地视频",)
page = st.sidebar.radio("视频来源", pages)
with st.sidebar.expander("数据来源"):
    st.write("内置案例来自 CARLA 仿真；本地导入支持真实录像。")
    st.markdown("[DeepAccident 仿真数据](https://deepaccident.github.io/) · "
                "[TUMTraf-Accid3nD 真实路侧数据](https://accident-dataset.github.io/) · "
                "[DoTA 真实行车记录仪数据](https://github.com/MoonBlvd/Detection-of-Traffic-Anomaly)")
if page == "选择现有案例":
    case_view(benchmark, available)
else:
    upload_view()
