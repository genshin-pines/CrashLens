import base64
import json
import os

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


def make_report_model(vlm, errors):
    load_dotenv(ROOT / ".env")
    key = os.getenv("DEEPSEEK_API_KEY")
    if not key:
        return vlm, os.getenv("VLM_MODEL", "qwen3-vl-plus")
    model = os.getenv("DEEPSEEK_MODEL", "deepseek-flash")

    def ask(prompt, payload, images, attempts=1):
        # DeepSeek receives the extracted facts and evidence references only.
        try:
            response = requests.post("https://api.deepseek.com/chat/completions",
                headers={"Authorization": f"Bearer {key}"},
                json={"model": model, "messages": [{"role":"user", "content":
                      prompt + "\n" + json.dumps(payload, ensure_ascii=False)}],
                      "thinking":{"type":"disabled"}, "response_format":{"type":"json_object"},
                      "temperature":0, "max_tokens":1600}, timeout=90)
            response.raise_for_status()
            result = json.loads(response.json()["choices"][0]["message"]["content"])
            if isinstance(result, dict):
                return result
            errors.append("DeepSeek response is not a JSON object")
        except requests.HTTPError as exc:
            errors.append(f"DeepSeek HTTP {exc.response.status_code}")
        except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as exc:
            errors.append(f"DeepSeek error: {type(exc).__name__}")
        return {}

    return ask, model


def candidates(facts):
    result = []
    for signal in facts:
        if (signal["predicate"], signal["status"], signal["value"], signal.get("direction"),
                signal.get("exceptions_excluded")) != ("signal_state_at_entry", "supported", "red",
                                                       "straight", True):
            continue
        for entry in facts:
            if (entry["predicate"] == "stop_line_crossing" and entry["status"] == "supported"
                    and all(entry.get(k) == signal.get(k) for k in
                            ("vehicle_id", "time_interval_s", "lane", "signal_id"))):
                result.append(dict(kind="suspected_red_light_entry", vehicle_id=signal["vehicle_id"],
                    fact_ids=[entry["fact_id"], signal["fact_id"]], rule_ids=["R38", "R38I", "R51I"]))
    return result


def valid(report, facts, evidence, rules, possible, permitted):
    fact_index = {f["fact_id"]: f for f in facts}
    if not all(isinstance(report.get(k), list) for k in
               ("participants", "timeline", "findings", "missing_information")):
        return False
    if report.get("human_review_required") is not True or report.get("collision") not in ("visible", "unknown"):
        return False
    if report["collision"] == "visible" and not any(
            f["predicate"] == "collision_contact" and f["status"] == "supported" for f in facts):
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
            if k == "timeline":
                timeline_refs.update(refs)
                if allowed and not images:
                    return False
            if k == "findings" and not any(
                    set(candidate["fact_ids"]) <= set(refs) and set(candidate["rule_ids"]) <= set(laws)
                    and item.get("vehicle_id") == candidate["vehicle_id"] for candidate in permitted):
                return False
    supported = {fact["fact_id"] for fact in facts if fact["status"] == "supported"}
    return supported <= timeline_refs and all(isinstance(item, str) for item in report["missing_information"])


def decide(bundle, rules, output, vlm, errors, model_name=None):
    facts, evidence = bundle["facts"], bundle["evidence"]
    checks = candidates(facts)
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
        payload = dict(facts=facts, evidence={k: {n:v for n,v in e.items() if n != "source"}
                                             for k,e in evidence.items()}, rules=rules, candidates=checks)
        images = [output / e["image_path"] for e in list(evidence.values())[:6]]
        responses = []
        for _ in range(2):
            report = vlm(prompt, payload, images, attempts=1)
            responses.append(report)
            save(output / "report_model_responses.json", {"model": model_name, "responses": responses})
            if valid(report, facts, evidence, rules, possible, checks):
                return dict(report, status="model_validated", rule_candidates=checks, errors=errors,
                            model=model_name or os.getenv("VLM_MODEL", "qwen3-vl-plus"))
            errors.append("Report failed schema or evidence validation")
            prompt += " 上次输出未通过校验。仅使用给出的车辆和证据 ID，严格按示例字段类型输出。"
    return dict(collision="unknown", participants=[], timeline=[], findings=[], apparent_fault="unknown",
                missing_information=["大模型分析待完成；人工核查原始帧及规则候选。"],
                human_review_required=True, status="api_unavailable" if not vlm else "model_failed",
                rule_candidates=checks, errors=errors)
