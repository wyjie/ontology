"""
agent-runtime 请求与响应 Schema
"""
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

ApprovalDecision = Literal["approve", "reject"]
FeedbackCategory = Literal[
    "factual_error",
    "bad_citation",
    "missing_info",
    "approval_mismatch",
    "other",
]


class ChatRequest(BaseModel):
    """本体自主 Agent Harness 对话入参"""

    message: str = Field(min_length=1, max_length=4000, description="用户提问或业务指令")
    thread_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        description="会话 ID（多轮对话传同一个 thread_id 自动继承记忆；不传则自动新建）",
    )
    allow_actions: bool = Field(
        default=True,
        description="是否允许 Agent 提议/执行租户已启用的 ActionType 写回动作",
    )
    custom_instructions: str | None = Field(
        default=None,
        max_length=2000,
        description="可选：追加给 Agent 的临时业务指示",
    )


class ApprovalResumeRequest(BaseModel):
    """人工审批恢复入参（对话与画布流程通用）"""

    decision: ApprovalDecision = Field(description="审批决议：approve（批准）或 reject（拒绝）")
    edited_params: dict[str, Any] | None = Field(
        default=None,
        description="可选：批准时对原动作参数进行微调覆盖（如修改备注或改派目标人）",
    )
    comment: str | None = Field(
        default=None,
        max_length=1000,
        description="审批意见或拒绝理由（拒绝时会回传给 Agent 告知用户）",
    )


class ChatResponseOut(BaseModel):
    """非流式对话/恢复响应"""

    thread_id: str
    trace_id: str | None = None
    status: Literal["completed", "waiting_approval"]
    answer: str
    pending_approval: dict[str, Any] | None = None
    tool_steps: list[dict[str, Any]] = Field(default_factory=list)


class FeedbackCreateRequest(BaseModel):
    """用户对 Agent 回答质量的点踩/点赞反馈入参（POST /api/chat/feedback）"""

    trace_id: str = Field(min_length=8, max_length=64, description="该轮回答关联的全链路 trace_id")
    thread_id: str | None = Field(default=None, max_length=128, description="可选：会话 thread_id")
    score: Literal[-1, 1] = Field(description="1=有帮助(👍)，-1=有问题(👎)")
    category: FeedbackCategory | None = Field(default=None, description="可选：负反馈错因分类")
    comment: str | None = Field(default=None, max_length=1000, description="可选：文字补充说明")


class FeedbackOut(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    user_id: uuid.UUID | None = None
    trace_id: str
    thread_id: str | None = None
    score: int
    category: str | None = None
    comment: str | None = None
    created_at: datetime


class WorkflowRunRequest(BaseModel):
    """手动触发已发布画布流程入参"""

    input_data: dict[str, Any] = Field(
        default_factory=dict,
        description="传给画布 start 节点的启动参数字典",
    )


class InternalTriggerFireRequest(BaseModel):
    """ontology-service 本体事件自动触发流程的内部入参"""

    workflow_id: uuid.UUID
    trigger_id: uuid.UUID
    input_data: dict[str, Any] = Field(default_factory=dict)
    trigger_depth: int = Field(default=0, ge=0, le=50)
    trigger_chain: list[str] = Field(default_factory=list)


class InternalTriggerAcceptedOut(BaseModel):
    accepted: bool = True
    workflow_id: uuid.UUID
    trigger_id: uuid.UUID
