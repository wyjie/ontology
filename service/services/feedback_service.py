"""
Agent 用户反馈持久化与 Langfuse Score 上报服务
"""
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.observability import record_langfuse_score
from models.feedback import AgentFeedback
from schemas.feedback import AgentFeedbackCreate


async def create_feedback(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    data: AgentFeedbackCreate,
    *,
    actor_user_id: uuid.UUID | None = None,
) -> AgentFeedback:
    resolved_uid = data.user_id or actor_user_id
    fb = AgentFeedback(
        tenant_id=tenant_id,
        user_id=resolved_uid,
        trace_id=data.trace_id.strip(),
        thread_id=data.thread_id.strip() if data.thread_id else None,
        score=int(data.score),
        category=data.category,
        comment=data.comment.strip() if data.comment else None,
    )
    db.add(fb)
    await db.commit()
    await db.refresh(fb)

    # 同步上报 Langfuse User Feedback Score（容错，不影响主流程）
    record_langfuse_score(
        trace_id=fb.trace_id,
        name="user_feedback",
        value=float(fb.score),
        data_type="NUMERIC",
        comment=(
            f"[{fb.category}] {fb.comment or ''}".strip()
            if fb.category
            else fb.comment
        ),
        metadata={
            "tenant_id": str(tenant_id),
            "thread_id": fb.thread_id,
            "category": fb.category,
            "feedback_id": str(fb.id),
        },
    )
    return fb


async def list_feedbacks(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    *,
    limit: int = 50,
) -> list[AgentFeedback]:
    return list(
        await db.scalars(
            select(AgentFeedback)
            .where(AgentFeedback.tenant_id == tenant_id)
            .order_by(AgentFeedback.created_at.desc())
            .limit(limit)
        )
    )
