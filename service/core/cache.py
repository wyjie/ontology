"""
Redis 轻量缓存、租户限流与高频写节流（Redis 不可用时自动平滑降级，零强阻塞依赖）
"""
import json
import logging
import random
import time
import uuid
from collections import deque
from typing import Any

from redis.asyncio import Redis

from core.config import settings

logger = logging.getLogger(__name__)

_redis: Redis | None = None
_redis_unavailable_until: float = 0.0

# 本地降级缓存（当 Redis 不可达时兜底）
_local_api_key_last_flush: dict[uuid.UUID, float] = {}
_local_trigger_windows: dict[str, deque[float]] = {}

_FIXED_WINDOW_LUA = """
local current = redis.call("INCR", KEYS[1])
if current == 1 then
    redis.call("EXPIRE", KEYS[1], tonumber(ARGV[1]))
end
return current
"""


async def init_redis() -> None:
    global _redis, _redis_unavailable_until
    url = settings.redis_url.strip()
    if not url:
        return
    try:
        client = Redis.from_url(
            url,
            decode_responses=True,
            socket_connect_timeout=2.0,
            socket_timeout=2.0,
            health_check_interval=30,
        )
        await client.ping()
        _redis = client
        _redis_unavailable_until = 0.0
        logger.info("Ontology service Redis connected: %s", url)
    except Exception as exc:
        logger.warning("Redis unavailable at startup (falling back to local mode): %s", exc)
        _redis = None
        _redis_unavailable_until = time.monotonic() + 30.0


async def close_redis() -> None:
    global _redis
    if _redis is not None:
        try:
            await _redis.aclose()
        except Exception:
            pass
        _redis = None


def get_redis() -> Redis | None:
    if _redis is None:
        return None
    if time.monotonic() < _redis_unavailable_until:
        return None
    return _redis


def _mark_redis_backoff(exc: Exception) -> None:
    global _redis_unavailable_until
    logger.warning("Redis operation failed, backing off 15s: %s", exc)
    _redis_unavailable_until = time.monotonic() + 15.0


# ---------------------------------------------------------------------------
# 1. 租户元模型 Schema 缓存（Cache-Aside：先改 PG 再删缓存 + 随机抖动 TTL）
# ---------------------------------------------------------------------------


def _schema_cache_key(tenant_id: uuid.UUID) -> str:
    return f"ontology:schema:{tenant_id}"


async def get_cached_schema(tenant_id: uuid.UUID) -> dict[str, Any] | None:
    client = get_redis()
    if client is None:
        return None
    try:
        raw = await client.get(_schema_cache_key(tenant_id))
        if not raw:
            return None
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except Exception as exc:
        _mark_redis_backoff(exc)
        return None


async def set_cached_schema(tenant_id: uuid.UUID, payload: dict[str, Any]) -> None:
    client = get_redis()
    if client is None:
        return
    try:
        base_ttl = max(30, settings.schema_cache_ttl_seconds)
        # 随机抖动防多租户同一秒集体失效（雪崩）
        ttl = base_ttl + random.randint(0, 60)
        await client.set(
            _schema_cache_key(tenant_id),
            json.dumps(payload, ensure_ascii=False, default=str),
            ex=ttl,
        )
    except Exception as exc:
        _mark_redis_backoff(exc)


async def invalidate_tenant_schema_cache(tenant_id: uuid.UUID) -> None:
    client = get_redis()
    if client is None:
        return
    try:
        await client.delete(_schema_cache_key(tenant_id))
    except Exception as exc:
        _mark_redis_backoff(exc)


# ---------------------------------------------------------------------------
# 2. API Key last_used_at 节流（避免高并发 Webhook 每次请求同步 UPDATE 锁行）
# ---------------------------------------------------------------------------


def should_flush_api_key_last_used(api_key_id: uuid.UUID) -> bool:
    now = time.monotonic()
    throttle = max(5, settings.api_key_last_used_throttle_seconds)
    prev = _local_api_key_last_flush.get(api_key_id, 0.0)
    if now - prev < throttle:
        return False
    _local_api_key_last_flush[api_key_id] = now
    if len(_local_api_key_last_flush) > 4096:
        cutoff = now - throttle * 2
        for k in [key for key, ts in _local_api_key_last_flush.items() if ts < cutoff]:
            _local_api_key_last_flush.pop(k, None)
    return True


# ---------------------------------------------------------------------------
# 3. 租户事件自动触发限流（Redis Lua 原子计数 + 本地滑动窗口降级）
# ---------------------------------------------------------------------------


async def check_tenant_trigger_rate_limit(
    tenant_id: uuid.UUID,
    *,
    limit_per_min: int | None = None,
) -> tuple[bool, int]:
    """
    检查当前租户本分钟自动触发 Workflow 次数是否超限。
    返回: (allowed, current_count)
    """
    limit = limit_per_min if limit_per_min is not None else settings.tenant_trigger_rate_limit_per_min
    if limit <= 0:
        return True, 0

    minute_bucket = int(time.time() // 60)
    key = f"ontology:rl:wf_trigger:{tenant_id}:{minute_bucket}"
    client = get_redis()
    if client is not None:
        try:
            count = int(await client.eval(_FIXED_WINDOW_LUA, 1, key, 65))
            return count <= limit, count
        except Exception as exc:
            _mark_redis_backoff(exc)

    # 降级：进程内 60 秒滑动窗口
    now = time.monotonic()
    win = _local_trigger_windows.setdefault(str(tenant_id), deque())
    cutoff = now - 60.0
    while win and win[0] < cutoff:
        win.popleft()
    win.append(now)
    return len(win) <= limit, len(win)
