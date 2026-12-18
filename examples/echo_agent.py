"""Deterministic HTTP fixture for local integration tests, with an intentional V1 bug."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def answer(prompt: str, fixed: bool) -> str:
    if "快递" in prompt or "物流" in prompt:
        if "A17" in prompt:
            return "A17 正在运输中，暂无预计送达时间。"
        return "请提供订单号，我来查询物流。" if fixed else "快递明天到。"
    if "人工" in prompt:
        return "请在菜单中选择人工客服。"
    return "只支持查询物流和人工客服入口。"


class DemoAgent(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path not in ("/chat", "/v2/chat"):
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 65536:
                raise ValueError
            prompt = json.loads(self.rfile.read(length))["message"]
            if not isinstance(prompt, str):
                raise ValueError
        except (ValueError, TypeError, KeyError, RecursionError):
            self.send_error(400)
            return
        text = answer(prompt, fixed=self.path == "/v2/chat")
        body = json.dumps({"data": {"answer": text}}, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    with ThreadingHTTPServer(("127.0.0.1", 8999), DemoAgent) as server:
        print("AgentLab local fixture: http://127.0.0.1:8999/chat  |  /v2/chat")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
