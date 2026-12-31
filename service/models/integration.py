"""
外部系统接入与 Webhook 触发器数据模型（M2）

包含 3 张表：
- ApiKey：租户级外部系统接入密钥（仅存 SHA-256 哈希，不存明文）
- WebhookTrigger：入站 Webhook 映射规则（原始 JSON -> 对象 Upsert + 自动建边）
- WebhookDelivery：入站 Webhook 调用日志（只追加不修改，便于联调排查与重放）
"""
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from core.db import Base
from models.base import TenantMixin, TimestampMixin, UUIDPkMixin


class ApiKey(UUIDPkMixin, TenantMixin, TimestampMixin, Base):
    """
    租户级外部接入 API Key 表
    用于 HR / ERP 等外部业务系统通过 X-API-Key 请求头鉴权并绑定到对应租户。
    """
    __tablename__ = "api_keys"

    name: Mapped[str] = mapped_column(
        String(128),
        comment="密钥备注名称（如：HR系统入职同步密钥）",
    )
    key_prefix: Mapped[str] = mapped_column(
        String(20),
        comment="明文密钥前 12 位前缀（如 ont_8f3a1c2d），仅用于列表辨识",
    )
    key_hash: Mapped[str] = mapped_column(
        String(64),
        unique=True,
        comment="密钥的 SHA-256 十六进制哈希（全局唯一索引，收到 X-API-Key 时据此毫秒级定位）",
    )
    scopes: Mapped[list[str]] = mapped_column(
        JSONB,
        default=list,
        server_default=text("'[]'::jsonb"),
        comment="权限范围列表（如 ['webhook:invoke']、['ontology:write']、['*']）",
    )
    status: Mapped[str] = mapped_column(
        String(16),
        default="active",
        comment="密钥状态：active（启用）/ revoked（已吊销）",
    )
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        comment="可选过期时间（带时区）；NULL 表示永不过期",
    )
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        comment="最近一次调用时间（带时区）",
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        index=True,
        comment="创建该密钥的租户管理员用户 ID（删除用户时置空）",
    )


class WebhookTrigger(UUIDPkMixin, TenantMixin, TimestampMixin, Base):
    """
    入站 Webhook 映射触发器配置表
    定义外部系统推送原始 JSON 时，如何提取 external_id、映射实体属性并自动建立实体间关系。
    """
    __tablename__ = "webhook_triggers"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_webhook_triggers_tenant_code"),
    )

    code: Mapped[str] = mapped_column(
        String(64),
        comment="租户内唯一触发器编码（也是外部调用路径 /api/hooks/{code} 中的标识）",
    )
    name: Mapped[str] = mapped_column(
        String(128),
        comment="触发器展示名称（如：HR 员工入职同步）",
    )
    description: Mapped[str | None] = mapped_column(
        Text,
        comment="触发器用途与上游报文说明",
    )
    target_object_type_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("object_types.id", ondelete="RESTRICT"),
        index=True,
        comment="映射写入的目标对象类型 ID（关联 object_types.id）",
    )
    external_id_path: Mapped[str] = mapped_column(
        String(128),
        comment="从上游 JSON 提取 external_id 的点号路径（如 emp_no 或 data.employee.id）",
    )
    field_mappings: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        default=list,
        server_default=text("'[]'::jsonb"),
        comment="字段映射规则列表：[{source, target, value_map?, default?, required?}]",
    )
    link_rules: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        default=list,
        server_default=text("'[]'::jsonb"),
        comment="自动建边规则列表：[{link_type_code, direction, peer_object_type_code, peer_external_id_path, ignore_missing_peer?}]",
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        comment="是否启用该触发器（停用后外部调用将直接被拒绝）",
    )


class WebhookDelivery(UUIDPkMixin, TenantMixin, Base):
    """
    入站 Webhook 调用日志表（只追加、不修改）
    记录每次外部 Webhook 推送的原始报文、映射结果、失败原因与耗时，用于联调排查与重放。
    注意：trigger_id / api_key_id 不加外键，避免删除规则或密钥时阻塞或丢失历史日志。
    """
    __tablename__ = "webhook_deliveries"
    __table_args__ = (
        Index("ix_webhook_deliveries_tenant_created", "tenant_id", "created_at"),
        Index(
            "ix_webhook_deliveries_tenant_trigger",
            "tenant_id",
            "trigger_id",
            "created_at",
        ),
    )

    trigger_id: Mapped[uuid.UUID | None] = mapped_column(
        comment="命中的触发器 ID（无外键约束，删规则不丢历史调用日志）",
    )
    trigger_code: Mapped[str] = mapped_column(
        String(64),
        comment="本次调用的触发器编码",
    )
    api_key_id: Mapped[uuid.UUID | None] = mapped_column(
        comment="本次调用所使用的 API Key ID（无外键约束）",
    )
    status: Mapped[str] = mapped_column(
        String(16),
        comment="处理结果状态：success（成功）/ failed（失败）",
    )
    request_payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        comment="外部系统推送的原始 JSON 请求体",
    )
    mapped_result: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        comment="映射提取并执行后的结果摘要（external_id、object_id、created、link_ids 等）",
    )
    error_message: Mapped[str | None] = mapped_column(
        Text,
        comment="失败时的错误详情（成功时为 NULL）",
    )
    duration_ms: Mapped[int] = mapped_column(
        Integer,
        default=0,
        comment="本次 Webhook 处理耗时（毫秒）",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        comment="调用接收时间（带时区）",
    )
