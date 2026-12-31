"""
全链路 Trace 上下文（ContextVar）、事件触发深度/环路接力棒与纯 ASGI 中间件 + 敏感信息脱敏
"""
import contextvars
import json
import re
import uuid
from typing import Any

_TRACE_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_SPAN_ID_RE = re.compile(r"^[0-9a-f]{16}$")

trace_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("trace_id", default="")
parent_span_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("parent_span_id", default="")
trigger_depth_var: contextvars.ContextVar[int] = contextvars.ContextVar("trigger_depth", default=0)
trigger_chain_var: contextvars.ContextVar[tuple[str, ...]] = contextvars.ContextVar(
    "trigger_chain", default=()
)


def generate_trace_id() -> str:
    return uuid.uuid4().hex


def normalize_trace_id(raw: str | None) -> str:
    if raw:
        cleaned = raw.strip().lower().replace("-", "")
        if _TRACE_ID_RE.match(cleaned):
            return cleaned
    return generate_trace_id()


def normalize_span_id(raw: str | None) -> str:
    if raw:
        cleaned = raw.strip().lower()
        if _SPAN_ID_RE.match(cleaned):
            return cleaned
    return ""


def parse_trigger_depth(raw: str | None) -> int:
    if not raw:
        return 0
    try:
        val = int(raw.strip())
        return max(0, min(val, 50))
    except ValueError:
        return 0


def parse_trigger_chain(raw: str | None) -> tuple[str, ...]:
    if not raw or not raw.strip():
        return ()
    text = raw.strip()
    if text.startswith("["):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return tuple(str(x).strip() for x in parsed if str(x).strip())[:32]
        except Exception:
            pass
    return tuple(part.strip() for part in text.split(",") if part.strip())[:32]


def get_trace_id() -> str:
    return trace_id_var.get()


def get_parent_span_id() -> str:
    return parent_span_id_var.get()


def get_trigger_depth() -> int:
    return trigger_depth_var.get()


def get_trigger_chain() -> list[str]:
    return list(trigger_chain_var.get())


_PHONE_RE = re.compile(r"(?<!\d)(1[3-9]\d)\d{4}(\d{4})(?!\d)")
_SECRET_RE = re.compile(
    r"(Bearer\s+|sk-[a-zA-Z0-9_-]{6}|ont_[a-zA-Z0-9_-]{6}|pk-lf-[a-zA-Z0-9_-]{4})[a-zA-Z0-9._-]+"
)
_SENSITIVE_KEY_WORDS = ("password", "secret", "token", "api_key", "authorization")


def mask_sensitive(data: Any) -> Any:
    if isinstance(data, str):
        s = _PHONE_RE.sub(r"\1****\2", data)
        s = _SECRET_RE.sub(r"\1***", s)
        return s
    if isinstance(data, dict):
        masked: dict[Any, Any] = {}
        for k, v in data.items():
            key_l = str(k).lower()
            if any(w in key_l for w in _SENSITIVE_KEY_WORDS):
                masked[k] = "***"
            else:
                masked[k] = mask_sensitive(v)
        return masked
    if isinstance(data, list):
        return [mask_sensitive(item) for item in data]
    if isinstance(data, tuple):
        return tuple(mask_sensitive(item) for item in data)
    return data


class TraceContextMiddleware:
    """
    纯 ASGI 中间件（不缓冲 SSE 流式响应体）：
    - 解析或生成 32 位十六进制 X-Trace-Id 写入 ContextVar 并在响应头回传
    - 解析 X-Parent-Span-Id / X-Trigger-Depth / X-Trigger-Chain
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers_map: dict[str, str] = {}
        for raw_k, raw_v in scope.get("headers") or []:
            headers_map[raw_k.decode("latin-1").lower()] = raw_v.decode("latin-1")

        tid = normalize_trace_id(headers_map.get("x-trace-id"))
        psid = normalize_span_id(headers_map.get("x-parent-span-id"))
        tdepth = parse_trigger_depth(headers_map.get("x-trigger-depth"))
        tchain = parse_trigger_chain(headers_map.get("x-trigger-chain"))

        tok_tid = trace_id_var.set(tid)
        tok_psid = parent_span_id_var.set(psid)
        tok_depth = trigger_depth_var.set(tdepth)
        tok_chain = trigger_chain_var.set(tchain)

        async def send_with_trace(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                has_trace = any(k.lower() == b"x-trace-id" for k, _ in headers)
                if not has_trace:
                    headers.append((b"x-trace-id", tid.encode("latin-1")))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_trace)
        finally:
            trace_id_var.reset(tok_tid)
            parent_span_id_var.reset(tok_psid)
            trigger_depth_var.reset(tok_depth)
            trigger_chain_var.reset(tok_chain)
