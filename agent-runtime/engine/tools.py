"""
本体标准 Tool 工厂：
- 9 个标准只读工具：
  search_ontology、traverse_path、aggregate_ontology、get_object_detail、
  query_subgraph、search_knowledge、list_events、search_schema、get_schema_detail
- 支持两种企业级写回动作暴露模式（由 ACTION_TOOL_MODE 控制）：
  1. progressive（渐进式发现，默认）/ auto（超过阈值自动切换）：
     仅注入 `search_actions` + `execute_action` 2 个通用工具，支持按 `target_object_type_codes` 精准过滤与关键词检索，
     支撑租户定义上百个 ActionType 而不撑爆 Function Calling Tool Schema。
  2. inline（平铺模式）：动态编译 `action__<code>` 强类型独立工具。
- 所有写回路径统一复用 `_execute_action_core`：动态 Pydantic 强校验 + LangGraph `interrupt()` 审批挂起 +
  `ref_object_type_code` 实体展示名回查防改派幻觉 + Langfuse 隐式审批质量打分。
"""
import json
import logging
import re
import uuid
from typing import Any, Literal

from langchain_core.tools import BaseTool, StructuredTool
from langgraph.types import interrupt
from pydantic import BaseModel, Field, ValidationError, create_model

from core.config import settings
from core.exceptions import AppException
from core.observability import record_langfuse_score
from core.ontology_client import OntologyServiceClient
from core.tracing import get_trace_id
from engine.projector import (
    build_schema_lookup,
    compact_object,
    project_graph_payload,
    project_search_payload,
    project_traverse_payload,
)

logger = logging.getLogger(__name__)

_MAX_TOOL_OUTPUT_CHARS = 16000
_TOKEN_SPLIT_RE = re.compile(r"[\s,，。、;；:/|_\-()（）\[\]【】]+")
_CJK_SPAN_RE = re.compile(r"[\u4e00-\u9fff]{2,}")


def _dumps_safe(data: Any) -> str:
    raw = json.dumps(data, ensure_ascii=False, default=str)
    if len(raw) > _MAX_TOOL_OUTPUT_CHARS:
        return raw[:_MAX_TOOL_OUTPUT_CHARS] + "...(已截断，请缩小查询范围或减少 expand_depth)"
    return raw


def should_use_progressive_actions(
    action_count: int,
    mode: str | None = None,
) -> bool:
    """判断当前是否应使用 search_actions + execute_action 渐进式模式"""
    resolved = (mode or settings.action_tool_mode or "progressive").strip().lower()
    if resolved == "progressive":
        return True
    if resolved == "inline":
        return False
    return action_count > settings.action_inline_threshold


def _tokenize_search_query(query: str) -> list[str]:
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


def _score_lexical_fields(query: str, weighted_fields: list[tuple[str, float]]) -> float:
    q = query.strip().lower()
    if not q:
        return 1.0
    tokens = _tokenize_search_query(q)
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


# ---------------------------------------------------------------------------
# 标准只读工具入参 Schema
# ---------------------------------------------------------------------------


class PropertyFilterArg(BaseModel):
    field: str = Field(description="属性字段名，必须来自元模型 properties_schema")
    op: Literal["eq", "ne", "gt", "gte", "lt", "lte", "in", "contains"] = Field(
        default="eq",
        description="比较操作符",
    )
    value: Any = Field(description="比较目标值")


class SearchOntologyArgs(BaseModel):
    query: str | None = Field(
        default=None,
        description="改写后的干净语义检索关键词（可选；纯结构化过滤可不传）",
    )
    object_type_codes: list[str] | None = Field(
        default=None,
        description="限定的对象类型编码列表，如 ['house'] 或 ['community']",
    )
    states: list[str] | None = Field(
        default=None,
        description="限定的实体生命周期状态列表，如 ['listed'] 或 ['active']",
    )
    property_filters: list[PropertyFilterArg] = Field(
        default_factory=list,
        description="针对 JSONB properties 的结构化 AND 过滤条件列表",
    )
    top_k: int = Field(default=10, ge=1, le=30, description="最多返回命中条数")
    min_score: float = Field(default=0.0, ge=0.0, le=1.0, description="语义相似度最低阈值（仅传 query 时生效）")
    expand_depth: int = Field(
        default=0,
        ge=0,
        le=3,
        description="对命中实体自动向外展开关联图谱的跳数（0 不展开，1~3 展开邻居与边）",
    )
    expand_direction: Literal["out", "in", "both"] = Field(
        default="both",
        description="图展开方向：out / in / both",
    )
    expand_link_type_codes: list[str] | None = Field(
        default=None,
        description="可选：图展开时仅沿指定关系编码遍历",
    )


class QuerySubgraphArgs(BaseModel):
    object_id: str = Field(description="起点对象实例 UUID")
    depth: int = Field(default=1, ge=1, le=3, description="图展开跳数（1~3）")
    direction: Literal["out", "in", "both"] = Field(default="both", description="遍历方向：out / in / both")
    link_type_codes: list[str] | None = Field(
        default=None,
        description="可选：仅沿指定关系类型编码遍历（如 ['community_has_house']）",
    )
    max_nodes: int = Field(default=50, ge=1, le=200, description="最多返回节点数")


class GetObjectDetailArgs(BaseModel):
    object_id: str = Field(
        description="要读取完整未截断属性的单个对象实例 UUID"
    )


class TraverseStepArg(BaseModel):
    link_type_code: str = Field(
        description="本跳要走的关系类型编码（必须来自元模型 LinkTypes，如 'req_has_test_case' / 'product_has_developer'）"
    )
    direction: Literal["out", "in"] = Field(
        description="严格单向遍历方向：对照元模型 `source ──▶ target`，从 source 走到 target 填 'out'，从 target 反查 source 填 'in'"
    )
    edge_filters: list[PropertyFilterArg] = Field(
        default_factory=list,
        description="可选：对本跳关系边 properties 的 AND 过滤（如 modules contains '退款核心引擎'）",
    )
    target_states: list[str] | None = Field(
        default=None,
        description="可选：限定本跳到达实体的生命周期状态列表（如 ['active']）",
    )
    target_filters: list[PropertyFilterArg] = Field(
        default_factory=list,
        description="可选：对本跳到达实体 properties 的 AND 过滤",
    )


class TraversePathArgs(BaseModel):
    start_object_ids: list[str] = Field(
        min_length=1,
        max_length=50,
        description="起始对象实例 UUID 列表（1~50 个）",
    )
    steps: list[TraverseStepArg] = Field(
        min_length=1,
        max_length=6,
        description=(
            "按执行顺序排列的 1~6 跳定向路径步骤。"
            "示例：从 test_case 追到在岗主责 developer，可按序填 4 步："
            "req_has_test_case(in) -> release_includes_req(in) -> product_has_release(in) -> product_has_developer(out)"
        ),
    )
    per_hop_limit: int = Field(
        default=200,
        ge=1,
        le=500,
        description="单跳去重节点数熔断上限（1~500），超限自动中止防止扇出爆炸",
    )
    return_intermediate: bool = Field(
        default=True,
        description="True 返回路径各层节点与边；False 仅返回终点节点与最后一跳边（最省上下文）",
    )


class AggregateMetricArg(BaseModel):
    op: Literal["count", "sum", "avg", "min", "max"] = Field(
        default="count",
        description="聚合函数：count（去重计数）/ sum / avg / min / max",
    )
    field: str | None = Field(
        default=None,
        description="op 为 sum/avg/min/max 时必填，必须来自该对象类型 properties_schema 中的 int/float 数值字段名",
    )
    alias: str | None = Field(
        default=None,
        description="可选：结果指标别名（如 'bug_count'、'avg_price'）",
    )


class AggregateLinkScopeArg(BaseModel):
    object_id: str = Field(description="限定范围的锚点对象实例 UUID（如某版本或某产品 UUID）")
    link_type_code: str = Field(description="连接锚点对象与待统计对象的关系类型编码")
    direction: Literal["out", "in"] = Field(
        description="以锚点 object_id 为视角：out 表示 object_id → 待统计对象，in 表示 待统计对象 → object_id"
    )


class GroupByLinkSpecArg(BaseModel):
    link_type_code: str = Field(description="按关联邻居分组的关系类型编码（如 'developer_assigned_bug'）")
    direction: Literal["out", "in"] = Field(
        description="以待统计对象为视角：若关系定义为 `developer ──▶ bug`，统计 `bug` 按开发分组应填 'in'；若统计 `developer` 按其负责对象分组则填 'out'"
    )


class AggregateOntologyArgs(BaseModel):
    object_type_code: str = Field(description="要统计的对象类型编码（必须来自元模型 ObjectTypes，如 'bug'、'house'）")
    states: list[str] | None = Field(
        default=None,
        description="可选：限定实体生命周期状态列表",
    )
    property_filters: list[PropertyFilterArg] = Field(
        default_factory=list,
        description="可选：针对 JSONB properties 的多条件 AND 过滤",
    )
    link_scope: AggregateLinkScopeArg | None = Field(
        default=None,
        description="可选：仅统计与某个指定实体相连的对象子集",
    )
    group_by: list[str] = Field(
        default_factory=list,
        max_length=3,
        description="可选：最多 3 个分组维度，仅允许 'state' 或该对象类型 properties_schema 中的属性名",
    )
    group_by_link: GroupByLinkSpecArg | None = Field(
        default=None,
        description="可选：按相邻实体分组统计（自动返回邻居 peer_id 与 peer_title，未关联归为 '未关联'）",
    )
    metrics: list[AggregateMetricArg] = Field(
        default_factory=lambda: [AggregateMetricArg(op="count")],
        min_length=1,
        max_length=6,
        description="聚合指标列表（1~6 项），默认仅统计 count",
    )
    order_by_metric: str | None = Field(
        default=None,
        description="可选：按哪个指标别名降序排序，默认按第一个指标降序",
    )
    limit: int = Field(default=50, ge=1, le=200, description="最多返回的分组行数（1~200）")


class ListEventsArgs(BaseModel):
    object_id: str | None = Field(default=None, description="按对象实例 UUID 过滤变更履历")
    event_type: str | None = Field(
        default=None,
        description="按事件类型过滤，如 object.created / object.state_changed / action.executed",
    )
    page_size: int = Field(default=15, ge=1, le=50, description="返回最近条数")


class SearchSchemaArgs(BaseModel):
    query: str | None = Field(
        default=None,
        description="按中文业务名、编码、描述或字段名检索对象类型与关系类型（可留空并配合 object_type_code 精确过滤）",
    )
    kind: Literal["all", "object", "link"] = Field(
        default="all",
        description="检索范围：all（对象与关系）/ object（仅对象类型）/ link（仅关系类型）",
    )
    object_type_code: str | None = Field(
        default=None,
        description="可选：按对象类型编码精确筛选其自身定义及所有出/入关系类型（含方向标注）",
    )
    top_k: int = Field(default=10, ge=1, le=30, description="每类最多返回条数")


class GetSchemaDetailArgs(BaseModel):
    object_type_code: str = Field(description="要查看详细字段、关联关系与关联动作的对象类型编码")


class SearchActionsArgs(BaseModel):
    query: str | None = Field(
        default=None,
        description="按动作中文名、编码、描述或参数名检索（如 '调价'、'改派经纪人'、'提交缺陷'、'测试用例'）",
    )
    object_type_code: str | None = Field(
        default=None,
        description="可选：按目标对象类型编码精准过滤关联动作（如 'house'、'bug'、'requirement'）",
    )
    top_k: int = Field(default=8, ge=1, le=20, description="最多返回动作数量")


class ExecuteActionArgs(BaseModel):
    action_code: str = Field(
        min_length=1,
        description="要执行的动作编码（必须先通过 search_actions 确认存在并核对 input_schema）",
    )
    params: dict[str, Any] = Field(
        default_factory=dict,
        description="动作参数字典，须严格符合 search_actions 返回的 input_schema 定义（UUID 必须来自真实检索结果）",
    )


class SearchKnowledgeArgs(BaseModel):
    query: str = Field(min_length=1, description="要在知识库文档中检索的问题、专有名词、错误码或语义关键词")
    search_mode: Literal["hybrid", "vector", "keyword"] = Field(
        default="hybrid",
        description="检索模式：hybrid（向量+关键词双路RRF混合，默认）/ vector（纯语义）/ keyword（纯词法精确匹配）",
    )
    neighbor_window: int = Field(
        default=1,
        ge=0,
        le=2,
        description="上下文补全窗口：命中分块时自动带出同章节前后相邻块数量（默认 1，防止规则与表格割裂）",
    )
    use_rerank: bool = Field(
        default=False,
        description="可选：是否启用 Rerank 精排模型（未配置时自动走 RRF）",
    )
    object_ids: list[str] | None = Field(
        default=None,
        description="可选：限定仅在挂载到这些本体对象 UUID（如某产品/版本/需求）的文档范围内检索",
    )
    expand_depth: int = Field(
        default=0,
        ge=0,
        le=3,
        description="传入 object_ids 时，是否沿本体图谱向外展开 1~3 跳并纳入关联对象挂载的文档",
    )
    expand_direction: Literal["out", "in", "both"] = Field(
        default="both",
        description="图谱范围展开方向：out / in / both",
    )
    doc_types: list[Literal["prd", "test_report", "design", "manual", "other"]] | None = Field(
        default=None,
        description="可选：按文档分类过滤，如 ['prd'] 或 ['test_report', 'design']",
    )
    top_k: int = Field(default=6, ge=1, le=20, description="最多返回文档分块数量")
    min_score: float = Field(default=0.0, ge=0.0, le=1.0, description="最低相似度/匹配阈值")


# ---------------------------------------------------------------------------
# 动态 Pydantic 参数编译与统一 Action 执行核心（HITL 审批 + 防改派幻觉 + 隐式打分）
# ---------------------------------------------------------------------------


def _prop_def_to_pydantic_field(prop: dict[str, Any]) -> tuple[Any, Any]:
    prop_type = prop.get("type", "string")
    required = bool(prop.get("required", False))
    default = prop.get("default")
    label = prop.get("label", prop["name"])
    desc = prop.get("description") or label
    enum_values = prop.get("enum_values")
    ref_code = prop.get("ref_object_type_code")

    py_type: Any
    if prop_type == "int":
        py_type = int
    elif prop_type == "float":
        py_type = float
    elif prop_type == "bool":
        py_type = bool
    elif prop_type == "array":
        py_type = list[Any]
    elif prop_type == "json":
        py_type = Any
    elif prop_type == "enum" and enum_values:
        py_type = Literal[*tuple(enum_values)]
        desc = f"{desc}（可选值: {enum_values}）"
    else:
        py_type = str
        if ref_code:
            desc = f"{desc}（必须传入对象类型 `{ref_code}` 的真实实体 UUID，严禁编造）"

    if required and default is None:
        return py_type, Field(description=desc)
    return py_type | None, Field(default=default, description=desc)


def _compile_action_args_model(action_def: dict[str, Any]) -> type[BaseModel]:
    action_code: str = action_def["code"]
    fields: dict[str, tuple[Any, Any]] = {}
    for prop in action_def.get("input_schema") or []:
        fields[prop["name"]] = _prop_def_to_pydantic_field(prop)
    return create_model(f"Action_{action_code}_Args", **fields)


async def _execute_action_core(
    client: OntologyServiceClient,
    tenant_id: uuid.UUID,
    action_def: dict[str, Any],
    raw_params: dict[str, Any],
    actor_id: str | None,
) -> str:
    """
    统一动作执行核心（供 progressive 模式 execute_action 与 inline 模式 action__<code> 共用）：
    1. 动态 Pydantic 强类型校验，出错时直接返回清晰校验错误与完整 input_schema 供 LLM 自纠
    2. require_approval=True 时触发 LangGraph interrupt() 挂起等待审批
    3. 自动识别审批人修改的字段并回查 ref_object_type_code 展示名，彻底消除改派后幻觉
    4. 向 Langfuse 上报隐式审批质量指标（approved / approved_with_edits / rejected）
    """
    action_code: str = action_def["code"]
    action_name: str = action_def["name"]
    require_approval: bool = bool(action_def.get("require_approval", False))
    desc = action_def.get("description") or action_name
    input_schema = action_def.get("input_schema") or []

    # 1. 运行时动态 Pydantic 强类型校验
    args_model = _compile_action_args_model(action_def)
    try:
        validated = args_model.model_validate(raw_params or {})
        params = {k: v for k, v in validated.model_dump().items() if v is not None}
    except ValidationError as exc:
        return _dumps_safe(
            {
                "executed": False,
                "action_code": action_code,
                "error": "动作参数校验未通过，请严格对照 input_schema 修正后重试",
                "validation_errors": exc.errors(include_url=False),
                "input_schema": input_schema,
            }
        )

    original_params = dict(params)
    approval_comment: str | None = None
    modified_fields: dict[str, dict[str, Any]] = {}

    # 2. 人工审批中断与改参回查
    if require_approval:
        resume_payload = interrupt(
            {
                "type": "action_approval",
                "action_code": action_code,
                "action_name": action_name,
                "description": desc,
                "input_schema": input_schema,
                "params": params,
            }
        )
        if isinstance(resume_payload, dict):
            decision = str(resume_payload.get("decision", "reject")).lower()
            edited = resume_payload.get("edited_params")
            approval_comment = resume_payload.get("comment")
        else:
            decision = "approve" if resume_payload is True else "reject"
            edited = None
            approval_comment = None

        trace_id = get_trace_id()
        if decision != "approve":
            if trace_id:
                record_langfuse_score(
                    trace_id=trace_id,
                    name="approval_outcome",
                    value="rejected",
                    data_type="CATEGORICAL",
                    comment=approval_comment or "rejected",
                    metadata={"action_code": action_code},
                )
            return _dumps_safe(
                {
                    "approved": False,
                    "action_code": action_code,
                    "rejected_reason": approval_comment or "审批人拒绝执行该操作",
                }
            )
        if isinstance(edited, dict):
            params.update(edited)

        # 精确识别审批人修改的参数，并对声明了 ref_object_type_code 的对象 UUID 自动回查展示名
        schema_by_name = {
            p["name"]: p for p in input_schema if isinstance(p, dict) and p.get("name")
        }
        for k in sorted(set(original_params.keys()) | set(params.keys())):
            before_v = original_params.get(k)
            after_v = params.get(k)
            if before_v != after_v:
                diff_entry: dict[str, Any] = {"before": before_v, "after": after_v}
                prop_def = schema_by_name.get(k) or {}
                if prop_def.get("ref_object_type_code"):
                    for side, raw_id in (("before_label", before_v), ("after_label", after_v)):
                        if isinstance(raw_id, str) and raw_id.strip():
                            try:
                                obj_info = await client.get_object(
                                    tenant_id, raw_id.strip(), actor_id=actor_id
                                )
                                if isinstance(obj_info, dict):
                                    title = obj_info.get("title") or raw_id
                                    ext = obj_info.get("external_id")
                                    diff_entry[side] = f"{title} ({ext})" if ext else title
                            except Exception:
                                pass
                modified_fields[k] = diff_entry

        if trace_id:
            record_langfuse_score(
                trace_id=trace_id,
                name="approval_outcome",
                value="approved_with_edits" if modified_fields else "approved",
                data_type="CATEGORICAL",
                comment=approval_comment,
                metadata={
                    "action_code": action_code,
                    "modified_fields": list(modified_fields.keys()),
                },
            )

    # 3. 执行下游本体受控动作
    try:
        result = await client.execute_action(
            tenant_id,
            action_code,
            params,
            actor_id=actor_id,
        )
        payload_out: dict[str, Any] = {
            "approved": True,
            "executed": True,
            "action_code": action_code,
            "effective_params": params,
            "result": result,
        }
        if approval_comment:
            payload_out["approval_comment"] = approval_comment
        if modified_fields:
            payload_out["approver_modified_params"] = modified_fields
            payload_out["notice"] = (
                "重要：审批人在批准前修改了参数（见 approver_modified_params），"
                "本次动作已按 effective_params 实际落库执行完毕，总结时务必以修改后的最终实体和参数为准，不得沿用修改前的原推荐值！"
            )
        else:
            payload_out["notice"] = "审批已通过且动作已真实落库执行完毕，请直接汇报最终执行结果。"
        return _dumps_safe(payload_out)
    except AppException as exc:
        return _dumps_safe(
            {
                "executed": False,
                "action_code": action_code,
                "effective_params": params,
                "error": exc.message,
                "details": exc.data,
            }
        )


def _build_inline_action_tool(
        client: OntologyServiceClient,
        tenant_id: uuid.UUID,
        action_def: dict[str, Any],
        actor_id: str | None,
) -> StructuredTool:
    action_code: str = action_def["code"]
    action_name: str = action_def["name"]
    require_approval: bool = bool(action_def.get("require_approval", False))
    desc = action_def.get("description") or action_name
    approval_note = "（执行前需人工审批确认）" if require_approval else ""
    args_model = _compile_action_args_model(action_def)

    async def _run_action(**kwargs: Any) -> str:
        return await _execute_action_core(client, tenant_id, action_def, kwargs, actor_id)

    return StructuredTool.from_function(
        coroutine=_run_action,
        name=f"action__{action_code}",
        description=f"执行企业本体动作【{action_name}】{approval_note}：{desc}",
        args_schema=args_model,
    )


def _infer_action_targets(action_def: dict[str, Any]) -> list[str]:
    """优先使用 ActionType.target_object_type_codes，缺省时从 input_schema / operations 兜底"""
    explicit = action_def.get("target_object_type_codes")
    if isinstance(explicit, list) and explicit:
        return [str(c) for c in explicit if c]
    inferred: list[str] = []
    for op in action_def.get("operations") or []:
        code = op.get("object_type_code")
        if code and code not in inferred:
            inferred.append(str(code))
    for prop in action_def.get("input_schema") or []:
        ref = prop.get("ref_object_type_code")
        if ref and ref not in inferred:
            inferred.append(str(ref))
    return inferred


def build_ontology_tools(
        client: OntologyServiceClient,
        tenant_id: uuid.UUID,
        schema_ctx: dict[str, Any],
        *,
        actor_id: str | None = None,
        allow_actions: bool = True,
        allowed_action_codes: list[str] | None = None,
        action_tool_mode: str | None = None,
) -> list[BaseTool]:
    """
    为指定租户构造完整本体 Tool 集合：
    - 9 个标准只读工具（search_ontology / traverse_path / aggregate_ontology / get_object_detail /
      query_subgraph / search_knowledge / list_events / search_schema / get_schema_detail）
    - 写回动作工具（progressive 模式下仅注入 search_actions + execute_action 2 个工具，
      inline 模式下平铺为 action__<code>）
    """
    obj_type_map, _ = build_schema_lookup(schema_ctx)
    object_types_list: list[dict[str, Any]] = schema_ctx.get("object_types") or []
    link_types_list: list[dict[str, Any]] = schema_ctx.get("link_types") or []
    type_id_to_code = {t["id"]: t["code"] for t in object_types_list if t.get("id")}

    all_actions: list[dict[str, Any]] = schema_ctx.get("action_types") or []
    allowed_set = set(allowed_action_codes) if allowed_action_codes is not None else None
    available_actions: list[dict[str, Any]] = [
        act for act in all_actions
        if allowed_set is None or act.get("code") in allowed_set
    ]
    available_action_map: dict[str, dict[str, Any]] = {
        act["code"]: act for act in available_actions if act.get("code")
    }

    async def _search_ontology(
            query: str | None = None,
            object_type_codes: list[str] | None = None,
            states: list[str] | None = None,
            property_filters: list[PropertyFilterArg] | None = None,
            top_k: int = 10,
            min_score: float = 0.0,
            expand_depth: int = 0,
            expand_direction: Literal["out", "in", "both"] = "both",
            expand_link_type_codes: list[str] | None = None,
    ) -> str:
        body: dict[str, Any] = {
            "query": query,
            "object_type_codes": object_type_codes,
            "states": states,
            "property_filters": [
                f.model_dump() if isinstance(f, BaseModel) else f
                for f in (property_filters or [])
            ],
            "top_k": top_k,
            "min_score": min_score if query else 0.0,
            "expand_depth": expand_depth,
            "expand_direction": expand_direction,
            "expand_link_type_codes": expand_link_type_codes,
        }
        try:
            data = await client.hybrid_search(tenant_id, body, actor_id=actor_id)
            projected = project_search_payload(data, schema_ctx)
            return _dumps_safe(projected)
        except AppException as exc:
            return _dumps_safe({"error": exc.message, "details": exc.data})

    async def _traverse_path(
            start_object_ids: list[str],
            steps: list[TraverseStepArg],
            per_hop_limit: int = 200,
            return_intermediate: bool = True,
    ) -> str:
        serialized_steps: list[dict[str, Any]] = []
        for s in steps:
            if isinstance(s, BaseModel):
                serialized_steps.append(s.model_dump())
            else:
                serialized_steps.append(dict(s))
        body: dict[str, Any] = {
            "start_object_ids": start_object_ids,
            "steps": serialized_steps,
            "per_hop_limit": per_hop_limit,
            "return_intermediate": return_intermediate,
        }
        try:
            data = await client.traverse_path(tenant_id, body, actor_id=actor_id)
            projected = project_traverse_payload(data, schema_ctx)
            return _dumps_safe(projected)
        except AppException as exc:
            return _dumps_safe({"error": exc.message, "details": exc.data})

    async def _aggregate_ontology(
            object_type_code: str,
            states: list[str] | None = None,
            property_filters: list[PropertyFilterArg] | None = None,
            link_scope: AggregateLinkScopeArg | None = None,
            group_by: list[str] | None = None,
            group_by_link: GroupByLinkSpecArg | None = None,
            metrics: list[AggregateMetricArg] | None = None,
            order_by_metric: str | None = None,
            limit: int = 50,
    ) -> str:
        body: dict[str, Any] = {
            "object_type_code": object_type_code,
            "states": states,
            "property_filters": [
                f.model_dump() if isinstance(f, BaseModel) else f
                for f in (property_filters or [])
            ],
            "link_scope": (
                link_scope.model_dump() if isinstance(link_scope, BaseModel) else link_scope
            ),
            "group_by": group_by or [],
            "group_by_link": (
                group_by_link.model_dump() if isinstance(group_by_link, BaseModel) else group_by_link
            ),
            "metrics": [
                m.model_dump() if isinstance(m, BaseModel) else m
                for m in (metrics or [AggregateMetricArg(op="count")])
            ],
            "order_by_metric": order_by_metric,
            "limit": limit,
        }
        try:
            data = await client.aggregate_objects(tenant_id, body, actor_id=actor_id)
            return _dumps_safe(data)
        except AppException as exc:
            return _dumps_safe({"error": exc.message, "details": exc.data})

    async def _get_object_detail(object_id: str) -> str:
        try:
            data = await client.get_object(tenant_id, object_id, actor_id=actor_id)
            if not isinstance(data, dict):
                return _dumps_safe(data)
            detail = compact_object(data, obj_type_map, truncate_long_strings=False)
            if data.get("created_at"):
                detail["created_at"] = data["created_at"]
            if data.get("updated_at"):
                detail["updated_at"] = data["updated_at"]
            return _dumps_safe(detail)
        except AppException as exc:
            return _dumps_safe({"error": exc.message, "details": exc.data})

    async def _query_subgraph(
            object_id: str,
            depth: int = 1,
            direction: Literal["out", "in", "both"] = "both",
            link_type_codes: list[str] | None = None,
            max_nodes: int = 50,
    ) -> str:
        try:
            data = await client.query_subgraph(
                tenant_id,
                object_id,
                depth=depth,
                direction=direction,
                link_type_codes=link_type_codes,
                max_nodes=max_nodes,
                actor_id=actor_id,
            )
            projected = project_graph_payload(data, schema_ctx)
            return _dumps_safe(projected)
        except AppException as exc:
            return _dumps_safe({"error": exc.message})

    async def _list_events(
            object_id: str | None = None,
            event_type: str | None = None,
            page_size: int = 15,
    ) -> str:
        try:
            data = await client.list_events(
                tenant_id,
                object_id=object_id,
                event_type=event_type,
                page=1,
                page_size=page_size,
                actor_id=actor_id,
            )
            return _dumps_safe(data)
        except AppException as exc:
            return _dumps_safe({"error": exc.message})

    async def _search_schema(
            query: str | None = None,
            kind: Literal["all", "object", "link"] = "all",
            object_type_code: str | None = None,
            top_k: int = 10,
    ) -> str:
        q = (query or "").strip()
        ot_filter = (object_type_code or "").strip()
        result: dict[str, Any] = {
            "total_object_types": len(object_types_list),
            "total_link_types": len(link_types_list),
        }

        if kind in ("all", "object"):
            scored_objs: list[tuple[float, dict[str, Any]]] = []
            for ot in object_types_list:
                if ot_filter and ot.get("code") != ot_filter:
                    continue
                prop_text = " ".join(
                    f"{p.get('name', '')} {p.get('label', '')} {p.get('description', '')}"
                    for p in (ot.get("properties_schema") or [])
                )
                score = _score_lexical_fields(
                    q,
                    [
                        (str(ot.get("code") or ""), 3.0),
                        (str(ot.get("name") or ""), 2.5),
                        (str(ot.get("description") or ""), 1.2),
                        (prop_text, 0.8),
                    ],
                )
                if not q or score > 0:
                    scored_objs.append((score, ot))
            scored_objs.sort(key=lambda x: x[0], reverse=True)
            top_objs = [ot for _, ot in scored_objs[:top_k]]
            include_full_props = len(top_objs) <= 5
            result["object_types"] = [
                {
                    "code": ot["code"],
                    "name": ot["name"],
                    "description": ot.get("description"),
                    "state_config": ot.get("state_config"),
                    **(
                        {"properties_schema": ot.get("properties_schema") or []}
                        if include_full_props
                        else {
                            "property_names": [
                                p.get("name") for p in (ot.get("properties_schema") or []) if p.get("name")
                            ]
                        }
                    ),
                }
                for ot in top_objs
            ]

        if kind in ("all", "link"):
            scored_links: list[tuple[float, dict[str, Any], str | None]] = []
            for lt in link_types_list:
                src_code = type_id_to_code.get(lt.get("source_type_id"), str(lt.get("source_type_id") or ""))
                tgt_code = type_id_to_code.get(lt.get("target_type_id"), str(lt.get("target_type_id") or ""))
                dir_from_ot: str | None = None
                if ot_filter:
                    if src_code == ot_filter and tgt_code == ot_filter:
                        dir_from_ot = "both"
                    elif src_code == ot_filter:
                        dir_from_ot = "out"
                    elif tgt_code == ot_filter:
                        dir_from_ot = "in"
                    else:
                        continue
                edge_prop_text = " ".join(
                    f"{p.get('name', '')} {p.get('label', '')}"
                    for p in (lt.get("properties_schema") or [])
                )
                score = _score_lexical_fields(
                    q,
                    [
                        (str(lt.get("code") or ""), 3.0),
                        (str(lt.get("name") or ""), 2.5),
                        (str(lt.get("reverse_name") or ""), 2.0),
                        (f"{src_code} {tgt_code}", 1.8),
                        (edge_prop_text, 0.8),
                    ],
                )
                if not q or score > 0:
                    scored_links.append((score, lt, dir_from_ot))
            scored_links.sort(key=lambda x: x[0], reverse=True)
            formatted_links: list[dict[str, Any]] = []
            for _, lt, dir_from_ot in scored_links[:top_k]:
                entry: dict[str, Any] = {
                    "code": lt["code"],
                    "name": lt["name"],
                    "reverse_name": lt.get("reverse_name"),
                    "source_type_code": type_id_to_code.get(lt.get("source_type_id"), lt.get("source_type_id")),
                    "target_type_code": type_id_to_code.get(lt.get("target_type_id"), lt.get("target_type_id")),
                    "cardinality": lt.get("cardinality"),
                    "properties_schema": lt.get("properties_schema") or [],
                }
                if dir_from_ot is not None:
                    entry["direction_from_object"] = dir_from_ot
                formatted_links.append(entry)
            result["link_types"] = formatted_links

        return _dumps_safe(result)

    async def _get_schema_detail(object_type_code: str) -> str:
        target = next((t for t in object_types_list if t["code"] == object_type_code), None)
        if target is None:
            return _dumps_safe({"error": f"对象类型 '{object_type_code}' 不存在，可先调用 search_schema 检索"})
        related_links = []
        for lt in link_types_list:
            if lt["source_type_id"] == target["id"] or lt["target_type_id"] == target["id"]:
                related_links.append(
                    {
                        **lt,
                        "source_type_code": type_id_to_code.get(lt["source_type_id"], lt["source_type_id"]),
                        "target_type_code": type_id_to_code.get(lt["target_type_id"], lt["target_type_id"]),
                    }
                )
        related_actions = [
            {
                "code": act["code"],
                "name": act["name"],
                "require_approval": bool(act.get("require_approval", False)),
            }
            for act in available_actions
            if object_type_code in _infer_action_targets(act)
        ]
        return _dumps_safe(
            {
                "object_type": target,
                "related_link_types": related_links,
                "related_actions": related_actions,
            }
        )

    async def _search_knowledge(
            query: str,
            search_mode: Literal["hybrid", "vector", "keyword"] = "hybrid",
            neighbor_window: int = 1,
            use_rerank: bool = False,
            object_ids: list[str] | None = None,
            expand_depth: int = 0,
            expand_direction: Literal["out", "in", "both"] = "both",
            doc_types: list[Literal["prd", "test_report", "design", "manual", "other"]] | None = None,
            top_k: int = 6,
            min_score: float = 0.0,
    ) -> str:
        body: dict[str, Any] = {
            "query": query,
            "search_mode": search_mode,
            "rewrite_query": False,  # Agent 对话本身负责改写，避免双重写叠加延迟
            "use_rerank": use_rerank,
            "neighbor_window": neighbor_window,
            "object_ids": object_ids,
            "expand_depth": expand_depth,
            "expand_direction": expand_direction,
            "doc_types": doc_types,
            "top_k": top_k,
            "min_score": min_score,
        }
        try:
            data = await client.search_knowledge(tenant_id, body, actor_id=actor_id)
            return _dumps_safe(data)
        except AppException as exc:
            return _dumps_safe({"error": exc.message, "details": exc.data})

    tools: list[BaseTool] = [
        StructuredTool.from_function(
            coroutine=_search_ontology,
            name="search_ontology",
            description="混合检索企业本体实体：支持自然语言语义召回、对象类型/状态/JSONB属性精确过滤及1~3跳关联图谱展开",
            args_schema=SearchOntologyArgs,
        ),
        StructuredTool.from_function(
            coroutine=_traverse_path,
            name="traverse_path",
            description=(
                "定向多跳路径查询管道（1~6跳）：已知明确关系链路时首选！"
                "支持逐跳指定 link_type_code、单向 direction('out'/'in')、边属性过滤 edge_filters、目标状态与属性过滤，"
                "内置单跳熔断防扇出爆炸，一次调用精准直达目标节点并保留关系边属性"
            ),
            args_schema=TraversePathArgs,
        ),
        StructuredTool.from_function(
            coroutine=_aggregate_ontology,
            name="aggregate_ontology",
            description=(
                "数据库原生聚合统计：用于计数(count)、求和(sum)、均值(avg)、最值(min/max)、"
                "按状态/属性/关联邻居(group_by_link)分组统计与排行。"
                "凡涉及“有多少个/各人分布/均值/最高最低”等统计问题必须使用本工具，严禁靠 search_ontology 拉列表手数"
            ),
            args_schema=AggregateOntologyArgs,
        ),
        StructuredTool.from_function(
            coroutine=_get_object_detail,
            name="get_object_detail",
            description="按对象 UUID 读取单个实体的完整未截断属性详情（当列表或图谱中长文本字段被截断时调用）",
            args_schema=GetObjectDetailArgs,
        ),
        StructuredTool.from_function(
            coroutine=_search_knowledge,
            name="search_knowledge",
            description="语义检索企业知识库文档（PRD需求文档、测试报告、设计方案、操作手册等），支持全局召回或按本体对象UUID及1~3跳图谱作用域精准过滤，返回带文档标题、章节面包屑与页码溯源的片段",
            args_schema=SearchKnowledgeArgs,
        ),
        StructuredTool.from_function(
            coroutine=_query_subgraph,
            name="query_subgraph",
            description="从指定实体 UUID 出发做 1~3 跳探索性邻居子图展开（适用于不确定周围有哪些关系时的局部概览；已知路径请优先用 traverse_path）",
            args_schema=QuerySubgraphArgs,
        ),
        StructuredTool.from_function(
            coroutine=_list_events,
            name="list_events",
            description="查询本体对象或租户的变更审计履历（如入职时间、状态变更记录、历史动作执行记录）",
            args_schema=ListEventsArgs,
        ),
        StructuredTool.from_function(
            coroutine=_search_schema,
            name="search_schema",
            description="按关键词或 object_type_code 渐进式检索当前租户的对象类型（ObjectType）与关系类型（LinkType），在大规模元模型场景下精准发现目标类型与有向关系边",
            args_schema=SearchSchemaArgs,
        ),
        StructuredTool.from_function(
            coroutine=_get_schema_detail,
            name="get_schema_detail",
            description="查看某个对象类型的完整字段定义、枚举值、状态机、关联关系类型及关联写回动作",
            args_schema=GetSchemaDetailArgs,
        ),
    ]

    if allow_actions and available_actions:
        if should_use_progressive_actions(len(available_actions), mode=action_tool_mode):
            async def _search_actions(
                query: str | None = None,
                object_type_code: str | None = None,
                top_k: int = 8,
            ) -> str:
                q = (query or "").strip()
                ot_filter = (object_type_code or "").strip()
                scored: list[tuple[float, dict[str, Any], list[str]]] = []
                for act in available_actions:
                    targets = _infer_action_targets(act)
                    if ot_filter and ot_filter not in targets:
                        continue
                    param_text = " ".join(
                        f"{p.get('name', '')} {p.get('label', '')} {p.get('description', '')}"
                        for p in (act.get("input_schema") or [])
                    )
                    score = _score_lexical_fields(
                        q,
                        [
                            (str(act.get("code") or ""), 3.0),
                            (str(act.get("name") or ""), 2.5),
                            (str(act.get("description") or ""), 1.5),
                            (" ".join(targets), 1.8),
                            (param_text, 0.8),
                        ],
                    )
                    if not q or score > 0:
                        scored.append((score, act, targets))

                scored.sort(key=lambda x: x[0], reverse=True)
                matched = [
                    {
                        "action_code": act["code"],
                        "name": act["name"],
                        "description": act.get("description"),
                        "target_object_type_codes": targets,
                        "require_approval": bool(act.get("require_approval", False)),
                        "input_schema": act.get("input_schema") or [],
                    }
                    for _, act, targets in scored[:top_k]
                ]
                return _dumps_safe(
                    {
                        "total_available_actions": len(available_actions),
                        "matched_count": len(matched),
                        "actions": matched,
                        "hint": (
                            "调用 execute_action(action_code='<编码>', params={...}) 执行目标动作；"
                            "若未找到匹配项可放宽 query 或省略 object_type_code 重搜。"
                        ),
                    }
                )

            async def _execute_action(
                action_code: str,
                params: dict[str, Any] | None = None,
            ) -> str:
                code = (action_code or "").strip()
                act_def = available_action_map.get(code)
                if act_def is None:
                    return _dumps_safe(
                        {
                            "executed": False,
                            "error": f"动作编码 '{code}' 不存在或当前无权执行，请先调用 search_actions 查询可用动作清单",
                        }
                    )
                return await _execute_action_core(
                    client, tenant_id, act_def, params or {}, actor_id
                )

            tools.append(
                StructuredTool.from_function(
                    coroutine=_search_actions,
                    name="search_actions",
                    description=(
                        "检索当前租户允许执行的受控写回动作（ActionType）及其完整 input_schema 参数定义："
                        "支持按关联对象类型编码 object_type_code（如 'house'、'bug'）精准过滤与自然语言关键词搜索。"
                        "执行任何写回操作前请先调用本工具确认 action_code 与必填参数结构"
                    ),
                    args_schema=SearchActionsArgs,
                )
            )
            tools.append(
                StructuredTool.from_function(
                    coroutine=_execute_action,
                    name="execute_action",
                    description=(
                        "统一执行企业本体受控写回动作：传入 action_code 与严格符合 input_schema 的 params 字典；"
                        "若目标动作标记 require_approval=True，将自动挂起等待人工审批并按审批确认后的最终参数落库"
                    ),
                    args_schema=ExecuteActionArgs,
                )
            )
        else:
            for act in available_actions:
                tools.append(_build_inline_action_tool(client, tenant_id, act, actor_id))

    return tools
