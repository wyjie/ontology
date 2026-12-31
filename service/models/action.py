"""
本体受控写回动作（ActionType）数据模型（M3 Step 1）
"""
from typing import Any

from sqlalchemy import Boolean, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from core.db import Base
from models.base import TenantMixin, TimestampMixin, UUIDPkMixin


class ActionType(UUIDPkMixin, TenantMixin, TimestampMixin, Base):
    """
    本体动作类型定义表（元模型层的“动词”）
    声明式定义企业允许对本体执行的标准业务动作（入参 Schema、原子变更步骤、审批开关与可选外部回调），
    既给前端业务按钮调用，也自动暴露为 LangGraph Agent 的受控 Tool。
    """
    __tablename__ = "action_types"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_action_types_tenant_code"),
    )

    code: Mapped[str] = mapped_column(
        String(64),
        comment="动作类型唯一编码（租户内唯一，如 assign_house_agent、unlist_house）",
    )
    name: Mapped[str] = mapped_column(
        String(128),
        comment="展示名称（如：分配房源主责经纪人）",
    )
    description: Mapped[str | None] = mapped_column(
        Text,
        comment="业务说明（同时作为 DeepSeek / LangGraph Agent 的 Tool Description）",
    )
    target_object_type_codes: Mapped[list[str]] = mapped_column(
        JSONB,
        default=list,
        server_default=text("'[]'::jsonb"),
        comment="该动作关联的目标对象类型编码列表（便于 search_actions 按对象类型精确检索，创建/更新时未传可自动推导）",
    )
    input_schema: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        default=list,
        server_default=text("'[]'::jsonb"),
        comment="动作入参定义列表（格式与 ObjectType.properties_schema 一致，复用 PropertyDefinition）",
    )
    operations: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        default=list,
        server_default=text("'[]'::jsonb"),
        comment="执行动作时按顺序触发的一组声明式本体变更操作（create/update object、create/replace/delete link）",
    )
    require_approval: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        comment="Agent 提议执行时是否强制人工审批（供 LangGraph interrupt 判断）",
    )
    outbound_webhook_url: Mapped[str | None] = mapped_column(
        String(500),
        comment="可选：本体执行成功后异步 POST 通知外部业务系统的回调地址（如回写 ERP）",
    )
    status: Mapped[str] = mapped_column(
        String(16),
        default="active",
        comment="动作类型状态：active（启用）/ archived（归档停用）",
    )
