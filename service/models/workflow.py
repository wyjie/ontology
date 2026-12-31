"""
可视化流程编排与运行记录数据模型（M3 Step 2）

包含 4 张表（全部归属 service/ 管理，agent-runtime 通过 /api/internal/* 桥接访问）：
- Workflow：流程主表（含当前可编辑草稿画布 JSON 与当前发布版本指针）
- WorkflowVersion：发布时冻结的不可变画布版本快照（防编辑草稿影响运行中/审批中的实例）
- WorkflowTrigger：本体事件订阅规则（如 employee.status 变为 active 自动触发流程）
- WorkflowRun：流程运行实例记录（关联 LangGraph thread_id、人工审批待办载荷与节点执行轨迹）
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


class Workflow(UUIDPkMixin, TenantMixin, TimestampMixin, Base):
    """
    Agent 编排流程主表
    每个租户可定义多条可视化 LangGraph 流程，草稿画布随时编辑，发布后生成不可变 WorkflowVersion。
    """
    __tablename__ = "workflows"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_workflows_tenant_code"),
    )

    code: Mapped[str] = mapped_column(
        String(64),
        comment="租户内唯一流程编码（如 house_recommend_agent、employee_onboard_guide）",
    )
    name: Mapped[str] = mapped_column(
        String(128),
        comment="流程展示名称",
    )
    description: Mapped[str | None] = mapped_column(
        Text,
        comment="流程业务说明",
    )
    draft_graph: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        default=dict,
        server_default=text("'{}'::jsonb"),
        comment="当前草稿画布 JSON（包含 nodes 和 edges，前端画布随时保存）",
    )
    published_version_id: Mapped[uuid.UUID | None] = mapped_column(
        index=True,
        comment="当前线上生效的 WorkflowVersion ID（无循环外键，发布时更新）",
    )
    status: Mapped[str] = mapped_column(
        String(16),
        default="draft",
        comment="流程状态：draft（草稿未发布）/ published（已发布）/ archived（已归档）",
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        index=True,
        comment="创建该流程的管理员用户 ID",
    )


class WorkflowVersion(UUIDPkMixin, TenantMixin, Base):
    """
    流程发布版本快照表（只追加、不可变）
    每次点击发布都会校验画布合法性并冻结一份 graph_json，确保正在等待人工审批的流程恢复时结构不变。
    """
    __tablename__ = "workflow_versions"
    __table_args__ = (
        UniqueConstraint("workflow_id", "version_no", name="uq_workflow_versions_wf_ver"),
    )

    workflow_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workflows.id", ondelete="CASCADE"),
        index=True,
        comment="所属流程 ID（关联 workflows.id）",
    )
    version_no: Mapped[int] = mapped_column(
        Integer,
        comment="单流程内递增版本号（1, 2, 3...）",
    )
    graph_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        comment="发布时刻冻结的不可变画布 JSON（含 nodes 与 edges），供 agent-runtime 编译为 StateGraph",
    )
    changelog: Mapped[str | None] = mapped_column(
        Text,
        comment="本次发布说明",
    )
    published_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        comment="发布人用户 ID",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        comment="版本发布时间（带时区）",
    )


class WorkflowTrigger(UUIDPkMixin, TenantMixin, TimestampMixin, Base):
    """
    本体事件驱动触发器表
    定义当某类本体事件发生（如 employee 状态变为 active）且满足过滤条件时，自动触发对应已发布流程。
    """
    __tablename__ = "workflow_triggers"
    __table_args__ = (
        Index("ix_workflow_triggers_tenant_event", "tenant_id", "event_type", "enabled"),
    )

    workflow_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workflows.id", ondelete="CASCADE"),
        index=True,
        comment="命中后要触发的流程 ID（关联 workflows.id）",
    )
    name: Mapped[str] = mapped_column(
        String(128),
        comment="触发规则名称（如：新员工转正自动推送带看清单）",
    )
    event_type: Mapped[str] = mapped_column(
        String(64),
        comment="订阅的本体事件类型：object.created / object.updated / object.state_changed / link.created / action.executed",
    )
    object_type_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("object_types.id", ondelete="RESTRICT"),
        index=True,
        comment="可选：仅监听指定对象类型的事件（如 employee）；为空表示不限类型",
    )
    filter_condition: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        comment="可选事件过滤条件（如 {'to_state': 'active'} 或 {'from_state': 'signing', 'to_state': 'active'}）",
    )
    input_mapping: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        default=dict,
        server_default=text("'{}'::jsonb"),
        comment="事件数据 -> 流程启动入参的模板映射（如 {'employee_id': '{{object_id}}'}）",
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        comment="是否启用该事件触发规则",
    )
    ignore_agent_events: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        comment="是否默认忽略由 Agent/Workflow 自身产生的变更事件，防止无心配置死循环",
    )


class WorkflowRun(UUIDPkMixin, TenantMixin, TimestampMixin, Base):
    """
    流程运行实例记录表
    保存每次运行的 LangGraph thread_id、输入输出、人工审批待办载荷（pending_approval）与节点执行轨迹。
    """
    __tablename__ = "workflow_runs"
    __table_args__ = (
        Index("ix_workflow_runs_tenant_created", "tenant_id", "created_at"),
        Index("ix_workflow_runs_tenant_status", "tenant_id", "status", "created_at"),
        Index("ix_workflow_runs_workflow_created", "workflow_id", "created_at"),
    )

    workflow_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workflows.id", ondelete="CASCADE"),
        index=True,
        comment="所属流程 ID",
    )
    workflow_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workflow_versions.id", ondelete="RESTRICT"),
        index=True,
        comment="本次运行绑定的冻结发布版本 ID",
    )
    thread_id: Mapped[str] = mapped_column(
        String(128),
        unique=True,
        comment="对应 agent-runtime LangGraph Checkpointer 的 thread_id，用于 interrupt 后精准恢复",
    )
    trigger_type: Mapped[str] = mapped_column(
        String(16),
        comment="触发方式：manual（手动/对话）/ event（本体事件自动触发）/ api",
    )
    triggered_by: Mapped[str | None] = mapped_column(
        String(128),
        comment="触发者标识（user_id / workflow_trigger_id / api_key_id）",
    )
    status: Mapped[str] = mapped_column(
        String(24),
        default="running",
        comment="运行状态：running / waiting_approval / completed / failed / rejected",
    )
    input_data: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        default=dict,
        server_default=text("'{}'::jsonb"),
        comment="流程启动入参（如用户提问或事件映射参数）",
    )
    output_data: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        comment="流程最终输出结果",
    )
    pending_approval: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        comment="当 status='waiting_approval' 时保存挂起节点及待审批 Action 预览，供前端弹窗展示",
    )
    node_traces: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        default=list,
        server_default=text("'[]'::jsonb"),
        comment="已执行节点轨迹列表（node_id、type、status、duration_ms、output_summary）",
    )
    error_message: Mapped[str | None] = mapped_column(
        Text,
        comment="失败时的错误详情",
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        comment="运行开始时间（带时区）",
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        comment="运行结束时间（带时区）",
    )
