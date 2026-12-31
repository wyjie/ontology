from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from core.db import Base
from models.base import TimestampMixin, UUIDPkMixin


class Tenant(UUIDPkMixin, TimestampMixin, Base):
    __tablename__ = "tenants"

    code: Mapped[str] = mapped_column(String(64), unique=True)  # 登录时用的租户标识
    name: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16), default="active")  # active / disabled
