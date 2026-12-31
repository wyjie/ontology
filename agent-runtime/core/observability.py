"""
agent-runtime Langfuse 5.3.0 全链路可观测封装：
- 自动绑定 X-Trace-Id 作为 OTel trace_id
- 自动通过 propagate_attributes 写入 user_id / session_id / tags / metadata
- 提供 LangChain CallbackHandler 捕获全部 DeepSeek LLM Token/Latency 与 Tool 执行轨迹
- 暴露 get_current_span_id() 供 ontology_client 通过 X-Parent-Span-Id 将下游检索 Span 嵌套在同一棵 Trace 树内
- 内置 mask_sensitive 自动脱敏手机号、JWT 与 API Key；Langfuse 未配置或异常时静默降级
"""
import logging
import os
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from core.config import settings
from core.tracing import generate_trace_id, get_trace_id, mask_sensitive

logger = logging.getLogger(__name__)

_langfuse_client: Any = None
_langfuse_ready = False


def _ensure_localhost_no_proxy() -> None:
    """确保 OTLP Exporter (requests) 访问本地 Langfuse 时绕过系统代理"""
    for env_key in ("NO_PROXY", "no_proxy"):
        existing = [x.strip() for x in os.environ.get(env_key, "").split(",") if x.strip()]
        for host in ("localhost", "127.0.0.1", "::1"):
            if host not in existing:
                existing.append(host)
        os.environ[env_key] = ",".join(existing)


def init_observability() -> None:
    global _langfuse_client, _langfuse_ready
    if not settings.langfuse_enabled:
        logger.info("Langfuse observability disabled by configuration")
        return
    if not settings.langfuse_public_key.strip() or not settings.langfuse_secret_key.strip():
        logger.info("Langfuse keys not configured; observability running in no-op mode")
        return
    try:
        _ensure_localhost_no_proxy()
        import httpx
        from langfuse import Langfuse

        _langfuse_client = Langfuse(
            public_key=settings.langfuse_public_key.strip(),
            secret_key=settings.langfuse_secret_key.strip(),
            host=settings.langfuse_host.strip(),
            mask=mask_sensitive,
            httpx_client=httpx.Client(trust_env=False),
        )
        _langfuse_ready = True
        logger.info("Langfuse observability initialized (host=%s)", settings.langfuse_host)
    except Exception as exc:
        _langfuse_client = None
        _langfuse_ready = False
        logger.warning("Failed to initialize Langfuse observability (falling back to no-op): %s", exc)


def shutdown_observability() -> None:
    global _langfuse_client, _langfuse_ready
    if _langfuse_client is not None:
        try:
            _langfuse_client.flush()
            _langfuse_client.shutdown()
        except Exception:
            pass
    _langfuse_client = None
    _langfuse_ready = False


def get_langfuse_client() -> Any:
    return _langfuse_client if _langfuse_ready else None


def get_current_span_id() -> str:
    """获取当前活跃 Langfuse OTel observation/span ID（16 位十六进制），供透传到下游服务"""
    client = get_langfuse_client()
    if client is None:
        return ""
    try:
        obs_id = client.get_current_observation_id()
        return str(obs_id) if obs_id else ""
    except Exception:
        return ""


@dataclass
class TraceHandle:
    trace_id: str
    callbacks: list[Any] = field(default_factory=list)
    _span: Any = None
    _extra_meta: dict[str, Any] = field(default_factory=dict)

    def set_output(self, output: Any, *, metadata: dict[str, Any] | None = None) -> None:
        if self._span is None:
            return
        merged_meta = {**self._extra_meta, **(metadata or {})}
        try:
            self._span.update(
                output=mask_sensitive(output),
                metadata=mask_sensitive(merged_meta) if merged_meta else None,
            )
        except Exception:
            pass

    def record_ttft(self, ttft_ms: int) -> None:
        self._extra_meta["ttft_ms"] = ttft_ms

    def set_error(self, error_msg: str) -> None:
        if self._span is None:
            return
        try:
            self._span.update(level="ERROR", status_message=str(error_msg)[:500])
        except Exception:
            pass


@contextmanager
def trace_agent_execution(
    name: str,
    *,
    trace_id: str | None = None,
    tenant_id: str | None = None,
    user_id: str | None = None,
    session_id: str | None = None,
    tags: list[str] | None = None,
    input_data: Any = None,
    metadata: dict[str, Any] | None = None,
):
    """
    包裹一次 Agent 对话、审批恢复或画布工作流执行：
    - 打开根 Span 并绑定全链路 trace_id
    - 通过 propagate_attributes 将 user_id / session_id / tags / tenant_id 继承给所有子 Generation/Tool Span
    - 创建 Langfuse CallbackHandler 供传入 LangGraph config["callbacks"]
    注意：对于 SSE 异步生成器，务必在生成器函数体内部使用 `with trace_agent_execution(...)`，
    确保 Span 在整个流式输出完成前始终保持活跃。
    """
    resolved_tid = trace_id or get_trace_id() or generate_trace_id()
    client = get_langfuse_client()
    if client is None:
        yield TraceHandle(trace_id=resolved_tid)
        return

    try:
        from langfuse import propagate_attributes
        from langfuse.langchain import CallbackHandler

        all_tags = list(tags or [])
        if tenant_id:
            all_tags.append(f"tenant:{tenant_id}")

        attr_meta: dict[str, str] = {}
        if tenant_id:
            attr_meta["tenant_id"] = str(tenant_id)
        for k, v in (metadata or {}).items():
            if v is not None:
                attr_meta[str(k)] = str(v)[:180]

        with client.start_as_current_observation(
            as_type="span",
            name=name,
            trace_context={"trace_id": resolved_tid},
            input=mask_sensitive(input_data),
            metadata=mask_sensitive(metadata or {}),
        ) as root_span:
            with propagate_attributes(
                user_id=str(user_id) if user_id else None,
                session_id=str(session_id) if session_id else None,
                tags=all_tags[:10] if all_tags else None,
                metadata=attr_meta or None,
            ):
                handler = CallbackHandler()
                handle = TraceHandle(
                    trace_id=resolved_tid,
                    callbacks=[handler],
                    _span=root_span,
                )
                yield handle
    except Exception as exc:
        logger.debug("Langfuse trace_agent_execution degraded cleanly: %s", exc)
        yield TraceHandle(trace_id=resolved_tid)


def record_langfuse_score(
    *,
    trace_id: str,
    name: str,
    value: float | str | bool,
    data_type: str = "NUMERIC",
    comment: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> bool:
    client = get_langfuse_client()
    if client is None or not trace_id:
        return False
    try:
        client.create_score(
            trace_id=trace_id,
            name=name,
            value=value,
            data_type=data_type,
            comment=mask_sensitive(comment) if comment else None,
            metadata=mask_sensitive(metadata or {}),
        )
        return True
    except Exception as exc:
        logger.debug("Failed to record Langfuse score '%s': %s", name, exc)
        return False
