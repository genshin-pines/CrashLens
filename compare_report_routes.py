"""Compare two report routes on the same prepared images or replay saved MVP facts."""
import argparse
import csv
import json
import os
from pathlib import Path
from time import perf_counter
from urllib.parse import urlparse

from dotenv import load_dotenv

from decide import DEEPSEEK_URL, candidates, decide, json_completion, publish_fields, valid
from facts import SEQUENCE_PROMPT, contribution_fact, source_frame_number
from ingest import ROOT, read_json, save, write_image
from report_route_frames import prepare, report_image


ROUTES = ("qwen_then_deepseek", "deepseek_vision")
KINDS = {"entry": "entry", "signal": "lamp", "identity": "vehicle", "contact": "review",
         "direction": "entry", "occlusion": "review"}
VALUES = {"entry": ("proxy", "stop_line"), "signal": ("green", "yellow", "red"),
          "identity": ("same_vehicle", "different_vehicles"), "contact": ("visible",),
          "direction": ("straight", "turn"), "occlusion": ("visible_occlusion",)}
PROMPT = """Review these synchronized simulation frames. Return a JSON object with exactly six keys:
entry, signal, identity, contact, direction, occlusion. Each value is {"value":"unknown","refs":[]}.
Choose from the supplied values or unknown. Cite exact panel IDs. For entry, compare BOTH boxed
vehicle positions against the drawn boundary; proxy means intersection entrance only, stop_line
requires a physical stop line. For signal use BOTH simultaneous applicable lamp crops; context
is a different head. For identity compare vehicle crops from different cameras. For direction
require a visible complete maneuver. For contact cite a same-camera sequence showing deformation
or impact followed by deflection and include cue new_deformation or impact_and_deflection.
Occlusion requires an observed obstruction that hides the interaction. Never infer impact from
box overlap. Use unknown with empty refs when evidence is insufficient."""


def observation_schema(pair):
    fields = {}
    for name, options in VALUES.items():
        props = {"value": {"type": "string", "enum": [*options, "unknown"]},
                 "refs": {"type": "array", "maxItems": 6, "items": {"type": "string", "pattern": "^E[0-9]{2,3}$"}}}
        if name == "contact":
            props["cue"] = {"type": "string", "enum": ["new_deformation", "impact_and_deflection", "unknown"]}
            if pair:
                props["vehicle_ids"] = {"type": "array", "maxItems": 2, "items": {"type": "string"}}
        fields[name] = {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


def extract(answer, prepared):
    evidence = prepared["evidence"]
    vehicle, lane = prepared["vehicle"], prepared["lane"]
    facts, issues = [], []
    for name, kind in KINDS.items():
        item = answer.get(name)
        if not isinstance(item, dict) or not isinstance(item.get("value"), str):
            raise ValueError("invalid_model_schema: " + name)
        value, refs = item["value"], item.get("refs")
        if value not in (*VALUES[name], "unknown") or not isinstance(refs, list):
            raise ValueError("invalid_model_schema: " + name)
        available = {e for e, v in evidence.items() if v["kind"] == kind}
        allowed = all(isinstance(e, str) and e in available for e in refs)
        if value != "unknown" and allowed:
            frames = {evidence[e]["frame_id"] for e in refs}
            cams = {evidence[e]["camera"] for e in refs}
            if name == "identity":
                allowed = len(cams) >= 2 and any(len({evidence[e]["camera"] for e in refs
                              if evidence[e]["frame_id"] == n}) >= 2 for n in frames)
            elif name in ("entry", "signal", "direction"):
                allowed = len(frames) >= 2
            elif name == "contact":
                pair = prepared["pair"]
                allowed = (len(set(pair)) == 2 and item.get("vehicle_ids") == pair
                           and item.get("cue") in ("new_deformation", "impact_and_deflection")
                           and all(set(pair) <= set(evidence[e].get("track_ids", [])) for e in refs)
                           and any(len({evidence[e]["frame_id"] for e in refs
                                        if evidence[e]["camera"] == cam}) >= 2 for cam in cams))
            else:
                allowed = bool(refs)
        if name == "entry" and value == "stop_line" and lane.get("entry_proxy"):
            allowed = False
        if name in ("signal", "entry") and value != "unknown" and not prepared["crossed"]:
            allowed = False
        if not allowed:
            issues.append("invalid_evidence_reference:" + name)
            value, refs = "unknown", []
        if value == "unknown":
            refs = []
        pred = {"entry": "stop_line_crossing" if value == "stop_line" else "intersection_entry",
                "signal": "signal_state_at_entry", "identity": "cross_view_identity",
                "contact": "collision_contact", "direction": "travel_direction", "occlusion": "occlusion"}[name]
        times = [evidence[e]["time_s"] for e in refs]
        f = dict(fact_id=f"F{len(facts)+1:03}", predicate=pred, value="entered" if
                 name == "entry" and value != "unknown" else value, vehicle_id=vehicle if name in
                 ("entry", "signal", "direction", "identity") else None,
                 time_s=min(times) if times else None, status="unknown" if value == "unknown" else "supported",
                 method="visual_review", evidence=list(dict.fromkeys(refs)), question=name, observed_value=value)
        if name in ("entry", "signal"):
            f.update(lane=lane["id"], signal_id=lane["signal_id"],
                     time_interval_s=[min(times), max(times)] if times else None,
                     direction=lane.get("direction", "unknown"), exceptions_excluded=lane.get("exceptions_excluded", False))
        if name == "contact" and value == "visible":
            pair = set(prepared["pair"])
            if len(pair) == 2 and all(pair <= set(evidence[e].get("track_ids", [])) for e in refs):
                f["candidate_vehicle_ids"] = prepared["pair"]
            f["time_s"] = max(times)
        facts.append(f)
    observed_direction = next((f for f in facts if f.get("question") == "direction"
                               and f.get("vehicle_id") == vehicle and f.get("status") == "supported"), None)
    configured_direction = lane.get("direction", "unknown")
    if (observed_direction and observed_direction.get("observed_value") in ("turn", "straight")
            and configured_direction in ("turn", "straight")
            and observed_direction["observed_value"] != configured_direction):
        issues.append("direction_conflict")
        for f in facts:
            if f.get("question") in ("entry", "signal"):
                f["direction"] = "unknown"
    return dict(schema_version=1, facts=facts, evidence=evidence), issues


def replay(case_id, mode, dest, rules):
    legacy = ROOT / "outputs" / case_id / mode
    data = read_json(legacy / "facts.json")
    data["schema_version"] = 1
    for eid, ev in data["evidence"].items():
        ev.setdefault("source_frame_id", source_frame_number(ev["source"]))
        saved = legacy / ev["image_path"]
        relative_media = dest / "evidence" / f"{eid}.jpg"
        if saved.is_file() and saved.drive != dest.resolve().drive:
            write_image(relative_media, report_image(saved))
            saved = relative_media
        original = ROOT / ev["source"]
        if not saved.is_file() and original.is_file():
            pixels = report_image(original)
            if ev.get("roi"):
                x1,y1,x2,y2 = ev["roi"]
                pixels = pixels[y1:y2, x1:x2]
            saved = relative_media
            write_image(saved, pixels)
            ev.update(reconstructed_from_source=True, annotated=False)
        ev["media_available"] = saved.is_file()
        ev["image_path"] = (Path(os.path.relpath(saved, dest)).as_posix() if ev["media_available"]
                            else f"evidence/{eid}.jpg")
    report = decide(data, rules, dest, None, [])
    old = read_json(legacy / "report.json")
    possible = {f["vehicle_id"] for f in data["facts"] if f["vehicle_id"]} | {
        v for f in data["facts"] for v in f.get("candidate_vehicle_ids", [])}
    if valid(old, data["facts"], data["evidence"], rules, possible, candidates(data["facts"])):
        published = publish_fields(old, data["facts"], data["evidence"], rules)
        for field in ("collision", "participants", "timeline", "findings",
                      "missing_information", "proposed_assessments"):
            if field in published:
                report[field] = published[field]
        report["model"] = old.get("model")
    report["status"] = "offline_replay"
    return data, report


def compare(prepared, route, dest, rules, record):
    key = os.getenv("DEEPSEEK_API_KEY")
    if not key:
        raise ValueError("missing_deepseek_key")
    ds = os.getenv("DEEPSEEK_MODEL", "deepseek-flash")
    url, model = DEEPSEEK_URL, ds
    if route == ROUTES[0]:
        base = os.getenv("VLM_BASE_URL", "http://127.0.0.1:8189/v1")
        if urlparse(base).hostname not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("qwen_requires_local_endpoint")
        url, model = base.rstrip("/") + "/chat/completions", os.getenv("VLM_MODEL", "qwen3-vl-local")
    public = dict(vehicle_id=prepared["vehicle"], lane=prepared["lane"]["id"], values=VALUES,
                  panels={e: [v["kind"], v["camera"], v["source_frame_id"]]
                          for e, v in prepared["evidence"].items()})
    calls = record["calls"]
    sheet = [prepared["sheet"]]
    schema = observation_schema(prepared["pair"])
    public["format"] = {name: {"value": "unknown", "refs": [], **({"cue":"unknown"} if name=="contact" else {})}
                        for name in KINDS}
    prompt = PROMPT + " Follow format exactly. Limit refs to six IDs per answer."
    if prepared["pair"]:
        public["tracked_pair"] = prepared["pair"]
        public["format"]["contact"]["vehicle_ids"] = []
        prompt += " For visible contact, identify both marked vehicles in vehicle_ids in tracked_pair order."
    for attempt in range(2):
        try:
            raw = json_completion(url, model, prompt, public, sheet,
                                  key=key if route == ROUTES[1] else None, calls=calls, schema=schema)
            record["observations"] = raw
            data, issues = extract(raw, prepared)
            break
        except ValueError as exc:
            if attempt or not str(exc).startswith(("invalid_model_json", "invalid_model_schema")):
                raise
            record["retry_reason"] = str(exc)
            prompt += " Your previous output failed JSON parsing or field validation. Use exactly the requested object."
    contact = next(f for f in data["facts"] if f["question"] == "contact")
    if contact.get("candidate_vehicle_ids") and candidates(data["facts"]):
        sequence = json_completion(url, model, SEQUENCE_PROMPT,
                                   {"pair": prepared["pair"], "panels": public["panels"]}, sheet,
                                   key=key if route == ROUTES[1] else None, calls=calls)
        record["sequence_review"] = sequence
        causal = contribution_fact(data["facts"], data["evidence"], contact, sequence, data["evidence"])
        if causal:
            data["facts"].append(causal)
    record["issues"] = issues

    def reporter(prompt, payload, images, attempts=1):
        return json_completion(DEEPSEEK_URL, ds, prompt, payload, sheet if route == ROUTES[1] else [],
                               key=key, calls=calls, attempts=attempts)

    try:
        report = decide(data, rules, dest, reporter, [], ds, route=route)
    except (ValueError, OSError) as exc:
        report = decide(data, rules, dest, None, [str(exc)], ds)
        report["status"] = "report_api_failed"
    return data, report


def score(record, data, report, reference):
    rows = []
    for f in data["facts"]:
        if "question" not in f:
            continue
        name, value = f["question"], f["observed_value"]
        expected = reference["facts"][name]
        outcome = "unknown" if value == "unknown" else "correct" if value == expected else "wrong"
        panels = data["evidence"]
        valid_frames = reference["frames"].get(name, {})
        refs = f["evidence"]
        hit = sum(panels[e]["source_frame_id"] in valid_frames.get(panels[e]["camera"], []) for e in refs)
        raw_value = record["observations"][name]["value"]
        rows.append(dict(item=name, expected=expected, raw=raw_value, accepted=value, outcome=outcome,
                         overclaim=expected=="unknown" and raw_value!="unknown",
                         reference_hits=hit, reference_total=len(refs),
                         rejected=f"invalid_evidence_reference:{name}" in record["issues"]))
    for row in report["party_assessments"]:
        expected = reference["parties"][row["party"]]
        outcome = "correct" if row["assessment"] == expected else "wrong"
        rows.append(dict(item=row["party"], expected=expected,
                         raw=report.get("proposed_assessments", {}).get(row["party"]), accepted=row["assessment"],
                         outcome=outcome if report["status"] == "model_validated" else "unavailable"))
    return rows


def run(manifest, route, output):
    specs = read_json(manifest)
    rules = read_json(ROOT / "rules.json")
    refs = read_json(ROOT / specs["reference"]) if route != "offline" else {}
    records, scores = [], []
    for spec in specs["cases"]:
        case_id = spec["case_id"]
        if case_id not in read_json(ROOT / "cases.json"):
            raise ValueError("unknown_case")
        for mode in ("fixed", "multi"):
            folder = output / case_id / mode
            prepared = None
            for name in ROUTES if route == "both" else [route]:
                dest = folder / name
                dest.mkdir(parents=True, exist_ok=True)
                start = perf_counter()
                record = dict(schema_version=1, case_id=case_id, mode=mode, route=name, calls=[])
                data = dict(schema_version=1, facts=[], evidence={})
                report = decide(data, rules, dest, None, [])
                save(dest / "report_model_responses.json", {"responses": []})
                try:
                    if name == "offline":
                        data, report = replay(case_id, mode, dest, rules)
                    else:
                        if prepared is None:
                            prepared = prepare(spec, mode, folder)
                        record["input_sha256"] = prepared["sha256"]
                        inference_start = perf_counter()
                        data, report = compare(prepared, name, dest, rules, record)
                        record["inference_s"] = round(perf_counter()-inference_start, 3)
                        record["scores"] = score(record, data, report, refs[case_id][mode])
                        scores.extend(dict(case_id=case_id, mode=mode, route=name, **row) for row in record["scores"])
                    record["status"] = report["status"]
                except (ValueError, OSError, KeyError) as exc:
                    record["status"] = "failed"
                    record["error"] = str(exc)
                    report["errors"] = [str(exc)]
                record["wall_s"] = round(perf_counter()-start, 3)
                save(dest / "facts.json", data)
                save(dest / "report.json", report)
                save(dest / "result.json", record)
                records.append({k:v for k,v in record.items() if k not in ("scores","observations")})
                print(case_id, mode, name, record["status"], record.get("error", ""), flush=True)
    save(output / f"routes_{route}.json", records)
    if route != "offline":
        with (output / f"scores_{route}.csv").open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=["case_id","mode","route","item","expected","raw",
                                    "accepted","outcome","overclaim","reference_hits","reference_total","rejected"])
            writer.writeheader()
            writer.writerows(scores)
    return all(r["status"] in ("offline_replay", "model_validated") for r in records)


if __name__ == "__main__":
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--route", choices=("both", *ROUTES, "offline"), default="both")
    parser.add_argument("--output", type=Path, default=ROOT / "outputs/team")
    args = parser.parse_args()
    raise SystemExit(0 if run(args.manifest, args.route, args.output) else 1)
