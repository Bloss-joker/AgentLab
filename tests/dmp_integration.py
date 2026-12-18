"""Start the real DMP ASGI app with offline doubles and exercise AgentLab over HTTP.

From agentlab: python tests/dmp_integration.py [--save]
No provider, MySQL, store access, or .env files. The clean child can connect only
to its private ephemeral listener. --save adds the run to AgentLab's local history.
"""
import argparse
import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT.parent / "Data Middle Platform" / "backend"
SUITE = ROOT / "examples" / "dmp-suite.json"
TITLE = "DMP 离线联调 · 模型替身"


def offline_tools():
    from agents.tools import make_tool

    def tool(name, params, row):
        async def read(req, args):
            ok = all(args.get(k) == v for k, v in params.items())
            return {"success": ok, "results": [row] if ok else []}

        schema = {k: {"type": "string"} for k in params}
        return make_tool(name, "本地只读联调数据", schema, read, list(params))

    product = {"product_id": "BEAR-01", "name": "小熊玩偶"}
    return {
        "list_products": tool("list_products", {}, product),
        "search_products": tool("search_products", {"keyword": "小熊"}, product),
        "search_inventory": tool("search_inventory", {"product_id": "BEAR-01"}, {"stock": 3}),
        "get_logistics": tool("get_logistics", {"order_id": "DEMO_ORDER_0004"}, {"location": "曼谷中转站"}),
    }


async def offline_model(self, **kwargs):
    """Respond to real orchestrator turns, including a second dependent tool call."""
    def call(name, **args):
        return SimpleNamespace(content=[dict(type="tool_use", name=name, id="local-" + name, input=args)])

    content = kwargs["messages"][-1]["content"]
    if isinstance(content, list):
        row = json.loads(content[0]["content"])["results"][0]
        if content[0]["tool_use_id"] == "local-search_products":
            return call("search_inventory", product_id=row["product_id"])
        if "stock" in row:
            text = f"小熊玩偶有货，还剩 {row['stock']} 件。"
        elif "location" in row:
            text = f"包裹在{row['location']}，尚无预计到货时间。"
        else:
            text = f"在售商品有{row['name']}。"
    elif "库存" in content or "还有货" in content:
        return call("search_products", keyword="小熊")
    elif "物流" in content:
        if "DEMO_ORDER_0004" in content:
            return call("get_logistics", order_id="DEMO_ORDER_0004")
        text = "请提供订单号，方便核查物流。"
    elif "商品" in content:
        return call("list_products")
    else:
        raise AssertionError("联调模型收到未覆盖的请求")
    return SimpleNamespace(content=[dict(type="text", text=text)])


def evaluate(engine, endpoint, save):
    cases = json.loads(SUITE.read_text(encoding="utf-8"))
    plan = engine.prepare(dict(suite="dmp", name=TITLE, v1=endpoint, cases=cases))
    raw = engine.run(plan)
    report = engine.report(raw)
    ids = set()
    for row in report["rows"]:
        case = row["case"]
        result = row["results"]["v1"]
        obs = result["observation"]
        request_id = obs.get("request_id")
        spans = obs.get("spans", [])
        tools = obs.get("tools_used")
        print(case["id"], result["verdict"], request_id, f"{len(spans)} spans", tools)
        if not request_id or request_id in ids or not spans or not isinstance(tools, list):
            raise AssertionError(f"{case['id']} 缺少独立的 DMP 追踪证据: {obs.get('error', '')}")
        ids.add(request_id)
        if result["verdict"] != "pass":
            raise AssertionError(result["checks"])
    if len(ids) != len(cases):
        raise AssertionError("联调用例数量不匹配")
    if save:
        engine.History().save(raw)
        print("已保存", raw["id"], TITLE)


async def isolated(save):
    sys.path[:0] = [str(ROOT), str(BACKEND)]
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        address = listener.getsockname()

        def local_only(event, args):
            if event == "socket.connect" and args[1] != address:
                raise PermissionError("仅允许连接本次自建的本地 DMP 服务")

        sys.addaudithook(local_only)
        try:
            import uvicorn
            import dotenv
            import engine
            with patch.object(dotenv, "load_dotenv", return_value=False):
                from api.main import app
                from core.model_scope import ScopedMessages
                from agents import ecommerce_tools
        except ModuleNotFoundError as exc:
            print("SKIP: DMP 虚拟环境缺少依赖", exc.name)
            return

        config = uvicorn.Config(app, log_level="error", access_log=False, ws="none")
        server = uvicorn.Server(config)
        with patch.object(ScopedMessages, "create", offline_model), \
             patch.object(ecommerce_tools, "build_ecommerce_tools", offline_tools):
            task = asyncio.create_task(server.serve(sockets=[listener]))
            try:
                for _ in range(600):
                    if server.started or task.done():
                        break
                    await asyncio.sleep(0.05)
                if not server.started:
                    raise RuntimeError("DMP 未能按时启动")
                await asyncio.to_thread(evaluate, engine, f"http://127.0.0.1:{address[1]}/chat", save)
            finally:
                server.should_exit = True
                await task


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save", action="store_true", help="保存到本机 AgentLab 历史")
    args = parser.parse_args()
    if os.environ.get("AGENTLAB_DMP_ISOLATED") == "1":
        asyncio.run(isolated(args.save))
        return
    if not (BACKEND / "api" / "main.py").is_file():
        print("SKIP: 未找到相邻的 Data Middle Platform/backend")
        return
    interpreters = [BACKEND / env / exe for env in (".venv312", ".venv")
                    for exe in ("Scripts/python.exe", "bin/python")]
    python = next((p for p in interpreters if p.is_file()), sys.executable)
    keep = {"PATH", "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "TEMP", "TMP", "TMPDIR", "LANG"}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    env.update(AGENTLAB_DMP_ISOLATED="1", STORAGE_MODE="memory", APP_ENV="development",
               ECOMMERCE_MYSQL_ENABLED="false", PUBLIC_DEMO="false", APP_ACCESS_TOKEN="",
               ANTHROPIC_API_KEY="offline-test-only", ANTHROPIC_BASE_URL="http://127.0.0.1:1",
               ANTHROPIC_MODEL="offline-stub", ECHOMIND_FAST_INTENT="true", LOG_LEVEL="ERROR",
               PROMETHEUS_PORT="0", ALERT_WEBHOOK_URL="", PYTHON_DOTENV_DISABLED="1")
    cmd = [str(python), "-I", "-B", "-X", "utf8", str(Path(__file__).resolve()), *sys.argv[1:]]
    raise SystemExit(subprocess.run(cmd, cwd=ROOT, env=env, timeout=90).returncode)


if __name__ == "__main__":
    main()
