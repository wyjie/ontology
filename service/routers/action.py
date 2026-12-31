import uuid

from fastapi import APIRouter, BackgroundTasks
from sqlalchemy import select

from core.deps import (
    ActionExecutePrincipal,
    AdminUser,
    DbSession,
    ReadPrincipal,
    api_key_has_scope,
)
from core.exceptions import ForbiddenError
from models.action import ActionType
from schemas.action import (
    ActionExecuteOut,
    ActionExecuteRequest,
    ActionTypeCreate,
    ActionTypeOut,
    ActionTypeUpdate,
)
from schemas.ontology import SchemaStatus
from schemas.response import ApiResponse, ok
from services import action_service, embedding_service, event_dispatcher

router = APIRouter(prefix="/api/ontology/actions", tags=["本体动作 ActionType"])


@router.post("", response_model=ApiResponse[ActionTypeOut], summary="创建动作类型")
async def create_action_type(body: ActionTypeCreate, db: DbSession, user: AdminUser):
    action = await action_service.create_action_type(db, user.tenant_id, body)
    return ok(ActionTypeOut.model_validate(action))


@router.get("", response_model=ApiResponse[list[ActionTypeOut]], summary="动作类型列表")
async def list_action_types(
        db: DbSession,
        principal: ReadPrincipal,
        status: SchemaStatus | None = None,
):
    items = await action_service.list_action_types(db, principal.tenant_id, status=status)
    return ok([ActionTypeOut.model_validate(item) for item in items])


@router.get("/{action_id}", response_model=ApiResponse[ActionTypeOut], summary="动作类型详情")
async def get_action_type(action_id: uuid.UUID, db: DbSession, principal: ReadPrincipal):
    action = await action_service.get_action_type(db, principal.tenant_id, action_id)
    return ok(ActionTypeOut.model_validate(action))


@router.patch("/{action_id}", response_model=ApiResponse[ActionTypeOut], summary="更新动作类型")
async def update_action_type(
        action_id: uuid.UUID,
        body: ActionTypeUpdate,
        db: DbSession,
        user: AdminUser,
):
    action = await action_service.update_action_type(db, user.tenant_id, action_id, body)
    return ok(ActionTypeOut.model_validate(action))


@router.delete("/{action_id}", response_model=ApiResponse[None], summary="删除动作类型")
async def delete_action_type(action_id: uuid.UUID, db: DbSession, user: AdminUser):
    await action_service.delete_action_type(db, user.tenant_id, action_id)
    return ok()


@router.post(
    "/{action_code}/execute",
    response_model=ApiResponse[ActionExecuteOut],
    summary="执行指定本体动作（支持控制台 JWT 或持 action:execute 的 X-API-Key；API Key 默认拦截 require_approval=True 动作）",
)
async def execute_action(
        action_code: str,
        body: ActionExecuteRequest,
        background_tasks: BackgroundTasks,
        db: DbSession,
        principal: ActionExecutePrincipal,
):
    if principal.api_key is not None:
        action_orm: ActionType | None = await db.scalar(
            select(ActionType).where(
                ActionType.tenant_id == principal.tenant_id,
                ActionType.code == action_code,
                ActionType.status == "active",
            )
        )
        if (
            action_orm is not None
            and action_orm.require_approval
            and not api_key_has_scope(principal.api_key, "action:execute_approved")
        ):
            raise ForbiddenError(
                f"动作 '{action_code}' 需要人工审批（require_approval=True），"
                "当前 API Key 未授予 action:execute_approved 权限，已拦截直写"
            )

    out, pending_embed_ids, outbound_url, emitted_event_ids = await action_service.execute_action(
        db,
        principal.tenant_id,
        action_code,
        body.params,
        actor_type=principal.actor_type,
        actor_id=principal.actor_id,
    )

    for obj_id in pending_embed_ids:
        background_tasks.add_task(
            embedding_service.process_object_embedding,
            principal.tenant_id,
            obj_id,
        )

    for event_id in emitted_event_ids:
        background_tasks.add_task(
            event_dispatcher.dispatch_event_by_id,
            principal.tenant_id,
            event_id,
        )

    if outbound_url:
        background_tasks.add_task(
            action_service.dispatch_outbound_webhook,
            outbound_url,
            {
                "event": "action.executed",
                "tenant_id": str(principal.tenant_id),
                "actor_type": principal.actor_type,
                "actor_id": principal.actor_id,
                "action_code": out.action_code,
                "action_name": out.action_name,
                "params": body.params,
                "results": out.results,
            },
        )

    return ok(out)
