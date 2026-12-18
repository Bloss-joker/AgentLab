"""DMP contract tests. Never connect to a running service or a provider."""

import json
import unittest
from unittest.mock import MagicMock, patch

import dmp_adapter as dmp


def response(data, code=200, header=None):
    obj = MagicMock()
    obj.__enter__.return_value = obj
    obj.status = code
    obj.read.return_value = json.dumps(data).encode()
    obj.getheader.return_value = header
    return obj


def span(i, **usage):
    return {"id": str(i), "parent_id": None, "kind": "model", "name": "模型",
            "status": "success", "start_ms": 0, "duration_ms": 10, "attributes": usage}


class DmpContract(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(dmp, "HTTPConnection")
        self.connection = patcher.start()
        self.addCleanup(patcher.stop)
        self.client = self.connection.return_value
        self.config = dmp.make_config("http://localhost:8003/chat", "fake-token")
        self.chat = {"request_id": "r1", "response": "回复", "conv_id": "c1", "latency_ms": 15,
                     "intent": "query", "model": "demo", "agent_types": ["service"],
                     "state": {"completed": True}, "tools_used": ["lookup"], "execution_status": "success"}
        self.detail = {"request_id": "r1", "status": "success", "span_count": 2,
                       "spans": [span(1, input_tokens=10, output_tokens=3),
                                 span(2, input_tokens=15, output_tokens=5)]}
        self.tools = {"request_id": "r1", "found": True, "trace": {"request_id": "r1", "tool_calls": [
            {"tool_name": "lookup", "success": True, "input": {"order": "sensitive"}, "latency_ms": 3},
            {"tool_name": "lookup", "success": False, "error": "sensitive timeout"}]}}

    def run_case(self, *responses):
        self.client.getresponse.side_effect = responses or [
            response(self.chat), response(self.detail), response(self.tools)]
        return dmp.invoke(self.config, {"prompt": "问题"})

    def test_protocol_metrics_and_privacy(self):
        with patch.object(dmp, "perf_counter", side_effect=[1.0, 1.048]):
            result = self.run_case()
        calls = self.client.request.call_args_list
        self.assertEqual([c.args for c in calls], [
            ("POST", "/chat"), ("GET", "/trace/requests/r1"), ("GET", "/trace/tool/r1")])
        self.assertEqual(len({c.kwargs["headers"]["X-Trace-Session"] for c in calls}), 1)
        self.assertTrue(all(c.kwargs["headers"]["X-Access-Token"] == "fake-token" for c in calls))
        self.assertEqual(result["elapsed_ms"], 48)
        self.assertEqual(result["latency_ms"], 15)
        self.assertEqual(result["input_tokens"], 25)
        self.assertEqual(result["output_tokens"], 8)
        self.assertTrue(result["trace_complete"])
        self.assertEqual([t["status"] for t in result["trace"]], ["ok", "timeout"])
        self.assertNotIn("state", result)
        self.assertNotIn("sensitive", str(result))
        self.assertNotIn("fake-token", str(result))
        self.run_case()
        previous, current = self.client.request.call_args_list[::3]
        for field in ("user_id", "conv_id"):
            self.assertNotEqual(json.loads(previous.kwargs["body"])[field], json.loads(current.kwargs["body"])[field])
        self.assertNotEqual(previous.kwargs["headers"]["X-Trace-Session"],
                            current.kwargs["headers"]["X-Trace-Session"])

    def test_incomplete_usage_and_absent_tools(self):
        self.detail["spans"][1]["attributes"] = {}
        for value in (None, "lookup", [17]):
            self.chat["tools_used"] = value
            result = self.run_case()
            for key in ("input_tokens", "output_tokens", "tools_used"):
                self.assertNotIn(key, result)
        self.chat["tools_used"] = []
        self.assertEqual(self.run_case()["tools_used"], [])

    def test_truncated_or_mismatched_detail(self):
        self.detail["truncated"] = True
        self.tools["trace"]["request_id"] = "other"
        result = self.run_case()
        self.assertFalse(result["trace_complete"])
        self.assertNotIn("input_tokens", result)
        self.assertEqual(result["trace"], [])
        self.assertEqual(len(result["warnings"]), 2)

    def test_missing_or_unsafe_id_never_followed(self):
        for rid in (None, "../other", "x?y", "", ["id"], "x" * 129):
            self.chat["request_id"] = rid
            result = self.run_case()
            self.assertFalse(result["trace_complete"])
            self.assertEqual(result["reply"], "回复")
            self.client.request.assert_called_once()
            self.client.reset_mock()
        self.chat["request_id"] = "r1"
        self.assertFalse(self.run_case(response(self.chat, header="r2"))["trace_complete"])
        self.client.request.assert_called_once()

    def test_trace_error_keeps_answer_and_no_private_errors(self):
        result = self.run_case(response(self.chat), TimeoutError("sensitive"), response({}, 403))
        self.assertEqual(result["reply"], "回复")
        self.assertEqual(len(result["warnings"]), 2)
        self.assertNotIn("sensitive", str(result))

    def test_refuses_unexpected_target_and_never_retries_chat(self):
        for url in ("http://external.test:80/chat", "http://localhost:80/admin"):
            with self.assertRaises(ValueError):
                dmp.make_config(url)
        with self.assertRaises(ValueError) as caught:
            self.run_case(TimeoutError("sensitive"))
        self.assertNotIn("sensitive", str(caught.exception))
        self.client.request.assert_called_once()
        self.client.close.assert_called_once()
