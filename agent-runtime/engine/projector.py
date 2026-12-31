"""
紧凑图谱与检索结果投影器（Stage 1 Module A）：
- 将 object_type_id / link_type_id UUID 翻译为人类与大模型直接可读的 code
- 剔除 tenant_id / version / embedding_status / timestamps 等高噪冗余字段
- 针对长文本字段（如复现步骤、长描述）温和截断并引导按需调用 get_object_detail
- 以结构化字符预算代替暴力字符串切片（raw[:16000]），保证输出永远是合法 JSON 且保留已选中节点之间的诱导边
"""
import json
from typing import Any

_DEFAULT_CHAR_BUDGET = 14000
_NODE_BUDGET_RATIO = 0.65
_TRUNCATE_HINT = (
    "已按预算保留完整结构，如需精准多跳过滤请改用 traverse_path，"
    "如需统计总数请改用 aggregate_ontology"
)


def _json_len(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, default=str))


def build_schema_lookup(schema_ctx: dict[str, Any]) -> tuple[dict[str, str], dict[str, str]]:
    """
    从租户元模型上下文构建 ID -> Code 映射表：
    - obj_type_map:  object_type_id -> object_type.code
    - link_type_map: link_type_id   -> link_type.code
    """
    obj_type_map: dict[str, str] = {}
    for t in schema_ctx.get("object_types") or []:
        if isinstance(t, dict) and t.get("id") and t.get("code"):
            obj_type_map[str(t["id"])] = str(t["code"])

    link_type_map: dict[str, str] = {}
    for lt in schema_ctx.get("link_types") or []:
        if isinstance(lt, dict) and lt.get("id") and lt.get("code"):
            link_type_map[str(lt["id"])] = str(lt["code"])

    return obj_type_map, link_type_map


def _compact_props(
    raw_props: dict[str, Any] | None,
    *,
    max_str_len: int = 240,
    truncate_long_strings: bool = True,
    max_list_items: int = 20,
    str_truncate_suffix: str = "...(截断，需全文请调 get_object_detail)",
) -> dict[str, Any]:
    """精简对象或关系边的 JSONB 属性字典：去空值、控长串、控超长数组"""
    if not isinstance(raw_props, dict):
        return {}

    out: dict[str, Any] = {}
    for key, val in raw_props.items():
        if val is None:
            continue
        if isinstance(val, str):
            if val == "":
                continue
            if truncate_long_strings and len(val) > max_str_len:
                out[key] = val[:max_str_len] + str_truncate_suffix
            else:
                out[key] = val
        elif isinstance(val, list):
            if not val:
                continue
            compacted_items: list[Any] = []
            slice_items = val[:max_list_items] if truncate_long_strings else val
            for item in slice_items:
                if isinstance(item, str) and truncate_long_strings and len(item) > max_str_len:
                    compacted_items.append(item[:max_str_len] + "...")
                else:
                    compacted_items.append(item)
            if truncate_long_strings and len(val) > max_list_items:
                compacted_items.append(
                    f"...(共{len(val)}项，需完整内容请调 get_object_detail)"
                )
            out[key] = compacted_items
        elif isinstance(val, dict):
            if not val:
                continue
            if truncate_long_strings:
                serialized = json.dumps(val, ensure_ascii=False, default=str)
                if len(serialized) > max_str_len * 2:
                    out[key] = serialized[: max_str_len * 2] + str_truncate_suffix
                    continue
            out[key] = val
        else:
            out[key] = val
    return out


def compact_object(
    obj: dict[str, Any],
    obj_type_map: dict[str, str],
    *,
    max_str_len: int = 240,
    truncate_long_strings: bool = True,
) -> dict[str, Any]:
    """
    压缩单个 ObjectOut 字典：
    - 保留 id / type(code) / title / 非空 external_id / 非空 state / 非空精简 props
    - 丢弃 tenant_id / object_type_id / embedding_status / version / created_at / updated_at
    """
    raw_type_id = str(obj.get("object_type_id") or "")
    out: dict[str, Any] = {
        "id": obj.get("id"),
        "type": obj_type_map.get(raw_type_id, raw_type_id),
        "title": obj.get("title"),
    }
    ext_id = obj.get("external_id")
    if ext_id is not None and ext_id != "":
        out["external_id"] = ext_id
    state = obj.get("state")
    if state is not None and state != "":
        out["state"] = state

    props = _compact_props(
        obj.get("properties"),
        max_str_len=max_str_len,
        truncate_long_strings=truncate_long_strings,
    )
    if props:
        out["props"] = props
    return out


def compact_edge(
    edge: dict[str, Any],
    link_type_map: dict[str, str],
    *,
    max_str_len: int = 200,
) -> dict[str, Any]:
    """
    压缩单个 LinkOut 字典：
    - 保留 from / link(code) / to / 非空 props（完整保留边属性如 modules / role）
    - 丢弃 id / tenant_id / link_type_id / created_at / updated_at
    """
    raw_lt_id = str(edge.get("link_type_id") or "")
    out: dict[str, Any] = {
        "from": edge.get("source_object_id"),
        "link": link_type_map.get(raw_lt_id, raw_lt_id),
        "to": edge.get("target_object_id"),
    }
    props = _compact_props(
        edge.get("properties"),
        max_str_len=max_str_len,
        truncate_long_strings=True,
        str_truncate_suffix="...(截断)",
    )
    if props:
        out["props"] = props
    return out


def _pack_graph_nodes_and_edges(
    all_nodes: list[dict[str, Any]],
    all_edges: list[dict[str, Any]],
    *,
    content_budget: int,
    allow_dangling_edges: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """
    核心结构化预算截断算法：
    - 预留 65% 预算给 nodes，剩余（至少 35%）给 edges；若 nodes 未用满，余量自动流转给 edges
    - 默认仅保留起终点均在 kept_ids 内的诱导边；当 allow_dangling_edges=True（如 return_intermediate=False）时，
      对于某端点原本就不在 all_nodes 中的最后跳边，只要另一端点在 kept_ids 中也予以保留
    """
    all_node_ids = {str(n.get("id")) for n in all_nodes if n.get("id") is not None}
    node_budget = int(content_budget * _NODE_BUDGET_RATIO)

    kept_nodes: list[dict[str, Any]] = []
    kept_ids: set[str] = set()
    used_node_chars = 0

    for node in all_nodes:
        item_cost = _json_len(node) + (2 if kept_nodes else 0)
        if kept_nodes and used_node_chars + item_cost > node_budget:
            break
        kept_nodes.append(node)
        if node.get("id") is not None:
            kept_ids.add(str(node["id"]))
        used_node_chars += item_cost

    edge_budget = max(0, content_budget - used_node_chars)

    candidate_edges: list[dict[str, Any]] = []
    for edge in all_edges:
        src = str(edge.get("from") or "")
        tgt = str(edge.get("to") or "")
        if src in kept_ids and tgt in kept_ids:
            candidate_edges.append(edge)
        elif allow_dangling_edges:
            src_kept = src in kept_ids
            tgt_kept = tgt in kept_ids
            src_outside = src not in all_node_ids
            tgt_outside = tgt not in all_node_ids
            if (src_kept and tgt_outside) or (tgt_kept and src_outside):
                candidate_edges.append(edge)

    kept_edges: list[dict[str, Any]] = []
    used_edge_chars = 0
    for edge in candidate_edges:
        item_cost = _json_len(edge) + (2 if kept_edges else 0)
        if kept_edges and used_edge_chars + item_cost > edge_budget:
            break
        if not kept_edges and item_cost > edge_budget and edge_budget < 200:
            break
        kept_edges.append(edge)
        used_edge_chars += item_cost

    truncated = len(kept_nodes) < len(all_nodes) or len(kept_edges) < len(all_edges)
    meta: dict[str, Any] = {
        "total_nodes": len(all_nodes),
        "returned_nodes": len(kept_nodes),
        "total_edges": len(all_edges),
        "returned_edges": len(kept_edges),
        "truncated": truncated,
    }
    if truncated:
        meta["hint"] = _TRUNCATE_HINT
    return kept_nodes, kept_edges, meta


def project_graph_payload(
    raw_graph: dict[str, Any],
    schema_ctx: dict[str, Any],
    *,
    char_budget: int = _DEFAULT_CHAR_BUDGET,
) -> dict[str, Any]:
    """将 query_subgraph / HybridGraphOut 响应压缩为合法、带结构化预算截断的紧凑图谱 JSON"""
    obj_type_map, link_type_map = build_schema_lookup(schema_ctx)
    all_nodes = [
        compact_object(n, obj_type_map)
        for n in (raw_graph.get("nodes") or [])
        if isinstance(n, dict)
    ]
    all_edges = [
        compact_edge(e, link_type_map)
        for e in (raw_graph.get("edges") or [])
        if isinstance(e, dict)
    ]

    envelope_overhead = 420
    content_budget = max(800, char_budget - envelope_overhead)
    kept_nodes, kept_edges, meta = _pack_graph_nodes_and_edges(
        all_nodes,
        all_edges,
        content_budget=content_budget,
    )

    result: dict[str, Any] = {}
    if "root_id" in raw_graph:
        result["root_id"] = raw_graph.get("root_id")
    if "depth" in raw_graph:
        result["depth"] = raw_graph.get("depth")
    result["nodes"] = kept_nodes
    result["edges"] = kept_edges
    result["meta"] = meta
    return result


def project_search_payload(
    raw_search: dict[str, Any],
    schema_ctx: dict[str, Any],
    *,
    char_budget: int = _DEFAULT_CHAR_BUDGET,
) -> dict[str, Any]:
    """将 hybrid_search 响应（hits + 可选 graph）压缩为结构化紧凑 JSON"""
    obj_type_map, _ = build_schema_lookup(schema_ctx)
    raw_hits = raw_search.get("hits") or []
    all_hits: list[dict[str, Any]] = []
    for hit in raw_hits:
        if not isinstance(hit, dict) or not isinstance(hit.get("object"), dict):
            continue
        item = compact_object(hit["object"], obj_type_map)
        if hit.get("score") is not None:
            item = {"score": hit["score"], **item}
        all_hits.append(item)

    raw_graph = raw_search.get("graph")
    has_graph = isinstance(raw_graph, dict)

    envelope_overhead = 320
    content_budget = max(800, char_budget - envelope_overhead)
    hits_budget = int(content_budget * 0.45) if has_graph else content_budget

    kept_hits: list[dict[str, Any]] = []
    used_hits_chars = 0
    for hit_item in all_hits:
        item_cost = _json_len(hit_item) + (2 if kept_hits else 0)
        if kept_hits and used_hits_chars + item_cost > hits_budget:
            break
        kept_hits.append(hit_item)
        used_hits_chars += item_cost

    graph_out: dict[str, Any] | None = None
    graph_truncated = False
    if has_graph:
        graph_budget = max(1200, char_budget - used_hits_chars - envelope_overhead)
        graph_out = project_graph_payload(raw_graph, schema_ctx, char_budget=graph_budget)
        graph_truncated = bool((graph_out.get("meta") or {}).get("truncated"))

    truncated = len(kept_hits) < len(all_hits) or graph_truncated
    meta: dict[str, Any] = {
        "total_hits": len(all_hits),
        "returned_hits": len(kept_hits),
        "truncated": truncated,
    }
    if truncated:
        meta["hint"] = _TRUNCATE_HINT

    result: dict[str, Any] = {
        "hits": kept_hits,
        "meta": meta,
    }
    if graph_out is not None:
        result["graph"] = graph_out
    return result


def project_traverse_payload(
    raw_traverse: dict[str, Any],
    schema_ctx: dict[str, Any],
    *,
    char_budget: int = _DEFAULT_CHAR_BUDGET,
) -> dict[str, Any]:
    """
    将 traverse_path 响应压缩为结构化紧凑 JSON：
    - 保留 start_object_ids / terminal_object_ids / hop_stats / truncated / truncated_reason
    - 预算紧张时优先保留终点节点（terminal_object_ids）与起点节点，确保最终答案不丢失
    """
    obj_type_map, link_type_map = build_schema_lookup(schema_ctx)
    start_ids = [str(x) for x in (raw_traverse.get("start_object_ids") or [])]
    terminal_ids = [str(x) for x in (raw_traverse.get("terminal_object_ids") or [])]
    terminal_set = set(terminal_ids)
    start_set = set(start_ids)

    raw_nodes = [n for n in (raw_traverse.get("nodes") or []) if isinstance(n, dict)]
    # 排序优先级：终点节点 > 起点节点 > 中间路径节点，保证截断时绝不丢失最终目标实体
    prioritized_raw_nodes = sorted(
        raw_nodes,
        key=lambda n: (
            0 if str(n.get("id")) in terminal_set else (1 if str(n.get("id")) in start_set else 2)
        ),
    )
    all_nodes = [compact_object(n, obj_type_map) for n in prioritized_raw_nodes]
    all_edges = [
        compact_edge(e, link_type_map)
        for e in (raw_traverse.get("edges") or [])
        if isinstance(e, dict)
    ]

    header_shell = {
        "start_object_ids": raw_traverse.get("start_object_ids") or [],
        "terminal_object_ids": raw_traverse.get("terminal_object_ids") or [],
        "hop_stats": raw_traverse.get("hop_stats") or [],
        "truncated": bool(raw_traverse.get("truncated")),
        "truncated_reason": raw_traverse.get("truncated_reason"),
    }
    header_overhead = _json_len(header_shell) + 420
    content_budget = max(1200, char_budget - header_overhead)

    kept_nodes, kept_edges, meta = _pack_graph_nodes_and_edges(
        all_nodes,
        all_edges,
        content_budget=content_budget,
        allow_dangling_edges=True,
    )

    backend_truncated = bool(raw_traverse.get("truncated"))
    combined_truncated = backend_truncated or bool(meta["truncated"])
    truncated_reason = raw_traverse.get("truncated_reason")
    if not truncated_reason and meta["truncated"]:
        truncated_reason = meta.get("hint")

    return {
        "start_object_ids": raw_traverse.get("start_object_ids") or [],
        "terminal_object_ids": raw_traverse.get("terminal_object_ids") or [],
        "hop_stats": raw_traverse.get("hop_stats") or [],
        "truncated": combined_truncated,
        "truncated_reason": truncated_reason,
        "nodes": kept_nodes,
        "edges": kept_edges,
        "meta": meta,
    }
