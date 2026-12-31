from datetime import datetime

from sqlalchemy import DateTime, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from core.db import Base
from models.base import TenantMixin, TimestampMixin, UUIDPkMixin


class User(UUIDPkMixin, TimestampMixin, TenantMixin, Base):
    __tablename__ = 'users'
    # 用户名只要求在租户内唯一（tenant_id + username）
    # JWT 里同时放 user_id 和 tenant_id，后续接口都从 token 里取 tenant_id，不信任前端传来的值。
    __table_args__ = (UniqueConstraint("tenant_id", "username", name="uq_users_tenant_username"),)

    username: Mapped[str] = mapped_column(String(64))
    password_hash: Mapped[str] = mapped_column(String(255))
    nickname: Mapped[str | None] = mapped_column(String(64))
    email: Mapped[str | None] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16), default="member")  # admin / member
    status: Mapped[str] = mapped_column(String(16), default="active")  # active / disabled
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
