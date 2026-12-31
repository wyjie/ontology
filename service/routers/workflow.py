import uuid

from fastapi import APIRouter, Query

from core.deps import AdminUser, CurrentUser, DbSession
from schemas.response import ApiResponse, PageData, ok
from schemas.workflow import (
    WorkflowCreate,
    WorkflowOut,
    WorkflowPublishRequest,
    WorkflowRunOut,
    WorkflowRunStatus,
    WorkflowStatus,
    WorkflowTriggerCreate,
    WorkflowTriggerOut,
    WorkflowTriggerUpdate,
    WorkflowUpdate,
    WorkflowVersionOut,
)
from services import workflow_service

router = APIRouter(prefix="/api", tags=["Agent 流程编排配置"])


# ---------------------------------------------------------------------------
# Workflow 主表与版本发布
# ---------------------------------------------------------------------------


@router.post("/workflows", response_model=ApiResponse[WorkflowOut], summary="创建编排流程")
async def create_workflow(body: WorkflowCreate, db: DbSession, user: AdminUser):
    wf = await workflow_service.create_workflow(db, user.tenant_id, user.id, body)
    return ok(WorkflowOut.model_validate(wf))


@router.get("/workflows", response_model=ApiResponse[list[WorkflowOut]], summary="编排流程列表")
async def list_workflows(
        db: DbSession,
        user: CurrentUser,
        status: WorkflowStatus | None = None,
):
    items = await workflow_service.list_workflows(db, user.tenant_id, status=status)
    return ok([WorkflowOut.model_validate(item) for item in items])


@router.get("/workflows/{workflow_id}", response_model=ApiResponse[WorkflowOut], summary="编排流程详情")
async def get_workflow(workflow_id: uuid.UUID, db: DbSession, user: CurrentUser):
    wf = await workflow_service.get_workflow(db, user.tenant_id, workflow_id)
    return ok(WorkflowOut.model_validate(wf))


@router.patch("/workflows/{workflow_id}", response_model=ApiResponse[WorkflowOut], summary="保存草稿或更新流程")
async def update_workflow(
        workflow_id: uuid.UUID,
        body: WorkflowUpdate,
        db: DbSession,
        user: AdminUser,
):
    wf = await workflow_service.update_workflow(db, user.tenant_id, workflow_id, body)
    return ok(WorkflowOut.model_validate(wf))


@router.delete("/workflows/{workflow_id}", response_model=ApiResponse[None], summary="删除编排流程")
async def delete_workflow(workflow_id: uuid.UUID, db: DbSession, user: AdminUser):
    await workflow_service.delete_workflow(db, user.tenant_id, workflow_id)
    return ok()


@router.post(
    "/workflows/{workflow_id}/publish",
    response_model=ApiResponse[WorkflowVersionOut],
    summary="校验并发布流程版本",
)
async def publish_workflow(
        workflow_id: uuid.UUID,
        body: WorkflowPublishRequest,
        db: DbSession,
        user: AdminUser,
):
    version = await workflow_service.publish_workflow(
        db, user.tenant_id, workflow_id, user.id, body
    )
    return ok(WorkflowVersionOut.model_validate(version))


@router.get(
    "/workflows/{workflow_id}/versions",
    response_model=ApiResponse[list[WorkflowVersionOut]],
    summary="查询流程历史发布版本",
)
async def list_versions(workflow_id: uuid.UUID, db: DbSession, user: CurrentUser):
    items = await workflow_service.list_versions(db, user.tenant_id, workflow_id)
    return ok([WorkflowVersionOut.model_validate(item) for item in items])


# ---------------------------------------------------------------------------
# WorkflowTrigger（本体事件驱动触发器）
# ---------------------------------------------------------------------------


@router.post(
    "/workflows/{workflow_id}/triggers",
    response_model=ApiResponse[WorkflowTriggerOut],
    summary="为流程添加本体事件触发器",
)
async def create_trigger(
        workflow_id: uuid.UUID,
        body: WorkflowTriggerCreate,
        db: DbSession,
        user: AdminUser,
):
    trigger = await workflow_service.create_trigger(
        db, user.tenant_id, workflow_id, body
    )
    return ok(WorkflowTriggerOut.model_validate(trigger))


@router.get(
    "/workflows/{workflow_id}/triggers",
    response_model=ApiResponse[list[WorkflowTriggerOut]],
    summary="流程事件触发器列表",
)
async def list_triggers(workflow_id: uuid.UUID, db: DbSession, user: CurrentUser):
    items = await workflow_service.list_triggers(db, user.tenant_id, workflow_id)
    return ok([WorkflowTriggerOut.model_validate(item) for item in items])


@router.patch(
    "/workflow-triggers/{trigger_id}",
    response_model=ApiResponse[WorkflowTriggerOut],
    summary="更新流程事件触发器",
)
async def update_trigger(
        trigger_id: uuid.UUID,
        body: WorkflowTriggerUpdate,
        db: DbSession,
        user: AdminUser,
):
    trigger = await workflow_service.update_trigger(
        db, user.tenant_id, trigger_id, body
    )
    return ok(WorkflowTriggerOut.model_validate(trigger))


@router.delete(
    "/workflow-triggers/{trigger_id}",
    response_model=ApiResponse[None],
    summary="删除流程事件触发器",
)
async def delete_trigger(trigger_id: uuid.UUID, db: DbSession, user: AdminUser):
    await workflow_service.delete_trigger(db, user.tenant_id, trigger_id)
    return ok()


# ---------------------------------------------------------------------------
# WorkflowRun（运行历史与待人工审批队列）
# ---------------------------------------------------------------------------


@router.get(
    "/workflow-runs",
    response_model=ApiResponse[PageData[WorkflowRunOut]],
    summary="分页查询流程运行记录（支持按 waiting_approval 查待审批队列）",
)
async def list_runs(
        db: DbSession,
        user: CurrentUser,
        workflow_id: uuid.UUID | None = None,
        status: WorkflowRunStatus | None = None,
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=20, ge=1, le=100),
):
    items, total = await workflow_service.list_runs(
        db,
        user.tenant_id,
        workflow_id=workflow_id,
        status=status,
        page=page,
        page_size=page_size,
    )
    return ok(
        PageData(
            items=[WorkflowRunOut.model_validate(item) for item in items],
            total=total,
            page=page,
            page_size=page_size,
        )
    )


@router.get(
    "/workflow-runs/{run_id}",
    response_model=ApiResponse[WorkflowRunOut],
    summary="流程运行详情与节点执行轨迹",
)
async def get_run(run_id: uuid.UUID, db: DbSession, user: CurrentUser):
    run = await workflow_service.get_run(db, user.tenant_id, run_id)
    return ok(WorkflowRunOut.model_validate(run))
