import uuid

from fastapi import APIRouter

from core.deps import AdminUser, DbSession, ReadPrincipal
from schemas.ontology import (
    LinkTypeCreate,
    LinkTypeOut,
    LinkTypeUpdate,
    ObjectTypeCreate,
    ObjectTypeOut,
    ObjectTypeUpdate,
    SchemaStatus,
)
from schemas.response import ApiResponse, ok
from services import ontology_schema_service

router = APIRouter(prefix="/api/ontology", tags=["本体元模型"])


# ---------------------------------------------------------------------------
# ObjectType 接口
# ---------------------------------------------------------------------------


@router.post("/object-types", response_model=ApiResponse[ObjectTypeOut], summary="创建对象类型")
async def create_object_type(body: ObjectTypeCreate, db: DbSession, user: AdminUser):
    obj = await ontology_schema_service.create_object_type(db, user.tenant_id, body)
    return ok(ObjectTypeOut.model_validate(obj))


@router.get("/object-types", response_model=ApiResponse[list[ObjectTypeOut]], summary="对象类型列表")
async def list_object_types(
        db: DbSession,
        principal: ReadPrincipal,
        status: SchemaStatus | None = None,
):
    items = await ontology_schema_service.list_object_types(db, principal.tenant_id, status=status)
    return ok([ObjectTypeOut.model_validate(item) for item in items])


@router.get("/object-types/{type_id}", response_model=ApiResponse[ObjectTypeOut], summary="对象类型详情")
async def get_object_type(type_id: uuid.UUID, db: DbSession, principal: ReadPrincipal):
    obj = await ontology_schema_service.get_object_type(db, principal.tenant_id, type_id)
    return ok(ObjectTypeOut.model_validate(obj))


@router.patch("/object-types/{type_id}", response_model=ApiResponse[ObjectTypeOut], summary="更新对象类型")
async def update_object_type(
        type_id: uuid.UUID,
        body: ObjectTypeUpdate,
        db: DbSession,
        user: AdminUser,
):
    obj = await ontology_schema_service.update_object_type(db, user.tenant_id, type_id, body)
    return ok(ObjectTypeOut.model_validate(obj))


@router.delete("/object-types/{type_id}", response_model=ApiResponse[None], summary="删除对象类型")
async def delete_object_type(type_id: uuid.UUID, db: DbSession, user: AdminUser):
    await ontology_schema_service.delete_object_type(db, user.tenant_id, type_id)
    return ok()


# ---------------------------------------------------------------------------
# LinkType 接口
# ---------------------------------------------------------------------------


@router.post("/link-types", response_model=ApiResponse[LinkTypeOut], summary="创建关系类型")
async def create_link_type(body: LinkTypeCreate, db: DbSession, user: AdminUser):
    obj = await ontology_schema_service.create_link_type(db, user.tenant_id, body)
    return ok(LinkTypeOut.model_validate(obj))


@router.get("/link-types", response_model=ApiResponse[list[LinkTypeOut]], summary="关系类型列表")
async def list_link_types(
        db: DbSession,
        principal: ReadPrincipal,
        status: SchemaStatus | None = None,
):
    items = await ontology_schema_service.list_link_types(db, principal.tenant_id, status=status)
    return ok([LinkTypeOut.model_validate(item) for item in items])


@router.get("/link-types/{link_type_id}", response_model=ApiResponse[LinkTypeOut], summary="关系类型详情")
async def get_link_type(link_type_id: uuid.UUID, db: DbSession, principal: ReadPrincipal):
    obj = await ontology_schema_service.get_link_type(db, principal.tenant_id, link_type_id)
    return ok(LinkTypeOut.model_validate(obj))


@router.patch("/link-types/{link_type_id}", response_model=ApiResponse[LinkTypeOut], summary="更新关系类型")
async def update_link_type(
        link_type_id: uuid.UUID,
        body: LinkTypeUpdate,
        db: DbSession,
        user: AdminUser,
):
    obj = await ontology_schema_service.update_link_type(db, user.tenant_id, link_type_id, body)
    return ok(LinkTypeOut.model_validate(obj))


@router.delete("/link-types/{link_type_id}", response_model=ApiResponse[None], summary="删除关系类型")
async def delete_link_type(link_type_id: uuid.UUID, db: DbSession, user: AdminUser):
    await ontology_schema_service.delete_link_type(db, user.tenant_id, link_type_id)
    return ok()
