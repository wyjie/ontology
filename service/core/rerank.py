"""
阿里云百炼 Rerank 精排异步客户端（可选组件）

特性：
- 仅当配置 RERANK_API_KEY 且请求启用 use_rerank=True 时触发
- 兼容 DashScope 原生 text-rerank API 与标准 /rerank 接口响应格式
- 禁用 trust_env 避免受本机系统代理变更影响；调用超时或异常时自动平滑降级回 RRF 融合排序
"""
import logging
from typing import Any

import httpx

from core.config import settings

logger = logging.getLogger(__name__)


def is_rerank_configured() -> bool:
    return bool(settings.rerank_api_key.strip() and settings.rerank_base_url.strip())


async def rerank_documents(
    query: str,
    documents: list[str],
    *,
    top_n: int,
) -> tuple[list[tuple[int, float]] | None, str | None]:
    """
    对候选文档片段进行交叉编码器精排。
    返回:
    - ([(original_index, relevance_score), ...], None) 表示精排成功
    - (None, reason) 表示未配置或降级，调用方保持 RRF 排序
    """
    if not documents:
        return [], None

    api_key = settings.rerank_api_key.strip()
    base_url = settings.rerank_base_url.strip()
    if not api_key or not base_url:
        return None, "未配置 RERANK_API_KEY，已自动使用双路 RRF 融合排序"

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload: dict[str, Any] = {
        "model": settings.rerank_model,
        "input": {
            "query": query,
            "documents": [doc[:4000] for doc in documents],
        },
        "parameters": {
            "return_documents": False,
            "top_n": min(top_n, len(documents)),
        },
    }

    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(connect=5.0, read=12.0, write=8.0, pool=5.0),
            trust_env=False,
        ) as cli:
            resp = await cli.post(base_url, headers=headers, json=payload)

        if resp.status_code >= 400:
            logger.warning(
                "Rerank API returned HTTP %s: %s", resp.status_code, resp.text[:300]
            )
            return None, f"Rerank 服务返回 HTTP {resp.status_code}，已自动降级为 RRF 排序"

        body = resp.json()
        raw_results = (
            (body.get("output") or {}).get("results")
            if isinstance(body.get("output"), dict)
            else body.get("results")
        )
        if not isinstance(raw_results, list):
            return None, "Rerank 响应格式异常，已自动降级为 RRF 排序"

        ranked: list[tuple[int, float]] = []
        for item in raw_results:
            if not isinstance(item, dict):
                continue
            idx = item.get("index")
            score = item.get("relevance_score", item.get("score"))
            if isinstance(idx, int) and 0 <= idx < len(documents) and isinstance(score, (int, float)):
                ranked.append((idx, max(0.0, min(1.0, round(float(score), 4)))))

        if not ranked:
            return None, "Rerank 未返回有效评分，已自动降级为 RRF 排序"

        ranked.sort(key=lambda pair: pair[1], reverse=True)
        return ranked, None

    except Exception as exc:
        logger.warning("Rerank call failed, falling back to RRF: %s", exc)
        return None, f"Rerank 调用异常（{type(exc).__name__}），已自动降级为 RRF 排序"
