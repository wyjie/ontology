"""
Agent 对话用户显式反馈表（与 Langfuse Score 双写兜底，便于离线沉淀 Bad Case）
"""
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Index, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from core.db import Base
from models.base import TenantMixin, UUIDPkMixin


class AgentFeedback(UUIDPkMixin, TenantMixin, Base):
    __tablename__ = "agent_feedbacks"
    __table_args__ = (
        Index("ix_agent_feedbacks_tenant_created", "tenant_id", "created_at"),
        Index("ix_agent_feedbacks_trace", "tenant_id", "trace_id"),
    )

    user_id: Mapped[uuid.UUID | None] = mapped_column(
        nullable=True,
        comment="提交反馈的用户 ID",
    )
    trace_id: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        comment="关联的全链路 32 位 hex trace_id",
    )
    thread_id: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
        comment="关联的对话会话 ID",
    )
    # +1（点赞）或 -1（点踩）
    score: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        comment="反馈评分：1 表示有帮助，-1 表示有问题",
    )
    # hallucination / wrong_citation / missing_info / approval_mismatch / other
    category: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        comment="问题分类标签（点踩时可选）",
    )
    comment: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="用户补充说明",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
