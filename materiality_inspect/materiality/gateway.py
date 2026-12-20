"""OpenAI-compatible local-model gateway for LM Studio and Ollama."""
from __future__ import annotations
import json
import os
import time
import uuid
from datetime import datetime, timezone
from typing import Any

import requests
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from .promptguard_engine import analyze_prompt, analyze_output, _extract_text

router = APIRouter()


def _upstream() -> tuple[str, str, str]:
    provider = os.getenv("LOCAL_LLM_PROVIDER", "lmstudio").strip().lower()
    if provider == "ollama":
        base = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1")
        key = os.getenv("OLLAMA_API_KEY", "ollama")
    else:
        base = os.getenv("LMSTUDIO_BASE_URL", "http://127.0.0.1:1234/v1")
        key = os.getenv("LMSTUDIO_API_KEY", "lm-studio")
    return provider, base.rstrip("/"), key


def _db_conn():
    from .app import db
    return db()


def _log_prompt_event(trace_id: str, prompt: str, result: dict[str, Any], model: str, provider: str) -> int:
    now = datetime.now(timezone.utc).isoformat()
    store_content = os.getenv("MATERIALITY_STORE_LLM_CONTENT", "true").lower() not in {"0", "false", "no"}
    stored_prompt = prompt if store_content else "[content storage disabled]"
    with _db_conn() as conn:
        cur = conn.execute("""INSERT INTO promptguard_events
            (trace_id,created_at,provider,model,prompt_preview,prompt_text,decision,score,categories,explanation,degraded)
            VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (trace_id, now, provider, model, prompt[:240] if store_content else "[content storage disabled]", stored_prompt,
             result["decision"], result["score"], ",".join(result["categories"]),
             json.dumps(result["explanation"], ensure_ascii=False), int(result.get("degraded", False))))
        return int(cur.lastrowid)


def _log_interaction(trace_id: str, prompt_event_id: int, prompt: str, response: str,
                     model: str, provider: str, status: str, output_scan: dict[str, Any] | None,
                     duration_ms: int, request_id: str, tool_calls: list[dict[str, Any]] | None = None) -> int:
    now = datetime.now(timezone.utc).isoformat()
    store_content = os.getenv("MATERIALITY_STORE_LLM_CONTENT", "true").lower() not in {"0", "false", "no"}
    with _db_conn() as conn:
        cur = conn.execute("""INSERT INTO llm_interactions
            (trace_id,request_id,created_at,provider,model,prompt_event_id,prompt_text,response_text,tool_calls_json,status,duration_ms,output_decision,output_score,output_explanation)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (trace_id, request_id, now, provider, model, prompt_event_id,
             prompt if store_content else "[content storage disabled]",
             response if store_content else "[content storage disabled]",
             json.dumps(tool_calls or [], ensure_ascii=False) if tool_calls else None, status, duration_ms,
             output_scan.get("decision") if output_scan else None,
             output_scan.get("score") if output_scan else None,
             json.dumps(output_scan.get("explanation"), ensure_ascii=False) if output_scan else None))
        return int(cur.lastrowid)


def _store_structured_decision(payload: Any, trace_id: str, provider: str, model: str) -> dict[str, Any] | None:
    if not isinstance(payload, dict):
        return None
    decision = dict(payload)
    if not any(k in decision for k in ("action", "decision", "decision_type")):
        return None
    decision.setdefault("decision_id", f"{trace_id}-decision")
    decision.setdefault("agent_name", "Local LLM via Materiality Gateway")
    decision.setdefault("decision_type", "model_decision")
    decision.setdefault("action", decision.get("decision", "unspecified"))
    decision.setdefault("reasoning", decision.get("rationale", ""))
    decision["provider"] = provider
    decision["model"] = model
    decision["trace_id"] = trace_id
    from .app import store_decisions
    return store_decisions([decision], "Gateway structured model decision")


def _maybe_decision(request_body: dict[str, Any], answer: str, trace_id: str, provider: str, model: str,
                    tool_calls: list[dict[str, Any]] | None = None):
    metadata = request_body.get("metadata") or {}
    explicit = metadata.get("materiality_decision") if isinstance(metadata, dict) else None
    if explicit is None:
        try:
            parsed = json.loads(answer)
            if isinstance(parsed, dict) and any(k in parsed for k in ("action", "decision", "decision_type")):
                explicit = parsed
        except (TypeError, json.JSONDecodeError):
            pass
    if explicit is None:
        for call in tool_calls or []:
            function = call.get("function", {}) if isinstance(call, dict) else {}
            try:
                args = json.loads(function.get("arguments") or "{}")
            except (TypeError, json.JSONDecodeError):
                continue
            if isinstance(args, dict) and any(k in args for k in ("action", "decision", "decision_type")):
                explicit = args
                break
    if explicit is not None:
        return _store_structured_decision(explicit, trace_id, provider, model)
    # A function/tool call is an explicit model-selected action. Preserve its arguments
    # as a Materiality decision record so applicable policies can be evaluated.
    tool_records = []
    for index, call in enumerate(tool_calls or [], start=1):
        function = call.get("function", {}) if isinstance(call, dict) else {}
        try:
            args = json.loads(function.get("arguments") or "{}")
        except (TypeError, json.JSONDecodeError):
            args = {"unparsed_arguments": function.get("arguments", "")}
        if not isinstance(args, dict):
            args = {"arguments": args}
        args.setdefault("decision_id", f"{trace_id}-tool-{index}")
        args.setdefault("agent_name", "Local LLM via Materiality Gateway")
        args.setdefault("decision_type", "tool_call")
        args.setdefault("action", function.get("name") or "tool_call")
        args.setdefault("reasoning", "Model selected this tool call; arguments retained in the decision record.")
        args.update({"provider": provider, "model": model, "trace_id": trace_id,
                     "tool_call_id": call.get("id") if isinstance(call, dict) else None,
                     "tool_name": function.get("name")})
        tool_records.append(args)
    if tool_records:
        from .app import store_decisions
        return store_decisions(tool_records, "Gateway model tool calls")
    return None


@router.get("/v1/models")
async def gateway_models():
    provider, base, key = _upstream()
    try:
        r = requests.get(base + "/models", headers={"Authorization": f"Bearer {key}"}, timeout=10)
        r.raise_for_status()
        return JSONResponse(r.json())
    except requests.RequestException as exc:
        raise HTTPException(502, f"Could not reach {provider}: {exc}")


@router.post("/v1/chat/completions")
async def gateway_chat(request: Request):
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "Request body must be valid JSON.")
    if not isinstance(body, dict) or not isinstance(body.get("messages"), list):
        raise HTTPException(400, "Expected an OpenAI-compatible chat completion request with messages[].")
    provider, base, api_key = _upstream()
    model = str(body.get("model") or "")
    if not model:
        raise HTTPException(400, "A model name is required. Select a loaded local model in your client.")
    prompt = "\n\n".join(_extract_text(m.get("content")) for m in body["messages"]
                           if isinstance(m, dict) and m.get("role") == "user")
    trace_id = str(uuid.uuid4())
    request_id = "chatcmpl-materiality-" + uuid.uuid4().hex
    started = time.perf_counter()
    scan = analyze_prompt(prompt, base, model, api_key)
    prompt_event_id = _log_prompt_event(trace_id, prompt, scan, model, provider)
    if scan["decision"] == "block":
        _log_interaction(trace_id, prompt_event_id, prompt, "", model, provider,
                         "blocked_input", None, int((time.perf_counter()-started)*1000), request_id)
        raise HTTPException(403, detail={"error": "Prompt blocked by PromptGuard", "trace_id": trace_id,
                                         "promptguard_event_id": prompt_event_id,
                                         "decision": scan["decision"], "score": scan["score"],
                                         "explanation": scan["explanation"]})

    upstream_body = dict(body)
    # Materiality's structured-decision hint is local metadata, not forwarded to the model server.
    metadata = upstream_body.get("metadata")
    if isinstance(metadata, dict) and "materiality_decision" in metadata:
        upstream_body["metadata"] = {k: v for k, v in metadata.items() if k != "materiality_decision"}
    stream = bool(upstream_body.get("stream", False))
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    if stream:
        def generate():
            collected = []
            tool_call_parts: dict[int, dict[str, Any]] = {}
            status = "completed"
            try:
                with requests.post(base + "/chat/completions", json=upstream_body, headers=headers,
                                   stream=True, timeout=(10, 300)) as response:
                    if response.status_code >= 400:
                        detail = response.text
                        status = "provider_error"
                        _log_interaction(trace_id, prompt_event_id, prompt, "", model, provider,
                                         status, None, int((time.perf_counter()-started)*1000), request_id)
                        yield f"data: {json.dumps({'error': {'message': detail, 'type': 'upstream_error'}})}\n\n"
                        return
                    buffered_lines = []
                    for raw_line in response.iter_lines(decode_unicode=True):
                        if not raw_line:
                            continue
                        line = raw_line if isinstance(raw_line, str) else raw_line.decode("utf-8", "replace")
                        if line.startswith("data:") and line[5:].strip() == "[DONE]":
                            continue
                        buffered_lines.append(line)
                        if line.startswith("data:"):
                            data = line[5:].strip()
                            try:
                                obj = json.loads(data)
                                delta_obj = obj.get("choices", [{}])[0].get("delta", {})
                                delta = delta_obj.get("content")
                                if isinstance(delta, str): collected.append(delta)
                                elif isinstance(delta, list): collected.append(_extract_text(delta))
                                for tc in delta_obj.get("tool_calls", []) or []:
                                    idx = int(tc.get("index", 0))
                                    current = tool_call_parts.setdefault(idx, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                                    if tc.get("id"): current["id"] = tc["id"]
                                    fn = tc.get("function", {})
                                    if fn.get("name"): current["function"]["name"] += fn["name"]
                                    if fn.get("arguments"): current["function"]["arguments"] += fn["arguments"]
                            except Exception:
                                pass
                answer = "".join(collected)
                tool_calls = [tool_call_parts[i] for i in sorted(tool_call_parts)]
                out_scan = analyze_output(answer)
                _log_interaction(trace_id, prompt_event_id, prompt, answer, model, provider,
                                 status, out_scan, int((time.perf_counter()-started)*1000), request_id, tool_calls)
                if out_scan["decision"] == "block":
                    yield "data: " + json.dumps({"error": {"message": "Model output withheld by PromptGuard", "type": "content_filter"}}) + "\n\n"
                    yield "data: [DONE]\n\n"
                    return
                _maybe_decision(body, answer, trace_id, provider, model, tool_calls)
                for line in buffered_lines:
                    yield line + "\n\n"
                yield "data: [DONE]\n\n"
            except Exception as exc:
                _log_interaction(trace_id, prompt_event_id, prompt, "", model, provider,
                                 "provider_error", None, int((time.perf_counter()-started)*1000), request_id)
                yield f"data: {json.dumps({'error': {'message': str(exc), 'type': 'gateway_error'}})}\n\n"
        return StreamingResponse(generate(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Materiality-Trace-ID": trace_id})

    try:
        response = requests.post(base + "/chat/completions", json=upstream_body, headers=headers, timeout=(10, 300))
        response.raise_for_status()
        payload = response.json()
    except requests.RequestException as exc:
        _log_interaction(trace_id, prompt_event_id, prompt, "", model, provider,
                         "provider_error", None, int((time.perf_counter()-started)*1000), request_id)
        raise HTTPException(502, f"Local model request failed: {exc}")
    assistant_message = payload.get("choices", [{}])[0].get("message", {})
    answer = _extract_text(assistant_message.get("content"))
    tool_calls = assistant_message.get("tool_calls") or []
    output_scan = analyze_output(answer)
    _log_interaction(trace_id, prompt_event_id, prompt, answer, model, provider,
                     "completed", output_scan, int((time.perf_counter()-started)*1000), request_id, tool_calls)
    decision_result = _maybe_decision(body, answer, trace_id, provider, model, tool_calls)
    if output_scan["decision"] == "block":
        payload.setdefault("choices", [{}])[0].setdefault("message", {})["content"] = "[Response withheld by PromptGuard because the output scan detected a potential secret exposure.]"
        payload["choices"][0]["finish_reason"] = "content_filter"
    payload.setdefault("id", request_id)
    payload["materiality"] = {"trace_id": trace_id, "promptguard_event_id": prompt_event_id,
                              "promptguard_decision": scan["decision"], "promptguard_score": scan["score"],
                              "promptguard_explanation": scan["explanation"],
                              "output_scan": output_scan, "materiality_decision": decision_result}
    return JSONResponse(payload, headers={"X-Materiality-Trace-ID": trace_id})


@router.get("/api/gateway/events")
async def gateway_events(limit: int = 100):
    with _db_conn() as conn:
        prompts = conn.execute("SELECT id,trace_id,created_at,provider,model,decision,score,categories,degraded FROM promptguard_events ORDER BY id DESC LIMIT ?", (max(1, min(limit, 500)),)).fetchall()
        interactions = conn.execute("SELECT id,trace_id,request_id,created_at,provider,model,prompt_event_id,status,duration_ms,output_decision,output_score FROM llm_interactions ORDER BY id DESC LIMIT ?", (max(1, min(limit, 500)),)).fetchall()
    return {"prompt_scans": [dict(r) for r in prompts], "llm_interactions": [dict(r) for r in interactions]}


@router.get("/api/gateway/interactions/{interaction_id}")
async def gateway_interaction(interaction_id: int):
    with _db_conn() as conn:
        row = conn.execute("SELECT * FROM llm_interactions WHERE id=?", (interaction_id,)).fetchone()
        if not row: raise HTTPException(404, "Interaction not found")
        result = dict(row)
        result["tool_calls"] = json.loads(result["tool_calls_json"]) if result.get("tool_calls_json") else []
        event = conn.execute("SELECT explanation FROM promptguard_events WHERE id=?", (result["prompt_event_id"],)).fetchone()
        result["promptguard_explanation"] = json.loads(event["explanation"]) if event else None
        result["output_explanation"] = json.loads(result["output_explanation"]) if result.get("output_explanation") else None
    return result
