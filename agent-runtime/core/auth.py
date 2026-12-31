"""
agent-runtime 鉴权依赖：
- CurrentUser：透传前端 JWT 到 ontology-service /api/auth/me 校验（零 ORM 复制、实时生效）
- InternalTenant：校验 service -> agent-runtime 事件触发请求的 X-Internal-Token + X-Tenant-Id
"""
import secrets
import uuid
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header
from fastapi.security import APIKeyHeader

from core.config import settings
from core.exceptions import UnauthorizedError
from core.ontology_client import ontology_client

_bearer_header = APIKeyHeader(
    name="Authorization",
    auto_error=False,
    scheme_name="BearerAuth",
)


@dataclass(frozen=True)
class AuthenticatedUser:
    user_id: uuid.UUID
    tenant_id: uuid.UUID
    username: str
    role: str


async def get_current_user(
        raw_auth: Annotated[str | None, Depends(_bearer_header)],
) -> AuthenticatedUser:
    if not raw_auth or not raw_auth.lower().startswith("bearer "):
        raise UnauthorizedError("未登录或登录已过期")

    user_data = await ontology_client.verify_user_token(raw_auth)
    return AuthenticatedUser(
        user_id=uuid.UUID(user_data["id"]),
        tenant_id=uuid.UUID(user_data["tenant_id"]),
        username=user_data["username"],
        role=user_data["role"],
    )


CurrentUser = Annotated[AuthenticatedUser, Depends(get_current_user)]


async def get_internal_tenant_id(
        internal_token: Annotated[str | None, Header(alias="X-Internal-Token")] = None,
        raw_tenant_id: Annotated[str | None, Header(alias="X-Tenant-Id")] = None,
) -> uuid.UUID:
    expected = settings.internal_service_token.strip()
    if not expected or not internal_token or not secrets.compare_digest(internal_token, expected):
        raise UnauthorizedError("无效的内部服务凭证")
    if not raw_tenant_id:
        raise UnauthorizedError("缺少 X-Tenant-Id 请求头")
    try:
        return uuid.UUID(raw_tenant_id.strip())
    except ValueError:
        raise UnauthorizedError("无效的 X-Tenant-Id 格式")


InternalTenantId = Annotated[uuid.UUID, Depends(get_internal_tenant_id)]
