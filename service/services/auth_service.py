from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.security import verify_password
from models import Tenant, User


async def authenticate(db: AsyncSession, tenant_code: str, username: str, password: str) -> User | None:
    """
    校验 租户编码 + 用户名 + 密码, 成功返回用户, 失败返回 None
    所有失败原因统一返回 None, 不向外透露是哪一项错了
    """
    stmt = (
        select(User)
        .join(Tenant, Tenant.id == User.tenant_id)
        .where(Tenant.code == tenant_code, User.username == username)
        .add_columns(Tenant.status)  # 顺便查出租户状态, 结果行是 (User, tenant_status)
    )
    row = (await db.execute(stmt)).first()

    if row is None:
        verify_password(password, None)  # 保持耗时一致
        return None

    user, tenant_status = row
    if not verify_password(password, user.password_hash):
        return None
    if user.status != "active" or tenant_status != "active":
        return None

    user.last_login_at = datetime.now(timezone.utc)
    await db.commit()
    return user
