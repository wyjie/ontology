import uuid

from fastapi import APIRouter, BackgroundTasks, Query

from core.deps import AdminUser, CurrentUser, DbSession, ReadPrincipal
from schemas.ontology_object import (
    ObjectCreate,
    ObjectOut,
    ObjectUpdate,
    ObjectUpsert,
    ObjectUpsertOut,
)
from schemas.response import ApiResponse, PageData, ok
from services import embedding_service, event_dispatcher, ontology_object_service

router = APIRouter(prefix="/api/ontology/objects", tags=["本体实例"])


def _schedule_post_write_tasks(
        background_tasks: BackgroundTasks,
        tenant_id: uuid.UUID,
        obj,
) -> None:
    if obj.embedding_status == "pending":
        background_tasks.add_task(
            embedding_service.process_object_embedding,
            tenant_id,
            obj.id,
        )
    last_event_id = getattr(obj, "_last_event_id", None)
    if last_event_id is not None:
        background_tasks.add_task(
            event_dispatcher.dispatch_event_by_id,
            tenant_id,
            last_event_id,
        )


@router.post("", response_model=ApiResponse[ObjectOut], summary="创建对象实例")
async def create_object(
        body: ObjectCreate,
        background_tasks: BackgroundTasks,
        db: DbSession,
        user: CurrentUser,
):
    obj = await ontology_object_service.create_object(
        db,
        user.tenant_id,
        body,
        actor_type="user",
        actor_id=str(user.id),
    )
    _schedule_post_write_tasks(background_tasks, user.tenant_id, obj)
    return ok(ObjectOut.model_validate(obj))


@router.put("/upsert", response_model=ApiResponse[ObjectUpsertOut], summary="按外部主键幂等同步对象实例")
async def upsert_object(
        body: ObjectUpsert,
        background_tasks: BackgroundTasks,
        db: DbSession,
        user: CurrentUser,
):
    obj, created = await ontology_object_service.upsert_object(
        db,
        user.tenant_id,
        body,
        actor_type="user",
        actor_id=str(user.id),
    )
    _schedule_post_write_tasks(background_tasks, user.tenant_id, obj)
    return ok(ObjectUpsertOut(object=ObjectOut.model_validate(obj), created=created))


@router.get("", response_model=ApiResponse[PageData[ObjectOut]], summary="分页查询对象实例")
async def list_objects(
        db: DbSession,
        principal: ReadPrincipal,
        object_type_code: str | None = None,
        state: str | None = None,
        keyword: str | None = None,
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=20, ge=1, le=100),
):
    items, total = await ontology_object_service.list_objects(
        db,
        principal.tenant_id,
        object_type_code=object_type_code,
        state=state,
        keyword=keyword,
        page=page,
        page_size=page_size,
    )
    return ok(
        PageData(
            items=[ObjectOut.model_validate(item) for item in items],
            total=total,
            page=page,
            page_size=page_size,
        )
    )


@router.get("/{object_id}", response_model=ApiResponse[ObjectOut], summary="对象实例详情")
async def get_object(object_id: uuid.UUID, db: DbSession, principal: ReadPrincipal):
    obj = await ontology_object_service.get_object(db, principal.tenant_id, object_id)
    return ok(ObjectOut.model_validate(obj))


@router.patch("/{object_id}", response_model=ApiResponse[ObjectOut], summary="局部更新对象实例")
async def update_object(
        object_id: uuid.UUID,
        body: ObjectUpdate,
        background_tasks: BackgroundTasks,
        db: DbSession,
        user: CurrentUser,
):
    obj = await ontology_object_service.update_object(
        db,
        user.tenant_id,
        object_id,
        body,
        actor_type="user",
        actor_id=str(user.id),
    )
    _schedule_post_write_tasks(background_tasks, user.tenant_id, obj)
    return ok(ObjectOut.model_validate(obj))


@router.delete("/{object_id}", response_model=ApiResponse[None], summary="删除对象实例")
async def delete_object(object_id: uuid.UUID, db: DbSession, user: AdminUser):
    await ontology_object_service.delete_object(
        db,
        user.tenant_id,
        object_id,
        actor_type="user",
        actor_id=str(user.id),
    )
    return ok()
