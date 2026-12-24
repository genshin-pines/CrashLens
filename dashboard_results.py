"""Read CrashLens team outputs without importing the ML runtime."""
from bisect import bisect_left
from collections import defaultdict
import json
import math
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BENCH = ROOT / "outputs" / "accident_benchmark"
COMPARISON = "comparison_pretrained3_q90.json"
NAMES = {"roadside": "路侧", "dash_a": "车载 A", "dash_b": "车载 B"}
REPORT_ROUTES = ("offline", "qwen_then_deepseek", "deepseek_vision")
FILES = ("frame_map", "sync_log", "matches", "detection", "facts", "report")


def read(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def inside(root, relative):
    if not isinstance(relative, str) or not relative:
        return None
    p = (root / relative).resolve()
    return p if p.is_relative_to(root.resolve()) and p.is_file() else None


def number(n):
    return isinstance(n, (float, int)) and not isinstance(n, bool) and math.isfinite(n)


def nearest(times, t):
    i = bisect_left(times, t)
    return min(range(max(0, i-1), min(len(times), i+1)), key=lambda k: abs(times[k]-t))


def sources_of(frame, legacy=False):
    sources = frame.get("sources") or {}
    return {cam: {**(sources.get(cam) or {}), "path": path,
                  "source_frame_id": (sources.get(cam) or {}).get("source_frame_id",
                       frame["frame_id"] if legacy else None)}
            for cam, path in (frame.get("paths") or {}).items()}


def mvp_detection(row, frames):
    if not row or not frames:
        return {}
    by_id = {f["frame_id"]: f for f in frames}
    result = {}
    for mode in ("fixed", "multi"):
        event = row.get(mode)
        limit = row.get("threshold", {}).get(mode)
        if not event or not number(limit) or not number(event.get("score")):
            continue
        cam = event["camera"]
        begin = by_id.get(event.get("window_start"))
        end = by_id.get(event.get("frame_id"))
        result[mode] = dict(status="ok", score=event["score"], threshold=limit,
                            detected=event["score"] >= limit,
                            candidate=dict(camera=cam, end_s=event["time_s"],
                               start_s=event.get("start_s", begin["time_s"] if begin else event["time_s"]),
                               source_start_frame_id=(begin or {}).get("frame_id"),
                               source_end_frame_id=(end or {}).get("frame_id")))
    return {"modes": result}


def expanded_cases(root):
    manifest = read(root / "benchmarks/tangjiahao_expanded_manifest.json")
    return {case["case_id"]: case for case in manifest.get("cases", [])}


def expanded_detection(root, case):
    folder = root / "outputs/tangjiahao-expanded-benchmark"
    saved = artifact(folder / case / "detection.json")
    if saved:
        return saved
    benchmark = artifact(folder / "benchmark.json")
    row = next((r for r in benchmark.get("cases", []) if r["case_id"] == case), None)
    if not row:
        return {}
    modes = {mode: {k: v for k, v in result.items() if k != "localization_error_s"}
             for mode, result in row["consensus"].items()}
    return dict(schema_version=1, case_id=case, algorithm="simpletad_consensus_v1",
                baseline_camera="roadside", modes=modes)


def benchmark_frames(case, spec):
    first, last = spec["common_frames"]
    return [{"frame_id": n, "time_s": (n-first)/spec["fps"],
             "paths": {cam: f"data/input/{case}/{folder}/rgb/{n:06}.jpg"
                       for cam, folder in spec["cameras"].items()}}
            for n in range(first, last+1)]


def inventory(root=ROOT):
    bench = root / "outputs" / "accident_benchmark"
    names = {p.parent.name for p in bench.glob("*/events.json")}
    names.update(p.parent.name for p in (root / "outputs").glob("*/multi/facts.json"))
    names.update(p.parent.parent.name for p in (root / "outputs/team").glob("*/*/*.json")
                 if p.parent.name in ("multi", "fixed"))
    names.update(p.parent.parent.parent.name for p in (root / "outputs/team").glob("*/*/*/report.json"))
    names.update(p.parent.name for p in (root / "outputs/tangjiahao-benchmark").glob("*/detection.json"))
    names.update(expanded_cases(root))
    return sorted((name for name in names if re.fullmatch(r"case[0-9]+", name)), key=lambda key: (key not in {"case07", "case05"}, key != "case07", key))


def artifact(path):
    data = read(path)
    return data if data.get("schema_version", 1) == 1 else {}


def report_routes(case, mode, root=ROOT):
    if mode not in ("fixed", "multi") or case not in inventory(root):
        return []
    folder = root / "outputs/team" / case / mode
    return [route for route in REPORT_ROUTES if artifact(folder / route / "report.json")]


def case_data(case, root=ROOT, mode="multi", route=None):
    if case not in inventory(root) or mode not in ("fixed", "multi"):
        raise ValueError("未知案例或模式")
    bench = root / "outputs" / "accident_benchmark"
    team = root / "outputs/team" / case / mode
    older = root / "outputs" / case / mode
    team_data = {key: artifact(team / f"{key}.json") for key in FILES}
    provenance = {k: "团队输出" for k, v in team_data.items() if v}
    data = dict(team_data)
    directories = {k: team for k in FILES}
    routes = report_routes(case, mode, root)
    chosen = route if route in routes else (routes[0] if routes and not data["report"] else None)
    if chosen:
        # Evidence and facts are scoped to the variant directory. Never borrow
        # a canonical E001 merely because a nested report also references "E001".
        for key in ("facts", "report"):
            data[key] = artifact(team / chosen / f"{key}.json")
            directories[key] = team / chosen
            provenance.pop(key, None)
            if data[key]:
                provenance[key] = "团队报告 · " + chosen
    for key in ("facts", "report", "matches", "frame_map"):
        if not data[key]:
            data[key] = read(older / f"{key}.json")
            if data[key]:
                directories[key] = older
                provenance[key] = "旧版专项输出"
    spec = expanded_cases(root).get(case)
    if not data["frame_map"] and spec:
        data["frame_map"] = {"fps": spec["fps"], "frames": benchmark_frames(case, spec)}
        provenance["frame_map"] = "MVP"
    legacy_map = bool(data["frame_map"] and not data["frame_map"].get("schema_version"))
    if not data["frame_map"]:
        events = read(bench / case / "events.json")
        if events:
            data["frame_map"] = {"fps": 10, "frames": events.get("frame_map", [])}
            provenance["frame_map"] = "MVP"
            legacy_map = True
    frames = [dict(frame, tracks=sources_of(frame, legacy_map)) for frame in data["frame_map"].get("frames", [])
              if number(frame.get("time_s")) and isinstance(frame.get("frame_id"), int)]
    frames.sort(key=lambda frame: frame["time_s"])
    if not data["detection"]:
        benchmark = expanded_detection(root, case) or artifact(
            root / "outputs/tangjiahao-benchmark" / case / "detection.json")
        paired = {mode: r for mode, r in (benchmark.get("modes") or {}).items() if isinstance(r, dict)}
        # A saved benchmark may come from a different subset of views. Only
        # accept a candidate time map if its exact source-frame join is safe.
        compatible = bool(paired) and all(
            not frames or not row.get("candidate") or (
                (c := row["candidate"]).get("source_end_frame_id") is not None
                and any(f["tracks"].get(c.get("camera"), {}).get("source_frame_id")
                        == c["source_end_frame_id"] and number(c.get("end_s"))
                        and abs(f["time_s"] - c["end_s"]) <= .051 for f in frames)
            ) for row in paired.values())
        if benchmark.get("case_id") == case and compatible:
            data["detection"] = benchmark
            provenance["detection"] = "团队评测 · SimpleTAD"
    if not data["detection"] and legacy_map:
        compare = read(bench / COMPARISON) or read(root / "benchmarks" / COMPARISON)
        row = next((r for r in compare.get("cases", []) if r.get("case") == case), {})
        data["detection"] = mvp_detection(row, frames)
        if data["detection"]:
            provenance["detection"] = "MVP · SimpleTAD"
    cache = root / "data/review_cache" / case
    if ((cache / "run_metrics.json").is_file() and
            (cache / "tracks.jsonl").is_file()):
        if mode == "multi" and not (directories["matches"] / "tracks.jsonl").is_file():
            data["matches"] = artifact(cache / "matches.json")
            directories["matches"] = cache
            provenance["matches"] = "本地离线分析"
        if mode == "multi" and not data["report"] and not data["facts"]:
            for key in ("facts", "report"):
                data[key] = artifact(cache / f"{key}.json")
                directories[key] = cache
                provenance[key] = "本地离线分析"
    # Read ground truth only for display after detection, never for inference.
    reference = {}
    if spec and not team_data["frame_map"]:
        reference = read(root / "benchmarks/tangjiahao_expanded_references.json").get(case, {})
    # A legacy report's references are scoped to its own facts bundle. Never
    # resolve an E001 or F001 against a different producer's namespace.
    report_refs = bool(data["report"] and data["facts"] and directories["report"] == directories["facts"])
    note = None
    if spec and frames and not any(inside(root, path) for path in frames[0].get("paths", {}).values()):
        note = (f"已加载评测数据。下载 {case} 原始画面请运行 python dataset.py "
                f"--manifest benchmarks/tangjiahao_expanded_manifest.json --select {case}")
    return dict(data, case=case, reference=reference, frames=frames, provenance=provenance, root=root, note=note,
                tracks_file=directories["matches"] / "tracks.jsonl", facts_dir=directories["facts"], report_refs=report_refs, report_route=chosen)


def participant_annotation(data):
    """Bind reviewed actions to the original reference frame and camera."""
    impact = (data.get("reference") or {}).get("localization") or {}
    if impact.get("kind") != "visible_event":
        return {}
    review = read(data["root"] / "data/ground_truth/participant_reviews.json").get(data["case"], {})
    anchor = review.get("anchor") or {}
    if not anchor or any(impact.get(k) != v for k, v in anchor.items()):
        return {}
    return review


def evidence_rows(data):
    rows = []
    for mode in ("multi", "fixed"):
        result = data["detection"].get("modes", {}).get(mode) or {}
        c = result.get("candidate") or {}
        if result.get("status") != "ok" or not c or not number(c.get("end_s")):
            continue
        rows.append(dict(id=mode.upper(), label="报警" if result.get("detected") else "复核线索",
                         kind="alarm" if result.get("detected") else "clue",
                         camera=c.get("camera"), start=c.get("start_s"), time=c["end_s"],
                         source_id=c.get("source_end_frame_id"), global_frame=None))
    impact = (data.get("reference") or {}).get("localization") or {}
    if impact.get("kind") == "visible_event":
        rows.append(dict(id="HIT", label="人工标注碰撞", kind="impact",
                         camera=impact["camera"], time=impact["time_s"],
                         source_id=impact["source_frame_id"], global_frame=None))
    for item in participant_annotation(data).get("evidence", []):
        cam, source = item["camera"], item["source_frame_id"]
        frame = next((f for f in data["frames"] if
                      f["tracks"].get(cam, {}).get("source_frame_id") == source), None)
        if frame:
            rows.append(dict(id=item["id"], label=item["label"], kind="evidence", camera=cam,
                             time=frame["time_s"], source_id=source, global_frame=frame["frame_id"]))
    by_ev = defaultdict(list)
    block = data["facts"]
    for fact in block.get("facts", []):
        for eid in fact.get("evidence") or []:
            by_ev[eid].append(fact)
    for eid, e in (block.get("evidence") or {}).items():
        if not number(e.get("time_s")):
            continue
        vehicle_ids = sorted({str(f["vehicle_id"]) for f in by_ev[eid] if f.get("vehicle_id")})
        rows.append(dict(id=eid, label=" / ".join(dict.fromkeys(
                         str(f.get("predicate", "")) for f in by_ev[eid])) or "证据",
                         kind="evidence", camera=e.get("camera"), time=e["time_s"],
                         source_id=e.get("source_frame_id"), global_frame=e.get("frame_id"),
                         vehicles=vehicle_ids, facts=[f.get("fact_id") for f in by_ev[eid]],
                         source=e.get("source"), annotated=e.get("image_path")))
    return rows


def evidence_index(frames, row, lookup=None):
    """Resolve camera + source number first; never substitute a wrong numbered frame."""
    if not frames:
        return None
    cam = row.get("camera")
    fid = row.get("source_id")
    if fid is not None:
        if lookup is not None:
            hits = lookup.get((cam, fid), [])
        else:
            hits = [i for i, f in enumerate(frames) if f["tracks"].get(cam, {}).get("source_frame_id") == fid]
        if hits:
            return min(hits, key=lambda i: abs(frames[i]["time_s"] - row["time"]))
        return None
    common = row.get("global_frame")
    if common is not None:
        for i, f in enumerate(frames):
            if f["frame_id"] == common and cam in f["tracks"]:
                if not row.get("source") or f["tracks"][cam].get("path") == row["source"]:
                    return i
    return nearest([f["time_s"] for f in frames], row["time"])


def segments(frames, cameras):
    status = {cam: [] for cam in cameras}
    for i, f in enumerate(frames):
        for cam in f["tracks"].keys() & status.keys():
            items = status[cam]
            if items and items[-1][1] == i - 1:
                items[-1][1] = i
            else:
                items.append([i, i])
    return status


def realign(data, manual):
    """Preview changed offsets without mixing stale detection or report timecodes."""
    frames = data["frames"]
    if not frames or not manual:
        return data
    if any(not number(value) or abs(value) > 3600 for value in manual.values()):
        raise ValueError("预览偏移须为 ±3600 秒内的有限数值")
    views = dict(data["sync_log"].get("views", {}))
    legacy = data["provenance"].get("frame_map") in ("旧版专项输出", "MVP")
    updated = defaultdict(dict)
    originals = defaultdict(dict)
    for frame in frames:
        for cam, s in frame["tracks"].items():
            if cam not in manual:
                updated[round(frame["time_s"], 6)][cam] = s
                continue
            t = s.get("local_time_s", frame["time_s"] if legacy else None)
            if number(t) and isinstance(s.get("path"), str):
                originals[cam][t] = dict(s, local_time_s=t)
    for cam, offset in manual.items():
        if not originals[cam]:
            raise ValueError(f"{NAMES.get(cam, cam)} 没有可核对的本地时间映射；请从原始录像重新导入。")
        for t, src in originals[cam].items():
            updated[round(t+offset,6)][cam] = src
        views[cam] = dict(offset_s=offset, status="manual", method="manual",
                          reason="当前工作台临时校正")
    if legacy:
        for cam in {cam for f in frames for cam in f["tracks"]} - manual.keys():
            views.setdefault(cam, dict(offset_s=0., status="reference", method="legacy"))
    return dict(data, reference={}, frames=[dict(frame_id=i+1, time_s=t, tracks=cols)
                              for i, (t, cols) in enumerate(sorted(updated.items()))],
                sync_log=dict(data["sync_log"], views=views), detection={}, facts={}, report={}, matches={},
                provenance={"frame_map":"人工校正预览"},
                note="人工校正预览 · 既有检测与报告仍属于原时间表")



def participant_name(identifier):
    if identifier in ("pedestrian", "person", "行人"):
        return "行人"
    if not identifier:
        return None
    _, sep, local = identifier.partition(":")
    return local if sep else identifier


def report_participants(data, review, rows):
    available = {row["id"] for row in rows}
    annotated = participant_annotation(data)
    tracks = data["matches"].get("matches", [])
    if annotated and "HIT" in available:
        participants = []
        for item in annotated["participants"]:
            track = item.get("track")
            if track:
                cam, local, source = track["camera"], track["local_id"], track["source_frame_id"]
                identity = next((group["global_id"] for group in tracks
                                 if any(m["camera"] == cam and m["local_id"] == local
                                        and m["frames"][0] <= source <= m["frames"][1]
                                        for m in group["members"])), None)
                name = identity or participant_name(f"{cam}:L{local}")
            else:
                name = "行人"
            participants.append(dict(name=name, kind="vehicle" if track else "pedestrian",
                                     description=item["description"],
                                     evidence_ids=[e for e in item["evidence_ids"] if e in available]))
        return participants

    observations = defaultdict(list)
    refs = defaultdict(list)
    facts = [fact for fact in data["facts"].get("facts", []) if fact.get("status") == "supported"]
    for fact in facts:
        identity = fact.get("vehicle_id")
        predicate, value = fact["predicate"], fact["value"]
        if not identity:
            continue
        text = {
            ("intersection_entry", "entered"): "驶入路口",
            ("stop_line_crossing", "entered"): "越过停止线",
            ("signal_state_at_entry", "green"): "绿灯时驶入路口",
            ("signal_state_at_entry", "red"): "入路口时适用信号为红灯",
        }.get((predicate, value))
        if text:
            observations[identity].append(text)
            refs[identity].extend(fact.get("evidence", []))
    for candidate in data.get("report", {}).get("rule_candidates", []):
        identity = candidate.get("vehicle_id")
        if identity and candidate.get("kind") == "suspected_red_light_entry":
            observations[identity].append("疑似闯红灯")
    if review and review["kind"] in ("suspected_contact", "visible_contact"):
        pair = review["vehicles"]
        contact = "与{}疑似接触" if review["kind"] == "suspected_contact" else "与{}发生可见接触"
        for identity, other in (pair, pair[::-1]):
            observations[identity].append(contact.format(participant_name(other)))
            refs[identity].extend(review["evidence_ids"])
    for party in data.get("report", {}).get("party_assessments", []):
        identity = party.get("vehicle_id")
        assessment = {"primary_candidate": "主要责任候选", "secondary_candidate": "次要责任候选"}.get(
            party.get("assessment"))
        if identity and assessment:
            observations[identity].append(assessment)
            refs[identity].extend(party.get("evidence_ids", []))
    for items in observations.values():
        if "驶入路口" in items and "绿灯时驶入路口" in items:
            items.remove("驶入路口")
    return [dict(name=participant_name(identity), description="，".join(dict.fromkeys(items)) + "。",
                 evidence_ids=[e for e in dict.fromkeys(refs[identity]) if e in available])
            for identity, items in observations.items()]


def incident_review(data, mode):
    """Turn every active alarm into a source-linked incident hypothesis."""
    modes = data["detection"].get("modes", {})
    if mode == "multi" and modes.get("multi", {}).get("status") != "ok":
        mode = "fixed"
    alarm = modes.get(mode, {})
    if alarm.get("status") != "ok" or not alarm.get("detected"):
        return None
    window = alarm.get("candidate") or {}
    start, stop = window.get("start_s"), window.get("end_s")
    rows = evidence_rows(data)
    hit = next((row for row in rows if row["id"] == "HIT"), None)
    bundle = data["facts"]
    evidence = bundle.get("evidence", {})
    contacts = []
    for fact in bundle.get("facts", []):
        time = fact.get("time_s")
        if (fact.get("predicate") == "collision_contact" and number(time)
                and number(start) and number(stop) and start <= time <= stop
                and len(fact.get("candidate_vehicle_ids", [])) == 2):
            refs = [ref for ref in fact.get("evidence", []) if ref in evidence]
            if refs:
                contacts.append((fact, refs))
    finding = dict(kind="suspected_traffic_incident", mode=mode,
                   conclusion="疑似道路交通事故，优先复核报警窗口内的车辆接触或异常运动。",
                   evidence_ids=[mode.upper()] if window else [], window=window, vehicles=[])
    if contacts:
        fact, refs = max(contacts, key=lambda item: (
            item[0].get("status") == "supported" and item[0].get("value") == "visible",
            any(evidence[ref].get("camera") == window.get("camera") for ref in item[1]),
            -abs(item[0]["time_s"] - stop)))
        vehicles = fact["candidate_vehicle_ids"]
        confirmed = fact.get("status") == "supported" and fact.get("value") == "visible"
        event = "可见接触" if confirmed else "疑似接触"
        finding.update(kind="visible_contact" if confirmed else "suspected_contact",
                       conclusion=f"{fact['time_s']:.1f} 秒，{participant_name(vehicles[0])} 与 {participant_name(vehicles[1])} {event}。",
                       evidence_ids=refs, vehicles=vehicles, time_s=fact["time_s"])
    if hit:
        loc = data["reference"]["localization"]
        reviewed = participant_annotation(data)
        finding.update(kind="reviewed_collision", conclusion=reviewed.get("summary") or loc.get("note") or "画面复核记录到碰撞。",
                       evidence_ids=["HIT"], vehicles=[], time_s=hit["time"])
    if all(number(alarm.get(key)) for key in ("score", "threshold")):
        finding["alarm_basis"] = (f"{'多视角融合' if mode == 'multi' else '单视角'}得分 "
                                  f"{alarm['score']:.3f}，达到报警阈值 {alarm['threshold']:.3f}。")
    return finding
