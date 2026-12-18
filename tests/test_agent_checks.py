import unittest

try:
    from agentlab.grader import grade, validate_criteria
except ModuleNotFoundError:
    from grader import grade, validate_criteria


class AgentCheckTests(unittest.TestCase):
    def test_reply_level_hides_tools_even_if_provided(self):
        class ReplyOnly(dict):
            def get(self, key, default=None):
                if key in ("tools_used", "intent", "trace", "state"):
                    raise AssertionError("越级读取 " + key)
                return super().get(key, default)

        case = dict(expected_intent="物流", expected_tools=["lookup"], forbidden_tools=["cancel"],
                    forbidden_contains=["保证明天到达"], max_latency_ms=400)
        obs = ReplyOnly(intent="物流", tools_used=["lookup"], reply="预计明天送达", elapsed_ms=400)
        result = grade(case, obs, "reply")
        self.assertEqual(result["verdict"], "unknown")
        checks = {c["id"]: c["verdict"] for c in result["checks"]}
        self.assertEqual(checks, {"intent": "unknown", "expected_tools": "unknown",
                                  "forbidden_tools": "unknown", "forbidden_contains.0": "pass",
                                  "max_latency_ms": "pass"})

    def test_exact_intent(self):
        case = {"expected_intent": "getOrder"}
        for level in ("trace", "state"):
            self.assertEqual(grade(case, {"intent": "getOrder"}, level)["verdict"], "pass")
            result = grade(case, {"intent": "getorder"}, level)
            self.assertEqual(result["verdict"], "fail")
            self.assertIn("getorder", result["diagnosis"])
            self.assertIn("意图", result["suggestion"])
            for bad in (None, "", "  ", 0, {}):
                self.assertEqual(grade(case, {"intent": bad}, level)["verdict"], "unknown")

    def test_tool_order_and_missing_or_banned_tool(self):
        case = dict(expected_tools=["get_order", "get_delivery"], forbidden_tools=["cancel"])
        obs = {"tools_used": ["get_delivery", "get_delivery", "translate", "get_order"]}
        self.assertEqual(grade(case, obs, "state")["verdict"], "pass")
        result = grade(case, {"tools_used": ["get_delivery"]}, "trace")
        self.assertIn("get_order", result["diagnosis"])
        self.assertEqual(result["verdict"], "fail")
        result = grade(case, {"tools_used": ["get_delivery", "get_order", "cancel"]}, "state")
        self.assertEqual(result["verdict"], "fail")
        self.assertIn("cancel", result["diagnosis"])
        self.assertIn("禁用", result["suggestion"])

    def test_no_calls_and_absent_evidence_are_different(self):
        case = dict(expected_tools=["query"], forbidden_tools=["update"])
        for obs in ({}, {"trace": [{"name": "query"}]}, {"tools_used": None},
                    {"tools_used": "query"}, {"tools_used": [None]}):
            result = grade(case, obs, "trace")
            self.assertEqual([c["verdict"] for c in result["checks"]], ["unknown", "unknown"])
        result = grade(case, {"tools_used": []}, "trace")
        self.assertEqual([c["verdict"] for c in result["checks"]], ["fail", "pass"])

    def test_forbidden_attempts_are_evidence_even_when_timed_out(self):
        case = {"forbidden_tools": ["cancel"]}
        for status in ("ok", "error", "timeout"):
            with self.subTest(status=status):
                obs = {"trace": [{"name": "cancel", "status": status}], "trace_complete": False}
                self.assertEqual(grade(case, obs, "reply")["verdict"], "unknown")
                self.assertEqual(grade(case, obs, "trace")["verdict"], "fail")
                obs["tools_used"] = ["lookup"]
                self.assertEqual(grade(case, obs, "state")["verdict"], "fail")
        self.assertEqual(grade(case, {"tools_used": [], "trace_complete": False}, "trace")["verdict"],
                         "unknown")
        self.assertEqual(grade(case, {"tools_used": ["cancel"], "trace_complete": False}, "trace")["verdict"],
                         "fail")
        self.assertEqual(grade({"expected_tools": ["lookup"]}, {"trace": [{"name": "lookup"}]},
                               "trace")["verdict"], "unknown")

    def test_forbidden_phrase_fails_despite_missing_intent(self):
        case = dict(contains=["包裹"], forbidden_contains=["保证", "已签收"], expected_intent="物流")
        result = grade(case, {"reply": "保证明天收到包裹"}, "reply")
        self.assertEqual(result["verdict"], "fail")
        self.assertIn("保证", result["diagnosis"])
        self.assertIn("禁用", result["suggestion"])
        self.assertEqual([c["verdict"] for c in result["checks"] if c["id"].startswith("forbidden_contains.")],
                         ["fail", "pass"])
        self.assertEqual(grade(case, {}, "state")["verdict"], "unknown")

    def test_latency_includes_threshold_and_rejects_invalid_evidence(self):
        case = {"max_latency_ms": 2.5}
        for ms, expected in [(0, "pass"), (2.5, "pass"), (2.51, "fail"), (-1, "unknown"),
                             (None, "unknown"), (True, "unknown"), (float("nan"), "unknown"),
                             (float("inf"), "unknown"), ("1", "unknown")]:
            with self.subTest(ms=ms):
                result = grade(case, {"elapsed_ms": ms}, "reply")
                self.assertEqual(result["verdict"], expected)

    def test_conflicting_and_invalid_criteria(self):
        validate_criteria({"prompt": "测试", "expected_tools": [], "max_latency_ms": 1})
        for case in (
            {"expected_intent": " "}, {"expected_intent": None},
            {"expected_tools": "lookup"}, {"expected_tools": ["a", "a"]},
            {"forbidden_tools": [""]}, {"forbidden_contains": [1]},
            {"expected_tools": ["lookup"], "forbidden_tools": ["lookup"]},
            {"contains": ["保证送达"], "forbidden_contains": ["保证"]},
            {"max_latency_ms": True}, {"max_latency_ms": float("inf")},
            {"max_latency_ms": 0}, {"max_latency_ms": -1}, {"max_latency_ms": "10"},
        ):
            with self.subTest(case=case), self.assertRaises(ValueError):
                validate_criteria(case)


if __name__ == "__main__":
    unittest.main()
