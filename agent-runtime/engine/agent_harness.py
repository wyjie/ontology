"""
开箱即用本体 Agent Loop Harness（LangGraph ReAct + PostgreSQL Checkpointer 多轮记忆 + 审批中断）
"""
import uuid
from typing import Annotated, Any, TypedDict

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AnyMessage, SystemMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode, tools_condition

from core.llm import create_chat_llm
from core.ontology_client import OntologyServiceClient
from engine.schema_prompt import build_harness_system_prompt
from engine.tools import build_ontology_tools


class HarnessState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]


def build_agent_harness(
        *,
        client: OntologyServiceClient,
        tenant_id: uuid.UUID,
        schema_ctx: dict[str, Any],
        checkpointer: BaseCheckpointSaver | None,
        actor_id: str | None = None,
        allow_actions: bool = True,
        allowed_action_codes: list[str] | None = None,
        custom_instructions: str | None = None,
        llm: BaseChatModel | None = None,
):
    """
    构建租户专属的自主本体 Agent Loop：
    START -> agent (DeepSeek + 元模型蓝图 + Tools) --(有 tool_calls)--> tools -> agent
                                                    --(无 tool_calls)--> END
    当调用需审批的 action__<code> 工具时，ToolNode 内部触发 interrupt() 挂起并持久化到 Checkpointer。
    """
    system_prompt = build_harness_system_prompt(
        schema_ctx,
        custom_instructions,
        allow_actions=allow_actions,
        allowed_action_codes=allowed_action_codes,
    )
    tools = build_ontology_tools(
        client,
        tenant_id,
        schema_ctx,
        actor_id=actor_id,
        allow_actions=allow_actions,
        allowed_action_codes=allowed_action_codes,
    )
    chat_llm = llm or create_chat_llm(streaming=True)
    llm_with_tools = chat_llm.bind_tools(tools)

    async def agent_node(state: HarnessState) -> dict[str, list[AnyMessage]]:
        prompt_messages = [SystemMessage(content=system_prompt), *state["messages"]]
        response = await llm_with_tools.ainvoke(prompt_messages)
        return {"messages": [response]}

    graph = StateGraph(HarnessState)
    graph.add_node("agent", agent_node)
    graph.add_node("tools", ToolNode(tools))
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", tools_condition, {"tools": "tools", END: END})
    graph.add_edge("tools", "agent")

    return graph.compile(checkpointer=checkpointer)
