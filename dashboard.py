"""CrashLens local multi-view review workstation (Streamlit entry point)."""
import base64
from collections import defaultdict
from dataclasses import replace
import json
import math
from pathlib import Path
import tempfile
import threading

import cv2
import streamlit as st
import streamlit.components.v1 as components

from dashboard_results import (ROOT, NAMES, case_data, evidence_index, evidence_rows,
                               inside, inventory, realign, report_routes, segments)
from accident_fusion import DEFAULT_THRESHOLDS
from dashboard_video import align_uploads, detect_upload, open_video, shared_range, snapshot

component = components.declare_component("crashlens_workstation", path=str(ROOT / "dashboard_ui"))
CAMERAS = tuple(NAMES)


@st.cache_resource
def engine():
    from accident_pretrained import model
    return model(), threading.Lock()


def highest(series):
    return max((entry for entries in series.values() for entry in entries), key=lambda entry: entry["score"])


def decisions(fixed, multi, thresholds):
    return {mode: {**event, "threshold": thresholds[mode], "detected": event["score"] >= thresholds[mode]}
            for mode, event in (("fixed", fixed), ("multi", multi))}


def encode(pic, width):
    if pic is None:
        return None
    if pic.shape[1] > width:
        pic = cv2.resize(pic, (width, max(1, round(pic.shape[0]*width/pic.shape[1]))),
                         interpolation=cv2.INTER_AREA)
    ok, value = cv2.imencode(".jpg", pic, [cv2.IMWRITE_JPEG_QUALITY, 84])
    return "data:image/jpeg;base64,"+base64.b64encode(value).decode() if ok else None


@st.cache_data(max_entries=100)
def still(path, mtime, width):
    try:
        from ingest import image
        return encode(image(path), width)
    except (OSError, ValueError, cv2.error):
        return None


@st.cache_data(max_entries=100)
def video_still(video, exact_frame, width):
    try:
        return encode(snapshot(video, video.offset_s + (exact_frame-1)/video.fps), width)
    except (ValueError, OSError, cv2.error):
        return None


def disk_still(path, width):
    if not path:
        return None
    try:
        return still(str(path), path.stat().st_mtime_ns, width)
    except OSError:
        return None


def blank(case="未载入", frames=None, **parts):
    return dict(case=case, frames=frames or [], root=ROOT, facts_dir=ROOT, report_refs=True,
                provenance={}, matches={}, detection={}, sync_log={}, facts={}, report={}, **parts)


def upload_panel():
    with st.popover("导入录像"):
        primary = st.file_uploader("基准视角", type=["mp4","mov","avi","mkv","webm"], key="primary")
        add = st.file_uploader("补充视角（最多两路）", type=["mp4","mov","avi","mkv","webm"],
                               accept_multiple_files=True, key="others")
        if not primary:
            return
        clips = [primary] + add[:2]
        cols = st.columns(3)
        offsets = [0.] + [cols[i].number_input(f"{NAMES[CAMERAS[i]]}偏移（s）", value=0., step=.1,
                            min_value=-3600., max_value=3600., key=f"offset-{i}-{f.file_id}") for i, f in enumerate(clips[1:], 1)]
        source = cols[0].selectbox("素材来源", ("未核实", "仿真录像", "真实录像"))
        if st.button("载入录像", key="stage"):
            temp = tempfile.TemporaryDirectory(prefix="crashlens-")
            try:
                vids = {}
                for i, (f, offset) in enumerate(zip(clips, offsets)):
                    path = Path(temp.name) / f"camera-{i}{Path(f.name).suffix.lower()}"
                    path.write_bytes(f.getbuffer())
                    vids[CAMERAS[i]] = open_video(path, f.name, offset)
                st.session_state.upload = dict(temp=temp, videos=vids, original_videos=vids, source=source, detection={})
                st.session_state.workspace = "upload"
                st.rerun()
            except (OSError, ValueError, cv2.error) as exc:
                temp.cleanup()
                st.error(str(exc))


def from_upload(run):
    if not run:
        return blank()
    videos = run["videos"]
    lo = min(v.offset_s for v in videos.values())
    hi = max(v.last_s for v in videos.values())
    # Preview samples at the fastest source rate (capped at 60); on every
    # sample retain the source number, not just a fractional seek position.
    fps = min(60., max(v.fps for v in videos.values()))
    count = max(1, math.ceil((hi-lo)*fps)+1) if math.isfinite(hi-lo) else 24001
    result = blank("本地导入", footage=run["source"],
                   fps=fps, videos=videos)
    # Prevent a long recording or mistaken offset from exhausting memory.
    if not math.isfinite(hi-lo) or count > 24000:
        result["note"] = "预览超出 24,000 帧；请先截取复核片段。"
    else:
        for i in range(count):
            now = min(hi, lo+i/fps)
            tracks = {cam: dict(source_frame_id=v.frame_at(now)+1)
                      for cam, v in videos.items() if v.offset_s-1e-7 <= now <= v.last_s+1e-7}
            result["frames"].append(dict(frame_id=i+1, time_s=now, tracks=tracks))
    result["sync_log"] = {"views": {cam: dict(offset_s=v.offset_s, status="reference" if i==0 else "manual")
                                    for i, (cam, v) in enumerate(videos.items())}}
    if run.get("sync_log"):
        result["sync_log"] = run["sync_log"]
        result["matches"] = run["matches"]
        result["upload_tracks"] = run.get("upload_tracks", [])
        missing = [cam for cam, plan in run["sync_log"]["views"].items()
                   if plan["status"] == "unresolved"]
        if missing:
            result["note"] = "未对齐，已排除：" + "、".join(missing)
        for frame in result["frames"]:
            for camera, plan in run["sync_log"]["views"].items():
                if plan["status"] == "unresolved":
                    frame["tracks"].pop(camera, None)
    result["detection"] = run["detection"]
    result["provenance"] = {"detection": "本地分析"} if run["detection"] else {}
    return result


def analyze_panel(run):
    if not run:
        return
    with st.expander("复核  /  重新计算本地录像"):
        if run["detection"]:
            st.caption(f"检测完成 · {run['detection']['elapsed_s']:.2f} 秒 · 结果见证据标签")
        vids = run["videos"]
        if len(vids) > 1:
            automatic = st.checkbox("自动估计时间偏移", value=True)
            if st.button("对齐并匹配车辆"):
                try:
                    with st.spinner("逐路跟踪并核对车辆身份"):
                        cache = ROOT / "data" / "upload_cache"
                        cache.mkdir(parents=True, exist_ok=True)
                        with tempfile.TemporaryDirectory(dir=cache) as tmp:
                            upload_tracks = []
                            def capture_tracks(groups):
                                for cam, tracks in groups.items():
                                    video = run["original_videos"][cam]
                                    for rows in tracks.values():
                                        for row in rows:
                                            source = video.frame_at(video.offset_s + (row["frame_id"]-1)/10) + 1
                                            upload_tracks.append(dict(row, source_frame_id=source))
                            log, matches = align_uploads(run["original_videos"], Path(tmp), automatic,
                                                         on_tracks=capture_tracks)
                    updated = {cam: replace(video, offset_s=log["views"][cam]["offset_s"] or 0.)
                               for cam, video in run["original_videos"].items()}
                    run.update(sync_log=log, matches=matches, upload_tracks=upload_tracks, videos=updated, detection={},
                               revision=run.get("revision", 0)+1)
                    st.rerun()
                except (ValueError, RuntimeError, OSError, cv2.error) as exc:
                    st.error(f"对齐失败：{exc}")
            unresolved = [cam for cam, plan in run.get("sync_log", {}).get("views", {}).items()
                          if plan["status"] == "unresolved"]
            if unresolved:
                st.warning("以下视角未对齐，已排除：" + "、".join(unresolved) +
                           "。可在导入时填写偏移，重新载入后取消自动估计再匹配。")
                vids = {k: v for k, v in vids.items() if k not in unresolved}
        lo, hi = shared_range(vids)
        if hi-lo < 1.5:
            st.caption("共同区间不足 1.5 秒；可以逐路浏览，不能运行共同窗口检测。")
            return
        c = st.columns(4)
        start = c[0].number_input("起点（共同秒）", value=lo, min_value=lo, max_value=hi)
        stop = c[1].number_input("终点（共同秒）", value=hi, min_value=lo, max_value=hi)
        limits = {"fixed":c[2].number_input("单视角阈值",0.,1.,DEFAULT_THRESHOLDS["fixed"],.01),
                  "multi":c[3].number_input("多视角阈值",0.,1.,DEFAULT_THRESHOLDS["multi"],.01)}
        if st.button("计算", key="analyze"):
            try:
                with st.spinner("本地计算中"):
                    compiled, lock = engine()
                    with lock:
                        detection = detect_upload(compiled, vids, start, stop, limits)
                run["revision"] = run.get("revision", 0) + 1
                run["detection"] = detection
                # The component is emitted before this expander on a Streamlit run.
                st.rerun()
            except (ImportError, ValueError, OSError, RuntimeError, cv2.error) as exc:
                st.error(f"未能计算：{exc}。原始录像仍可复核。")


def camera_list(data):
    cams = {cam for f in data["frames"] for cam in f["tracks"]}
    cams.update(data["sync_log"].get("views", {}))
    return sorted(cams, key=lambda c: (CAMERAS.index(c) if c in CAMERAS else 9, c))


@st.cache_data(max_entries=12)
def read_track_rows(path, mtime):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8-sig").splitlines()]


def vehicle_overlays(data):
    groups = {(m["camera"], m["local_id"]): g["global_id"]
              for g in data["matches"].get("matches", []) for m in g["members"]}
    path = data.get("tracks_file")
    rows = data.get("upload_tracks", [])
    if path and path.is_file():
        rows = read_track_rows(str(path), path.stat().st_mtime_ns)
    dimensions = {}
    boxes = defaultdict(lambda: defaultdict(list))
    for row in rows:
        cam = row["camera_id"]
        local_id = row["local_id"]
        if local_id is None:
            continue
        global_id = groups.get((cam, local_id))
        identity = global_id or f"L{local_id}"
        if cam not in dimensions:
            video = data.get("videos", {}).get(cam)
            path = next((p for f in data["frames"]
                        if (p := inside(data["root"], f["tracks"].get(cam, {}).get("path")))), None) if not video else None
            if video:
                frame = snapshot(video, video.offset_s)
            elif path:
                from ingest import image
                frame = image(path)
            else:
                continue
            height, width = frame.shape[:2]
            dimensions[cam] = width, height
        width, height = dimensions[cam]
        x1, y1, x2, y2 = [max(0., min(1., v / size)) for v, size in
                          zip(row["bbox_xyxy"], (width, height, width, height))]
        boxes[cam][row.get("source_frame_id", row["frame_id"])].append(
            [identity, x1, y1, x2-x1, y2-y1, bool(global_id)])
    return {cam: dict(aspect=w/h, frames=dict(boxes[cam]))
            for cam, (w, h) in dimensions.items()}


def workspace_payload(data, state):
    frames = data["frames"]
    seq = state.get("seq", 0)
    i = max(0, min(len(frames)-1, state.get("index", 0)))
    f = frames[i] if frames else {}
    cameras = camera_list(data)
    camera = state.get("camera") or (cameras[0] if cameras else None)
    active = state.get("evidence")
    rows = evidence_rows(data)
    selected = next((e for e in rows if e["id"] == active), None)
    offsets = data["sync_log"].get("views", {})
    legacy = data["provenance"].get("frame_map") in ("旧版专项输出", "MVP")
    panels = {}
    independent = state.get("independent", False)
    tracks = frames_for_cameras(frames) if independent else {}
    for cam in cameras:
        step = tracks.get(cam, [])
        at = state.get("local", {}).get(cam, 0)
        view = frames[step[min(max(0, at), len(step)-1)]] if independent and step else f
        spot = view.get("tracks", {}).get(cam, {})
        source = spot.get("source_frame_id")
        width = 1280 if camera == cam else 480
        annotated = False
        if cam in data.get("videos", {}) and source is not None:
            img = video_still(data["videos"][cam], source, width)
        else:
            path = inside(data["root"], spot.get("path"))
            if selected and selected.get("camera") == cam and not independent and (
                selected.get("source_id") == source and source is not None
                or selected.get("global_frame") == f.get("frame_id") and selected.get("source_id") is None
                or state.get("unmapped")
            ):
                if not path or state.get("unmapped"):
                    path = inside(data["root"], selected.get("source"))
                    if not path:
                        path = inside(data["facts_dir"], selected.get("annotated"))
                        annotated = bool(path)
                if selected.get("source_id") is not None or state.get("unmapped"):
                    source = selected.get("source_id")
            img = disk_still(path, width)
        sync = offsets.get(cam, {})
        local_time = spot.get("local_time_s")
        if local_time is None and cam in data.get("videos", {}) and source is not None:
            local_time = (source-1)/data["videos"][cam].fps
        if local_time is None and spot and legacy:
            local_time = view.get("time_s")
        panels[cam] = dict(image=img, source=source, time=local_time,
                           offset=sync.get("offset_s") if not legacy else 0,
                           sync=sync.get("status") if not legacy else "MVP",
                           count=len(step), index=at, annotated=annotated,
                           missing=not bool(spot), reason=sync.get("reason"))
    identification = defaultdict(list)
    for match in data["matches"].get("matches", []):
        for member in match.get("members", []):
            identification[match.get("global_id", "")].append(
                f"{NAMES.get(member.get('camera'), member.get('camera'))}:L{member.get('local_id')}")
    report = data["report"]
    return dict(case=data["case"], footage=data.get("footage", "CARLA 仿真" if data["case"].startswith("case") else ""),
                frames=len(frames), times=[x["time_s"] for x in frames], tick=i, frame=f.get("frame_id"),
                time=f.get("time_s"), seq=seq, camera=camera, active=active, panels=panels,
                cameras=cameras, names=NAMES, coverage=segments(frames, cameras), rows=rows,
                facts=data["facts"].get("facts", []), report=report, reportRefs=data["report_refs"],
                matches=dict(identification), unmatched=data["matches"].get("unmatched", []),
                modes=data["detection"].get("modes", {}), provenance=data["provenance"],
                independent=independent, unmapped=state.get("unmapped", False),
                note=data.get("note"), fps=data.get("fps", data.get("frame_map", {}).get("fps", 10)))


def frames_for_cameras(frames):
    track = defaultdict(list)
    for i, f in enumerate(frames):
        for cam in f["tracks"]:
            track[cam].append(i)
    return track


def apply_action(data, state, act):
    frames = data["frames"]
    action = act.get("action")
    if action != "prepare":
        state.pop("initial_alert", None)
    cameras = camera_list(data)
    if action == "camera" and act.get("camera") in cameras:
        state["camera"] = act["camera"]
        state["evidence"] = None
        state["unmapped"] = False
    elif action == "mode":
        state["independent"] = bool(act.get("value"))
        if state["independent"]:
            state["local"] = {}
            state["evidence"] = None
            state["unmapped"] = False
    elif action == "seek" and isinstance(act.get("index"), int):
        if state.get("independent") and act.get("camera") in cameras:
            state.setdefault("local", {})[act["camera"]] = max(0, act["index"])
        else:
            state["index"] = max(0, min(act["index"], len(frames)-1))
        state["evidence"] = None
        state["unmapped"] = False
    elif action == "evidence":
        row = next((e for e in evidence_rows(data) if e["id"] == act.get("id")), None)
        if row:
            state.update(camera=row["camera"], evidence=row["id"], independent=False)
            idx = evidence_index(frames, row)
            state["unmapped"] = idx is None
            if idx is not None:
                state["index"] = idx
    state["seq"] = act["seq"]


def app():
    st.set_page_config(page_title="CrashLens / 事故复核台", layout="wide")
    st.markdown("""<style>
    :root {color-scheme:dark;--workstation-ui:"Microsoft YaHei","微软雅黑","Noto Sans CJK SC","Noto Sans SC",system-ui,sans-serif}
    .stApp {background:#191c1d;color:#dce0de}
    .stApp,.stApp :is(button,input,select,textarea,label,p),[data-baseweb="select"],[data-baseweb="menu"] {
      font-family:var(--workstation-ui)
    }
    [data-testid="stMainBlockContainer"] {padding:10px 12px;max-width:none}
    [data-testid="stHeader"] {display:none}
    .st-key-workspace_tools [data-testid="stVerticalBlock"] {gap:6px}
    .st-key-workspace_tools [data-baseweb="select"]>div {min-height:30px;background:#282e2e;color:#d9dfdd;border:1px solid #404b48;border-radius:0;font-size:12px}
    .st-key-workspace_tools button {min-height:30px;padding:2px 10px;border-radius:0;border:1px solid #404b48;background:#282e2e;color:#d9dfdd;font-size:12px}
    .st-key-workspace_tools button:hover {color:#9bddd2;border-color:#67928c}
    iframe {display:block;width:100%;border:0}
    [data-testid="stVerticalBlock"] {gap:8px}
    </style>""", unsafe_allow_html=True)
    all_cases = inventory()
    ready = next((case for case in all_cases if (ROOT / "data/input" / case).is_dir()), None)
    case_default = ("case", ready) if ready else ("upload", None)
    st.session_state.setdefault("workspace", case_default[0])
    st.session_state.setdefault("selected_case", case_default[1])
    run = st.session_state.get("upload")
    with st.container(key="workspace_tools"):
        top = st.columns([1.5, 1, 1.1, 1.1, 3.8, 1.1], gap="small")
    with top[2]:
        upload_panel()
    label = top[0].selectbox("案例源", ["本地导入"] + all_cases,
                index=(1+all_cases.index(st.session_state.selected_case)
                       if st.session_state.workspace == "case" and st.session_state.selected_case in all_cases else 0),
                label_visibility="collapsed", key=f"input-{run['temp'].name if run else 'base'}")
    mode = top[1].selectbox("输出", ["multi","fixed"], format_func={"multi":"多视角","fixed":"固定视角"}.get,
                            label_visibility="collapsed")
    route = None
    if label == "本地导入":
        data = from_upload(run)
    else:
        routes = report_routes(label, mode)
        if routes:
            route = top[4].selectbox("报告路线", [None, *routes],
                    format_func={None:"报告 · 默认", "offline":"报告 · 离线",
                                 "qwen_then_deepseek":"报告 · Qwen → DeepSeek",
                                 "deepseek_vision":"报告 · DeepSeek Vision"}.get,
                    label_visibility="collapsed", key=f"route-{label}-{mode}")
        data = case_data(label, mode=mode, route=route)
    key = f"{label}/{mode}/{route or 'default'}" + (run["temp"].name if label == "本地导入" and run else "")
    if label == "本地导入" and run:
        key += f"/{run.get('revision', 0)}"
    manual = st.session_state.setdefault("case_offsets", {})
    if label != "本地导入" and camera_list(data):
        with top[3].popover("校正偏移"):
            columns = st.columns(len(camera_list(data)))
            cams = {}
            old_views = data["sync_log"].get("views", {})
            for col, cam in zip(columns, camera_list(data)):
                old = old_views.get(cam, {}).get("offset_s")
                if cam == "roadside":
                    col.caption("路侧 · 基准")
                    continue
                edit = col.checkbox(f"校正 {NAMES.get(cam, cam)}", key=f"edit-{key}-{cam}")
                if edit:
                    cams[cam] = col.number_input(f"{NAMES.get(cam, cam)} 偏移（s）", -3600.,3600.,
                        float(old or 0.), .1, key=f"local-{key}-{cam}")
            if st.button("应用偏移", key=f"apply-{key}"):
                manual[key] = cams
            if key in manual and st.button("恢复原时间表", key=f"reset-{key}"):
                del manual[key]
        try:
            data = realign(data, manual.get(key))
        except ValueError as exc:
            st.warning(str(exc))
        if data.get("note") and manual.get(key):
            key += "/adjusted/" + repr(sorted(manual[key].items()))
    state = st.session_state.setdefault("review_states", {}).setdefault(key, {})
    if "index" not in state:
        alarm = next((row for row in evidence_rows(data)
                      if row["kind"] == "alarm" and row["id"] == mode.upper()), None)
        if alarm:
            index = evidence_index(data["frames"], alarm)
            if index is not None:
                state.update(index=index, camera=alarm["camera"], evidence=alarm["id"], initial_alert=True)
    if (label != "本地导入" and mode == "multi" and data.get("reference")
            and not data.get("note") and not data["tracks_file"].is_file()):
        from dashboard_analysis import analyze_case
        retry = state.get("tracking_failed") and top[4].button("重试车辆跟踪", key="track-"+label)
        if not state.get("tracking_failed") or retry:
            try:
                with st.spinner(f"正在为 {label} 跟踪车辆并匹配镜头，首次分析通常需要几十秒…"):
                    analyze_case(label)
                data = case_data(label, mode=mode, route=route)
                state.pop("tracking_failed", None)
            except (ValueError, OSError, RuntimeError, cv2.error) as exc:
                state["tracking_failed"] = str(exc)
        if state.get("tracking_failed"):
            st.warning(f"车辆跟踪失败：{state['tracking_failed']}")
    if (route is None and data["report"].get("route") == "offline"
            and data["report_refs"] and data["facts"]):
        from decide import evidence_report
        from dashboard_results import read
        bundle = data["facts"]
        report = evidence_report(bundle["facts"], bundle["evidence"], read(ROOT / "rules.json"))
        data = dict(data, report={**data["report"], **report})
    from dashboard_results import incident_review, participant_annotation, report_participants
    review = incident_review(data, mode)
    participants = report_participants(data, review, evidence_rows(data))
    if review or participants:
        if participant_annotation(data) and participants:
            vehicles = [actor["name"] for actor in participants if actor["kind"] == "vehicle"]
            report = dict(collision="visible", participants=vehicles,
                          participant_behaviors=participants, source="frame_review",
                          model_report=data["report"])
            if review and review["kind"] == "reviewed_collision":
                review["vehicles"] = vehicles
        else:
            report = {**data["report"], "participant_behaviors": participants}
        if review:
            report["incident_review"] = review
        data = dict(data, report=report)
    preview = workspace_payload(data, state)
    preview["overlays"] = vehicle_overlays(data)
    preview["mode"] = mode
    preview["reference"] = data.get("reference") or {}
    preview["initialAlert"] = state.get("initial_alert", False)
    if state.pop("prepare", False):
        from dashboard_playback import prepare_playback
        try:
            st.session_state.playback = (key, prepare_playback(data, preview["cameras"]))
        except (OSError, ValueError, RuntimeError) as exc:
            preview["note"] = f"播放准备失败，请检查素材。{exc}"
    clip_key, clips = st.session_state.get("playback", (None, {}))
    if clip_key == key and st.runtime.exists():
        preview["frameNumbers"] = [f["frame_id"] for f in data["frames"]]
        media = st.runtime.get_instance().media_file_mgr
        preview["streams"] = {
            cam: dict(meta, url=media.add(blob, "video/mp4", f"review-{cam}"))
            for cam, (blob, meta) in clips.items()}
    elif clip_key != key:
        st.session_state.pop("playback", None)
    result = component(payload=preview, key="review-"+key, default=None)
    if isinstance(result, dict) and isinstance(result.get("seq"), (float,int)) and result["seq"] > state.get("seq",0):
        if result.get("action") == "prepare":
            state["prepare"] = True
        apply_action(data, state, result)
        st.rerun()
    export = {k: data[k] for k in ("case","provenance","detection","facts","report","matches","sync_log")}
    export["selection"] = {
        "camera":preview["camera"], "time_s":preview["time"], "frame_id":preview["frame"],
        "source_frame_id":preview["panels"].get(preview["camera"], {}).get("source"),
        "evidence_id":preview["active"], "independent":preview["independent"],
        "unmapped":preview["unmapped"],
    }
    top[5].download_button("导出 JSON", json.dumps(export,ensure_ascii=False,indent=2,allow_nan=False),
                           file_name=f"{data['case']}_review.json", mime="application/json")
    if label == "本地导入":
        analyze_panel(run)


app()
