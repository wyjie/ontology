"""
Agent 回答质量用户反馈（👍/👎 + 错因分类）Schema
"""
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

FeedbackCategory = Literal[
    "factual_error",
    "bad_citation",
    "missing_info",
    "approval_mismatch",
    "other",
]


class AgentFeedbackCreate(BaseModel):
    trace_id: str = Field(min_length=8, max_length=64, description="关联的全链路 X-Trace-Id")
    thread_id: str | None = Field(default=None, max_length=128, description="对话线程或流程运行 ID")
    score: Literal[-1, 1] = Field(description="1 表示有帮助（👍），-1 表示有问题（👎）")
    category: FeedbackCategory | None = Field(default=None, description="负反馈原因分类")
    comment: str | None = Field(default=None, max_length=1000, description="用户补充说明")
    user_id: uuid.UUID | None = Field(default=None, description="可选：反馈用户 ID")


class AgentFeedbackOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    user_id: uuid.UUID | None
    trace_id: str
    thread_id: str | None
    score: int
    category: str | None
    comment: str | None
    created_at: datetime
