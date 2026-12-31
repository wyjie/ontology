"""
知识库检索轻量提问重写器（可选 Query Rewrite）

在启用 rewrite_query=True 时调用 DeepSeek 将口语化长问题拆解为：
- semantic_query：更适合向量检索的干净语义问句
- keywords：1~5 个适合词法精确匹配的关键短语（错误码、接口路径、编号、专有术语）

任何超时或异常均自动回退原查询，绝不阻断检索主链路。
"""
import json
import logging
from dataclasses import dataclass

import httpx

from core.config import settings

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = """你是企业知识库检索查询改写器。请把用户的原始提问改写为更利于混合检索的结构化 JSON：
1. semantic_query：去除口语寒暄与无关修饰，提炼成清晰、精准的语义检索问句（保留核心业务对象与条件）。
2. keywords：提取 1~5 个关键检索短语（优先保留错误码如 ERR_DUP_409、需求编号如 REQ-2501、接口路径、专有业务术语或核心实体名词）。
严格仅输出合法 JSON，不要附带任何 Markdown 代码块或解释文本，格式如下：
{"semantic_query": "...", "keywords": ["...", "..."]}"""


@dataclass(frozen=True)
class RewriteResult:
    semantic_query: str
    keywords: list[str]
    applied: bool


def _strip_fences(text: str) -> str:
    s = text.strip()
    if s.startswith("```"):
        lines = s.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        s = "\n".join(lines).strip()
    return s


async def rewrite_search_query(original_query: str) -> RewriteResult:
    cleaned = original_query.strip()
    if not cleaned:
        return RewriteResult(semantic_query="", keywords=[], applied=False)

    api_key = settings.deepseek_api_key.strip()
    if not api_key:
        return RewriteResult(semantic_query=cleaned, keywords=[], applied=False)

    url = f"{settings.deepseek_base_url.rstrip('/')}/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": settings.deepseek_model,
        "temperature": 0.0,
        "max_tokens": 220,
        "messages": [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": cleaned},
        ],
    }

    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(connect=4.0, read=6.0, write=4.0, pool=4.0),
            trust_env=False,
        ) as cli:
            resp = await cli.post(url, headers=headers, json=payload)

        if resp.status_code >= 400:
            logger.warning("Query rewrite HTTP %s: %s", resp.status_code, resp.text[:200])
            return RewriteResult(semantic_query=cleaned, keywords=[], applied=False)

        body = resp.json()
        content = (
            (((body.get("choices") or [{}])[0]).get("message") or {}).get("content") or ""
        )
        parsed = json.loads(_strip_fences(content))
        if not isinstance(parsed, dict):
            return RewriteResult(semantic_query=cleaned, keywords=[], applied=False)

        sem = str(parsed.get("semantic_query") or "").strip() or cleaned
        raw_kws = parsed.get("keywords")
        kws: list[str] = []
        if isinstance(raw_kws, list):
            seen: set[str] = set()
            for item in raw_kws:
                s = str(item).strip()
                if s and s not in seen and len(s) <= 64:
                    seen.add(s)
                    kws.append(s)
        return RewriteResult(semantic_query=sem, keywords=kws[:5], applied=True)

    except Exception as exc:
        logger.warning("Query rewrite failed, falling back to raw query: %s", exc)
        return RewriteResult(semantic_query=cleaned, keywords=[], applied=False)
