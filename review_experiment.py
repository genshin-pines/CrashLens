"""Asynchronous CrashLens review, blinded input, and separate quality scoring."""
import csv
from dataclasses import replace
import json
from pathlib import Path
from queue import Empty, Queue
from statistics import median
from threading import Thread
from time import perf_counter

from dashboard_results import NAMES, number

FIELDS = ("reviewer_id","case_id","method","input_mode","cache_state","human_s","machine_s",
          "total_s","offset_error_s","match_correct","evidence_correct","selected_camera",
          "selected_source_frame_id","notes","phase","outcome","offsets","matches",
          "machine_reference_s","manual_correction","selected_common_time_s","assistance_source","collision_assessment")
CAMERAS = tuple(NAMES)


def append(path, row):
    path.parent.mkdir(parents=True, exist_ok=True)
    header = not path.is_file() or not path.stat().st_size
    if not header:
        with path.open(encoding="utf-8-sig", newline="") as f:
            if tuple(next(csv.reader(f), [])) != FIELDS:
                raise ValueError("CSV 表头不兼容；请选择新的输出路径")
    with path.open("a", encoding="utf-8" if not header else "utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, FIELDS)
        if header:
            w.writeheader()
        w.writerow(row)


def manifest_at(path, case):
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    if raw.get("case_id") != case:
        raise ValueError("输入清单的 case_id 与命令行不一致")
    views = raw["views"]
    if "roadside" not in views or len(views) < 2 or set(views) - set(CAMERAS):
        raise ValueError("清单需提供 roadside 及至少一路车载视角")
    for p in views.values():
        if not isinstance(p, str) or not p.strip():
            raise ValueError("views 的值必须是视频路径")
    limit = raw.get("timeout_s", 300)
    if not number(limit) or not 1 <= limit <= 7200:
        raise ValueError("timeout_s 必须在 1–7200 秒")
    return raw, float(limit)


def offsets_of(hint, views):
    raw = (hint.get("sync_log") or {}).get("views") or {}
    return {"roadside": 0., **{c:raw.get(c, {}).get("offset_s")
                if raw.get(c, {}).get("status") in ("manual","estimated","reference") else None
                for c in views if c != "roadside"}}


def comparable_groups(rows):
    """Use only strata with success in both modes; disclose all outcomes."""
    groups = {}
    for row in rows:
        if row["quality_pass"] != 1 or row["phase"] == "smoke":
            continue
        key = (row["case_id"],row["input_mode"],row["cache_state"],row["phase"])
        modes = groups.setdefault(key, {"manual":[], "assisted":[]})
        modes[row["method"]].append(float(row["total_s"]))
    return [{"case": key[0], "input_mode": key[1], "cache_state": key[2], "phase": key[3],
             "manual_n":len(v["manual"]), "assisted_n":len(v["assisted"]),
             "manual_median_s":median(v["manual"]), "assisted_median_s":median(v["assisted"]),
             "savings":1-median(v["assisted"])/median(v["manual"])}
            for key, v in groups.items() if v["manual"] and v["assisted"] and median(v["manual"])>0]


def match_pair(value):
    # Order of the two local IDs is not meaningful.
    a, sep, b = str(value).partition("=")
    if not sep:
        return a.strip()
    return "=".join(sorted((a.strip(), b.strip())))


def score_row(row, ref):
    offsets = json.loads(row["offsets"] or "{}")
    expected = ref.get("offsets", {})
    errors = [abs(offsets[c]-o) if number(offsets.get(c)) else None for c,o in expected.items()]
    error = max(errors) if errors and all(e is not None for e in errors) else None
    match = {match_pair(x) for x in json.loads(row["matches"] or "[]")}
    true_match = {match_pair(x) for x in (ref.get("matches") or [])}
    target = (ref.get("evidence") or {}).get(row["selected_camera"])
    if row["selected_source_frame_id"]:
        frame = int(row["selected_source_frame_id"])
    else:
        frame = -1
    evidence_ok = int(bool(target and target[0] <= frame <= target[1]))
    match_ok = int(true_match == match) if "matches" in ref else None
    toler = ref.get("offset_tolerance_s", .2)
    collision_ok = "collision" not in ref or row.get("collision_assessment") == ref["collision"]
    quality = int(row["outcome"]=="complete" and bool(evidence_ok) and collision_ok
                  and (match_ok is None or match_ok == 1)
                  and (not expected or error is not None and error <= toler))
    return dict(row, offset_error_s=error, match_correct=match_ok, evidence_correct=evidence_ok,
                quality_pass=quality)


def score_sessions(input_path, reference, output, phase):
    refs = json.loads(reference.read_text(encoding="utf-8-sig"))
    with input_path.open(encoding="utf-8-sig",newline="") as f:
        rows = [score_row(row, refs[row["case_id"]]) for row in csv.DictReader(f) if row["phase"] == phase]
    if not rows:
        raise ValueError("所选阶段没有记录")
    if phase=="formal" and any(refs[r["case_id"]].get("status")!="independently_reviewed" for r in rows):
        raise ValueError("正式评分需要 independently_reviewed 参考答案")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w",encoding="utf-8-sig",newline="") as f:
        writer = csv.DictWriter(f, [*FIELDS, "quality_pass"])
        writer.writeheader()
        writer.writerows(rows)
    counts = {m:{k:sum(1 for r in rows if r["method"]==m and
                      (bool(r["quality_pass"]) if k=="passed" else r["outcome"]==k))
                 for k in ("passed","complete","cancelled","timeout","failed")} for m in ("manual","assisted")}
    print(json.dumps(dict(phase=phase, outcomes=counts, comparisons=comparable_groups(rows)),
                     ensure_ascii=False, indent=2))


def read_before(prompt, expires):
    queue = Queue(maxsize=1)

    def worker():
        try:
            queue.put(input(prompt))
        except EOFError:
            queue.put(None)

    Thread(target=worker, daemon=True).start()
    try:
        answer = queue.get(timeout=max(0, expires-perf_counter()))
    except Empty as exc:
        raise TimeoutError() from exc
    if answer is None:
        raise KeyboardInterrupt()
    return answer


def review_async(case, method, reviewer, manifest, output, phase):
    import cv2
    import numpy as np

    from dashboard_video import open_video, snapshot

    raw, deadline = manifest_at(manifest, case)
    if phase != "smoke" and reviewer.upper().startswith(("AUTO-","SMOKE-")):
        raise ValueError("自动试跑只能使用 --phase smoke")
    if phase == "formal" and raw.get("kind") != "formal_candidate":
        raise ValueError("正式试验必须使用明确审核过的 formal_candidate 清单")
    started = perf_counter()
    machine_s = 0.
    machine_ref = None
    cache = raw.get("cache_state", "unspecified")
    assist_source = "none"
    guessed, confirmed_matches = {}, []
    source_frame, common, selected = None, None, ""
    correction = False
    collision_assessment = ""
    outcome = "failed"
    note = ""
    hint = {}
    human_begin = started
    window = "CrashLens review | 1-3 camera / A D step / J L x10 / O offsets / V vehicle IDs / Enter submit"
    created = False
    try:
        videos = {c:open_video(manifest.parent/p,c) for c,p in raw["views"].items()}
        observations = {}
        if raw.get("observations"):
            observations = json.loads((manifest.parent/raw["observations"]).read_text(encoding="utf-8-sig"))
        cameras = list(videos)
        camera = cameras[0]
        at = {c:0 for c in videos}
        if method == "assisted":
            begin = perf_counter()
            hintfile = raw.get("assistance")
            if not hintfile:
                raise ValueError("辅助条件需要指定同一素材的 assistance JSON")
            hint = json.loads((manifest.parent/hintfile).read_text(encoding="utf-8-sig"))
            if hint.get("case_id") != case:
                raise ValueError("辅助 JSON 不属于当前案例")
            if phase == "formal" and str(hint.get("origin","")).startswith("pilot_"):
                raise ValueError("试跑预置辅助不可用于正式条件")
            machine_s = perf_counter()-begin
            machine_ref = hint.get("machine_reference_s")
            assist_source = "cached_help"
        guessed = offsets_of(hint, videos)
        human_begin = perf_counter()
        linked = method=="assisted" and any(number(guessed.get(c)) for c in cameras[1:])
        detect = (hint.get("detection") or {}).get("modes",{}).get("multi") or {}
        candidate = detect.get("candidate") or {}
        if linked and detect.get("status")=="ok" and number(candidate.get("end_s")):
            camera = candidate.get("camera") if candidate.get("camera") in videos else camera
            if guessed.get(camera) is not None:
                v=videos[camera]
                at[camera]=replace(v,offset_s=guessed[camera]).frame_at(candidate["end_s"])
        match_data = (hint.get("matches") or {}).get("matches", [])
        # Advisory correspondences are never copied into the participant answer.
        match_lines = [str(g.get("global_id"))+" = "+" / ".join(
            f"{p.get('camera')}:L{p.get('local_id')}" for p in g.get("members", [])) for g in match_data]
        print("任务：独立估计各路起点偏移，记录同一车辆的局部 ID 对，选择可支持判断的源镜头和源帧。")
        print("1/2/3 换镜头；A/D 单步；J/L 十步；O 偏移；V 录入车辆 ID；C 碰撞判断；回车提交；Esc 取消。")
        if match_lines:
            print("辅助匹配候选（需人工确认）：\n"+"\n".join(match_lines))
        cv2.namedWindow(window, cv2.WINDOW_NORMAL)
        created = True
        while perf_counter()-started < deadline:
            current = videos[camera]
            now = at[camera]/current.fps
            origin = guessed.get(camera)
            panels = []
            shown = {}
            for cam, v in videos.items():
                offset = guessed.get(cam)
                local = now+origin-offset if linked and origin is not None and offset is not None else at[cam]/v.fps
                shown[cam] = local
                visible = 0 <= local <= v.last_s+1e-7
                try:
                    image = cv2.resize(snapshot(v,local),(450,254)) if visible else np.zeros((254,450,3),np.uint8)
                except ValueError:
                    image = np.zeros((254,450,3),np.uint8)
                    visible = False
                text = f"{cam} | F{v.frame_at(local)+1} | {local:.2f}s" if visible else f"{cam} | no frame"
                if visible:
                    for item in observations.get(cam,{}).get(str(v.frame_at(local)+1),[]):
                        x1,y1,x2,y2 = [int(max(0,min(.999,p))*s) for p,s in zip(item["box"],(450,254,450,254))]
                        cv2.rectangle(image,(x1,y1),(x2,y2),(116,168,173),1)
                        cv2.putText(image,"L"+str(item["id"]),(x1,max(12,y1-3)),
                                    cv2.FONT_HERSHEY_SIMPLEX,.37,(154,214,215),1)
                cv2.putText(image,text,(7,22),cv2.FONT_HERSHEY_SIMPLEX,.50,
                            (120,246,220) if cam==camera else (225,225,225),1)
                panels.append(image)
            cv2.imshow(window,np.hstack(panels))
            key = cv2.waitKey(50) & 255
            if key == 27 or cv2.getWindowProperty(window,cv2.WND_PROP_VISIBLE) < 1:
                outcome = "cancelled"
                break
            if key in (10,13):
                selected = camera
                source_frame = current.frame_at(now)+1
                common = now+origin if origin is not None else None
                outcome = "complete"
                break
            if key in (ord("1"),ord("2"),ord("3")) and (i:=key-ord("1")) < len(cameras):
                camera = cameras[i]
                if linked and 0 <= shown[camera] <= videos[camera].last_s:
                    at[camera] = videos[camera].frame_at(shown[camera])
            if key in (ord("o"),ord("O")):
                for cam in cameras:
                    if cam=="roadside":
                        continue
                    val = read_before(f"{cam} 共同秒偏移（当前 {guessed.get(cam)}，回车保留）: ", started+deadline).strip()
                    if val:
                        try:
                            revised = float(val)
                            if not number(revised):
                                raise ValueError()
                        except ValueError:
                            print("偏移须为有限数字，未修改。")
                            continue
                        correction |= method=="assisted" and revised!=guessed.get(cam)
                        guessed[cam] = revised
            if key in (ord("c"),ord("C")):
                val=read_before("碰撞判断（yes/no/unknown）: ",started+deadline).strip().lower()
                if val in ("yes","no","unknown"):
                    collision_assessment=val
                else:
                    print("未记录：请填 yes、no 或 unknown。")
            if key in (ord("v"),ord("V")):
                answer = read_before("录入确认的匹配（用分号分隔，例如 dash_a:L1=roadside:L2）: ", started+deadline)
                confirmed_matches = [x.strip() for x in answer.split(";") if x.strip()]
            if key in (ord("s"),ord("S")) and number(guessed.get(camera)):
                linked = not linked
            if key in (ord("a"),ord("d"),ord("j"),ord("l")):
                delta = {ord("a"):-1,ord("d"):1,ord("j"):-10,ord("l"):10}[key]
                at[camera] = max(0,min(current.count-1,at[camera]+delta))
        else:
            outcome = "timeout"
    except TimeoutError:
        outcome = "timeout"
    except KeyboardInterrupt:
        outcome = "cancelled"
    except Exception as exc:
        note = type(exc).__name__
        raise
    finally:
        end = perf_counter()
        if created:
            try:
                cv2.destroyAllWindows()
            except cv2.error:
                pass
        append(output, dict(reviewer_id=reviewer,case_id=case,method=method,input_mode="hidden_offset",
               cache_state=cache,human_s=round((end-human_begin) if created else 0,3),
               machine_s=round(machine_s,6),machine_reference_s=machine_ref,total_s=round(end-started,3),
               outcome=outcome,phase=phase,selected_camera=selected,selected_source_frame_id=source_frame,
               offsets=json.dumps(guessed),matches=json.dumps(confirmed_matches),manual_correction=int(correction),
               selected_common_time_s=common,notes=note,assistance_source=assist_source,collision_assessment=collision_assessment))
