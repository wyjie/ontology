"""
通用多租户企业本体 MCP 服务层（零硬编码，直连 ontology-service 内部核心服务）：
- 严格遵循调用方 API Key 所属租户与 scopes 隔离（ontology:read / knowledge:read / knowledge:write / action:execute / action:execute_approved）
- 暴露与平台 Agent Runtime 一致的渐进式工具集（12 个通用工具 + 1 个元模型只读资源）
- 分级写回治理：require_approval=True 的高危动作默认拒绝通过无状态 MCP 直写，保护核心数据安全
"""
import json
import logging
import re
import uuid
from collections import Counter
from typing import Any

from fastapi import BackgroundTasks
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.deps import api_key_has_scope
from core.exceptions import AppException, ForbiddenError
from models.action import ActionType
from models.integration import ApiKey
from models.knowledge import KnowledgeDocument
from models.ontology import OntologyLink, OntologyObject
from schemas.knowledge import (
    KnowledgeDocumentUpdate,
    KnowledgeSearchRequest,
    MarkdownDocumentCreate,
)
from schemas.ontology_search import HybridSearchRequest, OntologyAggregateRequest
from schemas.ontology_traverse import PathTraverseRequest
from schemas.workflow import OntologySchemaContextOut
from services import (
    action_service,
    embedding_service,
    event_dispatcher,
    knowledge_service,
    ontology_link_service,
    ontology_object_service,
    ontology_search_service,
    workflow_service,
)

logger = logging.getLogger(__name__)

MCP_SERVER_NAME = "ontology-platform-mcp"
MCP_SERVER_VERSION = "1.0.0"
MCP_SUPPORTED_PROTOCOL_VERSION = "2025-03-26"
MCP_SERVER_INSTRUCTIONS = (
    "这是多租户企业本体平台（Enterprise Ontology Platform）的通用 MCP 服务。"
    "所有工具均按当前 API Key 自动隔离到对应租户。"
    "推荐工作流：1) 先读 ontology://schema/overview 或调 search_schema 了解元模型；"
    "2) 按需使用 search_ontology / traverse_path / aggregate_ontology / search_knowledge 检索图谱与知识库；"
    "3) 写入本体前先调用 search_actions 核对 action_code 与 input_schema，再调用 execute_action 执行免审批草稿沉淀动作；"
    "需要沉淀长文档或创作规范时使用 upsert_knowledge_doc。"
)

_MAX_MCP_TEXT_CHARS = 24000
_TOKEN_SPLIT_RE = re.compile(r"[\s,，。、;；:/|_\-()（）\[\]【】]+")
_CJK_SPAN_RE = re.compile(r"[\u4e00-\u9fff]{2,}")


def _dumps_mcp(data: Any) -> str:
    raw = json.dumps(data, ensure_ascii=False, default=str)
    if len(raw) > _MAX_MCP_TEXT_CHARS:
        return raw[:_MAX_MCP_TEXT_CHARS] + "...(内容超长已截断，请缩小查询范围或改用 get_object_detail)"
    return raw


def _tokenize_query(query: str) -> list[str]:
    cleaned = query.strip().lower()
    if not cleaned:
        return []
    tokens: list[str] = []
    seen: set[str] = set()

    def _add(tok: str) -> None:
        t = tok.strip()
        if t and t not in seen:
            seen.add(t)
            tokens.append(t)

    _add(cleaned)
    for part in _TOKEN_SPLIT_RE.split(cleaned):
        if len(part) >= 2:
            _add(part)
        for cjk in _CJK_SPAN_RE.findall(part):
            if len(cjk) <= 4:
                _add(cjk)
            else:
                for i in range(len(cjk) - 1):
                    _add(cjk[i : i + 2])
    return tokens[:24]


def _score_lexical(query: str, weighted_fields: list[tuple[str, float]]) -> float:
    q = query.strip().lower()
    if not q:
        return 1.0
    tokens = _tokenize_query(q)
    score = 0.0
    for text_val, weight in weighted_fields:
        if not text_val:
            continue
        hay = text_val.lower()
        if q == hay:
            score += weight * 4.0
        elif q in hay:
            score += weight * 2.5
        for tok in tokens:
            if tok != q and tok in hay:
                score += weight * 0.6
    return round(score, 4)


def _compact_object_dict(
    obj: OntologyObject,
    ot_code_by_id: dict[uuid.UUID, str],
    *,
    truncate_long_strings: bool = True,
) -> dict[str, Any]:
    props_out: dict[str, Any] = {}
    for k, v in (obj.properties or {}).items():
        if truncate_long_strings and isinstance(v, str) and len(v) > 360:
            props_out[k] = v[:360] + "...(完整内容请调 get_object_detail)"
        else:
            props_out[k] = v
    return {
        "id": str(obj.id),
        "object_type_code": ot_code_by_id.get(obj.object_type_id, str(obj.object_type_id)),
        "external_id": obj.external_id,
        "title": obj.title,
        "state": obj.state,
        "version": obj.version,
        "properties": props_out,
    }


def _compact_link_dict(
    link: OntologyLink,
    lt_code_by_id: dict[uuid.UUID, str],
) -> dict[str, Any]:
    return {
        "id": str(link.id),
        "link_type_code": lt_code_by_id.get(link.link_type_id, str(link.link_type_id)),
        "source_object_id": str(link.source_object_id),
        "target_object_id": str(link.target_object_id),
        "properties": link.properties or {},
    }


# ---------------------------------------------------------------------------
# Tool 定义清单（带所需 Scope 元数据，动态按 API Key 权限过滤）
# ---------------------------------------------------------------------------

_PROPERTY_FILTER_SCHEMA = {
    "type": "object",
    "properties": {
        "field": {"type": "string", "description": "属性字段名（来自 ObjectType/LinkType properties_schema）"},
        "op": {
            "type": "string",
            "enum": ["eq", "ne", "gt", "gte", "lt", "lte", "in", "contains"],
            "default": "eq",
        },
        "value": {"description": "比较目标值"},
    },
    "required": ["field", "value"],
}

_TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "search_schema",
        "required_scopes": ("ontology:read",),
        "description": (
            "按关键词或 object_type_code 渐进式检索当前租户的对象类型（ObjectType）与关系类型（LinkType），"
            "返回字段定义、状态机与有向关系边方向（out/in）。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "可选：按中文名、编码、描述或字段名检索"},
                "kind": {"type": "string", "enum": ["all", "object", "link"], "default": "all"},
                "object_type_code": {"type": "string", "description": "可选：精确筛选指定对象类型及其关联关系"},
                "top_k": {"type": "integer", "minimum": 1, "maximum": 30, "default": 10},
            },
        },
    },
    {
        "name": "get_schema_detail",
        "required_scopes": ("ontology:read",),
        "description": "查看指定 object_type_code 的完整字段定义、枚举值、状态机、关联关系类型及关联写回动作。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "object_type_code": {"type": "string", "description": "对象类型编码（如 visual_asset / knowledge_topic）"},
            },
            "required": ["object_type_code"],
        },
    },
    {
        "name": "search_ontology",
        "required_scopes": ("ontology:read",),
        "description": (
            "混合检索本体实体：支持 pgvector 语义召回、object_type_codes/states/JSONB 结构化过滤"
            "以及 1~3 跳关联图谱展开。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "可选：语义检索关键词（纯结构化过滤可不传）"},
                "object_type_codes": {"type": "array", "items": {"type": "string"}},
                "states": {"type": "array", "items": {"type": "string"}},
                "property_filters": {"type": "array", "items": _PROPERTY_FILTER_SCHEMA},
                "top_k": {"type": "integer", "minimum": 1, "maximum": 30, "default": 10},
                "min_score": {"type": "number", "minimum": 0.0, "maximum": 1.0, "default": 0.0},
                "expand_depth": {"type": "integer", "minimum": 0, "maximum": 3, "default": 0},
                "expand_direction": {"type": "string", "enum": ["out", "in", "both"], "default": "both"},
                "expand_link_type_codes": {"type": "array", "items": {"type": "string"}},
            },
        },
    },
    {
        "name": "traverse_path",
        "required_scopes": ("ontology:read",),
        "description": (
            "1~6 跳定向路径查询管道：沿明确 LinkType 逐跳单向遍历（out/in），支持每跳边属性与目标实体过滤，"
            "适合查前置知识点依赖链、风格下的黄金锚点资产、某剧集关联的分镜与组件等。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "start_object_ids": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 50},
                "steps": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 6,
                    "items": {
                        "type": "object",
                        "properties": {
                            "link_type_code": {"type": "string"},
                            "direction": {"type": "string", "enum": ["out", "in"]},
                            "edge_filters": {"type": "array", "items": _PROPERTY_FILTER_SCHEMA},
                            "target_states": {"type": "array", "items": {"type": "string"}},
                            "target_filters": {"type": "array", "items": _PROPERTY_FILTER_SCHEMA},
                        },
                        "required": ["link_type_code", "direction"],
                    },
                },
                "per_hop_limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 200},
                "return_intermediate": {"type": "boolean", "default": True},
            },
            "required": ["start_object_ids", "steps"],
        },
    },
    {
        "name": "aggregate_ontology",
        "required_scopes": ("ontology:read",),
        "description": "数据库原生聚合统计（count/sum/avg/min/max、按状态/属性/关联邻居分组排行），严禁拉列表手数。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "object_type_code": {"type": "string"},
                "states": {"type": "array", "items": {"type": "string"}},
                "property_filters": {"type": "array", "items": _PROPERTY_FILTER_SCHEMA},
                "link_scope": {
                    "type": "object",
                    "properties": {
                        "object_id": {"type": "string"},
                        "link_type_code": {"type": "string"},
                        "direction": {"type": "string", "enum": ["out", "in"]},
                    },
                    "required": ["object_id", "link_type_code", "direction"],
                },
                "group_by": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
                "group_by_link": {
                    "type": "object",
                    "properties": {
                        "link_type_code": {"type": "string"},
                        "direction": {"type": "string", "enum": ["out", "in"]},
                    },
                    "required": ["link_type_code", "direction"],
                },
                "metrics": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "op": {"type": "string", "enum": ["count", "sum", "avg", "min", "max"], "default": "count"},
                            "field": {"type": "string"},
                            "alias": {"type": "string"},
                        },
                    },
                },
                "order_by_metric": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
            },
            "required": ["object_type_code"],
        },
    },
    {
        "name": "get_object_detail",
        "required_scopes": ("ontology:read",),
        "description": "按实体 UUID 读取单个本体对象的完整未截断属性（含大段 JSON/Design Tokens/props_schema/演练脚本）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "object_id": {"type": "string", "description": "本体对象实例 UUID"},
            },
            "required": ["object_id"],
        },
    },
    {
        "name": "query_subgraph",
        "required_scopes": ("ontology:read",),
        "description": "从指定实体 UUID 出发做 1~3 跳探索性邻居子图展开（不确定关系路径时使用）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "object_id": {"type": "string"},
                "depth": {"type": "integer", "minimum": 1, "maximum": 3, "default": 1},
                "direction": {"type": "string", "enum": ["out", "in", "both"], "default": "both"},
                "link_type_codes": {"type": "array", "items": {"type": "string"}},
                "max_nodes": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
            },
            "required": ["object_id"],
        },
    },
    {
        "name": "list_events",
        "required_scopes": ("ontology:read",),
        "description": "查询对象实例或租户的变更审计履历（如近期沉淀了哪些灵感、资产、状态变更记录）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "object_id": {"type": "string"},
                "event_type": {"type": "string"},
                "page_size": {"type": "integer", "minimum": 1, "maximum": 50, "default": 15},
            },
        },
    },
    {
        "name": "search_knowledge",
        "required_scopes": ("knowledge:read",),
        "description": (
            "双路混合检索（pgvector + 关键词 RRF + 相邻块上下文补全）租户知识库文档（如导演创作宪法、风格手册、脚本与技术文档），"
            "支持按本体对象 UUID 与 1~3 跳图谱作用域精准过滤。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "检索问题、规则关键词或专有名词"},
                "search_mode": {"type": "string", "enum": ["hybrid", "vector", "keyword"], "default": "hybrid"},
                "neighbor_window": {"type": "integer", "minimum": 0, "maximum": 2, "default": 1},
                "object_ids": {"type": "array", "items": {"type": "string"}},
                "expand_depth": {"type": "integer", "minimum": 0, "maximum": 3, "default": 0},
                "expand_direction": {"type": "string", "enum": ["out", "in", "both"], "default": "both"},
                "doc_types": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["prd", "test_report", "design", "manual", "other"]},
                },
                "top_k": {"type": "integer", "minimum": 1, "maximum": 20, "default": 6},
                "min_score": {"type": "number", "minimum": 0.0, "maximum": 1.0, "default": 0.0},
            },
            "required": ["query"],
        },
    },
    {
        "name": "upsert_knowledge_doc",
        "required_scopes": ("knowledge:write",),
        "description": (
            "新建或按标题/ID 幂等更新 Markdown 知识文档（自动触发双版本零停机解析与向量化），"
            "并可选挂载到指定本体对象（如系列、知识点或风格卡）。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "文档标题（同租户同名 Markdown 文档存在时自动执行更新）"},
                "content": {"type": "string", "description": "结构化 Markdown 正文（建议含清晰 H1/H2/H3 标题）"},
                "doc_type": {
                    "type": "string",
                    "enum": ["prd", "test_report", "design", "manual", "other"],
                    "default": "manual",
                },
                "tags": {"type": "array", "items": {"type": "string"}},
                "object_ids": {"type": "array", "items": {"type": "string"}, "description": "可选：要挂载的本体对象 UUID 列表"},
                "relation": {"type": "string", "enum": ["primary", "reference", "report"], "default": "primary"},
                "document_id": {"type": "string", "description": "可选：明确指定要更新的文档 UUID"},
            },
            "required": ["title", "content"],
        },
    },
    {
        "name": "search_actions",
        "required_scopes": ("ontology:read", "action:execute"),
        "scope_mode": "any",
        "description": (
            "检索当前租户可用的受控写回动作（ActionType）及其完整 input_schema 参数定义，"
            "支持按关联对象类型编码 object_type_code 精准筛选与关键词检索。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "可选：动作中文名、编码或描述关键词"},
                "object_type_code": {"type": "string", "description": "可选：按目标对象类型编码精准过滤"},
                "top_k": {"type": "integer", "minimum": 1, "maximum": 20, "default": 8},
            },
        },
    },
    {
        "name": "execute_action",
        "required_scopes": ("action:execute",),
        "description": (
            "在单个数据库事务内原子执行受控写回动作（请先调 search_actions 核对 action_code 与 input_schema）。"
            "安全护栏：标记 require_approval=True 的高危动作默认拒绝直写（除非 API Key 显式获授 action:execute_approved），"
            "请优先使用免审批草稿态沉淀动作（如 save_creative_idea / register_knowledge_topic / register_code_asset_draft）。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action_code": {"type": "string", "description": "目标动作编码"},
                "params": {"type": "object", "description": "严格符合 input_schema 的参数字典"},
            },
            "required": ["action_code", "params"],
        },
    },
]

_TOOL_MAP = {spec["name"]: spec for spec in _TOOL_SPECS}


def _can_access_tool(api_key: ApiKey, spec: dict[str, Any]) -> bool:
    req_scopes: tuple[str, ...] = spec["required_scopes"]
    mode = spec.get("scope_mode", "all")
    if mode == "any":
        return any(api_key_has_scope(api_key, s) for s in req_scopes)
    return all(api_key_has_scope(api_key, s) for s in req_scopes)


def list_mcp_tools(api_key: ApiKey) -> list[dict[str, Any]]:
    """按当前 API Key 的 scopes 动态过滤可见工具清单"""
    visible: list[dict[str, Any]] = []
    for spec in _TOOL_SPECS:
        if _can_access_tool(api_key, spec):
            visible.append(
                {
                    "name": spec["name"],
                    "description": spec["description"],
                    "inputSchema": spec["inputSchema"],
                }
            )
    return visible


def list_mcp_resources(api_key: ApiKey) -> list[dict[str, Any]]:
    if not api_key_has_scope(api_key, "ontology:read"):
        return []
    return [
        {
            "uri": "ontology://schema/overview",
            "name": "Tenant Ontology Schema Overview",
            "description": "当前租户启用的对象类型、关系类型与可用写回动作精简蓝图（Markdown）",
            "mimeType": "text/markdown",
        }
    ]


def _render_schema_overview_markdown(schema: OntologySchemaContextOut) -> str:
    obj_types = schema.object_types
    link_types = schema.link_types
    action_types = schema.action_types
    code_by_id = {o.id: o.code for o in obj_types}

    lines = [f"# Tenant Ontology Schema Overview (`{schema.tenant_id}`)", ""]

    if len(obj_types) <= 20:
        lines.append(f"## 1. ObjectTypes ({len(obj_types)})")
        for ot in obj_types:
            desc = f" — {ot.description}" if ot.description else ""
            lines.append(f"- **`{ot.code}`** ({ot.name}){desc}")
            prop_names = [p.name for p in (ot.properties_schema or [])]
            if prop_names:
                lines.append(f"  - 字段: `{', '.join(prop_names)}`")
    else:
        lines.append(f"## 1. ObjectTypes ({len(obj_types)} — 请使用 `search_schema` / `get_schema_detail` 按需查询)")
        for ot in obj_types[:30]:
            lines.append(f"- `{ot.code}` ({ot.name})")

    lines.append("")
    if len(link_types) <= 25:
        lines.append(f"## 2. LinkTypes ({len(link_types)})")
        for lt in link_types:
            src = code_by_id.get(lt.source_type_id, str(lt.source_type_id))
            tgt = code_by_id.get(lt.target_type_id, str(lt.target_type_id))
            lines.append(f"- **`{lt.code}`**: `{src}` ──[{lt.name}]──▶ `{tgt}` ({lt.cardinality})")
    else:
        lines.append(f"## 2. LinkTypes ({len(link_types)} — 请调用 `search_schema(kind='link', object_type_code=...)`)")

    lines.append("")
    if len(action_types) <= 15:
        lines.append(f"## 3. ActionTypes ({len(action_types)} — 执行前请调用 `search_actions` 核对入参)")
        for act in action_types:
            tag = "【需审批·MCP默认拦截】" if act.require_approval else "【免审批·可直接沉淀】"
            targets = f" @{','.join(act.target_object_type_codes)}" if act.target_object_type_codes else ""
            desc = f" — {act.description}" if act.description else ""
            lines.append(f"- **`{act.code}`** ({act.name}) {tag}{targets}{desc}")
    else:
        counter: Counter[str] = Counter()
        for act in action_types:
            for code in (act.target_object_type_codes or ["general"]):
                counter[code] += 1
        dist = ", ".join(f"`{k}`({v})" for k, v in counter.most_common(12))
        lines.append(f"## 3. ActionTypes ({len(action_types)}，按对象分布: {dist} — 请调用 `search_actions`)")

    return "\n".join(lines) + "\n"


async def read_mcp_resource(
    db: AsyncSession,
    api_key: ApiKey,
    uri: str,
) -> dict[str, Any]:
    if not api_key_has_scope(api_key, "ontology:read"):
        raise ForbiddenError("API Key 缺少 ontology:read 权限")
    if uri != "ontology://schema/overview":
        raise AppException(f"未知的 MCP Resource URI: {uri}", code=40400, status_code=404)
    schema = await workflow_service.get_tenant_ontology_context_cached(db, api_key.tenant_id)
    md = _render_schema_overview_markdown(schema)
    return {
        "contents": [
            {
                "uri": uri,
                "mimeType": "text/markdown",
                "text": md,
            }
        ]
    }


def _parse_uuid_arg(raw: Any, field_name: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(raw).strip())
    except Exception:
        raise AppException(f"参数 '{field_name}' 不是合法 UUID: {raw!r}", code=40000, status_code=400)


async def call_mcp_tool(
    db: AsyncSession,
    api_key: ApiKey,
    background_tasks: BackgroundTasks,
    name: str,
    arguments: dict[str, Any] | None,
) -> tuple[str, bool]:
    """
    执行单个 MCP 工具调用，返回 (json_text, is_error)。
    所有业务校验异常转化为结构化 JSON + isError=True，便于外部 AI Agent 自动纠偏重试。
    """
    spec = _TOOL_MAP.get(name)
    if spec is None:
        return _dumps_mcp({"error": f"未知工具: {name}"}), True
    if not _can_access_tool(api_key, spec):
        return _dumps_mcp(
            {
                "error": f"当前 API Key 无权调用工具 '{name}'",
                "required_scopes": list(spec["required_scopes"]),
                "current_scopes": api_key.scopes or [],
            }
        ), True

    args = arguments if isinstance(arguments, dict) else {}
    tenant_id = api_key.tenant_id
    actor_id = f"apikey:{api_key.key_prefix}:{api_key.name}"

    try:
        schema = await workflow_service.get_tenant_ontology_context_cached(db, tenant_id)
        ot_code_by_id = {o.id: o.code for o in schema.object_types}
        lt_code_by_id = {l.id: l.code for l in schema.link_types}

        # ------------------------------------------------------------------
        # 1. search_schema
        # ------------------------------------------------------------------
        if name == "search_schema":
            q = str(args.get("query") or "").strip()
            kind = str(args.get("kind") or "all")
            ot_filter = str(args.get("object_type_code") or "").strip()
            top_k = max(1, min(int(args.get("top_k") or 10), 30))

            res: dict[str, Any] = {
                "total_object_types": len(schema.object_types),
                "total_link_types": len(schema.link_types),
            }
            if kind in ("all", "object"):
                scored_objs = []
                for ot in schema.object_types:
                    if ot_filter and ot.code != ot_filter:
                        continue
                    prop_text = " ".join(
                        f"{p.name} {p.label} {p.description or ''}" for p in (ot.properties_schema or [])
                    )
                    s = _score_lexical(
                        q,
                        [
                            (ot.code, 3.0),
                            (ot.name, 2.5),
                            (ot.description or "", 1.2),
                            (prop_text, 0.8),
                        ],
                    )
                    if not q or s > 0:
                        scored_objs.append((s, ot))
                scored_objs.sort(key=lambda x: x[0], reverse=True)
                picked = [ot for _, ot in scored_objs[:top_k]]
                include_full = len(picked) <= 5
                res["object_types"] = [
                    {
                        "code": ot.code,
                        "name": ot.name,
                        "description": ot.description,
                        "state_config": ot.state_config.model_dump() if ot.state_config else None,
                        **(
                            {"properties_schema": [p.model_dump() for p in ot.properties_schema]}
                            if include_full
                            else {"property_names": [p.name for p in ot.properties_schema]}
                        ),
                    }
                    for ot in picked
                ]

            if kind in ("all", "link"):
                scored_links = []
                for lt in schema.link_types:
                    src = ot_code_by_id.get(lt.source_type_id, str(lt.source_type_id))
                    tgt = ot_code_by_id.get(lt.target_type_id, str(lt.target_type_id))
                    direction_from_ot: str | None = None
                    if ot_filter:
                        if src == ot_filter and tgt == ot_filter:
                            direction_from_ot = "both"
                        elif src == ot_filter:
                            direction_from_ot = "out"
                        elif tgt == ot_filter:
                            direction_from_ot = "in"
                        else:
                            continue
                    ep_text = " ".join(f"{p.name} {p.label}" for p in (lt.properties_schema or []))
                    s = _score_lexical(
                        q,
                        [
                            (lt.code, 3.0),
                            (lt.name, 2.5),
                            (lt.reverse_name or "", 2.0),
                            (f"{src} {tgt}", 1.8),
                            (ep_text, 0.8),
                        ],
                    )
                    if not q or s > 0:
                        scored_links.append((s, lt, src, tgt, direction_from_ot))
                scored_links.sort(key=lambda x: x[0], reverse=True)
                link_items = []
                for _, lt, src, tgt, dir_tag in scored_links[:top_k]:
                    item: dict[str, Any] = {
                        "code": lt.code,
                        "name": lt.name,
                        "reverse_name": lt.reverse_name,
                        "source_type_code": src,
                        "target_type_code": tgt,
                        "cardinality": lt.cardinality,
                        "properties_schema": [p.model_dump() for p in lt.properties_schema],
                    }
                    if dir_tag is not None:
                        item["direction_from_object"] = dir_tag
                    link_items.append(item)
                res["link_types"] = link_items
            return _dumps_mcp(res), False

        # ------------------------------------------------------------------
        # 2. get_schema_detail
        # ------------------------------------------------------------------
        if name == "get_schema_detail":
            code = str(args.get("object_type_code") or "").strip()
            target = next((o for o in schema.object_types if o.code == code), None)
            if target is None:
                return _dumps_mcp({"error": f"对象类型 '{code}' 不存在，请先调用 search_schema"}), True
            related_links = [
                {
                    "code": lt.code,
                    "name": lt.name,
                    "reverse_name": lt.reverse_name,
                    "source_type_code": ot_code_by_id.get(lt.source_type_id, str(lt.source_type_id)),
                    "target_type_code": ot_code_by_id.get(lt.target_type_id, str(lt.target_type_id)),
                    "cardinality": lt.cardinality,
                    "properties_schema": [p.model_dump() for p in lt.properties_schema],
                }
                for lt in schema.link_types
                if lt.source_type_id == target.id or lt.target_type_id == target.id
            ]
            related_actions = [
                {
                    "action_code": act.code,
                    "name": act.name,
                    "require_approval": act.require_approval,
                }
                for act in schema.action_types
                if code in (act.target_object_type_codes or [])
            ]
            return _dumps_mcp(
                {
                    "object_type": target.model_dump(mode="json"),
                    "related_link_types": related_links,
                    "related_actions": related_actions,
                }
            ), False

        # ------------------------------------------------------------------
        # 3. search_ontology
        # ------------------------------------------------------------------
        if name == "search_ontology":
            req = HybridSearchRequest.model_validate(args)
            hits, graph = await ontology_search_service.hybrid_search(db, tenant_id, req)
            out: dict[str, Any] = {
                "hits": [
                    {
                        "score": score,
                        "object": _compact_object_dict(obj, ot_code_by_id),
                    }
                    for obj, score in hits
                ],
            }
            if graph is not None:
                nodes, edges = graph
                out["graph"] = {
                    "nodes": [_compact_object_dict(n, ot_code_by_id) for n in nodes],
                    "edges": [_compact_link_dict(e, lt_code_by_id) for e in edges],
                }
            return _dumps_mcp(out), False

        # ------------------------------------------------------------------
        # 4. traverse_path
        # ------------------------------------------------------------------
        if name == "traverse_path":
            req = PathTraverseRequest.model_validate(args)
            result = await ontology_link_service.traverse_path(db, tenant_id, req)
            return _dumps_mcp(
                {
                    "start_object_ids": [str(x) for x in result["start_object_ids"]],
                    "nodes": [_compact_object_dict(n, ot_code_by_id) for n in result["nodes"]],
                    "edges": [_compact_link_dict(e, lt_code_by_id) for e in result["edges"]],
                    "terminal_object_ids": [str(x) for x in result["terminal_object_ids"]],
                    "hop_stats": [h.model_dump() for h in result["hop_stats"]],
                    "truncated": result["truncated"],
                    "truncated_reason": result["truncated_reason"],
                }
            ), False

        # ------------------------------------------------------------------
        # 5. aggregate_ontology
        # ------------------------------------------------------------------
        if name == "aggregate_ontology":
            req = OntologyAggregateRequest.model_validate(args)
            result = await ontology_search_service.aggregate_objects(db, tenant_id, req)
            return _dumps_mcp(result), False

        # ------------------------------------------------------------------
        # 6. get_object_detail
        # ------------------------------------------------------------------
        if name == "get_object_detail":
            obj_id = _parse_uuid_arg(args.get("object_id"), "object_id")
            obj = await ontology_object_service.get_object(db, tenant_id, obj_id)
            detail = _compact_object_dict(obj, ot_code_by_id, truncate_long_strings=False)
            detail["created_at"] = obj.created_at.isoformat() if obj.created_at else None
            detail["updated_at"] = obj.updated_at.isoformat() if obj.updated_at else None
            return _dumps_mcp(detail), False

        # ------------------------------------------------------------------
        # 7. query_subgraph
        # ------------------------------------------------------------------
        if name == "query_subgraph":
            obj_id = _parse_uuid_arg(args.get("object_id"), "object_id")
            depth = max(1, min(int(args.get("depth") or 1), 3))
            direction = str(args.get("direction") or "both")
            link_type_codes = args.get("link_type_codes")
            max_nodes = max(1, min(int(args.get("max_nodes") or 50), 200))
            nodes, edges = await ontology_link_service.query_subgraph(
                db,
                tenant_id,
                obj_id,
                depth=depth,
                direction=direction,  # type: ignore[arg-type]
                link_type_codes=link_type_codes,
                max_nodes=max_nodes,
            )
            return _dumps_mcp(
                {
                    "root_id": str(obj_id),
                    "depth": depth,
                    "nodes": [_compact_object_dict(n, ot_code_by_id) for n in nodes],
                    "edges": [_compact_link_dict(e, lt_code_by_id) for e in edges],
                }
            ), False

        # ------------------------------------------------------------------
        # 8. list_events
        # ------------------------------------------------------------------
        if name == "list_events":
            obj_id = _parse_uuid_arg(args["object_id"], "object_id") if args.get("object_id") else None
            event_type = str(args["event_type"]).strip() if args.get("event_type") else None
            page_size = max(1, min(int(args.get("page_size") or 15), 50))
            items, total = await ontology_link_service.list_events(
                db,
                tenant_id,
                object_id=obj_id,
                event_type=event_type,
                page=1,
                page_size=page_size,
            )
            return _dumps_mcp(
                {
                    "total": total,
                    "items": [
                        {
                            "id": str(ev.id),
                            "event_type": ev.event_type,
                            "object_id": str(ev.object_id) if ev.object_id else None,
                            "link_id": str(ev.link_id) if ev.link_id else None,
                            "actor_type": ev.actor_type,
                            "actor_id": ev.actor_id,
                            "diff": ev.diff,
                            "after_data": ev.after_data,
                            "created_at": ev.created_at.isoformat() if ev.created_at else None,
                        }
                        for ev in items
                    ],
                }
            ), False

        # ------------------------------------------------------------------
        # 9. search_knowledge
        # ------------------------------------------------------------------
        if name == "search_knowledge":
            req = KnowledgeSearchRequest.model_validate(args)
            res = await knowledge_service.search_knowledge(db, tenant_id, req)
            return _dumps_mcp(res.model_dump(mode="json")), False

        # ------------------------------------------------------------------
        # 10. upsert_knowledge_doc
        # ------------------------------------------------------------------
        if name == "upsert_knowledge_doc":
            title = str(args.get("title") or "").strip()
            content = str(args.get("content") or "")
            if not title or not content.strip():
                return _dumps_mcp({"error": "title 与 content 均不能为空"}), True
            doc_type = str(args.get("doc_type") or "manual")
            tags = [str(t) for t in (args.get("tags") or [])]
            relation = str(args.get("relation") or "primary")
            raw_obj_ids = args.get("object_ids") or []
            parsed_obj_ids = [_parse_uuid_arg(oid, "object_ids") for oid in raw_obj_ids]

            existing_doc: KnowledgeDocument | None = None
            if args.get("document_id"):
                doc_uuid = _parse_uuid_arg(args["document_id"], "document_id")
                existing_doc = await db.scalar(
                    select(KnowledgeDocument).where(
                        KnowledgeDocument.tenant_id == tenant_id,
                        KnowledgeDocument.id == doc_uuid,
                    )
                )
            else:
                existing_doc = await db.scalar(
                    select(KnowledgeDocument).where(
                        KnowledgeDocument.tenant_id == tenant_id,
                        KnowledgeDocument.source_type == "markdown",
                        KnowledgeDocument.title == title,
                    )
                )

            if existing_doc is not None:
                doc_out = await knowledge_service.update_document(
                    db,
                    tenant_id,
                    existing_doc.id,
                    KnowledgeDocumentUpdate(
                        title=title,
                        doc_type=doc_type,  # type: ignore[arg-type]
                        tags=tags if "tags" in args else None,
                        raw_markdown=content,
                    ),
                )
                if parsed_obj_ids:
                    doc_out = await knowledge_service.bind_document_links(
                        db,
                        tenant_id,
                        existing_doc.id,
                        parsed_obj_ids,
                        relation=relation,  # type: ignore[arg-type]
                    )
                return _dumps_mcp(
                    {
                        "action": "updated",
                        "document_id": str(doc_out.id),
                        "title": doc_out.title,
                        "status": doc_out.status,
                        "active_version": doc_out.active_version,
                        "linked_object_ids": [str(x) for x in doc_out.linked_object_ids],
                        "note": "文档已更新并异步触发双版本零停机解析与向量化",
                    }
                ), False

            doc_out = await knowledge_service.create_markdown_document(
                db,
                tenant_id,
                api_key.created_by,
                MarkdownDocumentCreate(
                    title=title,
                    content=content,
                    doc_type=doc_type,  # type: ignore[arg-type]
                    tags=tags,
                    object_ids=parsed_obj_ids,
                    relation=relation,  # type: ignore[arg-type]
                ),
            )
            return _dumps_mcp(
                {
                    "action": "created",
                    "document_id": str(doc_out.id),
                    "title": doc_out.title,
                    "status": doc_out.status,
                    "linked_object_ids": [str(x) for x in doc_out.linked_object_ids],
                    "note": "文档已创建并入队异步解析与向量化",
                }
            ), False

        # ------------------------------------------------------------------
        # 11. search_actions
        # ------------------------------------------------------------------
        if name == "search_actions":
            q = str(args.get("query") or "").strip()
            ot_filter = str(args.get("object_type_code") or "").strip()
            top_k = max(1, min(int(args.get("top_k") or 8), 20))
            can_exec_approved = api_key_has_scope(api_key, "action:execute_approved")

            scored = []
            for act in schema.action_types:
                targets = list(act.target_object_type_codes or [])
                if ot_filter and ot_filter not in targets:
                    continue
                param_text = " ".join(
                    f"{p.name} {p.label} {p.description or ''}" for p in (act.input_schema or [])
                )
                s = _score_lexical(
                    q,
                    [
                        (act.code, 3.0),
                        (act.name, 2.5),
                        (act.description or "", 1.5),
                        (" ".join(targets), 1.8),
                        (param_text, 0.8),
                    ],
                )
                if not q or s > 0:
                    scored.append((s, act, targets))

            scored.sort(key=lambda x: x[0], reverse=True)
            matched = [
                {
                    "action_code": act.code,
                    "name": act.name,
                    "description": act.description,
                    "target_object_type_codes": targets,
                    "require_approval": act.require_approval,
                    "mcp_direct_executable": (not act.require_approval) or can_exec_approved,
                    "input_schema": [p.model_dump() for p in act.input_schema],
                }
                for _, act, targets in scored[:top_k]
            ]
            return _dumps_mcp(
                {
                    "total_available_actions": len(schema.action_types),
                    "matched_count": len(matched),
                    "actions": matched,
                }
            ), False

        # ------------------------------------------------------------------
        # 12. execute_action（含分级治理护栏）
        # ------------------------------------------------------------------
        if name == "execute_action":
            action_code = str(args.get("action_code") or "").strip()
            params = args.get("params") if isinstance(args.get("params"), dict) else {}
            if not action_code:
                return _dumps_mcp({"executed": False, "error": "缺少 action_code"}), True

            action_orm: ActionType | None = await db.scalar(
                select(ActionType).where(
                    ActionType.tenant_id == tenant_id,
                    ActionType.code == action_code,
                    ActionType.status == "active",
                )
            )
            if action_orm is None:
                return _dumps_mcp(
                    {
                        "executed": False,
                        "error": f"动作 '{action_code}' 不存在或已归档，请先调用 search_actions 查询",
                    }
                ), True

            # 分级治理护栏：require_approval=True 的高危动作禁止普通 action:execute 密钥经由无状态 MCP 直写
            if action_orm.require_approval and not api_key_has_scope(api_key, "action:execute_approved"):
                return _dumps_mcp(
                    {
                        "executed": False,
                        "blocked_by_governance": True,
                        "action_code": action_code,
                        "action_name": action_orm.name,
                        "require_approval": True,
                        "error": (
                            f"动作 '{action_code}' 属于需人工审批的高危动作（require_approval=True），"
                            "当前 API Key 未授予 action:execute_approved 权限，MCP 已拦截直写。"
                            "请改用免审批草稿态沉淀动作（如 save_creative_idea / register_code_asset_draft），"
                            "或在本体平台 Web 后台发起审批执行。"
                        ),
                    }
                ), True

            out, pending_embed_ids, outbound_url, emitted_event_ids = await action_service.execute_action(
                db,
                tenant_id,
                action_code,
                params,
                actor_type="mcp",
                actor_id=actor_id,
            )
            for obj_id in pending_embed_ids:
                background_tasks.add_task(
                    embedding_service.process_object_embedding,
                    tenant_id,
                    obj_id,
                )
            for event_id in emitted_event_ids:
                background_tasks.add_task(
                    event_dispatcher.dispatch_event_by_id,
                    tenant_id,
                    event_id,
                )
            if outbound_url:
                background_tasks.add_task(
                    action_service.dispatch_outbound_webhook,
                    outbound_url,
                    {
                        "event": "action.executed",
                        "tenant_id": str(tenant_id),
                        "actor_type": "mcp",
                        "actor_id": actor_id,
                        "action_code": out.action_code,
                        "action_name": out.action_name,
                        "params": params,
                        "results": out.results,
                    },
                )
            return _dumps_mcp(
                {
                    "executed": True,
                    **out.model_dump(mode="json"),
                }
            ), False

        return _dumps_mcp({"error": f"未实现的工具: {name}"}), True

    except ValidationError as exc:
        return _dumps_mcp(
            {
                "error": "工具参数校验失败，请核对参数类型与必填项后重试",
                "validation_errors": exc.errors(include_url=False),
            }
        ), True
    except AppException as exc:
        return _dumps_mcp({"error": exc.message, "details": exc.data}), True
    except Exception as exc:
        logger.exception("MCP tool '%s' execution error (tenant=%s)", name, tenant_id)
        return _dumps_mcp({"error": f"工具执行内部异常: {str(exc)[:300]}"}), True
