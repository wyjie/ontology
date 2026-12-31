"""
内部事件触发入口：接收 ontology-service 在本体变更后派发的自动流程触发请求，
并完整透传 X-Trace-Id / X-Trigger-Depth / X-Trigger-Chain 防止事件递归死循环。
"""
import logging
import uuid
from typing import Any

from fastapi import APIRouter, BackgroundTasks

from core.auth import InternalTenantId
from core.exception_handler import ApiResponse, ok
from core.tracing import (
    generate_trace_id,
    get_trace_id,
    get_trigger_chain,
    get_trigger_depth,
    trace_id_var,
    trigger_chain_var,
    trigger_depth_var,
)
from engine import runner
from schemas.runtime import InternalTriggerAcceptedOut, InternalTriggerFireRequest

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/internal/triggers", tags=["内部事件自动触发"])


async def _run_triggered_workflow(
    tenant_id: uuid.UUID,
    workflow_id: uuid.UUID,
    trigger_id: uuid.UUID,
    input_data: dict[str, Any],
    *,
    trace_id: str,
    trigger_depth: int,
    trigger_chain: list[str],
) -> None:
    tok_tid = trace_id_var.set(trace_id)
    tok_depth = trigger_depth_var.set(trigger_depth)
    tok_chain = trigger_chain_var.set(tuple(trigger_chain))
    try:
        await runner.run_workflow(
            tenant_id=tenant_id,
            workflow_id=workflow_id,
            input_data=input_data,
            trigger_type="event",
            triggered_by=str(trigger_id),
            trigger_depth=trigger_depth,
            trigger_chain=trigger_chain,
        )
    except Exception:
        logger.exception(
            "Event-triggered workflow execution failed: tenant=%s workflow=%s trigger=%s",
            tenant_id,
            workflow_id,
            trigger_id,
        )
    finally:
        trace_id_var.reset(tok_tid)
        trigger_depth_var.reset(tok_depth)
        trigger_chain_var.reset(tok_chain)


@router.post(
    "/fire",
    response_model=ApiResponse[InternalTriggerAcceptedOut],
    summary="接收 ontology-service 本体事件并异步启动目标流程",
)
async def fire_trigger(
        body: InternalTriggerFireRequest,
        background_tasks: BackgroundTasks,
        tenant_id: InternalTenantId,
):
    trace_id = get_trace_id() or generate_trace_id()
    depth = body.trigger_depth if body.trigger_depth > 0 else get_trigger_depth()
    chain = body.trigger_chain if body.trigger_chain else get_trigger_chain()

    background_tasks.add_task(
        _run_triggered_workflow,
        tenant_id,
        body.workflow_id,
        body.trigger_id,
        body.input_data,
        trace_id=trace_id,
        trigger_depth=depth,
        trigger_chain=chain,
    )
    return ok(
        InternalTriggerAcceptedOut(
            workflow_id=body.workflow_id,
            trigger_id=body.trigger_id,
        )
    )
