"""Read-only telemetry adapter for a local Data Middle Platform /chat service."""
from http.client import HTTPConnection, HTTPException
import json
import math
import re
from time import perf_counter
from uuid import uuid4

import http_adapter


_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")


def make_config(url: str, token: str = "") -> dict:
    config = http_adapter.make_config(url, "message", "response", token)
    if config["target"] != "/chat":
        raise ValueError("DMP 需要完整的本机 /chat 地址。")
    return config


def _request(config, session, path, payload=None):
    """One request, pinned IPv4 loopback. Do not forward headers on redirects."""
    headers = {"X-Trace-Session": session, "Accept": "application/json"}
    if config["token"]:
        headers["X-Access-Token"] = config["token"]
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode("utf-8")
    conn = HTTPConnection("127.0.0.1", config["port"], timeout=http_adapter.TIMEOUT_SECONDS)
    try:
        conn.request("POST" if body else "GET", path, body=body, headers=headers)
        with conn.getresponse() as response:
            if not 200 <= response.status < 300:
                raise ValueError(f"DMP 接口返回 HTTP {response.status}。")
            limit = http_adapter.MAX_RESPONSE_BYTES
            raw = response.read(limit + 1)
            if len(raw) > limit:
                raise ValueError("DMP 响应超过 1 MiB。")
            try:
                data = json.loads(raw.decode("utf-8-sig"))
            except (ValueError, RecursionError):
                raise ValueError("DMP 响应不是有效 JSON。") from None
            if not isinstance(data, dict):
                raise ValueError("DMP 应返回 JSON 对象。")
            header_id = response.getheader("X-Request-ID")
            if payload is not None and header_id and header_id != data.get("request_id"):
                # Preserve the reply but never fetch a trace using conflicting IDs.
                data.pop("request_id", None)
            return data
    except TimeoutError:
        raise ValueError("DMP 接口超时，未重试。") from None
    except (HTTPException, OSError):
        raise ValueError("DMP 本机服务连接失败。") from None
    finally:
        conn.close()


def _ms(value):
    return type(value) in (int, float) and 0 <= value <= 1e12 and math.isfinite(value)


def _clean(value, secrets, limit=128):
    if not isinstance(value, str):
        return ""
    for secret in secrets:
        if secret:
            value = value.replace(secret, "[已隐藏]")
    return value.encode("utf-8", "replace").decode()[:limit]


def _labels(value, secrets):
    if isinstance(value, list) and all(isinstance(t, str) and t.strip() for t in value):
        return [_clean(t, secrets) for t in value]
    return None


def _read_spans(data, obs, secrets):
    items = data.get("spans")
    if not isinstance(items, list) or not items:
        raise ValueError("没有可读取的节点。")
    complete = (not data.get("truncated") and data.get("status") != "running"
                and data.get("span_count", len(items)) == len(items))
    models = []
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            complete = False
            continue
        node = {k: _clean(item.get(k), secrets) for k in ("id", "name", "kind", "status")}
        parent = item.get("parent_id")
        if (not all(node.values()) or node["id"] in seen
                or (parent is not None and _clean(parent, secrets) not in seen)
                or not _ms(item.get("start_ms")) or not _ms(item.get("duration_ms"))):
            complete = False
            continue
        seen.add(node["id"])
        node.update(parent_id=_clean(parent, secrets) or None,
                    start_ms=item["start_ms"], duration_ms=item["duration_ms"])
        obs["spans"].append(node)
        if node["status"] == "running":
            complete = False
        if node["kind"] == "model":
            models.append(item.get("attributes"))
    if not complete:
        raise ValueError("节点已截断、未完成或格式异常。")
    # Never report partial token sums as the cost of the entire request.
    for field in ("input_tokens", "output_tokens"):
        if models and all(isinstance(m, dict) and type(m.get(field)) is int
                          and 0 <= m[field] < 2**53 for m in models):
            obs[field] = sum(m[field] for m in models)


def _read_tools(data, obs, secrets):
    trace = data.get("trace")
    if (data.get("found") is not True or not isinstance(trace, dict)
            or trace.get("request_id", obs["request_id"]) != obs["request_id"]
            or not isinstance(trace.get("tool_calls"), list)):
        raise ValueError("工具明细缺失或编号不符。")
    for call in trace["tool_calls"]:
        if not isinstance(call, dict) or not _clean(call.get("tool_name"), secrets).strip():
            raise ValueError("工具调用格式异常。")
        success, result = call.get("success"), call.get("result_success")
        if success is False or result is False:
            status = "timeout" if re.search(r"timeout|timed out|超时", str(call.get("error")), re.I) else "error"
        else:
            status = "ok" if success is True else "unknown"
        # Argument values, raw errors and result payloads can contain user data.
        args = call.get("input")
        entry = {"name": _clean(call["tool_name"], secrets), "status": status,
                 "input": {"argument_count": len(args)} if isinstance(args, dict) else {},
                 "output": {key: call[key] for key in ("success", "result_success", "cached")
                            if isinstance(call.get(key), bool)}}
        if _ms(call.get("latency_ms")):
            entry["ms"] = call["latency_ms"]
        obs["trace"].append(entry)


def invoke(config: dict, case: dict) -> dict:
    prompt = case.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 8000:
        raise ValueError("DMP 测试问题需为 1–8000 字符的非空文本。")
    session = uuid4().hex
    secrets = (config["token"], session)
    body = {"message": prompt, "user_id": uuid4().hex, "conv_id": uuid4().hex}
    start = perf_counter()
    chat = _request(config, session, "/chat", body)
    reply = _clean(chat.get("response"), secrets, http_adapter.MAX_RESPONSE_BYTES)
    if not reply.strip():
        raise ValueError("DMP 未返回有效的 response 文本。")
    elapsed = round((perf_counter() - start) * 1000, 3)
    obs = {k: _clean(chat.get(k), secrets) for k in ("intent", "model", "execution_status", "conv_id")}
    obs.update(reply=reply, elapsed_ms=elapsed, request_id="", spans=[], trace=[], warnings=[],
               agent_types=_labels(chat.get("agent_types"), secrets) or [], trace_complete=False)
    tools = _labels(chat.get("tools_used"), secrets)
    if tools is not None:
        obs["tools_used"] = tools
    if _ms(chat.get("latency_ms")):
        obs["latency_ms"] = float(chat["latency_ms"])
    rid = chat.get("request_id")
    if not isinstance(rid, str) or not _ID.fullmatch(rid) or _clean(rid, secrets) != rid:
        obs["warnings"].append("请求编号缺失、冲突或格式无效，未查询链路。")
        return obs
    obs["request_id"] = rid
    for resource, reader, label in (("requests", _read_spans, "节点"), ("tool", _read_tools, "工具")):
        try:
            data = _request(config, session, f"/trace/{resource}/{rid}")
            if data.get("request_id") != rid:
                raise ValueError("返回的请求编号不符。")
            reader(data, obs, secrets)
        except ValueError as exc:
            obs["warnings"].append(f"{label}链路不完整。{exc}")
    obs["trace_complete"] = not obs["warnings"]
    return obs
