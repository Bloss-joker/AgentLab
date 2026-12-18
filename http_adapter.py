"""Local JSON-over-HTTP adapter. Treat the target's output as a reply only."""

from http.client import HTTPConnection, HTTPException
import json
import re


TIMEOUT_SECONDS = 15
MAX_RESPONSE_BYTES = 1024 * 1024
_URL = re.compile(r"http://(?:localhost|127\.0\.0\.1):([0-9]{1,5})(/[A-Za-z0-9._~%/-]*)?")
_KEY = re.compile(r"[A-Za-z0-9_-]{1,128}")


def make_config(url: str, field: str, path: str, token: str = "") -> dict:
    """Return transient settings. Never include these in an experiment record."""
    match = _URL.fullmatch(url) if isinstance(url, str) and len(url) <= 2048 else None
    if not match or not 1 <= int(match[1]) <= 65535:
        raise ValueError("仅支持 http://127.0.0.1:端口/路径 或 localhost，不能含查询参数或凭证。")
    if not isinstance(field, str) or not _KEY.fullmatch(field):
        raise ValueError("消息字段必须是单个 JSON 键，如 message。")
    if (not isinstance(path, str) or len(path) > 512
            or not all(_KEY.fullmatch(k) for k in path.split("."))):
        raise ValueError("请提供回复字段路径，如 data.answer 或 choices.0.message.content。")
    if not isinstance(token, str) or not re.fullmatch(r"[\x21-\x7e]{0,4096}", token):
        raise ValueError("Bearer 令牌须为不含空格和换行的 ASCII 字符串。")
    return {
        "port": int(match[1]),
        "target": match[2] or "/",
        "field": field,
        "path": path,
        "token": token,
    }


MAPPABLE = ('intent','tools_used','request_id','model','input_tokens','output_tokens')


def validate_mapping(mapping):
    if not isinstance(mapping, dict) or set(mapping)-set(MAPPABLE):
        raise ValueError("只能映射意图、工具名列表、请求编号、模型及用量。")
    for path in mapping.values():
        if not isinstance(path,str) or len(path)>512 or not all(_KEY.fullmatch(k) for k in path.split(".")):
            raise ValueError("映射路径应为点分隔的字段或下标。")
    return dict(mapping)


def _read_path(value, path):
    for key in path.split("."):
        if isinstance(value, dict) and key in value:
            value = value[key]
        elif isinstance(value, list) and key.isdigit() and int(key) < len(value):
            value = value[int(key)]
        else:
            raise ValueError("响应中找不到配置的回复字段，请核对字段路径。")
    return value


def _decode(body):
    try:
        value = json.loads(body.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        raise ValueError("Agent 未返回有效的 UTF-8 JSON。") from None
    return value


def _extract(body: bytes, path: str) -> str:
    return _reply(_read_path(_decode(body), path))


def _reply(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("回复字段必须是非空字符串。")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise ValueError("回复中存在无效 Unicode 字符。") from None
    return value


def _mapped(payload, config):
    token=config["token"]
    def clean(text):
        if not isinstance(text,str) or not text.strip() or len(text)>256:
            raise ValueError()
        text.encode('utf-8')
        return text.replace(token,"[已隐藏]") if token else text
    result={}
    for field,path in config.get("mapping",{}).items():
        try:
            v=_read_path(payload,path)
            if field.endswith("_tokens"):
                if type(v) is not int or not 0 <= v <= 2**53-1:
                    raise ValueError()
            elif field=="tools_used":
                if not isinstance(v,list) or len(v)>200:
                    raise ValueError()
                v=[clean(x) for x in v]
            else:
                v=clean(v)
            result[field]=v
        except ValueError:
            result.setdefault("warnings",[]).append(f"无法读取 {field}，请核对映射和字段类型。")
    return result


def invoke(config: dict, case: dict) -> dict:
    """Send one prompt. No proxy discovery, redirects, cookies, or silent retry."""
    prompt = case.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("测试问题不能为空。")
    payload = json.dumps({config["field"]: prompt}).encode("utf-8")
    headers = {"Content-Type": "application/json; charset=utf-8", "Accept": "application/json"}
    token = config["token"]
    if token:
        headers["Authorization"] = "Bearer " + token
    # Pin the network destination independently of the supplied hostname.
    conn = HTTPConnection("127.0.0.1", config["port"], timeout=TIMEOUT_SECONDS)
    try:
        conn.request("POST", config["target"], body=payload, headers=headers)
        with conn.getresponse() as response:
            if 300 <= response.status < 400:
                raise ValueError("本地 Agent 返回重定向，已拒绝跟随。请填写最终接口地址。")
            if not 200 <= response.status < 300:
                raise ValueError(f"Agent 返回 HTTP {response.status}，请检查接口与认证。")
            if response.length is not None and response.length > MAX_RESPONSE_BYTES:
                raise ValueError("Agent 响应超过 1 MiB。")
            body = response.read(MAX_RESPONSE_BYTES + 1)
            if len(body) > MAX_RESPONSE_BYTES:
                raise ValueError("Agent 响应超过 1 MiB。")
    except TimeoutError:
        raise ValueError("本地 Agent 响应超时（15 秒），未自动重试。") from None
    except (HTTPException, OSError):
        raise ValueError("与本地 Agent 通信失败，请确认服务已启动且端口正确。") from None
    finally:
        conn.close()
    payload = _decode(body)
    reply = _reply(_read_path(payload,config["path"]))
    if token:
        reply = reply.replace(token, "[已隐藏]")
    return {"reply": reply, **_mapped(payload,config)}
