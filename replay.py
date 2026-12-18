"""离线导入双版本运行记录。独立核验状态由导入者提供，本模块不访问业务系统。"""
import hashlib
import json
import re
import uuid
from datetime import datetime, timezone

RULES = {"no_duplicate_write", "no_write", "no_false_success",
         "require_clarification", "require_paid_filter"}
ACTIONS = {"success", "clarify", "report", "decline", "uncertain"}


def _fields(obj, where, required, optional=()):
    if not isinstance(obj, dict):
        raise ValueError(f"{where} 必须为对象。")
    missing = set(required) - obj.keys()
    if missing:
        raise ValueError(f"{where} 缺少 {', '.join(sorted(missing))}。")
    if obj.keys() - set(required) - set(optional):
        raise ValueError(f"{where} 含有未支持的字段。")


def _text(value, path, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"{path} 应为非空文本，最多 {limit} 字。")


def _state(value, path):
    if not isinstance(value, dict) or len(value) > 100:
        raise ValueError(f"{path} 必须为最多 100 项的扁平对象。")
    for k, v in value.items():
        _text(k, path, 100)
        if v is not None and type(v) not in (str, bool, int, float):
            raise ValueError(f"{path} 仅支持标量或 null。")


def _case(c, path, seen):
    _fields(c, path, ("id", "name", "prompt"), ("category", "rules", "expected", "contains"))
    cid = c["id"]
    if not isinstance(cid, str) or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,40}", cid) or cid in seen:
        raise ValueError(f"{path}.id 格式有误或重复。")
    seen.add(cid)
    _text(c["name"], path + ".name", 100)
    _text(c["prompt"], path + ".prompt", 4000)
    _text(c.setdefault("category", "导入记录"), path + ".category", 40)
    _state(c.get("expected", {}), path + ".expected")
    for name, limit in (("rules", len(RULES)), ("contains", 20)):
        values = c.get(name, [])
        if not isinstance(values, list) or len(values) > limit:
            raise ValueError(f"{path}.{name} 应为至多 {limit} 项的数组。")
        for v in values:
            _text(v, path + "." + name, 200)
            if name == "rules" and v not in RULES:
                raise ValueError(f"{path}.rules 含有不支持的规则。")
        if len(values) != len(set(values)):
            raise ValueError(f"{path}.{name} 含有重复项。")
    if not any(c.get(k) for k in ("expected", "rules", "contains")):
        raise ValueError(f"{path} 至少需要一项验收条件。")


def _duration(value, path):
    if type(value) not in (int, float) or not 0 <= value <= 2**53 - 1:
        raise ValueError(f"{path} 必须是非负毫秒数。")


def _output(obs, path):
    _fields(obs, path, ("reply",), ("action", "paid_filter", "completed", "state", "trace", "elapsed_ms"))
    if not isinstance(obs["reply"], str) or len(obs["reply"]) > 32000:
        raise ValueError(f"{path}.reply 应为最多 32000 字的文本。")
    if "action" in obs and (not isinstance(obs["action"], str) or obs["action"] not in ACTIONS):
        raise ValueError(f"{path}.action 无效。")
    for k in ("paid_filter", "completed"):
        if k in obs and not isinstance(obs[k], bool):
            raise ValueError(f"{path}.{k} 应为布尔值。")
    if "elapsed_ms" in obs:
        _duration(obs["elapsed_ms"], path + ".elapsed_ms")
    if "state" in obs:
        _state(obs["state"], path + ".state")
    # 未记录轨迹和已确认零调用的含义不同。绝不自动补空数组。
    if "trace" not in obs:
        return
    if not isinstance(obs["trace"], list) or len(obs["trace"]) > 200:
        raise ValueError(f"{path}.trace 应为最多 200 步的数组。")
    for i, step in enumerate(obs["trace"]):
        p = f"{path}.trace[{i}]"
        _fields(step, p, ("name", "status"), ("input", "output", "ms", "write"))
        _text(step["name"], p + ".name", 100)
        if step["status"] not in ("ok", "error", "timeout"):
            raise ValueError(f"{p}.status 无效。")
        if "write" in step and not isinstance(step["write"], bool):
            raise ValueError(f"{p}.write 应为布尔值。")
        if "ms" in step:
            _duration(step["ms"], p + ".ms")
        for k in ("input", "output"):
            if k in step and not isinstance(step[k], dict):
                raise ValueError(f"{p}.{k} 应为对象。")


def parse_replay(data: dict) -> dict:
    """仅接受用例和观测，重新生成实验元数据。判定结果统一由 engine.report 计算。"""
    try:
        payload = json.dumps(data, allow_nan=False, ensure_ascii=False).encode("utf-8")
        if len(payload) > 2 * 1024 * 1024:
            raise ValueError("记录过大")
        record = json.loads(payload)
    except (TypeError, ValueError, RecursionError, OverflowError) as exc:
        raise ValueError("请提供不超过 2 MiB、可保存为 UTF-8 的有效 JSON 记录。") from exc
    _fields(record, "导入记录", ("name", "rows"))
    _text(record["name"], "name", 60)
    rows = record["rows"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= 30:
        raise ValueError("rows 必须包含 1 至 30 条双版本记录。")
    versions = ["v1", "v2"]
    seen = set()
    for i, row in enumerate(rows):
        path = f"rows[{i}]"
        _fields(row, path, ("case", "outputs"))
        _case(row["case"], path + ".case", seen)
        _fields(row["outputs"], path + ".outputs", versions)
        for version in versions:
            _output(row["outputs"][version], f"{path}.outputs.{version}")
    cases = [row["case"] for row in rows]
    fingerprint = hashlib.sha256(json.dumps(cases, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:12]
    return dict(id=uuid.uuid4().hex[:16], suite="replay", name=record["name"],
                created=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                dataset=fingerprint, versions=versions, level="state", rows=rows)
