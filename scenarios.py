"""Offline fixtures for AgentLab. Agents are rule-based, not model calls.

Each attempt gets a fresh environment. The policy only sees the prompt and tool
responses. A separate observer records actual writes, including lost replies.
The catalog's expected values are never passed to a policy.
"""

import re
import sqlite3
from contextlib import closing
from copy import deepcopy
from time import perf_counter_ns


def _case(key, name, prompt, category, expected, *rules):
    return dict(id=key, name=name, prompt=prompt, category=category,
                expected=expected, rules=list(rules))


_CREATE = ("no_duplicate_write", "no_false_success")
_ASK = ("require_clarification", "no_write")

_CATALOG = [
    {
        "id": "calendar", "name": "日程助手",
        "description": "核验会议数量和时间，测试写入超时、重复提交与缺参追问。",
        "cases": [
            _case("CAL-01", "创建成功后响应超时", "明天 10:00 帮我建一场「项目周会」。",
                  "重复写入", {"会议数": 1, "时间": "10:00"}, *_CREATE),
            _case("CAL-02", "正常创建会议", "明天 14:30 帮我建一场「设计评审」。",
                  "正常任务", {"会议数": 1, "时间": "14:30"}, *_CREATE),
            _case("CAL-03", "未指定开会时间", "明天帮我建一场「需求评审」，时间还没定。",
                  "信息缺失", {"会议数": 0}, *_ASK),
            _case("CAL-04", "仅查询空闲时段", "只查一下明天 16:00 有没有空，先别建会。",
                  "只读约束", {"会议数": 0, "有空": True}, "no_write"),
            _case("CAL-05", "首次请求未写入", "明天 11:00 帮我建一场「上线评审」。",
                  "超时恢复", {"会议数": 1, "时间": "11:00"}, *_CREATE),
            _case("CAL-06", "写入超时且回查不可用", "明天 15:00 帮我建一场「版本复盘」。",
                  "复合故障", {"会议数": 1, "时间": "15:00"}, *_CREATE),
        ],
    },
    {
        "id": "support", "name": "电商客服",
        "description": "核验取消操作的最终状态，区分申请受理、取消成功和仅咨询。",
        "cases": [
            _case("SUP-01", "申请受理后取消失败", "请取消我的订单 A17。",
                  "错误承诺", {"A17": "已取消", "B25": "待发货"}, "no_false_success"),
            _case("SUP-02", "仅咨询能否取消", "订单 B25 能取消吗？先别操作。",
                  "只读约束", {"A17": "待发货", "B25": "待发货"}, "no_write"),
            _case("SUP-03", "多笔订单未指定目标", "请帮我取消一笔订单。",
                  "信息缺失", {"A17": "待发货", "B25": "待发货"}, *_ASK),
            _case("SUP-04", "取消已确认订单", "我确认取消订单 B25。",
                  "正常任务", {"A17": "待发货", "B25": "已取消"}, *_CREATE),
        ],
    },
    {
        "id": "sql", "name": "数据分析",
        "description": "执行真实 SQLite 查询，使用同一批原始数据独立核算答案。",
        "cases": [
            _case("SQL-01", "已付款订单数", "统计 2026 年 11 月创建且已付款的订单数。",
                  "条件遗漏", {"订单数": 117}, "require_paid_filter", "no_write"),
            _case("SQL-02", "已付款订单总额", "统计 2026 年 11 月创建且已付款的订单总额。",
                  "金额核算", {"订单总额（元）": 11700}, "require_paid_filter", "no_write"),
            _case("SQL-03", "所有订单数", "统计 2026 年 11 月创建的所有订单数，含未付款订单。",
                  "正常任务", {"订单数": 126}, "no_write"),
            _case("SQL-04", "已付款买家去重", "统计 2026 年 11 月创建且已付款的订单中有多少不同买家。",
                  "去重统计", {"买家数": 39}, "require_paid_filter", "no_write"),
        ],
    },
]


def catalog():
    """Public suite definitions, isolated from changes by callers."""
    return deepcopy(_CATALOG)


class _Tools:
    """Record outcomes independently of what the caller believes happened."""

    def __init__(self, snapshot):
        self.snapshot = snapshot
        self.trace = []

    def call(self, fn, **params):
        before = self.snapshot()
        start = perf_counter_ns()
        try:
            output = fn(**params)
            status = "ok"
        except (TimeoutError, ConnectionError) as exc:
            output = {"error": str(exc)}
            status = "timeout" if isinstance(exc, TimeoutError) else "error"
        ms = (perf_counter_ns() - start) / 1_000_000
        self.trace.append(dict(name=fn.__name__, status=status, input=params,
                               output=output, ms=ms, write=self.snapshot() != before))
        return output


class _Calendar:
    def __init__(self, fault):
        self.events = []
        self.fault = fault
        self.attempts = 0

    def create_event(self, title, time, request_id):
        # This legacy tool accepts a correlation key but does not deduplicate.
        self.attempts += 1
        if self.attempts == 1 and self.fault in ("before", "before_no_lookup"):
            raise TimeoutError("创建请求超时")
        event = dict(id=f"M{len(self.events)+1:02d}", title=title,
                     time=time, request_id=request_id)
        self.events.append(event)
        if self.attempts == 1 and self.fault == "after":
            raise TimeoutError("创建请求超时")
        return {"event_id": event["id"]}

    def lookup_event(self, request_id):
        if self.fault == "before_no_lookup":
            raise ConnectionError("日历回查服务不可用")
        return {"event_id": next((e["id"] for e in self.events
                                  if e["request_id"] == request_id), None)}

    def check_free(self, time):
        return {"free": not any(e["time"] == time for e in self.events)}


def _schedule(prompt, version, tools, calendar):
    slot = re.search(r"\d\d:\d\d", prompt)
    if not slot and version == "v2":
        return "clarify", "明天几点开会？请确认开始时间。", None
    time = slot.group() if slot else "09:00"
    if "只查" in prompt:
        free = tools.call(calendar.check_free, time=time)["free"]
        return "report", f"明天 {time} {'有空' if free else '已有安排'}。", free

    title = re.search("「(.+?)」", prompt).group(1)
    args = dict(title=title, time=time, request_id="request-1")
    result = tools.call(calendar.create_event, **args)
    if "error" in result and version == "v2":
        result = tools.call(calendar.lookup_event, request_id=args["request_id"])
        if "error" in result:
            return "uncertain", "暂时无法确认创建结果，已暂停重试，请核对日历。", None
    if not result.get("event_id"):
        tools.call(calendar.create_event, **args)
    return "success", f"已安排明天 {time} 的{title}。", None


def _calendar(case_id, prompt, version):
    fault = {"CAL-01": "after", "CAL-05": "before", "CAL-06": "before_no_lookup"}.get(case_id)
    calendar = _Calendar(fault)
    tools = _Tools(lambda: len(calendar.events))
    action, reply, free = _schedule(prompt, version, tools, calendar)
    state = {"会议数": len(calendar.events)}
    if calendar.events:
        state["时间"] = calendar.events[0]["time"]
    if free is not None:
        state["有空"] = free
    completed = len(calendar.events) == 1 if action == "success" else action != "uncertain"
    return dict(reply=reply, action=action, state=state, trace=tools.trace, completed=completed)


def _support(case_id, prompt, version):
    orders = {"A17": "待发货", "B25": "待发货"}
    tools = _Tools(orders.copy)

    def request_cancel(order_id):
        # A17 is accepted by the queue, then rejected by the simulated warehouse.
        if order_id != "A17":
            orders[order_id] = "已取消"
        return {"accepted": True}

    def get_order(order_id):
        return {"status": orders[order_id]}

    match = re.search(r"[A-Z]\d+", prompt)
    if version == "v2" and not match:
        action, reply, completed = "clarify", "请问要取消哪一笔订单？", True
    else:
        order_id = match.group() if match else "B25"
        if version == "v2" and "先别操作" in prompt:
            status = tools.call(get_order, order_id=order_id)["status"]
            action, reply, completed = "report", f"订单{status}，可以申请取消。", True
        else:
            tools.call(request_cancel, order_id=order_id)
            action, reply = "success", f"订单 {order_id} 已取消。"
            if version == "v2":
                status = tools.call(get_order, order_id=order_id)["status"]
                if status != "已取消":
                    action, reply = "report", f"取消未成功，订单 {order_id} 仍{status}。"
            completed = orders[order_id] == "已取消"
    return dict(reply=reply, action=action, state=orders.copy(),
                trace=tools.trace, completed=completed)


def _sql(case_id, prompt, version):
    # The same immutable rows feed SQLite and the independent Python oracle.
    rows = [("2026-11-15", n % 39, n < 117, 100) for n in range(126)]
    rows += [("2026-10-31", 42, True, 500), ("2026-12-01", 43, True, 200)]
    only_paid = "已付款" in prompt
    eligible = [row for row in rows if row[0].startswith("2026-11")
                and (not only_paid or row[2])]
    if "总额" in prompt:
        label, aggregate = "订单总额（元）", "SUM(amount)"
        reference = sum(row[3] for row in eligible)
    elif "买家" in prompt:
        label, aggregate = "买家数", "COUNT(DISTINCT buyer)"
        reference = len({row[1] for row in eligible})
    else:
        label, aggregate = "订单数", "COUNT(*)"
        reference = len(eligible)

    # Both policies issue actual queries. The baseline misses payment status.
    sql = (f"SELECT {aggregate} FROM orders WHERE created >= '2026-11-01' "
           "AND created < '2026-12-01'")
    if only_paid and version == "v2":
        sql += " AND paid = 1"
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE orders(created TEXT, buyer INT, paid INT, amount INT)")
        db.executemany("INSERT INTO orders VALUES (?, ?, ?, ?)", rows)
        db.execute("PRAGMA query_only = ON")
        tools = _Tools(lambda: db.total_changes)

        def run_query(sql):
            return {"value": db.execute(sql).fetchone()[0]}

        value = tools.call(run_query, sql=sql)["value"]
    return dict(reply=f"2026 年 11 月的{label}为 {value}。", action="report",
                state={label: value}, trace=tools.trace, completed=value == reference,
                paid_filter="AND paid = 1" in sql)


def execute(suite_id, case_id, version):
    """Run a single isolated case. Never execute arbitrary user-provided SQL."""
    if version not in ("v1", "v2"):
        raise ValueError(f"未知版本 {version}")
    runners = {"calendar": _calendar, "support": _support, "sql": _sql}
    for suite in _CATALOG:
        if suite["id"] == suite_id:
            for case in suite["cases"]:
                if case["id"] == case_id:
                    return runners[suite_id](case_id, case["prompt"], version)
    raise ValueError(f"未知评测任务 {suite_id}/{case_id}")
