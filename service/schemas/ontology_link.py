"""
本体关系实例（OntologyLink）、图谱子图（Graph）与审计事件（OntologyEvent）请求/响应 Schema
"""
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from schemas.ontology_object import ObjectOut

GraphDirection = Literal["out", "in", "both"]


class LinkCreate(BaseModel):
    """创建关系实例入参（POST /api/ontology/links）"""

    link_type_code: str = Field(
        min_length=1,
        max_length=64,
        description="所属关系类型编码（如 employee_manages_house）",
    )
    source_object_id: uuid.UUID = Field(description="关系起点对象实例 ID")
    target_object_id: uuid.UUID = Field(description="关系终点对象实例 ID")
    properties: dict[str, Any] = Field(
        default_factory=dict,
        description="关系边属性值字典，写入时按 LinkType.properties_schema 严格校验",
    )


class LinkUpdate(BaseModel):
    """局部更新关系实例属性入参（PATCH /api/ontology/links/{link_id}）"""

    properties: dict[str, Any] = Field(description="需要修改的关系边属性键值对（局部合并更新）")


class LinkOut(BaseModel):
    """关系实例响应出参"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    link_type_id: uuid.UUID
    source_object_id: uuid.UUID
    target_object_id: uuid.UUID
    properties: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class GraphOut(BaseModel):
    """N 跳子图查询响应出参（GET /api/ontology/graph/{object_id}）"""

    root_id: uuid.UUID = Field(description="图遍历起点对象实例 ID")
    depth: int = Field(description="本次查询的最大跳数（1~3）")
    nodes: list[ObjectOut] = Field(description="命中子图内的所有对象实例节点")
    edges: list[LinkOut] = Field(description="命中子图内节点之间的所有关系边")


class EventOut(BaseModel):
    """本体审计事件响应出参（GET /api/ontology/events）"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    event_type: str
    object_type_id: uuid.UUID | None
    object_id: uuid.UUID | None
    link_id: uuid.UUID | None
    actor_type: str
    actor_id: str | None
    before_data: dict[str, Any] | None
    after_data: dict[str, Any] | None
    diff: dict[str, Any] | None
    created_at: datetime
