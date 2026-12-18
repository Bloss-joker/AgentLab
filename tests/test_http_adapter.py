import json
import unittest
from unittest.mock import patch

import http_adapter as adapter


class LocalHttpTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(adapter, "HTTPConnection")
        self.connection = patcher.start()
        self.addCleanup(patcher.stop)
        self.conn = self.connection.return_value
        self.response = self.conn.getresponse.return_value.__enter__.return_value
        self.response.length = None
        self.response.status = 200
        self.config = adapter.make_config("http://localhost:8999/chat", "message", "data.answer", "secret")
        self.case = {"prompt": "查订单", "expected": {"private": "hidden"}}

    def test_loopback_only_and_no_credentials_in_url(self):
        for url in ["http://localhost", "http://localhost:0/api", "http://localhost:65536",
                    "http://127.0.0.1:8999/chat?password=secret", "http://localhost:80@other.test/",
                    "https://other.test:8000/chat", "http://localhost.other.test:80/api",
                    "http://localhost:8003/chat\n", "http://127.0.0.2:8080/"]:
            with self.subTest(url=url), self.assertRaises(ValueError):
                adapter.make_config(url, "message", "response")
        self.connection.assert_not_called()

    def test_rejects_bad_fields_and_token(self):
        for field, path, token in [("a.b", "response", ""), ("m", "data..answer", ""),
                                   ("m", "answer", "secret\r\nInjected: yes")]:
            with self.assertRaises(ValueError):
                adapter.make_config("http://localhost:8003/chat", field, path, token)

    def test_sends_only_prompt_and_returns_only_text(self):
        self.response.read.return_value = json.dumps({
            "data": {"answer": "运输中"}, "state": {"ok": True}, "trace": [{"write": True}],
        }).encode()
        self.assertEqual(adapter.invoke(self.config, self.case), {"reply": "运输中"})
        self.connection.assert_called_once_with("127.0.0.1", 8999, timeout=15)
        request = self.conn.request.call_args
        self.assertEqual(request.args, ("POST", "/chat"))
        self.assertEqual(json.loads(request.kwargs["body"]), {"message": "查订单"})
        self.assertEqual(request.kwargs["headers"]["Authorization"], "Bearer secret")
        self.conn.close.assert_called_once()

    def test_response_paths(self):
        for path, body in [("response", {"response": "好"}),
                           ("choices.0.text", {"choices": [{"text": "好"}]})]:
            cfg = adapter.make_config("http://127.0.0.1:8003/chat", "message", path)
            self.response.read.return_value = json.dumps(body).encode()
            self.assertEqual(adapter.invoke(cfg, self.case), {"reply": "好"})
            self.assertNotIn("Authorization", self.conn.request.call_args.kwargs["headers"])

    def test_untrusted_body_must_be_bounded_valid_text(self):
        for body in [b"secret", b"{}", b'{"data":{"answer":true}}',
                     b'{"data":{"answer":" "}}', b"x" * (adapter.MAX_RESPONSE_BYTES + 1)]:
            self.response.read.return_value = body
            with self.assertRaises(ValueError) as caught:
                adapter.invoke(self.config, self.case)
            self.assertNotIn("secret", str(caught.exception))
        self.response.read.assert_called_with(adapter.MAX_RESPONSE_BYTES + 1)

    def test_reported_length_guard(self):
        self.response.length = adapter.MAX_RESPONSE_BYTES + 1
        with self.assertRaises(ValueError):
            adapter.invoke(self.config, self.case)
        self.response.read.assert_not_called()

    def test_reject_redirect_and_failure_without_following_or_reading(self):
        for status in (301, 307, 403, 500):
            self.response.status = status
            with self.assertRaises(ValueError):
                adapter.invoke(self.config, self.case)
        self.assertEqual(self.conn.request.call_count, 4)
        self.response.read.assert_not_called()

    def test_timeout_closes_and_never_retries(self):
        self.conn.request.side_effect = TimeoutError("secret")
        with self.assertRaises(ValueError) as caught:
            adapter.invoke(self.config, self.case)
        self.assertNotIn("secret", str(caught.exception))
        self.conn.request.assert_called_once()
        self.conn.close.assert_called_once()

    def test_redacts_reflected_token(self):
        self.response.read.return_value = b'{"data":{"answer":"Bearer secret"}}'
        self.assertNotIn("secret", adapter.invoke(self.config, self.case)["reply"])
