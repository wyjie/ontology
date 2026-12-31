"""
租户外部接入 API Key 业务逻辑
"""
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.exceptions import NotFoundError
from core.security import generate_api_key
from models.integration import ApiKey
from schemas.api_key import ApiKeyCreate


async def create_api_key(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        created_by: uuid.UUID,
        data: ApiKeyCreate,
) -> tuple[ApiKey, str]:
    """
    为当前租户签发新的 API Key。
    返回 (api_key, raw_key)：数据库仅保存 SHA-256 哈希，明文仅返回给调用方一次。
    """
    raw_key, key_prefix, key_hash = generate_api_key()
    expires_at = (
        datetime.now(timezone.utc) + timedelta(days=data.expires_in_days)
        if data.expires_in_days is not None
        else None
    )

    api_key = ApiKey(
        tenant_id=tenant_id,
        name=data.name.strip(),
        key_prefix=key_prefix,
        key_hash=key_hash,
        scopes=list(data.scopes),
        status="active",
        expires_at=expires_at,
        created_by=created_by,
    )
    db.add(api_key)
    await db.commit()
    await db.refresh(api_key)
    return api_key, raw_key


async def list_api_keys(
        db: AsyncSession,
        tenant_id: uuid.UUID,
) -> list[ApiKey]:
    """查询当前租户下的全部 API Key（按创建时间倒序）"""
    stmt = (
        select(ApiKey)
        .where(ApiKey.tenant_id == tenant_id)
        .order_by(ApiKey.created_at.desc())
    )
    return list(await db.scalars(stmt))


async def revoke_api_key(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        api_key_id: uuid.UUID,
) -> ApiKey:
    """吊销指定 API Key（保留记录用于审计追溯，不物理删除）"""
    api_key: ApiKey | None = await db.scalar(
        select(ApiKey).where(
            ApiKey.tenant_id == tenant_id,
            ApiKey.id == api_key_id,
        )
    )
    if api_key is None:
        raise NotFoundError("API Key 不存在")

    if api_key.status != "revoked":
        api_key.status = "revoked"
        await db.commit()
        await db.refresh(api_key)

    return api_key
