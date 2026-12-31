import uuid

from fastapi import APIRouter

from core.deps import AdminUser, DbSession
from schemas.api_key import ApiKeyCreate, ApiKeyCreatedOut, ApiKeyOut
from schemas.response import ApiResponse, ok
from services import api_key_service

router = APIRouter(prefix="/api/api-keys", tags=["API Key 管理"])


@router.post("", response_model=ApiResponse[ApiKeyCreatedOut], summary="创建租户 API Key")
async def create_api_key(body: ApiKeyCreate, db: DbSession, user: AdminUser):
    api_key, raw_key = await api_key_service.create_api_key(
        db, user.tenant_id, user.id, body
    )
    data = ApiKeyCreatedOut(
        **ApiKeyOut.model_validate(api_key).model_dump(),
        raw_key=raw_key,
    )
    return ok(data)


@router.get("", response_model=ApiResponse[list[ApiKeyOut]], summary="API Key 列表")
async def list_api_keys(db: DbSession, user: AdminUser):
    items = await api_key_service.list_api_keys(db, user.tenant_id)
    return ok([ApiKeyOut.model_validate(item) for item in items])


@router.post(
    "/{api_key_id}/revoke",
    response_model=ApiResponse[ApiKeyOut],
    summary="吊销 API Key",
)
async def revoke_api_key(api_key_id: uuid.UUID, db: DbSession, user: AdminUser):
    api_key = await api_key_service.revoke_api_key(db, user.tenant_id, api_key_id)
    return ok(ApiKeyOut.model_validate(api_key))
