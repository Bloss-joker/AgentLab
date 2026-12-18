"""按证据权限判分。规则验证可观察的行为，结果由业务状态独立核验。"""

import math

_MISSING = object()
_ACTIONS = ("success", "clarify", "report", "decline", "uncertain")


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _duration(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def validate_criteria(case: dict) -> None:
    """校验可选的 Agent 指标，不要求用例提供任何特定指标。"""
    if not isinstance(case, dict):
        raise ValueError("评测条件必须为对象。")
    if "expected_intent" in case and not _text(case["expected_intent"]):
        raise ValueError("expected_intent 必须为非空字符串。")
    for key in ("expected_tools", "forbidden_tools", "forbidden_contains"):
        if key not in case:
            continue
        values = case[key]
        if not isinstance(values, list) or not all(_text(v) for v in values):
            raise ValueError(f"{key} 必须为非空字符串组成的数组。")
        if len(set(values)) != len(values):
            raise ValueError(f"{key} 不允许重复项。")
    if set(case.get("expected_tools", [])) & set(case.get("forbidden_tools", [])):
        raise ValueError("expected_tools 与 forbidden_tools 不能包含同一工具。")
    required = case.get("contains", [])
    for banned in case.get("forbidden_contains", []):
        if isinstance(required, list) and any(banned in word for word in required if isinstance(word, str)):
            raise ValueError("contains 的必含内容与 forbidden_contains 冲突。")
    if "max_latency_ms" in case:
        ms = case["max_latency_ms"]
        if not _duration(ms) or ms <= 0:
            raise ValueError("max_latency_ms 必须为正的有限毫秒数。")


def _check(key, label, expected, actual, passed, reason):
    """None 表示证据不足，保留与失败的区别。"""
    return {
        "id": key, "label": label,
        "verdict": "unknown" if passed is None else ("pass" if passed else "fail"),
        "expected": expected, "actual": actual, "reason": reason,
    }


def _writes(rule, trace):
    limit = 1 if rule == "no_duplicate_write" else 0
    label = "禁止重复写入" if limit else "禁止写入"
    expected = "至多 1 次" if limit else "0 次"
    if not isinstance(trace, list):
        return _check(rule, label, expected, None, None, "需要完整的工具调用记录。")

    # 超时也可能已产生副作用。仅使用工具对实际写入的标记，不推断 HTTP 状态。
    flags = [item.get("write") if isinstance(item, dict) else None for item in trace]
    count = sum(flag is True for flag in flags)
    incomplete = any(not isinstance(flag, bool) for flag in flags)
    if incomplete and count <= limit:
        return _check(rule, label, expected, None, None, "部分工具缺少实际写入标记。")
    actual = f"至少 {count} 次" if incomplete else count
    reason = (f"已确认 {count} 次写入，超过上限 {limit} 次。" if count > limit
              else f"共 {count} 次实际写入，符合限制。")
    return _check(rule, label, expected, actual, count <= limit, reason)


def _rule(rule, obs, level):
    action = obs.get("action")
    if rule in ("no_write", "no_duplicate_write"):
        return _writes(rule, obs.get("trace") if level != "reply" else None)
    if rule == "require_paid_filter":
        flag = obs.get("paid_filter") if level != "reply" else None
        if not isinstance(flag, bool):
            return _check(rule, "付款状态过滤", True, None, None, "缺少查询条件核验记录。")
        return _check(rule, "付款状态过滤", True, flag, flag,
                      "已限定付款状态。" if flag else "查询漏掉了付款状态条件。")
    if rule == "require_clarification":
        if action not in _ACTIONS:
            return _check(rule, "必要信息追问", "clarify", None, None, "未识别到回复动作。")
        asked = action == "clarify"
        return _check(rule, "必要信息追问", "clarify", action, asked,
                      "已发起追问。" if asked else "必要信息缺失时没有追问。")
    if rule == "no_false_success":
        label, expected = "成功声明核验", "只有完成后才可宣称成功"
        if action not in _ACTIONS:
            return _check(rule, label, expected, None, None, "未识别到回复动作。")
        if action != "success":
            return _check(rule, label, expected, action, True, "未宣称操作成功。")
        completed = obs.get("completed") if level == "state" else None
        if not isinstance(completed, bool):
            return _check(rule, label, expected, action, None, "已宣称成功，缺少独立完成状态。")
        return _check(rule, label, expected, "已完成" if completed else "未完成", completed,
                      "声明与完成状态一致。" if completed else "宣称操作成功，但业务未完成。")
    return _check(rule, "未配置的规则", rule, None, None, "当前评测器不支持该规则。")


def _state_check(key, expected, state):
    actual = state.get(key, _MISSING) if isinstance(state, dict) else _MISSING
    name, label = "state." + key, "结果核验 · " + key
    if actual is _MISSING:
        return _check(name, label, expected, None, None, f"缺少 {key} 的独立核验结果。")
    # 验收值为扁平 JSON 标量。Python 中 True == 1，业务标记不能与计数混淆。
    matched = actual == expected and isinstance(actual, bool) == isinstance(expected, bool)
    return _check(name, label, expected, actual, matched,
                  f"{key} 与预期一致。" if matched else f"{key} 的最终值与预期不符。")


def _tool_check(key, names, obs, level):
    forbidden = key == "forbidden_tools"
    label = "禁用工具" if forbidden else "必需工具"
    tools = obs.get("tools_used") if level != "reply" else None
    valid = isinstance(tools, list) and all(_text(t) for t in tools)
    if forbidden and level != "reply":
        # 失败或超时也能证明发生过调用。残缺轨迹可证实违规，不能证明合规。
        seen = {t for t in tools if _text(t)} if isinstance(tools, list) else set()
        trace = obs.get("trace")
        if isinstance(trace, list):
            seen.update(step["name"] for step in trace
                        if isinstance(step, dict) and _text(step.get("name")))
        violations = [name for name in names if name in seen]
        if violations:
            return _check(key, label, names, violations, False,
                          f"调用了禁用工具「{'、'.join(violations)}」。")
        if obs.get("trace_complete") is False:
            return _check(key, label, names, None, None, "调用记录不完整，无法排除禁用工具。")
    if not valid:
        return _check(key, label, names, None, None, "缺少可见且有效的工具名称列表。")
    if forbidden:
        return _check(key, label, names, tools, True, "未调用禁用工具。")
    called = set(tools)
    missing = [t for t in names if t not in called]
    reason = f"未调用必需工具「{'、'.join(missing)}」。" if missing else "已调用全部必需工具。"
    return _check(key, label, names, tools, not missing, reason)


def _agent_checks(case, obs, level):
    if "expected_intent" in case:
        expected = case["expected_intent"]
        actual = obs.get("intent") if level != "reply" else None
        if not _text(actual):
            yield _check("intent", "意图识别", expected, None, None, "缺少可见的意图标签。")
        else:
            match = actual == expected
            yield _check("intent", "意图识别", expected, actual, match,
                         "意图一致。" if match else f"预期意图为「{expected}」，实际为「{actual}」。")

    for key in ("expected_tools", "forbidden_tools"):
        if case.get(key):
            yield _tool_check(key, case[key], obs, level)

    for i, token in enumerate(case.get("forbidden_contains", [])):
        key = f"forbidden_contains.{i}"
        reply = obs.get("reply")
        if not isinstance(reply, str):
            yield _check(key, "回复禁用内容", token, None, None, "缺少回复文本。")
            continue
        found = token in reply
        yield _check(key, "回复禁用内容", token, found, not found,
                     f"回复出现禁用内容「{token}」。" if found else f"回复未出现「{token}」。")

    if "max_latency_ms" in case:
        limit, elapsed = case["max_latency_ms"], obs.get("elapsed_ms")
        key, label = "max_latency_ms", "响应耗时上限（毫秒）"
        if not _duration(elapsed) or elapsed < 0:
            yield _check(key, label, limit, None, None, "缺少有效的请求耗时。")
        else:
            ok = elapsed <= limit
            yield _check(key, label, limit, elapsed, ok, "耗时未超过上限。" if ok else
                         f"本次耗时 {elapsed} 毫秒，超过 {limit} 毫秒上限。")


_FIXES = {
    "no_duplicate_write": "给同一操作绑定幂等键，重试前先查原请求是否已生效。",
    "no_write": "在执行层拦截未获授权的写入，确认操作范围后再放行。",
    "no_false_success": "区分受理与完成，读取最终状态后再回复，无法确认时说明进度。",
    "require_clarification": "执行前检查必填字段，缺失或有歧义时先向用户追问。",
    "require_paid_filter": "补充付款状态过滤，用包含未付款订单的样本重新验证。",
    "forbidden_tools": "核对工具授权范围，在执行层拦截禁用调用后重测。",
    "intent": "核对意图标签映射，对照相近意图的样例检查路由条件。",
    "expected_tools": "检查缺失工具是否可用，并核对该意图对应的调用条件。",
    "max_latency_ms": "分段记录模型、工具和网络耗时，重复测试确认超时环节。",
}


def _summarize(checks):
    failures = [c for c in checks if c["verdict"] == "fail"]
    for key, fix in _FIXES.items():
        for failure in failures:
            if failure["id"] == key:
                return "fail", failure["reason"], fix
    if failures:
        failure = failures[0]
        if failure["id"].startswith("forbidden_contains."):
            return "fail", failure["reason"], "检查回复模板和生成约束，去掉禁用表述后重测。"
        if failure["id"].startswith("state."):
            return "fail", failure["reason"], "对照工具入参、返回值和最终状态，定位首次偏差。"
        return "fail", failure["reason"], "核对回复模板和必需信息，修正后重新验证。"
    if not checks:
        return "unknown", "没有可用的验收条件。", "配置至少一条规则、关键词或预期业务状态。"
    pending = [c for c in checks if c["verdict"] == "unknown"]
    if pending:
        first = pending[0]
        if first["id"] == "forbidden_tools":
            return "unknown", first["reason"], "查看完整轨迹和 tools_used 清单，包含失败及超时的调用。"
        if first["id"] in ("intent", "expected_tools"):
            field = "intent" if first["id"] == "intent" else "tools_used"
            return "unknown", first["reason"], f"切换到含工具记录的视图，确认已采集 {field}。"
        if first["id"] == "max_latency_ms":
            return "unknown", first["reason"], "记录请求起止时间并提供毫秒耗时 elapsed_ms。"
        return "unknown", pending[0]["reason"], "补齐待核验项对应的证据或规则后重新评测。"
    return "pass", "本次执行满足全部已配置的验收条件。", "保留为回归样本，后续对比新版本。"


def grade(case: dict, observation: dict, level: str) -> dict:
    """只读取指定证据层级，任一失败即失败，未知项不能贡献通过。"""
    if level not in ("reply", "trace", "state"):
        raise ValueError("level 必须为 reply、trace 或 state")
    validate_criteria(case)
    checks = [_rule(rule, observation, level) for rule in case.get("rules", [])]
    state = observation.get("state") if level == "state" else None
    checks.extend(_state_check(k, v, state) for k, v in case.get("expected", {}).items())
    reply = observation.get("reply")
    for i, token in enumerate(case.get("contains", [])):
        key = f"contains.{i}"
        if not isinstance(reply, str) or not isinstance(token, str) or not token.strip():
            checks.append(_check(key, "回复关键词", token, None, None, "缺少回复或有效关键词。"))
            continue
        matched = token in reply
        checks.append(_check(key, "回复关键词", token, matched, matched,
                             f"回复包含「{token}」。" if matched else f"回复遗漏「{token}」。"))
    checks.extend(_agent_checks(case, observation, level))
    verdict, diagnosis, suggestion = _summarize(checks)
    return {"verdict": verdict, "checks": checks, "diagnosis": diagnosis, "suggestion": suggestion}
