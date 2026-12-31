"""
混合图检索（pgvector 语义 + JSONB 属性过滤 + 1~3 跳图展开）与向量同步请求/响应 Schema
"""
import uuid
from typing import Any, Literal, Self

from pydantic import BaseModel, Field, model_validator

from schemas.ontology_link import GraphDirection, LinkOut
from schemas.ontology_object import ObjectOut

PropertyFilterOp = Literal["eq", "ne", "gt", "gte", "lt", "lte", "in", "contains"]
AggregateOp = Literal["count", "sum", "avg", "min", "max"]
AggregateDirection = Literal["out", "in"]

_FIELD_NAME_PATTERN = r"^[a-zA-Z_][a-zA-Z0-9_]*$"


class PropertyFilter(BaseModel):
    """单条 JSONB 结构化属性过滤条件"""

    field: str = Field(
        min_length=1,
        max_length=64,
        pattern=_FIELD_NAME_PATTERN,
        description="properties 中的属性名（如 price、rooms、city）",
    )
    op: PropertyFilterOp = Field(
        default="eq",
        description="比较操作符：eq / ne / gt / gte / lt / lte / in / contains",
    )
    value: Any = Field(description="比较目标值")

    @model_validator(mode="after")
    def validate_filter(self) -> Self:
        if self.op == "in":
            if not isinstance(self.value, list) or not self.value:
                raise ValueError("op='in' 时 value 必须是非空数组")
        elif self.op in ("gt", "gte", "lt", "lte"):
            if isinstance(self.value, bool) or not isinstance(self.value, (int, float, str)):
                raise ValueError(f"op='{self.op}' 仅支持数值或 ISO 日期/时间字符串")
        elif self.op == "contains":
            if self.value is None or isinstance(self.value, (dict, list)):
                raise ValueError("op='contains' 时 value 必须为非空标量（字符串/数值/布尔）")
        return self


class HybridSearchRequest(BaseModel):
    """混合检索请求入参（POST /api/ontology/search）"""

    query: str | None = Field(
        default=None,
        max_length=2000,
        description="自然语言语义查询文本（如：海淀近地铁南北通透三居室）；为空时执行纯结构化过滤查询",
    )
    object_type_codes: list[str] | None = Field(
        default=None,
        description="可选：限定检索的对象类型编码列表（如 ['house']）",
    )
    states: list[str] | None = Field(
        default=None,
        description="可选：限定实体生命周期状态列表（如 ['listed']、['active']）",
    )
    property_filters: list[PropertyFilter] = Field(
        default_factory=list,
        description="可选：针对 JSONB properties 的多条件 AND 过滤列表",
    )
    top_k: int = Field(default=10, ge=1, le=50, description="最多返回的命中实体数（1~50）")
    min_score: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="语义召回最低余弦相似度阈值（0.0~1.0，仅传 query 时生效）",
    )
    expand_depth: int = Field(
        default=0,
        ge=0,
        le=3,
        description="对命中实体自动向外展开的图谱跳数（0 表示不展开，1~3 表示展开关联子图）",
    )
    expand_direction: GraphDirection = Field(
        default="both",
        description="图展开方向：out / in / both",
    )
    expand_link_type_codes: list[str] | None = Field(
        default=None,
        description="可选：图展开时仅沿指定关系类型编码遍历",
    )
    max_graph_nodes: int = Field(
        default=100,
        ge=1,
        le=500,
        description="展开子图最多返回的节点总数",
    )


class SearchHitOut(BaseModel):
    """单条检索命中结果"""

    object: ObjectOut
    score: float | None = Field(
        default=None,
        description="余弦相似度得分（0~1，越高越相关）；纯结构化查询时为 None",
    )


class HybridGraphOut(BaseModel):
    """混合检索命中的多起点合并子图"""

    nodes: list[ObjectOut]
    edges: list[LinkOut]


class HybridSearchOut(BaseModel):
    """混合检索响应出参"""

    hits: list[SearchHitOut]
    graph: HybridGraphOut | None = Field(
        default=None,
        description="仅当 expand_depth > 0 且存在命中结果时返回合并关联子图",
    )


class EmbeddingSyncRequest(BaseModel):
    """手动触发向量同步/重试/重建入参（POST /api/ontology/embeddings/sync）"""

    object_type_code: str | None = Field(
        default=None,
        max_length=64,
        description="可选：仅同步指定对象类型；force_rebuild=True 时必填",
    )
    include_failed: bool = Field(
        default=True,
        description="是否同时重试此前 embedding_status='failed' 的记录",
    )
    force_rebuild: bool = Field(
        default=False,
        description="True 时按最新 embedding_config 重算该类型的 embedding_text 并重新生成向量",
    )
    limit: int = Field(
        default=50,
        ge=1,
        le=200,
        description="单次最多处理的实体数量（1~200）",
    )


class EmbeddingSyncOut(BaseModel):
    """向量同步结果摘要"""

    processed: int = Field(description="本次尝试向量化的记录数")
    succeeded: int = Field(description="成功回写 ready 的记录数")
    failed: int = Field(description="向量生成失败的记录数")
    skipped: int = Field(description="处理期间因文本已变化被 CAS 跳过的记录数")


# ---------------------------------------------------------------------------
# 数据库原生聚合统计 Schema（POST /api/ontology/aggregate）
# ---------------------------------------------------------------------------


class AggregateMetric(BaseModel):
    """单条聚合指标定义"""

    op: AggregateOp = Field(
        default="count",
        description="聚合操作类型：count / sum / avg / min / max",
    )
    field: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        pattern=_FIELD_NAME_PATTERN,
        description="op != 'count' 时必填，指向对象 properties_schema 中的数值字段名（int/float）",
    )
    alias: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        pattern=_FIELD_NAME_PATTERN,
        description="可选：输出字段别名，默认自动生成为 'count' 或 '<op>_<field>'",
    )

    @model_validator(mode="after")
    def validate_metric(self) -> Self:
        if self.op != "count" and not self.field:
            raise ValueError(f"聚合操作 op='{self.op}' 必须指定数值字段 field")
        return self

    def resolved_alias(self) -> str:
        if self.alias:
            return self.alias
        if self.field:
            return f"{self.op}_{self.field}"
        return "count"


class AggregateLinkScope(BaseModel):
    """前置关系作用域：限定仅统计与某个指定实体相连的对象"""

    object_id: uuid.UUID = Field(description="作用域锚点对象 UUID（如某版本或某产品 UUID）")
    link_type_code: str = Field(
        min_length=1,
        max_length=64,
        description="连接锚点对象与待统计对象的关系类型编码",
    )
    direction: AggregateDirection = Field(
        description="以锚点 object_id 为视角：out 表示 object_id→待统计对象，in 表示 待统计对象→object_id",
    )


class GroupByLinkSpec(BaseModel):
    """按相邻关联对象分组统计（如按开发人员统计名下 Bug 分布）"""

    link_type_code: str = Field(
        min_length=1,
        max_length=64,
        description="用于分组的关系类型编码（如 developer_assigned_bug）",
    )
    direction: AggregateDirection = Field(
        description="以待统计对象为视角：out 取其出边目标对象分组，in 取其入边来源对象分组",
    )


class OntologyAggregateRequest(BaseModel):
    """本体数据库原生聚合统计请求入参（POST /api/ontology/aggregate）"""

    object_type_code: str = Field(
        min_length=1,
        max_length=64,
        description="待统计的对象类型编码（如 bug / house / requirement）",
    )
    states: list[str] | None = Field(
        default=None,
        description="可选：限定实体生命周期状态列表",
    )
    property_filters: list[PropertyFilter] = Field(
        default_factory=list,
        description="可选：针对 JSONB properties 的多条件 AND 过滤",
    )
    link_scope: AggregateLinkScope | None = Field(
        default=None,
        description="可选：按指定关联实体的关系作用域筛选（使用 EXISTS，避免重复计数）",
    )
    group_by: list[str] = Field(
        default_factory=list,
        max_length=3,
        description="可选：最多 3 个分组维度，仅允许 'state' 或该对象类型 properties_schema 中定义的属性名",
    )
    group_by_link: GroupByLinkSpec | None = Field(
        default=None,
        description="可选：按关联邻居实体分组（LEFT JOIN，自动输出 peer_id 与 peer_title，未关联归为 '未关联'）",
    )
    metrics: list[AggregateMetric] = Field(
        default_factory=lambda: [AggregateMetric(op="count")],
        min_length=1,
        max_length=6,
        description="聚合指标列表（1~6 项），默认统计实体数 count",
    )
    order_by_metric: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        pattern=_FIELD_NAME_PATTERN,
        description="可选：按哪个指标别名降序排序，默认按第一个指标降序",
    )
    limit: int = Field(
        default=50,
        ge=1,
        le=200,
        description="最多返回的分组行数（1~200）",
    )


class OntologyAggregateOut(BaseModel):
    """本体聚合统计响应出参"""

    object_type_code: str = Field(description="统计的对象类型编码")
    total_matched: int = Field(description="满足筛选条件的实体总数（不受分组 limit 影响）")
    groups: list[dict[str, Any]] = Field(description="分组统计结果行数组（无分组时为 1 行汇总）")
    truncated_groups: bool = Field(
        default=False,
        description="当总分组数超过 limit 时为 True",
    )
