"""
向量模型客户端封装（兼容 OpenAI / 阿里云百炼 text-embedding-v4 接口）

特性：
- 异步连接池复用（httpx.AsyncClient），应用关闭时通过 close_embedding_client 释放
- 自动按每批最多 10 条切片（匹配阿里云百炼 text-embedding-v4 单次请求上限）
- 针对 429 限流、5xx 抖动与网络超时提供轻量指数退避重试
- 严格校验返回向量条数与维度（必须对齐 settings.embedding_dim）
"""
import asyncio
import logging
from typing import Any

import httpx

from core.config import settings
from core.exceptions import ServerError

logger = logging.getLogger(__name__)

# 阿里云百炼 text-embedding-v4 单次最多接受 10 条文本
_MAX_BATCH_SIZE = 10
_MAX_RETRIES = 2
_RETRY_BACKOFF_SECONDS = (0.5, 1.5)

_client: httpx.AsyncClient | None = None


def _get_client() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(
            timeout=httpx.Timeout(connect=10.0, read=30.0, write=10.0, pool=10.0),
            # 阿里云百炼为国内直连端点，禁用 trust_env 防止长驻单例连接池锁死已切换/关闭的本机系统代理端口
            trust_env=False,
        )
    return _client


async def close_embedding_client() -> None:
    """在 FastAPI lifespan 关闭阶段释放 httpx 连接池"""
    global _client
    if _client is not None and not _client.is_closed:
        await _client.aclose()
    _client = None


async def _request_batch(texts: list[str]) -> list[list[float]]:
    if not settings.embedding_api_key.strip():
        raise ServerError("未配置 EMBEDDING_API_KEY，无法生成向量")

    url = f"{settings.embedding_base_url.rstrip('/')}/embeddings"
    headers = {
        "Authorization": f"Bearer {settings.embedding_api_key}",
        "Content-Type": "application/json",
    }
    payload: dict[str, Any] = {
        "model": settings.embedding_model,
        "input": texts,
        "dimensions": settings.embedding_dim,
        "encoding_format": "float",
    }

    client = _get_client()
    last_error: Exception | None = None

    for attempt in range(_MAX_RETRIES + 1):
        try:
            resp = await client.post(url, headers=headers, json=payload)
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < _MAX_RETRIES:
                wait = _RETRY_BACKOFF_SECONDS[attempt]
                logger.warning(
                    "Embedding API transient status %s, retrying in %.1fs (attempt %d/%d)",
                    resp.status_code,
                    wait,
                    attempt + 1,
                    _MAX_RETRIES,
                )
                await asyncio.sleep(wait)
                continue

            if resp.status_code >= 400:
                logger.error(
                    "Embedding API error %s: %s",
                    resp.status_code,
                    resp.text[:500],
                )
                raise ServerError(f"向量模型调用失败（HTTP {resp.status_code}）")

            body = resp.json()
            items = body.get("data")
            if not isinstance(items, list) or len(items) != len(texts):
                raise ServerError("向量模型返回条数与输入不匹配")

            # 按 index 排序确保与输入顺序严格一致
            items.sort(key=lambda item: item.get("index", 0))
            vectors: list[list[float]] = []
            for item in items:
                vec = item.get("embedding")
                if not isinstance(vec, list) or len(vec) != settings.embedding_dim:
                    raise ServerError(
                        f"向量维度异常：期望 {settings.embedding_dim}，实际 {len(vec) if isinstance(vec, list) else 'invalid'}"
                    )
                vectors.append([float(x) for x in vec])
            return vectors

        except ServerError:
            raise
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_error = exc
            # 发生底层传输/连接异常（如休眠唤醒、网络切换、旧连接失效）时主动重建连接池自愈
            await close_embedding_client()
            client = _get_client()
            if attempt < _MAX_RETRIES:
                wait = _RETRY_BACKOFF_SECONDS[attempt]
                logger.warning(
                    "Embedding API network error (%s), rebuilt client and retrying in %.1fs",
                    exc,
                    wait,
                )
                await asyncio.sleep(wait)
                continue
            break
        except Exception as exc:
            logger.exception("Unexpected error calling embedding API")
            raise ServerError("向量模型响应解析失败") from exc

    logger.error("Embedding API failed after retries: %s", last_error)
    raise ServerError("向量模型调用超时或网络异常")


async def embed_texts(texts: list[str]) -> list[list[float]]:
    """批量将文本列表转为向量列表，自动按每批 10 条切分请求"""
    if not texts:
        return []

    all_vectors: list[list[float]] = []
    for offset in range(0, len(texts), _MAX_BATCH_SIZE):
        batch = texts[offset : offset + _MAX_BATCH_SIZE]
        batch_vectors = await _request_batch(batch)
        all_vectors.extend(batch_vectors)
    return all_vectors


async def embed_text(text: str) -> list[float]:
    """将单条文本转为向量"""
    vectors = await embed_texts([text])
    return vectors[0]
