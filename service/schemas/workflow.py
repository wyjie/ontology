"""
可视化流程编排（Workflow / Version / Trigger / Run）与内部桥接 Schema
"""
import uuid
from collections import deque
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from schemas.action import ActionTypeOut
from schemas.ontology import LinkTypeOut, ObjectTypeOut

NodeType = Literal[
    "start",
    "llm",
    "agent",
    "ontology_query",
    "ontology_action",
    "knowledge_search",
    "condition",
    "human_approval",
    "http",
    "end",
]
WorkflowStatus = Literal["draft", "published", "archived"]
WorkflowRunStatus = Literal["running", "waiting_approval", "resuming", "completed", "failed", "rejected"]
WorkflowTriggerType = Literal["manual", "event", "api"]
SubscribedEventType = Literal[
    "object.created",
    "object.updated",
    "object.state_changed",
    "link.created",
    "action.executed",
]

_WORKFLOW_CODE_PATTERN = r"^[a-z][a-z0-9_-]*$"


# ---------------------------------------------------------------------------
# 可视化画布 JSON 标准契约（frontend 画布 <-> service 校验 <-> agent-runtime LangGraph 编译）
# ---------------------------------------------------------------------------


class GraphNode(BaseModel):
    """画布单个节点定义"""

    id: str = Field(min_length=1, max_length=64, description="节点唯一 ID（如 start、rewrite_llm）")
    type: NodeType = Field(description="节点类型")
    name: str = Field(min_length=1, max_length=128, description="节点展示名称")
    config: dict[str, Any] = Field(
        default_factory=dict,
        description="节点类型专属配置（Prompt、查询模板、ActionCode、条件分支等）",
    )
    position: dict[str, float] | None = Field(
        default=None,
        description="前端画布坐标（如 {'x': 120, 'y': 240}），运行时忽略",
    )


class GraphEdge(BaseModel):
    """画布节点间有向连线"""

    source: str = Field(min_length=1, max_length=64, description="起点节点 ID")
    target: str = Field(min_length=1, max_length=64, description="终点节点 ID")
    condition_key: str | None = Field(
        default=None,
        max_length=64,
        description="分支路由标识（当起点是 condition / human_approval 节点时使用，如 approved/rejected/default）",
    )


class WorkflowGraph(BaseModel):
    """可视化画布图结构"""

    nodes: list[GraphNode] = Field(default_factory=list)
    edges: list[GraphEdge] = Field(default_factory=list)


def validate_graph_for_publish(graph: WorkflowGraph) -> None:
    """
    发布流程前的强拓扑校验（草稿保存允许不完整，发布时必须严格合法）：
    1. 节点 ID 不能重复
    2. 必须有且仅有 1 个 start 节点，至少 1 个 end 节点
    3. 所有边起终点必须存在，且禁止边指向 start、禁止边从 end 发出、禁止自环
    4. 从 start 出发 BFS 必须至少能到达 1 个 end 节点
    5. ontology_action 节点必须声明非空 config.action_code
    """
    if not graph.nodes:
        raise ValueError("画布不能为空，至少需要包含 start 和 end 节点")

    node_map: dict[str, GraphNode] = {}
    for node in graph.nodes:
        if node.id in node_map:
            raise ValueError(f"画布存在重复的节点 ID: '{node.id}'")
        node_map[node.id] = node

    start_nodes = [n for n in graph.nodes if n.type == "start"]
    end_nodes = [n for n in graph.nodes if n.type == "end"]
    if len(start_nodes) != 1:
        raise ValueError(f"画布必须有且仅有 1 个 start 节点（当前 {len(start_nodes)} 个）")
    if len(end_nodes) < 1:
        raise ValueError("画布至少需要 1 个 end 节点")

    start_id = start_nodes[0].id
    end_ids = {n.id for n in end_nodes}

    adj: dict[str, list[str]] = {nid: [] for nid in node_map}
    for edge in graph.edges:
        if edge.source not in node_map:
            raise ValueError(f"连线起点节点不存在: '{edge.source}'")
        if edge.target not in node_map:
            raise ValueError(f"连线终点节点不存在: '{edge.target}'")
        if edge.source == edge.target:
            raise ValueError(f"不支持单节点自环连线: '{edge.source}'")
        if edge.target == start_id:
            raise ValueError("不允许有连线指回 start 节点")
        if edge.source in end_ids:
            raise ValueError(f"end 节点 '{edge.source}' 不能有出边")
        adj[edge.source].append(edge.target)

    for node in graph.nodes:
        if node.type == "ontology_action":
            action_code = node.config.get("action_code")
            if not isinstance(action_code, str) or not action_code.strip():
                raise ValueError(f"ontology_action 节点 '{node.id}' 必须在 config 中配置 action_code")
        elif node.type == "http":
            url = node.config.get("url")
            if not isinstance(url, str) or not url.strip():
                raise ValueError(f"http 节点 '{node.id}' 必须在 config 中配置 url")

    # BFS 可达性校验：确保存在从 start 到至少一个 end 的路径
    visited: set[str] = {start_id}
    queue: deque[str] = deque([start_id])
    reached_end = False
    while queue:
        curr = queue.popleft()
        if curr in end_ids:
            reached_end = True
            break
        for nxt in adj[curr]:
            if nxt not in visited:
                visited.add(nxt)
                queue.append(nxt)

    if not reached_end:
        raise ValueError("画布拓扑无效：从 start 节点无法到达任何 end 节点")


# ---------------------------------------------------------------------------
# Workflow / Version 请求与响应
# ---------------------------------------------------------------------------


class WorkflowCreate(BaseModel):
    """创建编排流程入参（POST /api/workflows）"""

    code: str = Field(
        min_length=1,
        max_length=64,
        pattern=_WORKFLOW_CODE_PATTERN,
        description="租户内唯一流程编码（如 house_recommend_agent）",
    )
    name: str = Field(min_length=1, max_length=128, description="流程展示名称")
    description: str | None = None
    draft_graph: WorkflowGraph = Field(
        default_factory=WorkflowGraph,
        description="初始草稿画布 JSON（可为空，后续逐步编辑）",
    )


class WorkflowUpdate(BaseModel):
    """保存流程草稿或基础信息（PATCH /api/workflows/{workflow_id}）"""

    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = None
    draft_graph: WorkflowGraph | None = None
    status: Literal["draft", "archived"] | None = Field(
        default=None,
        description="仅允许改为 draft 或 archived；发布请调用 /publish 接口",
    )


class WorkflowOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    code: str
    name: str
    description: str | None
    draft_graph: dict[str, Any]
    published_version_id: uuid.UUID | None
    status: str
    created_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class WorkflowPublishRequest(BaseModel):
    changelog: str | None = Field(default=None, max_length=500, description="本次发布变更说明")


class WorkflowVersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    workflow_id: uuid.UUID
    version_no: int
    graph_json: dict[str, Any]
    changelog: str | None
    published_by: uuid.UUID | None
    created_at: datetime


# ---------------------------------------------------------------------------
# WorkflowTrigger（本体事件自动触发配置）
# ---------------------------------------------------------------------------


class WorkflowTriggerCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    event_type: SubscribedEventType
    object_type_code: str | None = Field(
        default=None,
        max_length=64,
        description="可选：限定仅监听指定对象类型编码（如 employee）",
    )
    filter_condition: dict[str, Any] | None = Field(
        default=None,
        description="可选过滤条件，如 {'from_state': 'signing', 'to_state': 'active'}",
    )
    input_mapping: dict[str, Any] = Field(
        default_factory=dict,
        description="事件载荷 -> 流程入参的模板映射，如 {'employee_id': '{{object_id}}'}",
    )
    ignore_agent_events: bool = Field(
        default=True,
        description="是否默认忽略由 Agent 自身写回产生的事件（防止事件触发器自我递归死循环）",
    )
    enabled: bool = True


class WorkflowTriggerUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    event_type: SubscribedEventType | None = None
    object_type_code: str | None = Field(default=None, max_length=64)
    filter_condition: dict[str, Any] | None = None
    input_mapping: dict[str, Any] | None = None
    ignore_agent_events: bool | None = None
    enabled: bool | None = None


class WorkflowTriggerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    workflow_id: uuid.UUID
    name: str
    event_type: str
    object_type_id: uuid.UUID | None
    filter_condition: dict[str, Any] | None
    input_mapping: dict[str, Any]
    ignore_agent_events: bool = True
    enabled: bool
    created_at: datetime
    updated_at: datetime


# ---------------------------------------------------------------------------
# WorkflowRun（运行实例记录与内部上报 DTO）
# ---------------------------------------------------------------------------


class WorkflowRunCreateInternal(BaseModel):
    """agent-runtime 启动一次流程时向 service 登记运行记录"""

    workflow_id: uuid.UUID
    workflow_version_id: uuid.UUID
    thread_id: str = Field(min_length=1, max_length=128)
    trigger_type: WorkflowTriggerType = "manual"
    triggered_by: str | None = Field(default=None, max_length=128)
    input_data: dict[str, Any] = Field(default_factory=dict)


class WorkflowRunUpdateInternal(BaseModel):
    """agent-runtime 上报节点轨迹、审批挂起或最终结果"""

    status: WorkflowRunStatus | None = None
    output_data: dict[str, Any] | None = None
    pending_approval: dict[str, Any] | None = None
    node_traces: list[dict[str, Any]] | None = None
    error_message: str | None = None
    finished: bool = Field(default=False, description="True 时自动写入 finished_at 时间戳")


class WorkflowRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    workflow_id: uuid.UUID
    workflow_version_id: uuid.UUID
    thread_id: str
    trigger_type: str
    triggered_by: str | None
    status: str
    input_data: dict[str, Any]
    output_data: dict[str, Any] | None
    pending_approval: dict[str, Any] | None
    node_traces: list[dict[str, Any]]
    error_message: str | None
    started_at: datetime
    finished_at: datetime | None
    created_at: datetime
    updated_at: datetime


# ---------------------------------------------------------------------------
# 内部桥接专用响应：租户完整元模型上下文（喂给 DeepSeek）
# ---------------------------------------------------------------------------


class OntologySchemaContextOut(BaseModel):
    """一次性返回租户所有启用态对象类型、关系类型和动作类型，供 agent-runtime 注入 LLM Prompt"""

    tenant_id: uuid.UUID
    object_types: list[ObjectTypeOut]
    link_types: list[LinkTypeOut]
    action_types: list[ActionTypeOut]
