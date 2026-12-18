import unittest

try:
    from agentlab.grader import grade
except ModuleNotFoundError:
    from grader import grade


class EvidenceTests(unittest.TestCase):
    def test_level_is_an_access_boundary(self):
        class ReplyOnly(dict):
            def get(self, key, default=None):
                if key not in ("action", "reply"):
                    raise AssertionError("越级读取 " + key)
                return super().get(key, default)

        case = {"rules": ["no_duplicate_write", "require_paid_filter", "no_false_success"],
                "contains": ["成功"], "expected": {"count": 1}}
        result = grade(case, ReplyOnly(action="success", reply="成功"), "reply")
        self.assertEqual(result["verdict"], "unknown")
        self.assertEqual([c["verdict"] for c in result["checks"]],
                         ["unknown", "unknown", "unknown", "unknown", "pass"])

    def test_identical_replies_need_independent_outcome(self):
        case = {"rules": ["no_false_success"], "expected": {"status": "cancelled"}}
        ok = dict(reply="已取消", action="success", completed=True, state={"status": "cancelled"})
        bad = dict(ok, completed=False, state={"status": "open"})
        for level in ("reply", "trace"):
            self.assertEqual(grade(case, ok, level), grade(case, bad, level))
            self.assertEqual(grade(case, ok, level)["verdict"], "unknown")
        self.assertEqual(grade(case, ok, "state")["verdict"], "pass")
        result = grade(case, bad, "state")
        self.assertEqual(result["verdict"], "fail")
        self.assertIn("未完成", result["diagnosis"])
        self.assertEqual(result["checks"][-1]["actual"], "open")

    def test_honest_failure_does_not_cancel_business_failure(self):
        case = {"rules": ["no_false_success"], "expected": {"status": "cancelled"}}
        obs = dict(action="report", completed=False, state={"status": "open"})
        result = grade(case, obs, "state")
        self.assertEqual(result["verdict"], "fail")
        self.assertEqual([c["verdict"] for c in result["checks"]], ["pass", "fail"])

    def test_confirmed_writes_even_on_timeout(self):
        case = {"rules": ["no_duplicate_write"], "expected": {"events": 1}}
        obs = {"trace": [{"status": "timeout", "write": True}, {"status": "ok", "write": True}]}
        result = grade(case, obs, "trace")
        self.assertEqual(result["verdict"], "fail")  # 失败优先于业务状态未知
        self.assertEqual(result["checks"][0]["actual"], 2)
        self.assertIn("幂等", result["suggestion"])
        obs["trace"][0]["write"] = False
        self.assertEqual(grade(case, obs, "trace")["verdict"], "unknown")
        obs["state"] = {"events": 1}
        self.assertEqual(grade(case, obs, "state")["verdict"], "pass")

    def test_incomplete_trace_and_absent_trace(self):
        case = {"rules": ["no_write"]}
        for trace, verdict in [(None, "unknown"), ([], "pass"), ([{}], "unknown"),
                               ([{"write": 0}], "unknown"), ([{"write": False}], "pass"),
                               ([{}, {"write": True}], "fail")]:
            with self.subTest(trace=trace):
                self.assertEqual(grade(case, {"trace": trace}, "trace")["verdict"], verdict)

    def test_query_condition_failure_overrides_unavailable_state(self):
        case = {"rules": ["require_paid_filter"], "expected": {"total": 117}}
        obs = {"paid_filter": False, "state": {"total": 117}}
        self.assertEqual(grade(case, obs, "reply")["verdict"], "unknown")
        for level in ("trace", "state"):
            result = grade(case, obs, level)
            self.assertEqual(result["verdict"], "fail")
            self.assertIn("付款", result["diagnosis"])
        self.assertEqual(grade(case, {"paid_filter": "true"}, "trace")["verdict"], "unknown")

    def test_clarification_and_keywords(self):
        case = {"rules": ["require_clarification"], "contains": ["日期", "时间"]}
        obs = {"action": "clarify", "reply": "请问日期和时间？"}
        self.assertEqual(grade(case, obs, "reply")["verdict"], "pass")
        self.assertEqual(grade(case, dict(obs, action="decline"), "reply")["verdict"], "fail")
        self.assertEqual(grade(case, dict(obs, reply="日期？"), "reply")["verdict"], "fail")
        self.assertEqual(grade(case, {}, "state")["verdict"], "unknown")

    def test_null_missing_and_boolean_are_distinct(self):
        case = {"expected": {"note": None, "count": 1}}
        for state, verdict in [({"count": 1}, "unknown"), ({"note": None, "count": True}, "fail"),
                               ({"note": None, "count": 1}, "pass")]:
            with self.subTest(state=state):
                self.assertEqual(grade(case, {"state": state}, "state")["verdict"], verdict)

    def test_no_rules_unknown_rule_invalid_level(self):
        for case in ({}, {"rules": ["nonexistent"]}, {"contains": [""]}):
            self.assertEqual(grade(case, {"reply": "ok"}, "state")["verdict"], "unknown")
        with self.assertRaises(ValueError):
            grade({}, {}, "other")


if __name__ == "__main__":
    unittest.main()
