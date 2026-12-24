import base64
import json
import math
import os
from time import perf_counter, sleep

import cv2
import requests
from dotenv import load_dotenv

from ingest import ROOT, image, save


def make_vlm(errors):
    load_dotenv(ROOT / ".env")
    endpoint = os.getenv("VLM_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1")
    local = endpoint in ("http://127.0.0.1:8189/v1", "http://localhost:8189/v1")
    key = os.getenv("DASHSCOPE_API_KEY")
    if not key and not local:
        errors.append("DASHSCOPE_API_KEY is missing")
        return None

    def ask(prompt, payload, images, attempts=2):
        content = [{"type": "text", "text": prompt + "\n" + json.dumps(payload, ensure_ascii=False)}]
        for path in images:
            raw = path.read_bytes()
            if local:
                frame = image(path)
                height, width = frame.shape[:2]
                if max(height, width) > 896:
                    ratio = 896/max(height, width)
                    ok, scaled = cv2.imencode(".jpg", cv2.resize(frame, (round(width*ratio), round(height*ratio)),
                                                                  interpolation=cv2.INTER_AREA))
                    if ok:
                        raw = scaled.tobytes()
            data = base64.b64encode(raw).decode()
            content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{data}"}})
        model = os.getenv("VLM_MODEL", "qwen3-vl-plus")
        for _ in range(attempts):
            try:
                reply = requests.post(f"{endpoint.rstrip('/')}/chat/completions",
                                      headers={} if local else {"Authorization": f"Bearer {key}"},
                                      json={"model": model, "messages": [{"role":"user", "content":content}],
                                            "response_format":{"type":"json_object"},
                                            "temperature":0, "max_tokens":1200}, timeout=240 if local else 90)
                reply.raise_for_status()
                result = json.loads(reply.json()["choices"][0]["message"]["content"])
                if isinstance(result, dict):
                    return result
                errors.append("VLM response is not a JSON object")
            except requests.HTTPError as exc:
                errors.append(f"VLM HTTP {exc.response.status_code}")
            except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as exc:
                errors.append(f"VLM error: {type(exc).__name__}")
        return {}
    return ask


DEEPSEEK_URL = "https://api.deepseek.com/chat/completions"


def json_completion(url, model, prompt, payload, images, *, key=None, calls=None, attempts=2, schema=None):
    """Send prepared images unchanged. Retain timings and numeric usage even for invalid JSON."""
    text = prompt + "\n" + json.dumps(payload, ensure_ascii=False)
    content = [{"type": "text", "text": text}]
    for path in images:
        raw = path.read_bytes()
        mime = "image/png" if raw.startswith(b"\x89PNG\r\n\x1a\n") else "image/jpeg"
        if mime == "image/jpeg" and not raw.startswith(b"\xff\xd8\xff"):
            raise ValueError("invalid_image")
        content.append({"type": "image_url", "image_url": {
            "url": f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")}})
    body = dict(model=model, messages=[dict(role="user", content=content if images else text)],
                response_format={"type": "json_object"}, temperature=0, max_tokens=1800)
    if url == DEEPSEEK_URL:
        if not key:
            raise ValueError("missing_deepseek_key")
        body["thinking"] = {"type": "disabled"}
    elif key:
        raise ValueError("unexpected_key_destination")
    elif schema:
        body["response_format"] = {"type": "json_schema", "json_schema": {"name": "observations", "schema": schema}}
    for attempt in range(attempts):
        start = perf_counter()
        record = {"model": model, "images": len(images), "usage": {}}
        try:
            response = requests.post(url, json=body, headers={"Authorization": f"Bearer {key}"} if key else {},
                                     timeout=(10, 240), allow_redirects=False)
            record["http_status"] = response.status_code
            if response.status_code != 200:
                if response.status_code in (408, 429, 500, 502, 503, 504) and attempt + 1 < attempts:
                    sleep(1)
                    continue
                raise ValueError(f"api_http_{response.status_code}")
            result = response.json()
            record["model"] = result.get("model", model)
            record["usage"] = {k: v for k, v in (result.get("usage") or {}).items() if type(v) is int}
            obj = json.loads(result["choices"][0]["message"]["content"])
            if not isinstance(obj, dict):
                raise ValueError("invalid_model_json")
            return obj
        except (requests.ConnectionError, requests.Timeout) as exc:
            if attempt + 1 == attempts:
                raise ValueError("api_" + type(exc).__name__) from exc
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise ValueError("invalid_model_json") from exc
        finally:
            record["wall_s"] = round(perf_counter() - start, 3)
            if calls is not None:
                calls.append(record)


def make_report_model(vlm, errors, *, vision=False, calls=None):
    load_dotenv(ROOT / ".env")
    key = os.getenv("DEEPSEEK_API_KEY")
    if not key:
        if vision:
            errors.append("missing_deepseek_key")
            return None, None
        return vlm, os.getenv("VLM_MODEL", "qwen3-vl-plus")
    model = os.getenv("DEEPSEEK_MODEL", "deepseek-flash")

    def ask(prompt, payload, images, attempts=1):
        try:
            return json_completion(DEEPSEEK_URL, model, prompt, payload, images if vision else [],
                                   key=key, calls=calls, attempts=attempts)
        except (OSError, ValueError, requests.RequestException) as exc:
            errors.append(str(exc) if isinstance(exc, ValueError) else type(exc).__name__)
        return {}

    return ask, model


def candidates(facts):
    result = []
    for signal in facts:
        interval = signal.get("time_interval_s")
        if not (signal.get("vehicle_id") and signal.get("lane") and signal.get("signal_id")
                and isinstance(interval, list) and len(interval) == 2 and
                all(type(t) in (int, float) and math.isfinite(t) for t in interval)
                and interval[0] <= interval[1]):
            continue
        if (signal["predicate"], signal["status"], signal["value"], signal.get("direction"),
                signal.get("exceptions_excluded")) != ("signal_state_at_entry", "supported", "red",
                                                       "straight", True):
            continue
        for entry in facts:
            if (entry["predicate"] == "stop_line_crossing" and entry["status"] == "supported"
                    and entry["value"] == "entered"
                    and all(entry.get(k) == signal.get(k) for k in
                            ("vehicle_id", "time_interval_s", "lane", "signal_id"))):
                result.append(dict(kind="suspected_red_light_entry", vehicle_id=signal["vehicle_id"],
                    fact_ids=[entry["fact_id"], signal["fact_id"]], rule_ids=["R38", "R38I", "R51I"]))
    return result


def sequence_covers_event(refs, evidence, crossing_time, impact):
    if (not isinstance(refs, list) or len(refs) < 3 or
            not all(isinstance(e, str) and e in evidence for e in refs)):
        return False
    times = [evidence[e].get("time_s") for e in refs]
    cameras = {evidence[e].get("camera") for e in refs}
    return (all(type(t) in (int, float) and math.isfinite(t) for t in times)
            and type(crossing_time) in (int, float)
            and len(cameras) == 1 and None not in cameras
            and times == sorted(set(times)) and times[0] <= crossing_time < times[-1]
            and times[-1] == impact.get("time_s") and refs[-1] in impact["evidence"])


def assess_parties(facts, evidence, rules):
    supported = [f for f in facts if f["status"] == "supported" and f["evidence"]
                 and all(ref in evidence for ref in f["evidence"])]
    contacts = [f for f in supported if f["predicate"] == "collision_contact"
                and f["value"] == "visible" and len(f.get("candidate_vehicle_ids", [])) == 2
                and all(isinstance(v, str) and v for v in f["candidate_vehicle_ids"])
                and len(set(f["candidate_vehicle_ids"])) == 2]
    pairs = {tuple(sorted(f["candidate_vehicle_ids"])) for f in contacts}
    entrants = {f["vehicle_id"] for f in supported if f["vehicle_id"] and f["predicate"] in
                ("intersection_entry", "stop_line_crossing", "cross_view_identity", "signal_state_at_entry")}
    # With no confirmed pair, A can identify one observed vehicle under review.
    if len(pairs) == 1:
        vehicles = list(next(iter(pairs)))
        if len(entrants.intersection(vehicles)) == 1:
            vehicles.sort(key=lambda v: v not in entrants)
    else:
        vehicles = [next(iter(entrants)) if len(entrants) == 1 else None, None]
    checked = candidates(supported)
    index = {f["fact_id"]: f for f in supported}
    rows = []
    for party, vehicle in zip(("A", "B"), vehicles):
        own = [f for f in supported if vehicle and f["vehicle_id"] == vehicle
               and f["predicate"] not in ("collision_contribution", "collision_contact")]
        impacts = [f for f in contacts if set(f["candidate_vehicle_ids"]) == set(vehicles)]
        cited = own + impacts
        decisions = set()
        laws = set()
        for c in checked:
            if c["vehicle_id"] != vehicle or not set(c["rule_ids"]) <= rules.keys():
                continue
            laws.update(c["rule_ids"])
            for impact in impacts:
                required = {*c["fact_ids"], impact["fact_id"]}
                for f in supported:
                    if (f["predicate"] == "collision_contribution" and f["vehicle_id"] == vehicle
                            and f["method"] == "reviewed_sequence"
                            and f["value"] in ("initiated_conflict", "aggravated_conflict")
                            and set(f.get("candidate_vehicle_ids", [])) == set(vehicles)
                            and set(f.get("basis_fact_ids", [])) == required
                            and f["time_s"] == impact["time_s"]
                            and all(sequence_covers_event(f["evidence"], evidence, index[k]["time_s"], impact)
                                    for k in c["fact_ids"])):
                        decisions.add("primary_candidate" if f["value"] == "initiated_conflict"
                                      else "secondary_candidate")
                        cited.append(f)
        decision = next(iter(decisions)) if len(decisions) == 1 else "undetermined"
        missing = []
        if not vehicle:
            missing.append("该方车辆身份未确认")
        if not impacts:
            missing.append("缺少能识别双方的接触帧")
        if decision == "undetermined":
            missing.append("缺少一致的行为与碰撞因果证据")
        rows.append(dict(party=party, vehicle_id=vehicle, assessment=decision,
                         observable_behavior=[f"{f['predicate']}={f['value']}" for f in own + impacts],
                         causal_assessment="已核查行为至碰撞的连续证据" if decisions and len(decisions) == 1
                         else "因果关系待定",
                         fact_ids=list(dict.fromkeys(f["fact_id"] for f in cited)),
                         evidence_ids=list(dict.fromkeys(e for f in cited for e in f["evidence"])),
                         rule_ids=sorted(laws), missing_information=missing))
    return rows


def _fact_narrative(fact):
    vehicle = fact.get("vehicle_id") or "未绑定车辆"
    return f"{fact['predicate']}={fact['value']} ({vehicle})"


def _timeline_item(item, fact_index):
    refs = list(item.get("fact_ids", []))
    supported = [fact_index[ref] for ref in refs
                 if ref in fact_index and fact_index[ref].get("status") == "supported"]
    text = "。".join(_fact_narrative(fact) for fact in supported)
    if not text:
        text = "证据不足以支持该时间点的正面事实。"
    return dict(text=text, vehicle_id=item.get("vehicle_id"), fact_ids=refs,
                evidence_ids=list(item.get("evidence_ids", [])),
                rule_ids=list(item.get("rule_ids", [])))


def _finding_item(item):
    laws = list(item.get("rule_ids", []))
    vehicle = item.get("vehicle_id") or "未绑定车辆"
    text = (f"{vehicle} 疑似红灯直行越过停止线（{','.join(laws)}）。"
            if {"R38", "R38I", "R51I"} <= set(laws)
            else f"规则候选 {','.join(laws)}（{vehicle}）。")
    return dict(text=text,
                vehicle_id=item.get("vehicle_id"), fact_ids=list(item.get("fact_ids", [])),
                evidence_ids=list(item.get("evidence_ids", [])), rule_ids=laws)


def publish_fields(report, facts, evidence, rules):
    """Render server-owned prose from validated structured citations."""
    fact_index = {f["fact_id"]: f for f in facts}
    parties = assess_parties(facts, evidence, rules)
    missing = []
    for row in parties:
        missing.extend(row.get("missing_information", []))
    missing = list(dict.fromkeys(missing)) or ["需要人工核查原始帧及结构化证据。"]
    published = dict(
        collision=report["collision"],
        participants=list(report["participants"]),
        timeline=[_timeline_item(item, fact_index) for item in report["timeline"]],
        findings=[_finding_item(item) for item in report["findings"]],
        apparent_fault=report["apparent_fault"],
        missing_information=missing,
        human_review_required=True,
    )
    canonical = {row["party"]: row["assessment"] for row in parties}
    if report.get("proposed_assessments") == canonical:
        published["proposed_assessments"] = canonical
    return published


def valid(report, facts, evidence, rules, possible, permitted):
    if not isinstance(report, dict):
        return False
    if report.get("schema_version") == 1 or "party_assessments" in report:
        checked = assess_parties(facts, evidence, rules)
        if (report.get("party_assessments") != checked or report.get("route") not in
                ("qwen_then_deepseek", "deepseek_vision", "offline") or report.get("apparent_fault") not in
                ["unknown", *(p["vehicle_id"] for p in checked if p["assessment"] in
                              ("primary_candidate", "secondary_candidate"))]):
            return False
    fact_index = {f["fact_id"]: f for f in facts}
    if not all(isinstance(report.get(k), list) for k in
               ("participants", "timeline", "findings", "missing_information")):
        return False
    if report.get("human_review_required") is not True or report.get("collision") not in ("visible", "unknown"):
        return False
    if report["collision"] == "visible" and not any(
            f["predicate"] == "collision_contact" and f["status"] == "supported"
            and f["value"] == "visible" for f in facts):
        return False
    if not all(isinstance(v, str) and v in possible for v in report["participants"]):
        return False
    if report.get("apparent_fault") not in ["unknown", *(c["vehicle_id"] for c in permitted)]:
        return False
    timeline_refs = set()
    for k in ("timeline", "findings"):
        for item in report[k]:
            if not isinstance(item, dict) or not isinstance(item.get("text"), str):
                return False
            vehicle = item.get("vehicle_id")
            if vehicle is not None and (not isinstance(vehicle, str) or vehicle not in possible):
                return False
            refs, images, laws = (item.get(name) for name in ("fact_ids", "evidence_ids", "rule_ids"))
            if not (isinstance(refs, list) and refs and all(isinstance(ref, str) and ref in fact_index for ref in refs)
                    and isinstance(laws, list) and all(isinstance(law, str) and law in rules for law in laws)
                    and isinstance(images, list)):
                return False
            allowed = {img for ref in refs for img in fact_index[ref]["evidence"]} & evidence.keys()
            if not all(isinstance(img, str) and img in allowed for img in images):
                return False
            if vehicle and any(fact_index[ref]["vehicle_id"] not in (None, vehicle) for ref in refs):
                return False
            if k == "timeline":
                timeline_refs.update(refs)
                if allowed and not images:
                    return False
            if k == "findings" and not any(
                    set(candidate["fact_ids"]) <= set(refs) and set(candidate["rule_ids"]) == set(laws)
                    and all(set(fact_index[fid]["evidence"]).intersection(images) for fid in candidate["fact_ids"])
                    and item.get("vehicle_id") == candidate["vehicle_id"] for candidate in permitted):
                return False
    supported = {fact["fact_id"] for fact in facts if fact["status"] == "supported"}
    return supported <= timeline_refs and all(isinstance(item, str) for item in report["missing_information"])


def evidence_report(facts, evidence, rules):
    """Build the substantive report even when a model response is unavailable."""
    supported = [f for f in facts if f["status"] == "supported" and f.get("evidence")
                 and all(ref in evidence for ref in f["evidence"])]
    index = {f["fact_id"]: f for f in supported}
    parties = assess_parties(supported, evidence, rules)
    findings = []
    for check in candidates(supported):
        if not set(check["rule_ids"]) <= rules.keys():
            continue
        refs = list(dict.fromkeys(ref for fid in check["fact_ids"]
                                 for ref in index[fid]["evidence"]))
        findings.append(dict(check, evidence_ids=refs))
    timeline = [dict(vehicle_id=f["vehicle_id"], fact_ids=[f["fact_id"]],
                     evidence_ids=f["evidence"], rule_ids=[]) for f in sorted(
                         supported, key=lambda f: f["time_s"] if f.get("time_s") is not None else math.inf)]
    primary = [p["vehicle_id"] for p in parties if p["assessment"] == "primary_candidate"]
    visible = any(f["predicate"] == "collision_contact" and f["value"] == "visible" for f in supported)
    return publish_fields(dict(collision="visible" if visible else "unknown",
                               participants=[p["vehicle_id"] for p in parties if p["vehicle_id"]],
                               timeline=timeline, findings=findings,
                               apparent_fault=primary[0] if len(primary) == 1 else "unknown"),
                          supported, evidence, rules)


def decide(bundle, rules, output, vlm, errors, model_name=None, *, route=None):
    facts, evidence = bundle["facts"], bundle["evidence"]
    checks = candidates(facts)
    parties = assess_parties(facts, evidence, rules)
    eligible = {row["vehicle_id"] for row in parties if row["assessment"] in
                ("primary_candidate", "secondary_candidate")}
    extra = dict(schema_version=1, party_assessments=parties, model=model_name)
    possible = {f["vehicle_id"] for f in facts if f["vehicle_id"]} | {
        v for f in facts for v in f.get("candidate_vehicle_ids", [])}
    if vlm:
        prompt = ("你是模拟事故证据分析助手。只依据结构化事实及规则，输出 JSON。"
                  "字段 collision 为 visible 或 unknown，participants 为 IDs 数组，"
                  "timeline 和 findings 为对象数组，每项含 text、vehicle_id、fact_ids、evidence_ids、rule_ids。"
                  "timeline 必须覆盖每一条 status=supported 的事实（包括非违规事实），并逐项引用至少一张已有证据图。"
                  "vehicle_id 用事实的 vehicle_id，未关联车辆时用 null。普通经过的 rule_ids 用空数组。"
                  "findings 只能使用已通过规则核查的候选，必须引用候选全部事实和条款。"
                  "apparent_fault 是有证据支持的优先核查车辆 ID 或 unknown，证据不足时弃权，"
                  "禁止添加速度、推测身份、责任比例和执法认定。missing_information 为字符串数组，"
                  "human_review_required 为 true。分清观察事实和推断，碰撞不可见时输出 unknown。"
                  '缺少证据时的结构示例：{"collision":"unknown","participants":[],"timeline":[],'
                  '"findings":[],"apparent_fault":"unknown","missing_information":[],'
                  '"human_review_required":true}。')
        prompt += " apparent_fault 只能从 eligible_fault 选，否则填 unknown。双方判断由后端写入。"
        payload = dict(facts=facts, eligible_fault=sorted(eligible), evidence={k: {n:v for n,v in e.items() if n != "source"}
                                             for k,e in evidence.items()}, rules=rules, candidates=checks)
        if route in ("qwen_then_deepseek", "deepseek_vision"):
            prompt += (' 增加 proposed_assessments 对象，分别给 A 和 B 选择 primary_candidate、'
                       'secondary_candidate、no_supported_contributing_fault 或 undetermined。'
                       '未确认因果关系及完整观察范围时填 undetermined。')
            payload["review_targets"] = {p["party"]: p["vehicle_id"] for p in parties}
        # Prioritize frames demonstrating contribution, then impact and applicable signal.
        priority = {"collision_contribution": 0, "collision_contact": 1,
                    "stop_line_crossing": 2, "signal_state_at_entry": 3}
        ranked = sorted((f for f in facts if f["status"] == "supported"),
                        key=lambda f: priority.get(f["predicate"], 4))
        refs = list(dict.fromkeys(ref for f in ranked for ref in f.get("evidence", []) if ref in evidence))
        refs.extend(ref for ref in evidence if ref not in refs)
        payload["image_evidence_ids"] = refs[:12]
        images = [output / evidence[ref]["image_path"] for ref in payload["image_evidence_ids"]]
        responses = []
        for _ in range(2):
            report = vlm(prompt, payload, images, attempts=1)
            responses.append(report)
            save(output / "report_model_responses.json", {"model": model_name, "responses": responses})
            if route and (not isinstance(report, dict) or report.get("proposed_assessments") !=
                          {p["party"]: p["assessment"] for p in parties}):
                errors.append("party_assessment_mismatch")
                prompt += " 重新核对 A、B 的初步判断与因果证据。"
                continue
            if valid(report, facts, evidence, rules, possible, checks) and (
                    report["apparent_fault"] == "unknown" or report["apparent_fault"] in eligible):
                published = publish_fields(report, facts, evidence, rules)
                return {**published, **extra, "status": "model_validated", "rule_candidates": checks,
                        "errors": errors, "route": route or "qwen_then_deepseek"}
            errors.append("Report failed schema or evidence validation")
            prompt += " 上次输出未通过校验。仅使用给出的车辆和证据 ID，严格按示例字段类型输出。"
    return {**evidence_report(facts, evidence, rules), **extra,
            "status": "api_unavailable" if not vlm else "model_failed",
            "route": "offline", "rule_candidates": checks, "errors": errors}
