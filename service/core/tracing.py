"""
全链路 Trace 上下文（ContextVar）、事件触发接力棒与纯 ASGI 中间件 + 敏感信息脱敏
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
        return _SECRET_RE.sub(r"\1***", s)
    if isinstance(data, dict):
        return {
            k: (
                "***"
                if any(w in str(k).lower() for w in _SENSITIVE_KEY_WORDS)
                else mask_sensitive(v)
            )
            for k, v in data.items()
        }
    if isinstance(data, list):
        return [mask_sensitive(i) for i in data]
    if isinstance(data, tuple):
        return tuple(mask_sensitive(i) for i in data)
    return data


class TraceContextMiddleware:
    """
    纯 ASGI 中间件（不缓冲 StreamingResponse，避免 BaseHTTPMiddleware 的 SSE 坑）：
    - 解析或生成全局 32 位 hex X-Trace-Id
    - 解析上游透传的 X-Parent-Span-Id / X-Trigger-Depth / X-Trigger-Chain
    - 在响应头回传 X-Trace-Id
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = {
            k.decode("latin-1").lower(): v.decode("latin-1")
            for k, v in scope.get("headers", [])
        }
        tid = normalize_trace_id(headers.get("x-trace-id"))
        pid = normalize_span_id(headers.get("x-parent-span-id"))
        depth = parse_trigger_depth(headers.get("x-trigger-depth"))
        chain = parse_trigger_chain(headers.get("x-trigger-chain"))

        t_tok = trace_id_var.set(tid)
        p_tok = parent_span_id_var.set(pid)
        d_tok = trigger_depth_var.set(depth)
        c_tok = trigger_chain_var.set(chain)

        async def send_with_trace_header(message):
            if message["type"] == "http.response.start":
                raw_headers = list(message.get("headers", []))
                raw_headers.append((b"x-trace-id", tid.encode("latin-1")))
                message = {**message, "headers": raw_headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_trace_header)
        finally:
            trace_id_var.reset(t_tok)
            parent_span_id_var.reset(p_tok)
            trigger_depth_var.reset(d_tok)
            trigger_chain_var.reset(c_tok)
