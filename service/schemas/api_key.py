"""
租户外部接入 API Key 请求与响应 Schema
"""
import uuid
from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

ApiKeyScope = Literal[
    "*",
    "ontology:read",
    "ontology:write",
    "knowledge:read",
    "knowledge:write",
    "media:write",
    "action:execute",
    "action:execute_approved",
    "webhook:invoke",
]


class ApiKeyCreate(BaseModel):
    """创建租户 API Key 入参（POST /api/api-keys）"""

    name: str = Field(
        min_length=1,
        max_length=128,
        description="密钥备注名（如：HR系统入职同步密钥）",
    )
    scopes: list[ApiKeyScope] = Field(
        default_factory=lambda: ["webhook:invoke"],
        min_length=1,
        description="授权范围列表，默认仅允许调用 Webhook；'*' 表示全权限",
    )
    expires_in_days: int | None = Field(
        default=None,
        ge=1,
        le=3650,
        description="有效天数（1~3650）；不传表示永不过期",
    )

    @model_validator(mode="after")
    def deduplicate_scopes(self) -> Self:
        # 保持顺序去重
        self.scopes = list(dict.fromkeys(self.scopes))
        return self


class ApiKeyOut(BaseModel):
    """API Key 列表/吊销响应出参（绝不暴露 key_hash 和明文密钥）"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    name: str
    key_prefix: str
    scopes: list[str]
    status: str
    expires_at: datetime | None
    last_used_at: datetime | None
    created_by: uuid.UUID | None
    created_at: datetime


class ApiKeyCreatedOut(ApiKeyOut):
    """仅在创建 API Key 时返回一次，包含唯一一次可见的明文密钥"""

    raw_key: str = Field(description="明文 API Key（仅本次展示，请立即妥善保存）")
