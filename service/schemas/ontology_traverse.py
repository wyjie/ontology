"""
定向多跳路径遍历管道（POST /api/ontology/graph/traverse）请求/响应 Schema
独立建文件以彻底避免与 schemas.ontology_search / schemas.ontology_link 产生循环依赖。
"""
import uuid
from typing import Literal

from pydantic import BaseModel, Field

from schemas.ontology_link import LinkOut
from schemas.ontology_object import ObjectOut
from schemas.ontology_search import PropertyFilter

TraverseDirection = Literal["out", "in"]


class TraverseStep(BaseModel):
    """单跳定向遍历步骤配置"""

    link_type_code: str = Field(
        min_length=1,
        max_length=64,
        description="本跳要遍历的关系类型编码（如 req_has_test_case / product_has_developer）",
    )
    direction: TraverseDirection = Field(
        description="本跳严格单向遍历方向：out（source→target）或 in（target→source）",
    )
    edge_filters: list[PropertyFilter] = Field(
        default_factory=list,
        description="可选：针对本跳关系边 links.properties 的 AND 过滤条件",
    )
    target_states: list[str] | None = Field(
        default=None,
        description="可选：限定本跳到达的下一跳实体生命周期状态列表（如 ['active']）",
    )
    target_filters: list[PropertyFilter] = Field(
        default_factory=list,
        description="可选：针对本跳到达实体 objects.properties 的 AND 过滤条件",
    )


class PathTraverseRequest(BaseModel):
    """定向多跳路径查询请求入参（支持 1~6 跳 + 每跳剪枝 + 单跳熔断）"""

    start_object_ids: list[uuid.UUID] = Field(
        min_length=1,
        max_length=50,
        description="起始对象实例 UUID 列表（1~50 个）",
    )
    steps: list[TraverseStep] = Field(
        min_length=1,
        max_length=6,
        description="按执行顺序排列的 1~6 跳定向路径步骤",
    )
    per_hop_limit: int = Field(
        default=200,
        ge=1,
        le=500,
        description="单跳去重节点数熔断阈值（1~500），超过即中止后续展开防止扇出爆炸",
    )
    return_intermediate: bool = Field(
        default=True,
        description="True 返回路径各层节点与边；False 仅返回终点层节点与最后一跳边",
    )


class TraverseHopStat(BaseModel):
    """单跳遍历执行统计"""

    step_index: int = Field(description="步骤序号（从 0 开始）")
    link_type_code: str = Field(description="本跳关系类型编码")
    direction: TraverseDirection = Field(description="本跳遍历方向")
    matched_edges: int = Field(description="本跳命中的关系边数量")
    matched_nodes: int = Field(description="本跳去重后的下一跳节点数量")
    overflowed: bool = Field(default=False, description="本跳是否触发 per_hop_limit 熔断")


class PathTraverseOut(BaseModel):
    """定向多跳路径查询响应出参"""

    start_object_ids: list[uuid.UUID] = Field(description="当前租户内实际存在的起始对象 UUID")
    nodes: list[ObjectOut] = Field(description="命中的去重实体列表")
    edges: list[LinkOut] = Field(description="命中的去重路径边列表")
    terminal_object_ids: list[uuid.UUID] = Field(
        description="最终一跳完整到达的终点实体 UUID 列表（中途熔断或未到达终点时为空）"
    )
    hop_stats: list[TraverseHopStat] = Field(description="每一跳的命中数与熔断状态明细")
    truncated: bool = Field(default=False, description="任意一跳触发熔断时为 True")
    truncated_reason: str | None = Field(default=None, description="触发熔断的原因与优化建议")
