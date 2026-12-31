import uuid
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Query

from core.deps import AdminUser, CurrentUser, DbSession, require_api_key_scope
from models.integration import ApiKey
from schemas.response import ApiResponse, PageData, ok
from schemas.webhook import (
    DeliveryStatus,
    WebhookDeliveryOut,
    WebhookInvokeOut,
    WebhookTriggerCreate,
    WebhookTriggerOut,
    WebhookTriggerUpdate,
)
from services import embedding_service, event_dispatcher, webhook_service

# 租户后台管理路由（JWT 鉴权）
router = APIRouter(prefix="/api/webhooks", tags=["Webhook 触发器管理"])

# 外部业务系统入站调用路由（X-API-Key 鉴权）
hook_router = APIRouter(prefix="/api/hooks", tags=["外部 Webhook 入站"])


# ---------------------------------------------------------------------------
# Webhook 触发器配置管理接口
# ---------------------------------------------------------------------------


@router.post("/triggers", response_model=ApiResponse[WebhookTriggerOut], summary="创建 Webhook 触发器")
async def create_trigger(body: WebhookTriggerCreate, db: DbSession, user: AdminUser):
    trigger = await webhook_service.create_trigger(db, user.tenant_id, body)
    return ok(WebhookTriggerOut.model_validate(trigger))


@router.get("/triggers", response_model=ApiResponse[list[WebhookTriggerOut]], summary="Webhook 触发器列表")
async def list_triggers(
        db: DbSession,
        user: CurrentUser,
        enabled: bool | None = None,
):
    items = await webhook_service.list_triggers(db, user.tenant_id, enabled=enabled)
    return ok([WebhookTriggerOut.model_validate(item) for item in items])


@router.get("/triggers/{trigger_id}", response_model=ApiResponse[WebhookTriggerOut], summary="Webhook 触发器详情")
async def get_trigger(trigger_id: uuid.UUID, db: DbSession, user: CurrentUser):
    trigger = await webhook_service.get_trigger(db, user.tenant_id, trigger_id)
    return ok(WebhookTriggerOut.model_validate(trigger))


@router.patch("/triggers/{trigger_id}", response_model=ApiResponse[WebhookTriggerOut], summary="更新 Webhook 触发器")
async def update_trigger(
        trigger_id: uuid.UUID,
        body: WebhookTriggerUpdate,
        db: DbSession,
        user: AdminUser,
):
    trigger = await webhook_service.update_trigger(db, user.tenant_id, trigger_id, body)
    return ok(WebhookTriggerOut.model_validate(trigger))


@router.delete("/triggers/{trigger_id}", response_model=ApiResponse[None], summary="删除 Webhook 触发器")
async def delete_trigger(trigger_id: uuid.UUID, db: DbSession, user: AdminUser):
    await webhook_service.delete_trigger(db, user.tenant_id, trigger_id)
    return ok()


@router.get("/deliveries", response_model=ApiResponse[PageData[WebhookDeliveryOut]], summary="分页查询 Webhook 调用日志")
async def list_deliveries(
        db: DbSession,
        user: CurrentUser,
        trigger_code: str | None = None,
        status: DeliveryStatus | None = None,
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=20, ge=1, le=100),
):
    items, total = await webhook_service.list_deliveries(
        db,
        user.tenant_id,
        trigger_code=trigger_code,
        status=status,
        page=page,
        page_size=page_size,
    )
    return ok(
        PageData(
            items=[WebhookDeliveryOut.model_validate(item) for item in items],
            total=total,
            page=page,
            page_size=page_size,
        )
    )


# ---------------------------------------------------------------------------
# 外部业务系统入站 Webhook 接口
# ---------------------------------------------------------------------------


@hook_router.post(
    "/{trigger_code}",
    response_model=ApiResponse[WebhookInvokeOut],
    summary="外部系统调用入站 Webhook（需携带 X-API-Key）",
)
async def invoke_webhook(
        trigger_code: str,
        payload: dict[str, Any],
        background_tasks: BackgroundTasks,
        db: DbSession,
        api_key: ApiKey = Depends(require_api_key_scope("webhook:invoke")),
):
    result = await webhook_service.invoke_webhook(db, api_key, trigger_code, payload)
    if result.embedding_status == "pending":
        background_tasks.add_task(
            embedding_service.process_object_embedding,
            api_key.tenant_id,
            result.object_id,
        )
    if result.event_id is not None:
        background_tasks.add_task(
            event_dispatcher.dispatch_event_by_id,
            api_key.tenant_id,
            result.event_id,
        )
    return ok(result)
