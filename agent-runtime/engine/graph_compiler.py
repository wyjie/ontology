"""
可视化画布 JSON -> LangGraph StateGraph 动态编译器（M3 & K1）

支持全部 10 种标准节点：
start / llm / agent / ontology_query / ontology_action / knowledge_search / condition / human_approval / http / end
"""
import json
import logging
import time
import uuid
from typing import Any, TypedDict

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from core.config import settings
from core.exceptions import BadRequestError
from core.llm import create_chat_llm
from core.ontology_client import OntologyServiceClient
from core.ssrf import safe_http_request
from core.tracing import trigger_chain_var, trigger_depth_var
from engine.agent_harness import build_agent_harness
from engine.schema_prompt import format_ontology_schema_prompt
from engine.template import extract_by_path, render_template

logger = logging.getLogger(__name__)


class WorkflowState(TypedDict, total=False):
    input: dict[str, Any]
    vars: dict[str, Any]
    traces: list[dict[str, Any]]
    output: dict[str, Any]
    approval_decision: str | None
    last_approval: dict[str, Any] | None
    trigger_depth: int
    trigger_chain: list[str]


def _build_ctx(state: WorkflowState) -> dict[str, Any]:
    """构造模板渲染上下文：支持 {{input.xxx}}、{{vars.xxx}} 以及直接 {{xxx}}（优先 vars 再 input）"""
    merged: dict[str, Any] = {}
    merged.update(state.get("input") or {})
    merged.update(state.get("vars") or {})
    merged["input"] = state.get("input") or {}
    merged["vars"] = state.get("vars") or {}
    merged["approval_decision"] = state.get("approval_decision")
    return merged


def _strip_json_fences(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def _eval_condition(state: WorkflowState, config: dict[str, Any]) -> str:
    """
    评估 condition 节点的路由 key：
    支持两种配置方式：
    1. cases 列表：[{"op": "eq"|"ne"|"gt"|"gte"|"lt"|"lte"|"contains"|"truthy", "value": ..., "route": "yes"}]
    2. cases 字典：{"active": "branch_a", "resigned": "branch_b"}
    未命中时返回 config.default_route 或 "default"。
    """
    ctx = _build_ctx(state)
    var_path = config.get("variable") or ""
    _, actual = extract_by_path(ctx, var_path) if var_path else (False, None)
    default_route = str(config.get("default_route") or "default")
    cases = config.get("cases")

    if isinstance(cases, dict):
        if actual in cases:
            return str(cases[actual])
        if str(actual) in cases:
            return str(cases[str(actual)])
        return default_route

    if isinstance(cases, list):
        for case in cases:
            op = case.get("op", "eq")
            expected = case.get("value")
            route = str(case.get("route") or case.get("condition_key") or default_route)
            if op == "eq" and actual == expected:
                return route
            if op == "ne" and actual != expected:
                return route
            if op == "truthy" and bool(actual):
                return route
            if op == "falsy" and not bool(actual):
                return route
            if op == "contains" and actual is not None and expected in actual:
                return route
            if op in ("gt", "gte", "lt", "lte") and isinstance(actual, (int, float)) and isinstance(expected, (int, float)):
                if op == "gt" and actual > expected:
                    return route
                if op == "gte" and actual >= expected:
                    return route
                if op == "lt" and actual < expected:
                    return route
                if op == "lte" and actual <= expected:
                    return route

    return default_route


def compile_workflow_graph(
        graph_json: dict[str, Any],
        *,
        client: OntologyServiceClient,
        tenant_id: uuid.UUID,
        schema_ctx: dict[str, Any],
        checkpointer: BaseCheckpointSaver | None,
        actor_id: str | None = None,
        llm_factory=None,
):
    """
    将已发布的冻结画布 graph_json 动态编译为可执行 LangGraph StateGraph。
    """
    nodes: list[dict[str, Any]] = graph_json.get("nodes") or []
    edges: list[dict[str, Any]] = graph_json.get("edges") or []
    if not nodes:
        raise BadRequestError("画布为空，无法编译执行")

    node_map = {n["id"]: n for n in nodes}
    start_nodes = [n for n in nodes if n["type"] == "start"]
    if len(start_nodes) != 1:
        raise BadRequestError("画布必须有且仅有 1 个 start 节点")
    start_id = start_nodes[0]["id"]

    action_meta_map = {a["code"]: a for a in (schema_ctx.get("action_types") or [])}
    schema_md = format_ontology_schema_prompt(schema_ctx)

    def _make_llm(cfg: dict[str, Any]) -> BaseChatModel:
        if llm_factory is not None:
            return llm_factory(cfg)
        return create_chat_llm(
            model=cfg.get("model"),
            temperature=float(cfg.get("temperature", 0.1)),
            streaming=True,
        )

    def _make_node_fn(node: dict[str, Any]):
        node_id: str = node["id"]
        node_type: str = node["type"]
        node_name: str = node.get("name", node_id)
        cfg: dict[str, Any] = node.get("config") or {}

        async def _run_node(state: WorkflowState) -> dict[str, Any]:
            state_depth = int(state.get("trigger_depth") or 0)
            state_chain = tuple(str(x) for x in (state.get("trigger_chain") or []))
            tok_depth = trigger_depth_var.set(state_depth) if state_depth > 0 else None
            tok_chain = trigger_chain_var.set(state_chain) if state_chain else None
            try:
                return await _run_node_inner(state)
            finally:
                if tok_depth is not None:
                    trigger_depth_var.reset(tok_depth)
                if tok_chain is not None:
                    trigger_chain_var.reset(tok_chain)

        async def _run_node_inner(state: WorkflowState) -> dict[str, Any]:
            t0 = time.perf_counter()
            new_vars = dict(state.get("vars") or {})
            traces = list(state.get("traces") or [])
            ctx = _build_ctx(state)

            def _record(status: str, summary: Any = None) -> list[dict[str, Any]]:
                traces.append(
                    {
                        "node_id": node_id,
                        "type": node_type,
                        "name": node_name,
                        "status": status,
                        "duration_ms": int((time.perf_counter() - t0) * 1000),
                        "output_summary": summary,
                    }
                )
                return traces

            if node_type == "start":
                return {"vars": new_vars, "traces": _record("completed")}

            if node_type == "llm":
                sys_tpl = cfg.get("system_prompt") or "你是企业智能流程助手。"
                user_tpl = cfg.get("user_prompt") or "{{input}}"
                sys_text = str(render_template(sys_tpl, ctx) or "")
                if cfg.get("inject_ontology_schema"):
                    sys_text = f"{sys_text}\n\n{schema_md}"
                user_rendered = render_template(user_tpl, ctx)
                user_text = (
                    json.dumps(user_rendered, ensure_ascii=False, default=str)
                    if isinstance(user_rendered, (dict, list))
                    else str(user_rendered or "")
                )

                llm = _make_llm(cfg)
                resp = await llm.ainvoke(
                    [SystemMessage(content=sys_text), HumanMessage(content=user_text)]
                )
                content = resp.content if isinstance(resp.content, str) else str(resp.content)

                result_val: Any = content
                if cfg.get("output_format") == "json":
                    try:
                        result_val = json.loads(_strip_json_fences(content))
                    except json.JSONDecodeError:
                        logger.warning("LLM node '%s' expected JSON but got plain text", node_id)

                output_key = cfg.get("output_key") or node_id
                new_vars[output_key] = result_val
                return {
                    "vars": new_vars,
                    "traces": _record("completed", str(content)[:200]),
                }

            if node_type == "agent":
                # 在确定性画布中嵌入一个自主本体 Agent Loop 子图
                prompt_tpl = cfg.get("prompt") or cfg.get("user_prompt") or "{{input}}"
                prompt_rendered = render_template(prompt_tpl, ctx)
                prompt_text = (
                    json.dumps(prompt_rendered, ensure_ascii=False, default=str)
                    if isinstance(prompt_rendered, (dict, list))
                    else str(prompt_rendered or "")
                )
                sub_agent = build_agent_harness(
                    client=client,
                    tenant_id=tenant_id,
                    schema_ctx=schema_ctx,
                    checkpointer=None,  # 继承外层父图 Checkpointer 以支持无缝 interrupt/resume
                    actor_id=actor_id,
                    allow_actions=bool(cfg.get("allow_actions", True)),
                    allowed_action_codes=cfg.get("allowed_action_codes"),
                    custom_instructions=cfg.get("system_prompt"),
                    llm=_make_llm(cfg),
                )
                max_steps = int(cfg.get("max_steps", settings.agent_max_steps))
                sub_res = await sub_agent.ainvoke(
                    {"messages": [HumanMessage(content=prompt_text)]},
                    config={"recursion_limit": max_steps * 2 + 2},
                )
                final_msgs = sub_res.get("messages") or []
                answer = final_msgs[-1].content if final_msgs else ""
                output_key = cfg.get("output_key") or node_id
                new_vars[output_key] = answer
                return {
                    "vars": new_vars,
                    "traces": _record("completed", str(answer)[:200]),
                }

            if node_type == "ontology_query":
                # 支持两种输入方式：引用上游 llm 产出的 query_plan_var，或直接渲染节点静态配置
                plan_var = cfg.get("query_plan_var")
                if plan_var:
                    _, plan = extract_by_path(ctx, plan_var)
                    search_body = dict(plan) if isinstance(plan, dict) else {}
                else:
                    search_body = {}

                if "query_expr" in cfg and cfg["query_expr"] is not None:
                    search_body["query"] = render_template(cfg["query_expr"], ctx)
                for key in (
                    "object_type_codes",
                    "states",
                    "property_filters",
                    "top_k",
                    "min_score",
                    "expand_depth",
                    "expand_direction",
                    "expand_link_type_codes",
                    "max_graph_nodes",
                ):
                    if key in cfg and cfg[key] is not None:
                        search_body[key] = render_template(cfg[key], ctx)

                search_res = await client.hybrid_search(
                    tenant_id, search_body, actor_id=actor_id
                )
                output_key = cfg.get("output_key") or node_id
                new_vars[output_key] = search_res
                hit_count = len((search_res or {}).get("hits") or [])
                return {
                    "vars": new_vars,
                    "traces": _record("completed", f"hits={hit_count}"),
                }

            if node_type == "knowledge_search":
                query_tpl = cfg.get("query_expr") or cfg.get("query") or "{{input.query}}"
                rendered_query = render_template(query_tpl, ctx)
                query_str = (
                    json.dumps(rendered_query, ensure_ascii=False, default=str)
                    if isinstance(rendered_query, (dict, list))
                    else str(rendered_query or "").strip()
                )
                if not query_str:
                    raise BadRequestError(f"knowledge_search 节点 '{node_id}' 解析后的 query 不能为空")

                search_body: dict[str, Any] = {"query": query_str}

                if cfg.get("object_ids_expr") is not None:
                    raw_oids = render_template(cfg["object_ids_expr"], ctx)
                    if isinstance(raw_oids, str) and raw_oids.strip():
                        search_body["object_ids"] = [
                            part.strip() for part in raw_oids.split(",") if part.strip()
                        ]
                    elif isinstance(raw_oids, list):
                        search_body["object_ids"] = [
                            str(x).strip() for x in raw_oids if x is not None and str(x).strip()
                        ]
                elif cfg.get("object_ids"):
                    search_body["object_ids"] = render_template(cfg["object_ids"], ctx)

                for key in (
                    "search_mode",
                    "rewrite_query",
                    "use_rerank",
                    "neighbor_window",
                    "expand_depth",
                    "expand_direction",
                    "doc_types",
                    "document_ids",
                    "top_k",
                    "min_score",
                ):
                    if key in cfg and cfg[key] is not None:
                        search_body[key] = render_template(cfg[key], ctx)

                kb_res = await client.search_knowledge(
                    tenant_id, search_body, actor_id=actor_id
                )
                output_key = cfg.get("output_key") or node_id
                new_vars[output_key] = kb_res
                hit_count = len((kb_res or {}).get("hits") or [])
                return {
                    "vars": new_vars,
                    "traces": _record("completed", f"chunks={hit_count}"),
                }

            if node_type == "ontology_action":
                action_code: str = cfg["action_code"]
                rendered_params = render_template(cfg.get("params") or {}, ctx)
                if not isinstance(rendered_params, dict):
                    rendered_params = {}

                action_meta = action_meta_map.get(action_code) or {}
                need_approval = bool(
                    cfg.get("require_approval") or action_meta.get("require_approval", False)
                )

                if need_approval:
                    resume_payload = interrupt(
                        {
                            "type": "action_approval",
                            "node_id": node_id,
                            "node_name": node_name,
                            "action_code": action_code,
                            "action_name": action_meta.get("name", action_code),
                            "description": action_meta.get("description"),
                            "input_schema": action_meta.get("input_schema") or [],
                            "params": rendered_params,
                        }
                    )
                    if isinstance(resume_payload, dict):
                        decision = str(resume_payload.get("decision", "reject")).lower()
                        edited = resume_payload.get("edited_params")
                        comment = resume_payload.get("comment")
                    else:
                        decision = "approve" if resume_payload is True else "reject"
                        edited = None
                        comment = None

                    if decision != "approve":
                        output_key = cfg.get("output_key") or node_id
                        new_vars[output_key] = {
                            "approved": False,
                            "rejected_reason": comment or "审批人已拒绝",
                        }
                        return {
                            "vars": new_vars,
                            "approval_decision": "rejected",
                            "last_approval": {"decision": "rejected", "comment": comment},
                            "traces": _record("rejected", comment or "审批拒绝"),
                        }
                    if isinstance(edited, dict):
                        rendered_params.update(edited)

                exec_res = await client.execute_action(
                    tenant_id, action_code, rendered_params, actor_id=actor_id
                )
                output_key = cfg.get("output_key") or node_id
                if isinstance(exec_res, dict):
                    new_vars[output_key] = {**exec_res, "effective_params": rendered_params}
                else:
                    new_vars[output_key] = exec_res
                return {
                    "vars": new_vars,
                    "approval_decision": "approved",
                    "last_approval": {"decision": "approved", "params": rendered_params},
                    "traces": _record("completed", f"action={action_code}"),
                }

            if node_type == "human_approval":
                payload_preview = render_template(cfg.get("payload_expr") or {}, ctx)
                resume_payload = interrupt(
                    {
                        "type": "human_approval",
                        "node_id": node_id,
                        "node_name": node_name,
                        "title": render_template(cfg.get("title") or node_name, ctx),
                        "description": render_template(cfg.get("description") or "", ctx),
                        "payload": payload_preview,
                    }
                )
                if isinstance(resume_payload, dict):
                    decision = "approved" if str(resume_payload.get("decision", "")).lower() == "approve" else "rejected"
                    comment = resume_payload.get("comment")
                else:
                    decision = "approved" if resume_payload is True else "rejected"
                    comment = None

                output_key = cfg.get("output_key") or node_id
                new_vars[output_key] = {"decision": decision, "comment": comment}
                return {
                    "vars": new_vars,
                    "approval_decision": decision,
                    "last_approval": {"decision": decision, "comment": comment},
                    "traces": _record(decision, comment),
                }

            if node_type == "condition":
                return {"vars": new_vars, "traces": _record("completed")}

            if node_type == "http":
                method = str(cfg.get("method", "POST")).upper()
                url = str(render_template(cfg["url"], ctx))
                headers = render_template(cfg.get("headers") or {}, ctx)
                body = render_template(cfg.get("body"), ctx) if "body" in cfg else None
                status_code, _content_type, body_bytes = await safe_http_request(
                    method,
                    url,
                    headers=headers if isinstance(headers, dict) else None,
                    json_body=body if isinstance(body, (dict, list)) else None,
                    timeout=15.0,
                )
                try:
                    resp_body: Any = json.loads(body_bytes.decode("utf-8"))
                except Exception:
                    resp_body = body_bytes.decode("utf-8", errors="replace")[:2000]
                output_key = cfg.get("output_key") or node_id
                new_vars[output_key] = {"status_code": status_code, "body": resp_body}
                return {
                    "vars": new_vars,
                    "traces": _record("completed", f"HTTP {status_code}"),
                }

            if node_type == "end":
                out_mapping = cfg.get("output_mapping")
                final_out = (
                    render_template(out_mapping, ctx)
                    if isinstance(out_mapping, dict) and out_mapping
                    else new_vars
                )
                return {
                    "output": final_out if isinstance(final_out, dict) else {"result": final_out},
                    "traces": _record("completed"),
                }

            raise BadRequestError(f"不支持的画布节点类型: '{node_type}'")

        return _run_node

    # 1. 注册全部节点
    sg = StateGraph(WorkflowState)
    for node in nodes:
        sg.add_node(node["id"], _make_node_fn(node))

    sg.add_edge(START, start_id)

    # 2. 按源节点分组注册普通边或条件分支边
    outgoing: dict[str, list[dict[str, Any]]] = {nid: [] for nid in node_map}
    for edge in edges:
        if edge["source"] in outgoing:
            outgoing[edge["source"]].append(edge)

    for src_id, src_edges in outgoing.items():
        src_node = node_map[src_id]
        if src_node["type"] == "end":
            sg.add_edge(src_id, END)
            continue

        if not src_edges:
            sg.add_edge(src_id, END)
            continue

        has_cond_keys = any(e.get("condition_key") for e in src_edges)
        if src_node["type"] == "condition" or (
            src_node["type"] in ("human_approval", "ontology_action") and has_cond_keys
        ):
            route_map: dict[str, str] = {}
            for edge in src_edges:
                key = str(edge.get("condition_key") or "default")
                route_map[key] = edge["target"]

            if src_node["type"] == "condition":
                src_cfg = src_node.get("config") or {}

                def _make_cond_router(c: dict[str, Any], rmap: dict[str, str]):
                    def _router(state: WorkflowState) -> str:
                        choice = _eval_condition(state, c)
                        if choice in rmap:
                            return choice
                        if "default" in rmap:
                            return "default"
                        return next(iter(rmap.keys()))

                    return _router

                sg.add_conditional_edges(src_id, _make_cond_router(src_cfg, route_map), route_map)
            else:
                def _make_approval_router(rmap: dict[str, str]):
                    def _router(state: WorkflowState) -> str:
                        decision = state.get("approval_decision") or "approved"
                        if decision in rmap:
                            return decision
                        if "default" in rmap:
                            return "default"
                        return next(iter(rmap.keys()))

                    return _router

                sg.add_conditional_edges(src_id, _make_approval_router(route_map), route_map)
        else:
            for edge in src_edges:
                sg.add_edge(src_id, edge["target"])

    return sg.compile(checkpointer=checkpointer)
