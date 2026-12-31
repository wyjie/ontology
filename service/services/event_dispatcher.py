"""
本体领域事件异步派发器与 Transactional Outbox 后台扫描器（衔接 service -> agent-runtime）

防死循环与可靠性防线：
1. Transactional Outbox：所有可触发事件随业务事务落库为 dispatch_status='pending'；
   立即派发与后台 poller 均通过原子抢占（pending -> processing / FOR UPDATE SKIP LOCKED）保证不重复且不丢失。
2. ignore_agent_events：默认忽略 actor_type='agent' 产出的事件，阻断最常见的自触发递归。
3. 最大深度熔断：event.trigger_depth >= settings.max_trigger_depth 时直接熔断。
4. 环路检测：event.trigger_chain 中已存在 f"{trigger.id}:{event.object_id or '*'}" 时拒绝再次派发。
5. 租户级限流：Redis Lua 滑动窗口限流（降级时退回内存窗口），单租户每分钟上限可配。
"""
import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import select, update

from core.cache import check_tenant_trigger_rate_limit
from core.config import settings
from core.db import SessionLocal
from core.tracing import generate_trace_id, get_trace_id
from models.ontology import OntologyEvent
from services import action_service, workflow_service

logger = logging.getLogger(__name__)


async def _mark_event_status(
        tenant_id: uuid.UUID,
        event_id: uuid.UUID,
        status: str,
) -> None:
    async with SessionLocal() as db:
        await db.execute(
            update(OntologyEvent)
            .where(
                OntologyEvent.tenant_id == tenant_id,
                OntologyEvent.id == event_id,
            )
            .values(dispatch_status=status)
        )
        await db.commit()


async def _dispatch_claimed_event(
        tenant_id: uuid.UUID,
        event_id: uuid.UUID,
) -> int:
    """对已被原子抢占（dispatch_status='processing'）的事件执行防循环检查与 HTTP 派发"""
    internal_token = settings.internal_service_token.strip()
    runtime_url = settings.agent_runtime_base_url.strip().rstrip("/")
    if not internal_token or not runtime_url:
        await _mark_event_status(tenant_id, event_id, "skipped")
        return 0

    matched_jobs: list[dict[str, Any]] = []
    next_depth = 1
    base_chain: list[str] = []

    async with SessionLocal() as db:
        event: OntologyEvent | None = await db.scalar(
            select(OntologyEvent).where(
                OntologyEvent.tenant_id == tenant_id,
                OntologyEvent.id == event_id,
            )
        )
        if event is None:
            return 0

        # 防线 1：全局触发深度熔断
        current_depth = int(event.trigger_depth or 0)
        if current_depth >= settings.max_trigger_depth:
            logger.warning(
                "Circuit-break event=%s tenant=%s: trigger_depth=%d >= max_trigger_depth=%d",
                event.id,
                tenant_id,
                current_depth,
                settings.max_trigger_depth,
            )
            event.dispatch_status = "skipped"
            await db.commit()
            return 0

        diff = event.diff or {}
        state_diff = diff.get("state") if isinstance(diff, dict) else None
        from_state = state_diff.get("from") if isinstance(state_diff, dict) else None
        to_state = (
            state_diff.get("to")
            if isinstance(state_diff, dict)
            else (event.after_data or {}).get("state")
        )

        triggers = await workflow_service.find_matching_triggers(
            db,
            tenant_id,
            event_type=event.event_type,
            object_type_id=event.object_type_id,
            from_state=from_state,
            to_state=to_state,
        )
        if not triggers:
            event.dispatch_status = "skipped"
            await db.commit()
            return 0

        base_chain = [str(item) for item in (event.trigger_chain or [])]
        next_depth = current_depth + 1

        event_payload = {
            "event_id": str(event.id),
            "event_type": event.event_type,
            "object_id": str(event.object_id) if event.object_id else None,
            "object_type_id": str(event.object_type_id) if event.object_type_id else None,
            "link_id": str(event.link_id) if event.link_id else None,
            "actor_type": event.actor_type,
            "actor_id": event.actor_id,
            "before_data": event.before_data or {},
            "after_data": event.after_data or {},
            "diff": diff,
        }

        for trigger in triggers:
            # 防线 2：默认忽略 Agent 自身写回产生的事件
            if trigger.ignore_agent_events and event.actor_type == "agent":
                logger.info(
                    "Skipped workflow_trigger=%s for event=%s (ignore_agent_events=True, actor_type=agent)",
                    trigger.id,
                    event.id,
                )
                continue

            # 防线 3：环路检测（同触发器 + 同对象不允许在同一链路重入）
            chain_key = f"{trigger.id}:{event.object_id or '*'}"
            if chain_key in base_chain:
                logger.warning(
                    "Cycle detected on workflow_trigger=%s event=%s chain=%s; circuit-breaking",
                    trigger.id,
                    event.id,
                    base_chain,
                )
                continue

            # 防线 4：租户级事件触发限流
            allowed, current_rate = await check_tenant_trigger_rate_limit(tenant_id)
            if not allowed:
                logger.warning(
                    "Rate limit exceeded for tenant=%s (%d/%d per min); dropping workflow_trigger=%s",
                    tenant_id,
                    current_rate,
                    settings.tenant_trigger_rate_limit_per_min,
                    trigger.id,
                )
                break

            try:
                mapped_input = (
                    action_service.render_template(trigger.input_mapping, event_payload)
                    if trigger.input_mapping
                    else event_payload
                )
            except Exception:
                logger.exception(
                    "Failed to render input_mapping for workflow_trigger=%s event=%s",
                    trigger.id,
                    event.id,
                )
                continue

            matched_jobs.append(
                {
                    "workflow_id": str(trigger.workflow_id),
                    "trigger_id": str(trigger.id),
                    "input_data": (
                        mapped_input if isinstance(mapped_input, dict) else {"value": mapped_input}
                    ),
                    "trigger_depth": next_depth,
                    "trigger_chain": [*base_chain, chain_key],
                }
            )

        if not matched_jobs:
            event.dispatch_status = "skipped"
            await db.commit()
            return 0

    dispatched = 0
    url = f"{runtime_url}/internal/triggers/fire"
    trace_id = get_trace_id() or generate_trace_id()

    async with httpx.AsyncClient(timeout=15.0, trust_env=False) as client:
        for job in matched_jobs:
            headers = {
                "X-Internal-Token": internal_token,
                "X-Tenant-Id": str(tenant_id),
                "X-Trace-Id": trace_id,
                "X-Trigger-Depth": str(job["trigger_depth"]),
                "X-Trigger-Chain": ",".join(job["trigger_chain"]),
                "Content-Type": "application/json",
            }
            try:
                resp = await client.post(url, headers=headers, json=job)
                if resp.status_code >= 400:
                    logger.warning(
                        "Failed to fire workflow trigger %s (HTTP %s): %s",
                        job["trigger_id"],
                        resp.status_code,
                        resp.text[:300],
                    )
                else:
                    dispatched += 1
            except Exception:
                logger.exception(
                    "Error calling agent-runtime for workflow trigger %s",
                    job["trigger_id"],
                )

    final_status = "dispatched" if dispatched > 0 else "failed"
    await _mark_event_status(tenant_id, event_id, final_status)
    return dispatched


async def dispatch_event_by_id(
        tenant_id: uuid.UUID,
        event_id: uuid.UUID,
) -> int:
    """
    按事件 ID 原子抢占（pending -> processing）并异步触发对应的已发布 Agent 流程。
    返回成功派发给 agent-runtime 的触发器数量（任何网络/配置异常均仅记日志，不影响主业务）。
    """
    async with SessionLocal() as db:
        claim = await db.execute(
            update(OntologyEvent)
            .where(
                OntologyEvent.tenant_id == tenant_id,
                OntologyEvent.id == event_id,
                OntologyEvent.dispatch_status == "pending",
            )
            .values(dispatch_status="processing")
        )
        await db.commit()
        if (claim.rowcount or 0) == 0:
            return 0

    return await _dispatch_claimed_event(tenant_id, event_id)


async def dispatch_pending_events_once(
        *,
        batch_size: int | None = None,
        min_age_seconds: float = 2.0,
) -> int:
    """
    Transactional Outbox 扫描补偿：
    使用 SELECT ... FOR UPDATE SKIP LOCKED 批量捞取漏派发的 pending 事件并原子标记为 processing，
    确保即使进程崩溃或 BackgroundTasks 丢失也能可靠补偿。
    """
    limit = batch_size or settings.outbox_batch_size
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=max(0.0, min_age_seconds))
    claimed_pairs: list[tuple[uuid.UUID, uuid.UUID]] = []

    async with SessionLocal() as db:
        stmt = (
            select(OntologyEvent)
            .where(
                OntologyEvent.dispatch_status == "pending",
                OntologyEvent.created_at <= cutoff,
            )
            .order_by(OntologyEvent.created_at.asc())
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        events = list(await db.scalars(stmt))
        if not events:
            return 0
        for ev in events:
            ev.dispatch_status = "processing"
            claimed_pairs.append((ev.tenant_id, ev.id))
        await db.commit()

    dispatched_total = 0
    for tenant_id, event_id in claimed_pairs:
        try:
            dispatched_total += await _dispatch_claimed_event(tenant_id, event_id)
        except Exception:
            logger.exception("Outbox dispatch failed for event=%s", event_id)
            await _mark_event_status(tenant_id, event_id, "failed")
    return dispatched_total


async def outbox_poller_loop(stop_event: asyncio.Event) -> None:
    """后台常驻 Outbox 补偿协程（在 service lifespan 中启停）"""
    interval = max(1.0, float(settings.outbox_poll_interval_seconds))
    logger.info("Ontology Outbox poller started (interval=%.1fs)", interval)
    while not stop_event.is_set():
        try:
            await dispatch_pending_events_once()
        except Exception:
            logger.exception("Ontology Outbox poller iteration failed")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
        except asyncio.TimeoutError:
            pass
    logger.info("Ontology Outbox poller stopped")
