"""
可视化画布 Workflow 执行与人工审批恢复接口（支持普通 JSON 与 SSE 流式）
"""
import uuid
from typing import Any

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from core.auth import CurrentUser
from core.exception_handler import ApiResponse, ok
from engine import runner
from schemas.runtime import ApprovalResumeRequest, WorkflowRunRequest

router = APIRouter(prefix="/api", tags=["可视化画布流程执行"])


@router.post(
    "/workflows/{workflow_id}/run",
    response_model=ApiResponse[dict[str, Any]],
    summary="执行已发布画布流程（JSON）",
)
async def run_workflow(
        workflow_id: uuid.UUID,
        body: WorkflowRunRequest,
        user: CurrentUser,
):
    run_out = await runner.run_workflow(
        tenant_id=user.tenant_id,
        workflow_id=workflow_id,
        input_data=body.input_data,
        trigger_type="manual",
        triggered_by=str(user.user_id),
    )
    return ok(run_out)


@router.post(
    "/workflows/{workflow_id}/run/stream",
    summary="执行已发布画布流程（SSE 流式）",
)
async def run_workflow_stream(
        workflow_id: uuid.UUID,
        body: WorkflowRunRequest,
        user: CurrentUser,
):
    gen = runner.stream_workflow(
        tenant_id=user.tenant_id,
        workflow_id=workflow_id,
        input_data=body.input_data,
        trigger_type="manual",
        triggered_by=str(user.user_id),
    )
    return StreamingResponse(
        gen,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post(
    "/runs/{run_id}/resume",
    response_model=ApiResponse[dict[str, Any]],
    summary="审批并恢复处于 waiting_approval 的流程运行实例",
)
async def resume_workflow_run(
        run_id: uuid.UUID,
        body: ApprovalResumeRequest,
        user: CurrentUser,
):
    run_out = await runner.resume_workflow_run(
        tenant_id=user.tenant_id,
        run_id=run_id,
        decision=body.decision,
        edited_params=body.edited_params,
        comment=body.comment,
    )
    return ok(run_out)
