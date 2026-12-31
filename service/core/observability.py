"""
ontology-service Langfuse 5.x (OTel-native) 可观测封装：
- 未配置密钥或异常时自动平滑降级为 no-op，绝不影响核心接口
- 自动接收 agent-runtime 透传的 X-Trace-Id + X-Parent-Span-Id，将检索 Span 挂在同一棵 Trace 树下
- 支持记录用户显式反馈 Score 到 Langfuse
"""
import logging
import os
from contextlib import contextmanager
from typing import Any

from core.config import settings
from core.tracing import get_parent_span_id, get_trace_id, mask_sensitive

logger = logging.getLogger(__name__)
_client = None


def _ensure_localhost_no_proxy() -> None:
    """确保 OTLP Exporter (requests) 访问本地 Langfuse 时绕过系统代理"""
    for env_key in ("NO_PROXY", "no_proxy"):
        existing = [x.strip() for x in os.environ.get(env_key, "").split(",") if x.strip()]
        for host in ("localhost", "127.0.0.1", "::1"):
            if host not in existing:
                existing.append(host)
        os.environ[env_key] = ",".join(existing)


def init_observability() -> None:
    global _client
    if not (
        settings.langfuse_enabled
        and settings.langfuse_public_key.strip()
        and settings.langfuse_secret_key.strip()
    ):
        logger.info("Service Langfuse observability disabled (no keys configured)")
        return
    try:
        _ensure_localhost_no_proxy()
        import httpx
        from langfuse import Langfuse

        _client = Langfuse(
            public_key=settings.langfuse_public_key.strip(),
            secret_key=settings.langfuse_secret_key.strip(),
            host=settings.langfuse_host.strip() or "http://localhost:3000",
            mask=mask_sensitive,
            httpx_client=httpx.Client(trust_env=False),
        )
        logger.info("Service Langfuse initialized: host=%s", settings.langfuse_host)
    except Exception:
        logger.exception("Failed to initialize service Langfuse, falling back to no-op")
        _client = None


def shutdown_observability() -> None:
    global _client
    if _client is not None:
        try:
            _client.flush()
            _client.shutdown()
        except Exception:
            logger.exception("Error flushing service Langfuse")
        _client = None


@contextmanager
def trace_retrieval_span(
    name: str,
    input_data: dict[str, Any] | None = None,
    metadata: dict[str, Any] | None = None,
):
    """
    将混合检索 / 知识库检索作为 retriever 子 Span 挂回上游 agent-runtime 的同一棵 Langfuse Trace 树。
    始终 yield 一个普通字典 holder，调用方写入 holder["output"] = {...}，退出上下文时自动安全上报。
    """
    holder: dict[str, Any] = {}
    if _client is None:
        yield holder
        return
    tid = get_trace_id()
    if not tid:
        yield holder
        return

    trace_ctx: dict[str, str] = {"trace_id": tid}
    pid = get_parent_span_id()
    if pid:
        trace_ctx["parent_span_id"] = pid

    try:
        ctx_mgr = _client.start_as_current_observation(
            as_type="retriever",
            name=name,
            trace_context=trace_ctx,
            input=mask_sensitive(input_data) if input_data is not None else None,
            metadata=mask_sensitive(metadata) if metadata is not None else None,
        )
    except Exception:
        logger.debug("Failed to create Langfuse retriever span %s", name, exc_info=True)
        yield holder
        return

    with ctx_mgr as span:
        try:
            yield holder
        finally:
            if "output" in holder:
                try:
                    span.update(output=mask_sensitive(holder["output"]))
                except Exception:
                    pass


def record_langfuse_score(
    *,
    trace_id: str,
    name: str,
    value: float | str,
    comment: str | None = None,
    data_type: str = "NUMERIC",
    metadata: dict[str, Any] | None = None,
) -> bool:
    """将用户反馈或隐式负反馈 Score 异步上报到 Langfuse"""
    if _client is None or not trace_id:
        return False
    try:
        _client.create_score(
            trace_id=trace_id,
            name=name,
            value=value,
            data_type=data_type,  # type: ignore[arg-type]
            comment=comment,
            metadata=mask_sensitive(metadata) if metadata else None,
        )
        return True
    except Exception:
        logger.warning("Failed to record Langfuse score for trace=%s", trace_id, exc_info=True)
        return False
