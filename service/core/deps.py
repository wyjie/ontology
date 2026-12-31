"""
FastAPI 公共依赖: 数据库会话、当前登录用户、外部系统 API Key 鉴权
"""
import asyncio
import logging
import secrets
import uuid
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Annotated, Any

import jwt
from fastapi import Depends, Header
from fastapi.security import APIKeyHeader
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from core.cache import should_flush_api_key_last_used
from core.config import settings
from core.db import SessionLocal, get_db
from core.exceptions import ForbiddenError, UnauthorizedError
from core.security import decode_access_token, hash_api_key
from models import ApiKey, Tenant, User

logger = logging.getLogger(__name__)

# 从配置的请求头读取 token, 格式: "Bearer <token>"
# auto_error=False: 没带请求头时不自动报 403, 由下面统一返回 401
# 指定不同的 scheme_name，避免两个 APIKeyHeader 在 Swagger Authorize 弹窗里同名冲突
_token_header = APIKeyHeader(
    name=settings.token_header,
    auto_error=False,
    scheme_name="BearerAuth",
)
_api_key_header = APIKeyHeader(
    name="X-API-Key",
    auto_error=False,
    scheme_name="ApiKeyAuth",
)

DbSession = Annotated[AsyncSession, Depends(get_db)]


async def get_current_user(
        db: DbSession,
        raw_token: Annotated[str | None, Depends(_token_header)],
) -> User:
    if not raw_token:
        raise UnauthorizedError("未登录或登录已过期")
    scheme, _, token = raw_token.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise UnauthorizedError("未登录或登录已过期")

    try:
        payload = decode_access_token(token)
        user_id = uuid.UUID(payload["sub"])
        tenant_id = uuid.UUID(payload["tid"])
    except (jwt.InvalidTokenError, ValueError):
        raise UnauthorizedError("未登录或登录已过期")

    # 每次请求都确认用户和租户仍是启用状态: 禁用后立即生效, 不用等 token 过期
    stmt = (
        select(User)
        .join(Tenant, Tenant.id == User.tenant_id)
        .where(
            User.id == user_id,
            User.tenant_id == tenant_id,
            User.status == "active",
            Tenant.status == "active",
        )
    )
    user: User | None = await db.scalar(stmt)
    if user is None:
        raise UnauthorizedError("未登录或登录已过期")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


async def require_admin(user: CurrentUser) -> User:
    if user.role != "admin":
        raise ForbiddenError("需要租户管理员权限")
    return user


AdminUser = Annotated[User, Depends(require_admin)]


async def get_current_api_key(
        db: DbSession,
        raw_key: Annotated[str | None, Depends(_api_key_header)],
        raw_auth: Annotated[str | None, Depends(_token_header)] = None,
) -> ApiKey:
    """
    校验外部系统或 MCP 客户端传入的 API Key：
    - 优先读取 X-API-Key: ont_...
    - 兼容 Authorization: Bearer ont_...（便于 Cursor / Claude Code / Antigravity 等 MCP 客户端配置）
    """
    candidate = raw_key
    if not candidate and raw_auth:
        scheme, _, token = raw_auth.partition(" ")
        if scheme.lower() == "bearer" and token.startswith("ont_"):
            candidate = token.strip()

    if not candidate or not candidate.startswith("ont_"):
        raise UnauthorizedError("无效的 API Key")

    key_hash = hash_api_key(candidate)
    stmt = (
        select(ApiKey)
        .join(Tenant, Tenant.id == ApiKey.tenant_id)
        .where(
            ApiKey.key_hash == key_hash,
            ApiKey.status == "active",
            Tenant.status == "active",
        )
    )
    api_key: ApiKey | None = await db.scalar(stmt)
    if api_key is None:
        raise UnauthorizedError("无效的 API Key")

    now = datetime.now(timezone.utc)
    if api_key.expires_at is not None and api_key.expires_at <= now:
        raise UnauthorizedError("API Key 已过期")

    # 节流异步刷新最近使用时间（默认每 60s 最多写库 1 次，避免高并发 Webhook 同步 UPDATE 引发单行锁争用）
    if should_flush_api_key_last_used(api_key.id):
        asyncio.create_task(_touch_api_key_last_used(api_key.id, now))
    return api_key


async def _touch_api_key_last_used(api_key_id: uuid.UUID, ts: datetime) -> None:
    try:
        async with SessionLocal() as bg_db:
            await bg_db.execute(
                update(ApiKey)
                .where(ApiKey.id == api_key_id)
                .values(last_used_at=ts)
            )
            await bg_db.commit()
    except Exception:
        logger.debug("Failed to flush api_key.last_used_at for %s", api_key_id, exc_info=True)


CurrentApiKey = Annotated[ApiKey, Depends(get_current_api_key)]


def api_key_has_scope(api_key: ApiKey, scope: str) -> bool:
    """检查 API Key 是否具备指定 scope（'*' 表示全权限）"""
    scopes = api_key.scopes or []
    return "*" in scopes or scope in scopes


def require_api_key_scope(
        scope: str,
) -> Callable[..., Coroutine[Any, Any, ApiKey]]:
    """构造校验指定 scope 权限的 FastAPI 依赖（'*' 代表全权限）"""

    async def _check_scope(api_key: CurrentApiKey) -> ApiKey:
        if not api_key_has_scope(api_key, scope):
            raise ForbiddenError(f"API Key 缺少所需权限: {scope}")
        return api_key

    return _check_scope


@dataclass(frozen=True)
class AuthPrincipal:
    """统一鉴权主体：同时兼容控制台登录用户（JWT）与外部系统密钥（X-API-Key）"""

    tenant_id: uuid.UUID
    actor_type: str  # "user" | "api_key"
    actor_id: str
    user: User | None = None
    api_key: ApiKey | None = None


async def _resolve_user_or_api_key(
        db: DbSession,
        raw_key: Annotated[str | None, Depends(_api_key_header)] = None,
        raw_auth: Annotated[str | None, Depends(_token_header)] = None,
) -> AuthPrincipal:
    """
    优先按 X-API-Key 或 Bearer ont_... 解析外部 API Key，否则按控制台 JWT 解析登录用户。
    """
    use_api_key = bool(raw_key and raw_key.strip())
    if not use_api_key and raw_auth:
        scheme, _, token = raw_auth.partition(" ")
        if scheme.lower() == "bearer" and token.strip().startswith("ont_"):
            use_api_key = True

    if use_api_key:
        api_key = await get_current_api_key(db, raw_key, raw_auth)
        return AuthPrincipal(
            tenant_id=api_key.tenant_id,
            actor_type="api_key",
            actor_id=f"apikey:{api_key.key_prefix}:{api_key.name}",
            api_key=api_key,
        )

    user = await get_current_user(db, raw_auth)
    return AuthPrincipal(
        tenant_id=user.tenant_id,
        actor_type="user",
        actor_id=str(user.id),
        user=user,
    )


async def get_read_principal(
        principal: Annotated[AuthPrincipal, Depends(_resolve_user_or_api_key)],
) -> AuthPrincipal:
    """本体只读查询鉴权：允许控制台登录用户或持有 ontology:read 权限的只读 API Key"""
    if principal.api_key is not None and not api_key_has_scope(
        principal.api_key, "ontology:read"
    ):
        raise ForbiddenError("API Key 缺少所需权限: ontology:read")
    return principal


async def get_media_write_principal(
        principal: Annotated[AuthPrincipal, Depends(_resolve_user_or_api_key)],
) -> AuthPrincipal:
    """媒体上传鉴权：允许控制台登录用户或持有 media:write / action:execute / ontology:write 的 API Key"""
    if principal.api_key is not None:
        allowed = any(
            api_key_has_scope(principal.api_key, s)
            for s in ("media:write", "action:execute", "ontology:write")
        )
        if not allowed:
            raise ForbiddenError("API Key 缺少媒体上传权限（需要 media:write 或 action:execute）")
    return principal


async def get_action_execute_principal(
        principal: Annotated[AuthPrincipal, Depends(_resolve_user_or_api_key)],
) -> AuthPrincipal:
    """受控动作执行鉴权：允许控制台登录用户或持有 action:execute 权限的 API Key"""
    if principal.api_key is not None and not api_key_has_scope(
        principal.api_key, "action:execute"
    ):
        raise ForbiddenError("API Key 缺少所需权限: action:execute")
    return principal


async def get_knowledge_read_principal(
        principal: Annotated[AuthPrincipal, Depends(_resolve_user_or_api_key)],
) -> AuthPrincipal:
    """知识库只读检索鉴权：允许控制台登录用户或持有 knowledge:read 权限的 API Key"""
    if principal.api_key is not None and not api_key_has_scope(
        principal.api_key, "knowledge:read"
    ):
        raise ForbiddenError("API Key 缺少所需权限: knowledge:read")
    return principal


ReadPrincipal = Annotated[AuthPrincipal, Depends(get_read_principal)]
MediaWritePrincipal = Annotated[AuthPrincipal, Depends(get_media_write_principal)]
ActionExecutePrincipal = Annotated[AuthPrincipal, Depends(get_action_execute_principal)]
KnowledgeReadPrincipal = Annotated[AuthPrincipal, Depends(get_knowledge_read_principal)]


@dataclass(frozen=True)
class InternalContext:
    """内部服务（agent-runtime）代表某租户调用 /api/internal/* 时解析出的上下文"""

    tenant_id: uuid.UUID
    actor_type: str = "agent"
    actor_id: str | None = None


async def get_internal_context(
        db: DbSession,
        internal_token: Annotated[str | None, Header(alias="X-Internal-Token")] = None,
        raw_tenant_id: Annotated[str | None, Header(alias="X-Tenant-Id")] = None,
        actor_id: Annotated[str | None, Header(alias="X-Actor-Id")] = None,
) -> InternalContext:
    """
    校验内部服务间共享密钥与目标租户状态：
    - settings.internal_service_token 未配置时默认拒绝访问（安全默认关闭）
    - 使用 secrets.compare_digest 常量时间比对防计时攻击
    - 复查目标租户在数据库中存在且处于 active 状态
    """
    expected = settings.internal_service_token.strip()
    if not expected or not internal_token or not secrets.compare_digest(internal_token, expected):
        raise UnauthorizedError("无效的内部服务凭证")

    if not raw_tenant_id:
        raise UnauthorizedError("缺少 X-Tenant-Id 请求头")
    try:
        tenant_id = uuid.UUID(raw_tenant_id.strip())
    except ValueError:
        raise UnauthorizedError("无效的 X-Tenant-Id 格式")

    active_tenant = await db.scalar(
        select(Tenant.id).where(Tenant.id == tenant_id, Tenant.status == "active").limit(1)
    )
    if active_tenant is None:
        raise UnauthorizedError("目标租户不存在或已禁用")

    return InternalContext(
        tenant_id=tenant_id,
        actor_type="agent",
        actor_id=actor_id.strip() if actor_id and actor_id.strip() else None,
    )


InternalAgent = Annotated[InternalContext, Depends(get_internal_context)]
