"""
统一运行调度器与 SSE 全事件流适配器：
- 自主本体 Agent Harness（对话 + 多轮记忆 + 审批挂起/恢复 + SSE 流式 + Langfuse 全链路观测）
- 可视化画布 Workflow（版本加载 + 运行登记 + 原子审批抢占 + 节点轨迹上报 + 触发深度防环 + SSE 流式）
"""
import json
import logging
import time
import uuid
from collections.abc import AsyncGenerator
from typing import Any

from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, ToolMessage
from langgraph.types import Command

from core.checkpointer import get_checkpointer
from core.config import settings
from core.exceptions import BadRequestError
from core.observability import trace_agent_execution
from core.ontology_client import ontology_client
from core.tracing import (
    generate_trace_id,
    get_trace_id,
    get_trigger_chain,
    get_trigger_depth,
    trace_id_var,
)
from engine.agent_harness import build_agent_harness
from engine.graph_compiler import WorkflowState, compile_workflow_graph

logger = logging.getLogger(__name__)


def _tenant_chat_thread_id(tenant_id: uuid.UUID, raw_thread_id: str) -> str:
    """强制拼入 tenant_id 前缀，彻底杜绝跨租户猜测 thread_id 读取或恢复他人会话"""
    return f"tenant:{tenant_id}:chat:{raw_thread_id}"


def format_sse(event: str, data: dict[str, Any]) -> str:
    payload = json.dumps(data, ensure_ascii=False, default=str)
    return f"event: {event}\ndata: {payload}\n\n"


def _extract_interrupts(snapshot: Any) -> list[dict[str, Any]]:
    """从 LangGraph StateSnapshot 中提取当前挂起的人工审批中断载荷"""
    interrupts: list[dict[str, Any]] = []
    for task in getattr(snapshot, "tasks", ()) or ():
        for intr in getattr(task, "interrupts", ()) or ():
            val = getattr(intr, "value", intr)
            interrupts.append(val if isinstance(val, dict) else {"payload": val})
    return interrupts


def _extract_last_ai_answer(messages: list[Any]) -> str:
    for msg in reversed(messages):
        if isinstance(msg, AIMessage) and msg.content:
            return msg.content if isinstance(msg.content, str) else str(msg.content)
    return ""


def _extract_knowledge_citations(tool_name: str | None, raw_content: str) -> list[dict[str, Any]]:
    """从 search_knowledge 工具原始 JSON 输出中提取无损文档溯源角标元数据"""
    if tool_name != "search_knowledge":
        return []
    try:
        parsed = json.loads(raw_content)
    except Exception:
        return []
    if not isinstance(parsed, dict):
        return []
    hits = parsed.get("hits")
    if not isinstance(hits, list):
        return []
    citations: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    for h in hits:
        if not isinstance(h, dict) or not h.get("document_id"):
            continue
        doc_id = str(h["document_id"])
        chunk_idx = int(h.get("chunk_index") or 0)
        key = (doc_id, chunk_idx)
        if key in seen:
            continue
        seen.add(key)
        citations.append(
            {
                "document_id": doc_id,
                "document_title": h.get("document_title") or "未命名文档",
                "doc_type": h.get("doc_type") or "other",
                "section_title": h.get("section_title"),
                "page_no": h.get("page_no"),
                "chunk_index": chunk_idx,
                "score": h.get("score"),
                "matched_channels": h.get("matched_channels") or [],
            }
        )
    return citations[:12]


def _extract_tool_history(messages: list[Any]) -> list[dict[str, Any]]:
    """提取最后一轮用户消息之后的工具调用摘要，供非流式响应返回"""
    last_human_idx = -1
    for i, m in enumerate(messages):
        if isinstance(m, HumanMessage):
            last_human_idx = i
    recent = messages[last_human_idx + 1 :] if last_human_idx >= 0 else messages
    calls: list[dict[str, Any]] = []
    for m in recent:
        if isinstance(m, AIMessage) and getattr(m, "tool_calls", None):
            for tc in m.tool_calls:
                calls.append({"type": "tool_call", "name": tc.get("name"), "args": tc.get("args")})
        elif isinstance(m, ToolMessage):
            content = m.content if isinstance(m.content, str) else str(m.content)
            item: dict[str, Any] = {
                "type": "tool_result",
                "name": m.name,
                "output_preview": content[:500],
                "output": content[:8000],
            }
            citations = _extract_knowledge_citations(m.name, content)
            if citations:
                item["citations"] = citations
            calls.append(item)
    return calls


# ---------------------------------------------------------------------------
# 1. 开箱即用本体 Agent Harness（对话与审批恢复）
# ---------------------------------------------------------------------------


async def run_chat(
        *,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        message: str,
        thread_id: str | None = None,
        allow_actions: bool = True,
        custom_instructions: str | None = None,
) -> dict[str, Any]:
    raw_tid = thread_id or uuid.uuid4().hex
    scoped_tid = _tenant_chat_thread_id(tenant_id, raw_tid)
    trace_id = get_trace_id() or generate_trace_id()

    with trace_agent_execution(
        "agent_chat",
        trace_id=trace_id,
        tenant_id=str(tenant_id),
        user_id=str(user_id),
        session_id=scoped_tid,
        tags=["chat", f"action_mode:{settings.action_tool_mode}"],
        input_data={"message": message, "allow_actions": allow_actions},
    ) as tr:
        try:
            schema_ctx = await ontology_client.get_ontology_schema(tenant_id)
            compiled = build_agent_harness(
                client=ontology_client,
                tenant_id=tenant_id,
                schema_ctx=schema_ctx,
                checkpointer=get_checkpointer(),
                actor_id=f"chat:{raw_tid}:user:{user_id}",
                allow_actions=allow_actions,
                custom_instructions=custom_instructions,
            )
            config: dict[str, Any] = {
                "configurable": {"thread_id": scoped_tid},
                "recursion_limit": settings.agent_max_steps * 2 + 2,
            }
            if tr.callbacks:
                config["callbacks"] = tr.callbacks

            await compiled.ainvoke({"messages": [HumanMessage(content=message)]}, config=config)
            snapshot = await compiled.aget_state(config)
            interrupts = _extract_interrupts(snapshot)
            msgs = (snapshot.values or {}).get("messages") or []

            if interrupts:
                out = {
                    "thread_id": raw_tid,
                    "trace_id": tr.trace_id,
                    "status": "waiting_approval",
                    "answer": "",
                    "pending_approval": interrupts[0],
                    "tool_steps": _extract_tool_history(msgs),
                }
                tr.set_output({"status": "waiting_approval", "pending_approval": interrupts[0]})
                return out

            answer = _extract_last_ai_answer(msgs)
            tool_steps = _extract_tool_history(msgs)
            out = {
                "thread_id": raw_tid,
                "trace_id": tr.trace_id,
                "status": "completed",
                "answer": answer,
                "pending_approval": None,
                "tool_steps": tool_steps,
            }
            tr.set_output({"status": "completed", "answer": answer[:2000], "tool_count": len(tool_steps)})
            return out
        except Exception as exc:
            tr.set_error(str(exc))
            raise


async def resume_chat(
        *,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        thread_id: str,
        decision: str,
        edited_params: dict[str, Any] | None = None,
        comment: str | None = None,
) -> dict[str, Any]:
    scoped_tid = _tenant_chat_thread_id(tenant_id, thread_id)
    trace_id = get_trace_id() or generate_trace_id()

    with trace_agent_execution(
        "agent_chat_resume",
        trace_id=trace_id,
        tenant_id=str(tenant_id),
        user_id=str(user_id),
        session_id=scoped_tid,
        tags=["chat_resume", f"decision:{decision}"],
        input_data={
            "decision": decision,
            "edited_params": edited_params,
            "comment": comment,
        },
    ) as tr:
        try:
            schema_ctx = await ontology_client.get_ontology_schema(tenant_id)
            compiled = build_agent_harness(
                client=ontology_client,
                tenant_id=tenant_id,
                schema_ctx=schema_ctx,
                checkpointer=get_checkpointer(),
                actor_id=f"chat:{thread_id}:user:{user_id}",
                allow_actions=True,
            )
            config: dict[str, Any] = {
                "configurable": {"thread_id": scoped_tid},
                "recursion_limit": settings.agent_max_steps * 2 + 2,
            }
            if tr.callbacks:
                config["callbacks"] = tr.callbacks

            before = await compiled.aget_state(config)
            if not _extract_interrupts(before):
                raise BadRequestError("当前会话没有待审批的中断任务")

            await compiled.ainvoke(
                Command(
                    resume={
                        "decision": decision,
                        "edited_params": edited_params,
                        "comment": comment,
                    }
                ),
                config=config,
            )
            snapshot = await compiled.aget_state(config)
            interrupts = _extract_interrupts(snapshot)
            msgs = (snapshot.values or {}).get("messages") or []

            if interrupts:
                out = {
                    "thread_id": thread_id,
                    "trace_id": tr.trace_id,
                    "status": "waiting_approval",
                    "answer": "",
                    "pending_approval": interrupts[0],
                    "tool_steps": _extract_tool_history(msgs),
                }
                tr.set_output({"status": "waiting_approval", "pending_approval": interrupts[0]})
                return out

            answer = _extract_last_ai_answer(msgs)
            out = {
                "thread_id": thread_id,
                "trace_id": tr.trace_id,
                "status": "completed",
                "answer": answer,
                "pending_approval": None,
                "tool_steps": _extract_tool_history(msgs),
            }
            tr.set_output({"status": "completed", "answer": answer[:2000]})
            return out
        except Exception as exc:
            tr.set_error(str(exc))
            raise


async def stream_chat(
        *,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        input_payload: Any,
        raw_thread_id: str,
        allow_actions: bool = True,
        custom_instructions: str | None = None,
        trace_id: str | None = None,
        input_summary: dict[str, Any] | None = None,
) -> AsyncGenerator[str, None]:
    """
    对话与审批恢复共用的 SSE 流式生成器：
    推送事件：token / tool_call / tool_result / approval_required / done / error
    注意：在生成器内部打开 trace_agent_execution，确保流式输出结束前 Span 始终保持打开。
    """
    scoped_tid = _tenant_chat_thread_id(tenant_id, raw_thread_id)
    resolved_tid = trace_id or get_trace_id() or generate_trace_id()
    is_resume = isinstance(input_payload, Command)
    tok_tid = trace_id_var.set(resolved_tid)
    t_start = time.perf_counter()
    first_token_recorded = False

    try:
        with trace_agent_execution(
            "agent_chat_resume_stream" if is_resume else "agent_chat_stream",
            trace_id=resolved_tid,
            tenant_id=str(tenant_id),
            user_id=str(user_id),
            session_id=scoped_tid,
            tags=[
                "chat_stream",
                "resume" if is_resume else "turn",
                f"action_mode:{settings.action_tool_mode}",
            ],
            input_data=input_summary or {"is_resume": is_resume},
        ) as tr:
            try:
                schema_ctx = await ontology_client.get_ontology_schema(tenant_id)
                compiled = build_agent_harness(
                    client=ontology_client,
                    tenant_id=tenant_id,
                    schema_ctx=schema_ctx,
                    checkpointer=get_checkpointer(),
                    actor_id=f"chat:{raw_thread_id}:user:{user_id}",
                    allow_actions=allow_actions,
                    custom_instructions=custom_instructions,
                )
                config: dict[str, Any] = {
                    "configurable": {"thread_id": scoped_tid},
                    "recursion_limit": settings.agent_max_steps * 2 + 2,
                }
                if tr.callbacks:
                    config["callbacks"] = tr.callbacks

                if is_resume:
                    before = await compiled.aget_state(config)
                    if not _extract_interrupts(before):
                        tr.set_error("当前会话没有待审批的中断任务")
                        yield format_sse(
                            "error",
                            {
                                "thread_id": raw_thread_id,
                                "trace_id": tr.trace_id,
                                "message": "当前会话没有待审批的中断任务",
                            },
                        )
                        return

                async for mode, chunk in compiled.astream(
                    input_payload,
                    config=config,
                    stream_mode=["messages", "updates"],
                ):
                    if mode == "messages":
                        msg_chunk, _meta = chunk
                        if isinstance(msg_chunk, AIMessageChunk) and msg_chunk.content:
                            if not first_token_recorded:
                                first_token_recorded = True
                                tr.record_ttft(int((time.perf_counter() - t_start) * 1000))
                            yield format_sse(
                                "token",
                                {
                                    "thread_id": raw_thread_id,
                                    "delta": str(msg_chunk.content),
                                },
                            )
                    elif mode == "updates" and isinstance(chunk, dict):
                        if "__interrupt__" in chunk:
                            continue
                        for node_name, update_val in chunk.items():
                            if not isinstance(update_val, dict):
                                continue
                            for m in update_val.get("messages") or []:
                                if isinstance(m, AIMessage) and getattr(m, "tool_calls", None):
                                    for tc in m.tool_calls:
                                        yield format_sse(
                                            "tool_call",
                                            {
                                                "thread_id": raw_thread_id,
                                                "name": tc.get("name"),
                                                "args": tc.get("args"),
                                            },
                                        )
                                elif isinstance(m, ToolMessage):
                                    content = m.content if isinstance(m.content, str) else str(m.content)
                                    tool_ev: dict[str, Any] = {
                                        "thread_id": raw_thread_id,
                                        "name": m.name,
                                        "output_preview": content[:800],
                                    }
                                    citations = _extract_knowledge_citations(m.name, content)
                                    if citations:
                                        tool_ev["citations"] = citations
                                    yield format_sse("tool_result", tool_ev)

                snapshot = await compiled.aget_state(config)
                interrupts = _extract_interrupts(snapshot)
                msgs = (snapshot.values or {}).get("messages") or []

                if interrupts:
                    tr.set_output({"status": "waiting_approval", "pending_approval": interrupts[0]})
                    yield format_sse(
                        "approval_required",
                        {
                            "thread_id": raw_thread_id,
                            "trace_id": tr.trace_id,
                            "status": "waiting_approval",
                            "pending_approval": interrupts[0],
                        },
                    )
                    return

                answer = _extract_last_ai_answer(msgs)
                tr.set_output({"status": "completed", "answer": answer[:2000]})
                yield format_sse(
                    "done",
                    {
                        "thread_id": raw_thread_id,
                        "trace_id": tr.trace_id,
                        "status": "completed",
                        "answer": answer,
                    },
                )
            except Exception as exc:
                logger.exception("SSE chat stream failed (thread=%s)", raw_thread_id)
                tr.set_error(str(exc))
                yield format_sse(
                    "error",
                    {
                        "thread_id": raw_thread_id,
                        "trace_id": tr.trace_id,
                        "message": str(exc),
                    },
                )
    finally:
        trace_id_var.reset(tok_tid)


# ---------------------------------------------------------------------------
# 2. 可视化画布 Workflow 执行与审批恢复（与 ontology-service WorkflowRun 同步）
# ---------------------------------------------------------------------------


async def run_workflow(
        *,
        tenant_id: uuid.UUID,
        workflow_id: uuid.UUID,
        input_data: dict[str, Any],
        trigger_type: str = "manual",
        triggered_by: str | None = None,
        trigger_depth: int | None = None,
        trigger_chain: list[str] | None = None,
) -> dict[str, Any]:
    """加载已发布冻结画布 -> 登记 WorkflowRun -> 编译执行 -> 回写最终/挂起状态"""
    eff_depth = trigger_depth if trigger_depth is not None else get_trigger_depth()
    eff_chain = list(trigger_chain) if trigger_chain is not None else get_trigger_chain()
    trace_id = get_trace_id() or generate_trace_id()

    version_data = await ontology_client.get_published_workflow(tenant_id, workflow_id)
    version_id = uuid.UUID(version_data["id"])
    thread_id = f"tenant:{tenant_id}:wf:{workflow_id}:{uuid.uuid4().hex}"

    run_record = await ontology_client.create_workflow_run(
        tenant_id,
        {
            "workflow_id": str(workflow_id),
            "workflow_version_id": str(version_id),
            "thread_id": thread_id,
            "trigger_type": trigger_type,
            "triggered_by": triggered_by,
            "input_data": input_data,
        },
    )
    run_id = uuid.UUID(run_record["id"])

    with trace_agent_execution(
        "workflow_run",
        trace_id=trace_id,
        tenant_id=str(tenant_id),
        user_id=triggered_by,
        session_id=thread_id,
        tags=["workflow", f"trigger:{trigger_type}"],
        input_data={"workflow_id": str(workflow_id), "input_data": input_data},
        metadata={"run_id": str(run_id), "trigger_depth": eff_depth},
    ) as tr:
        try:
            schema_ctx = await ontology_client.get_ontology_schema(tenant_id)
            compiled = compile_workflow_graph(
                version_data["graph_json"],
                client=ontology_client,
                tenant_id=tenant_id,
                schema_ctx=schema_ctx,
                checkpointer=get_checkpointer(),
                actor_id=f"run:{run_id}",
            )
            config: dict[str, Any] = {"configurable": {"thread_id": thread_id}}
            if tr.callbacks:
                config["callbacks"] = tr.callbacks

            init_state: WorkflowState = {
                "input": input_data,
                "vars": {},
                "traces": [],
                "output": {},
                "approval_decision": None,
                "last_approval": None,
                "trigger_depth": eff_depth,
                "trigger_chain": eff_chain,
            }
            await compiled.ainvoke(init_state, config=config)

            snapshot = await compiled.aget_state(config)
            interrupts = _extract_interrupts(snapshot)
            vals = snapshot.values or {}

            if interrupts:
                updated = await ontology_client.update_workflow_run(
                    tenant_id,
                    run_id,
                    {
                        "status": "waiting_approval",
                        "pending_approval": interrupts[0],
                        "node_traces": vals.get("traces") or [],
                    },
                )
                tr.set_output({"status": "waiting_approval", "pending_approval": interrupts[0]})
                return updated

            final_status = "rejected" if vals.get("approval_decision") == "rejected" else "completed"
            updated = await ontology_client.update_workflow_run(
                tenant_id,
                run_id,
                {
                    "status": final_status,
                    "output_data": vals.get("output") or vals.get("vars") or {},
                    "node_traces": vals.get("traces") or [],
                    "finished": True,
                },
            )
            tr.set_output({"status": final_status, "output": updated.get("output_data")})
            return updated
        except Exception as exc:
            logger.exception("Workflow run failed: run_id=%s", run_id)
            tr.set_error(str(exc))
            await ontology_client.update_workflow_run(
                tenant_id,
                run_id,
                {
                    "status": "failed",
                    "error_message": str(exc),
                    "finished": True,
                },
            )
            raise


async def resume_workflow_run(
        *,
        tenant_id: uuid.UUID,
        run_id: uuid.UUID,
        decision: str,
        edited_params: dict[str, Any] | None = None,
        comment: str | None = None,
) -> dict[str, Any]:
    """
    原子状态机抢占 + 按原冻结版本恢复挂起中的 WorkflowRun：
    先调用 /claim-resume 将 waiting_approval 原子转为 resuming，彻底防止并发审批重复执行。
    """
    run_record = await ontology_client.claim_workflow_run_resume(tenant_id, run_id)

    version_id = uuid.UUID(run_record["workflow_version_id"])
    thread_id = run_record["thread_id"]
    version_data = await ontology_client.get_workflow_version(tenant_id, version_id)
    trace_id = get_trace_id() or generate_trace_id()

    with trace_agent_execution(
        "workflow_resume",
        trace_id=trace_id,
        tenant_id=str(tenant_id),
        session_id=thread_id,
        tags=["workflow_resume", f"decision:{decision}"],
        input_data={"run_id": str(run_id), "decision": decision, "edited_params": edited_params},
    ) as tr:
        try:
            schema_ctx = await ontology_client.get_ontology_schema(tenant_id)
            compiled = compile_workflow_graph(
                version_data["graph_json"],
                client=ontology_client,
                tenant_id=tenant_id,
                schema_ctx=schema_ctx,
                checkpointer=get_checkpointer(),
                actor_id=f"run:{run_id}",
            )
            config: dict[str, Any] = {"configurable": {"thread_id": thread_id}}
            if tr.callbacks:
                config["callbacks"] = tr.callbacks

            await compiled.ainvoke(
                Command(
                    resume={
                        "decision": decision,
                        "edited_params": edited_params,
                        "comment": comment,
                    }
                ),
                config=config,
            )

            snapshot = await compiled.aget_state(config)
            interrupts = _extract_interrupts(snapshot)
            vals = snapshot.values or {}

            if interrupts:
                updated = await ontology_client.update_workflow_run(
                    tenant_id,
                    run_id,
                    {
                        "status": "waiting_approval",
                        "pending_approval": interrupts[0],
                        "node_traces": vals.get("traces") or [],
                    },
                )
                tr.set_output({"status": "waiting_approval"})
                return updated

            final_status = "rejected" if vals.get("approval_decision") == "rejected" else "completed"
            updated = await ontology_client.update_workflow_run(
                tenant_id,
                run_id,
                {
                    "status": final_status,
                    "output_data": vals.get("output") or vals.get("vars") or {},
                    "node_traces": vals.get("traces") or [],
                    "finished": True,
                },
            )
            tr.set_output({"status": final_status})
            return updated
        except Exception as exc:
            logger.exception("Workflow resume failed: run_id=%s", run_id)
            tr.set_error(str(exc))
            await ontology_client.update_workflow_run(
                tenant_id,
                run_id,
                {
                    "status": "failed",
                    "error_message": str(exc),
                    "finished": True,
                },
            )
            raise


async def stream_workflow(
        *,
        tenant_id: uuid.UUID,
        workflow_id: uuid.UUID,
        input_data: dict[str, Any],
        trigger_type: str = "manual",
        triggered_by: str | None = None,
        trace_id: str | None = None,
) -> AsyncGenerator[str, None]:
    """流式执行可视化画布 Workflow，推送 run_started / node_end / token / approval_required / done / error 事件"""
    run_id: uuid.UUID | None = None
    resolved_tid = trace_id or get_trace_id() or generate_trace_id()
    eff_depth = get_trigger_depth()
    eff_chain = get_trigger_chain()
    tok_tid = trace_id_var.set(resolved_tid)
    t_start = time.perf_counter()
    first_token_recorded = False

    try:
        with trace_agent_execution(
            "workflow_stream",
            trace_id=resolved_tid,
            tenant_id=str(tenant_id),
            user_id=triggered_by,
            tags=["workflow_stream", f"trigger:{trigger_type}"],
            input_data={"workflow_id": str(workflow_id), "input_data": input_data},
        ) as tr:
            try:
                version_data = await ontology_client.get_published_workflow(tenant_id, workflow_id)
                version_id = uuid.UUID(version_data["id"])
                thread_id = f"tenant:{tenant_id}:wf:{workflow_id}:{uuid.uuid4().hex}"

                run_record = await ontology_client.create_workflow_run(
                    tenant_id,
                    {
                        "workflow_id": str(workflow_id),
                        "workflow_version_id": str(version_id),
                        "thread_id": thread_id,
                        "trigger_type": trigger_type,
                        "triggered_by": triggered_by,
                        "input_data": input_data,
                    },
                )
                run_id = uuid.UUID(run_record["id"])
                yield format_sse(
                    "run_started",
                    {"run_id": str(run_id), "thread_id": thread_id, "trace_id": tr.trace_id},
                )

                schema_ctx = await ontology_client.get_ontology_schema(tenant_id)
                compiled = compile_workflow_graph(
                    version_data["graph_json"],
                    client=ontology_client,
                    tenant_id=tenant_id,
                    schema_ctx=schema_ctx,
                    checkpointer=get_checkpointer(),
                    actor_id=f"run:{run_id}",
                )
                config: dict[str, Any] = {"configurable": {"thread_id": thread_id}}
                if tr.callbacks:
                    config["callbacks"] = tr.callbacks

                init_state: WorkflowState = {
                    "input": input_data,
                    "vars": {},
                    "traces": [],
                    "output": {},
                    "approval_decision": None,
                    "last_approval": None,
                    "trigger_depth": eff_depth,
                    "trigger_chain": eff_chain,
                }

                async for mode, chunk in compiled.astream(
                    init_state,
                    config=config,
                    stream_mode=["messages", "updates"],
                ):
                    if mode == "messages":
                        msg_chunk, _meta = chunk
                        if isinstance(msg_chunk, AIMessageChunk) and msg_chunk.content:
                            if not first_token_recorded:
                                first_token_recorded = True
                                tr.record_ttft(int((time.perf_counter() - t_start) * 1000))
                            yield format_sse(
                                "token",
                                {"run_id": str(run_id), "delta": str(msg_chunk.content)},
                            )
                    elif mode == "updates" and isinstance(chunk, dict):
                        for node_name, _update_val in chunk.items():
                            if node_name == "__interrupt__":
                                continue
                            yield format_sse("node_end", {"run_id": str(run_id), "node_id": node_name})

                snapshot = await compiled.aget_state(config)
                interrupts = _extract_interrupts(snapshot)
                vals = snapshot.values or {}

                if interrupts:
                    await ontology_client.update_workflow_run(
                        tenant_id,
                        run_id,
                        {
                            "status": "waiting_approval",
                            "pending_approval": interrupts[0],
                            "node_traces": vals.get("traces") or [],
                        },
                    )
                    tr.set_output({"status": "waiting_approval"})
                    yield format_sse(
                        "approval_required",
                        {
                            "run_id": str(run_id),
                            "trace_id": tr.trace_id,
                            "status": "waiting_approval",
                            "pending_approval": interrupts[0],
                        },
                    )
                    return

                final_status = "rejected" if vals.get("approval_decision") == "rejected" else "completed"
                final_out = vals.get("output") or vals.get("vars") or {}
                await ontology_client.update_workflow_run(
                    tenant_id,
                    run_id,
                    {
                        "status": final_status,
                        "output_data": final_out,
                        "node_traces": vals.get("traces") or [],
                        "finished": True,
                    },
                )
                tr.set_output({"status": final_status})
                yield format_sse(
                    "done",
                    {
                        "run_id": str(run_id),
                        "trace_id": tr.trace_id,
                        "status": final_status,
                        "output": final_out,
                    },
                )
            except Exception as exc:
                logger.exception("SSE workflow stream failed (run_id=%s)", run_id)
                tr.set_error(str(exc))
                if run_id is not None:
                    try:
                        await ontology_client.update_workflow_run(
                            tenant_id,
                            run_id,
                            {"status": "failed", "error_message": str(exc), "finished": True},
                        )
                    except Exception:
                        logger.exception("Failed to report workflow failure for run_id=%s", run_id)
                yield format_sse(
                    "error",
                    {
                        "run_id": str(run_id) if run_id else None,
                        "trace_id": tr.trace_id,
                        "message": str(exc),
                    },
                )
    finally:
        trace_id_var.reset(tok_tid)
