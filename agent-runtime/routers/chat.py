"""
开箱即用本体 Agent Harness 对话、审批恢复与回答质量反馈接口（支持普通 JSON 与 SSE 全事件流）
"""
import uuid

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from langchain_core.messages import HumanMessage
from langgraph.types import Command

from core.auth import CurrentUser
from core.exception_handler import ApiResponse, ok
from core.ontology_client import ontology_client
from core.tracing import generate_trace_id, get_trace_id
from engine import runner
from schemas.runtime import (
    ApprovalResumeRequest,
    ChatRequest,
    ChatResponseOut,
    FeedbackCreateRequest,
    FeedbackOut,
)

router = APIRouter(prefix="/api/chat", tags=["本体自主 Agent 对话 (Harness)"])


@router.post("", response_model=ApiResponse[ChatResponseOut], summary="本体 Agent 对话（JSON）")
async def chat(body: ChatRequest, user: CurrentUser):
    result = await runner.run_chat(
        tenant_id=user.tenant_id,
        user_id=user.user_id,
        message=body.message,
        thread_id=body.thread_id,
        allow_actions=body.allow_actions,
        custom_instructions=body.custom_instructions,
    )
    return ok(ChatResponseOut(**result))


@router.post("/stream", summary="本体 Agent 对话（SSE 流式：token/tool_call/tool_result/approval_required/done）")
async def chat_stream(body: ChatRequest, user: CurrentUser):
    raw_tid = body.thread_id or uuid.uuid4().hex
    trace_id = get_trace_id() or generate_trace_id()
    gen = runner.stream_chat(
        tenant_id=user.tenant_id,
        user_id=user.user_id,
        input_payload={"messages": [HumanMessage(content=body.message)]},
        raw_thread_id=raw_tid,
        allow_actions=body.allow_actions,
        custom_instructions=body.custom_instructions,
        trace_id=trace_id,
        input_summary={"message": body.message},
    )
    return StreamingResponse(
        gen,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "X-Trace-Id": trace_id,
        },
    )


@router.post(
    "/{thread_id}/resume",
    response_model=ApiResponse[ChatResponseOut],
    summary="审批并恢复挂起中的对话会话（JSON）",
)
async def resume_chat(thread_id: str, body: ApprovalResumeRequest, user: CurrentUser):
    result = await runner.resume_chat(
        tenant_id=user.tenant_id,
        user_id=user.user_id,
        thread_id=thread_id,
        decision=body.decision,
        edited_params=body.edited_params,
        comment=body.comment,
    )
    return ok(ChatResponseOut(**result))


@router.post(
    "/{thread_id}/resume/stream",
    summary="审批并恢复挂起中的对话会话（SSE 流式）",
)
async def resume_chat_stream(thread_id: str, body: ApprovalResumeRequest, user: CurrentUser):
    trace_id = get_trace_id() or generate_trace_id()
    gen = runner.stream_chat(
        tenant_id=user.tenant_id,
        user_id=user.user_id,
        input_payload=Command(
            resume={
                "decision": body.decision,
                "edited_params": body.edited_params,
                "comment": body.comment,
            }
        ),
        raw_thread_id=thread_id,
        allow_actions=True,
        trace_id=trace_id,
        input_summary={
            "decision": body.decision,
            "edited_params": body.edited_params,
            "comment": body.comment,
        },
    )
    return StreamingResponse(
        gen,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "X-Trace-Id": trace_id,
        },
    )


@router.post(
    "/feedback",
    response_model=ApiResponse[FeedbackOut],
    summary="提交用户对 Agent 回答的点赞/点踩反馈（落库 PG 并同步写入 Langfuse Score）",
)
async def submit_feedback(body: FeedbackCreateRequest, user: CurrentUser):
    res = await ontology_client.create_feedback(
        user.tenant_id,
        {
            "trace_id": body.trace_id,
            "thread_id": body.thread_id,
            "score": body.score,
            "category": body.category,
            "comment": body.comment,
            "user_id": str(user.user_id),
        },
        actor_id=str(user.user_id),
    )
    return ok(FeedbackOut(**res))
