"""
本体对象实例（OntologyObject）请求与响应 Schema
"""
import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ObjectCreate(BaseModel):
    """手工创建对象实例入参（POST /api/ontology/objects）"""

    object_type_code: str = Field(
        min_length=1,
        max_length=64,
        description="所属对象类型编码（如 employee、house）",
    )
    external_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        description="外部业务系统主键（可选，如 HR 工号 EMP_1001）",
    )
    properties: dict[str, Any] = Field(
        default_factory=dict,
        description="实例属性值字典，写入时按对象类型 properties_schema 严格校验",
    )


class ObjectUpsert(BaseModel):
    """按外部业务主键幂等创建/更新对象实例入参（PUT /api/ontology/objects/upsert）"""

    object_type_code: str = Field(
        min_length=1,
        max_length=64,
        description="所属对象类型编码（如 employee、house）",
    )
    external_id: str = Field(
        min_length=1,
        max_length=128,
        description="外部业务系统主键（必填，用于判断新建还是更新）",
    )
    properties: dict[str, Any] = Field(
        default_factory=dict,
        description="实例属性值字典",
    )


class ObjectUpdate(BaseModel):
    """局部更新对象实例入参（PATCH /api/ontology/objects/{object_id}）"""

    properties: dict[str, Any] = Field(description="需要修改的属性键值对（局部合并更新）")
    expected_version: int | None = Field(
        default=None,
        ge=1,
        description="乐观锁版本号（可选）：传入时若数据库版本号不一致则拒绝更新，防止并发覆盖",
    )


class ObjectOut(BaseModel):
    """对象实例响应出参（不暴露高维 embedding 向量数组）"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    object_type_id: uuid.UUID
    external_id: str | None
    title: str
    state: str | None
    properties: dict[str, Any]
    embedding_status: str
    version: int
    created_at: datetime
    updated_at: datetime


class ObjectUpsertOut(BaseModel):
    """幂等 Upsert 响应出参"""

    object: ObjectOut
    created: bool = Field(description="True 表示本次为新建实例，False 表示命中已有实例执行更新")
