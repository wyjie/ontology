"""
本体元模型（ObjectType / LinkType）请求与响应 Schema，含元模型自身一致性校验
"""
import uuid
from datetime import datetime
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

PropertyType = Literal[
    "string",
    "int",
    "float",
    "bool",
    "date",
    "datetime",
    "enum",
    "array",
    "json",
]
Cardinality = Literal["one_to_one", "one_to_many", "many_to_many"]
SchemaStatus = Literal["active", "archived"]
StateMode = Literal["strict", "warn"]

_CODE_PATTERN = r"^[a-z][a-z0-9_]*$"
_FIELD_NAME_PATTERN = r"^[a-zA-Z_][a-zA-Z0-9_]*$"


class PropertyDefinition(BaseModel):
    """单个属性字段的元模型定义"""

    name: str = Field(
        min_length=1,
        max_length=64,
        pattern=_FIELD_NAME_PATTERN,
        description="属性字段名（字母或下划线开头，如 full_name、status）",
    )
    label: str = Field(
        min_length=1,
        max_length=128,
        description="属性展示名称（如：姓名、状态）",
    )
    type: PropertyType = Field(description="属性数据类型")
    required: bool = Field(default=False, description="是否必填")
    enum_values: list[str] | None = Field(
        default=None,
        description="仅当 type='enum' 时必填，枚举合法值列表",
    )
    default: Any = Field(default=None, description="字段默认值（可选）")
    ref_object_type_code: str | None = Field(
        default=None,
        max_length=64,
        description="可选：当 type='string' 时声明该字段引用某类本体对象实例 UUID（如 developer / employee），前端表单与审批卡片将自动渲染可搜索对象选择器",
    )
    description: str | None = Field(
        default=None,
        max_length=500,
        description="属性业务说明（同时提供给 Agent 理解）",
    )

    @model_validator(mode="after")
    def validate_enum_config(self) -> Self:
        if self.ref_object_type_code is not None:
            cleaned_ref = self.ref_object_type_code.strip()
            if not cleaned_ref:
                self.ref_object_type_code = None
            else:
                if self.type != "string":
                    raise ValueError(
                        f"属性 '{self.name}' 设置 ref_object_type_code 时，type 必须为 string"
                    )
                self.ref_object_type_code = cleaned_ref

        if self.type == "enum":
            if not self.enum_values:
                raise ValueError(f"属性 '{self.name}' 为 enum 类型，必须提供非空的 enum_values")
            if any(not v or not v.strip() for v in self.enum_values):
                raise ValueError(f"属性 '{self.name}' 的 enum_values 中不能包含空字符串")
            if len(set(self.enum_values)) != len(self.enum_values):
                raise ValueError(f"属性 '{self.name}' 的 enum_values 中存在重复值")
            if self.default is not None and self.default not in self.enum_values:
                raise ValueError(f"属性 '{self.name}' 的 default 必须在 enum_values 中")
        elif self.enum_values is not None:
            raise ValueError(f"属性 '{self.name}' 不是 enum 类型，不能设置 enum_values")
        return self


class StateConfig(BaseModel):
    """对象类型生命周期状态机配置"""

    field: str = Field(
        default="status",
        min_length=1,
        max_length=64,
        pattern=_FIELD_NAME_PATTERN,
        description="对应的状态属性名（必须指向 properties_schema 中的一个 enum 字段）",
    )
    initial: str = Field(
        min_length=1,
        max_length=64,
        description="新建实例时的默认初始状态",
    )
    mode: StateMode = Field(
        default="strict",
        description="非法流转处理策略：strict（拦截报错）/ warn（记录告警并放行外部同步）",
    )
    transitions: dict[str, list[str]] = Field(
        default_factory=dict,
        description="允许的状态流转映射，例如 {'signing': ['active', 'resigned'], 'active': ['resigned']}",
    )


class EmbeddingConfig(BaseModel):
    """对象类型向量化配置"""

    enabled: bool = Field(default=False, description="是否开启异步向量化")
    fields: list[str] = Field(
        default_factory=list,
        description="参与拼接语义文本的属性字段名列表",
    )

    @model_validator(mode="after")
    def validate_fields(self) -> Self:
        if self.enabled and not self.fields:
            raise ValueError("开启向量化时 embedding_config.fields 不能为空")
        if len(set(self.fields)) != len(self.fields):
            raise ValueError("embedding_config.fields 中存在重复字段")
        return self


def validate_unique_property_names(
    properties_schema: list[PropertyDefinition],
) -> dict[str, PropertyDefinition]:
    """校验属性名唯一并返回 name -> PropertyDefinition 映射"""
    prop_map: dict[str, PropertyDefinition] = {}
    for prop in properties_schema:
        if prop.name in prop_map:
            raise ValueError(f"properties_schema 中存在重复字段名: '{prop.name}'")
        prop_map[prop.name] = prop
    return prop_map


def validate_object_type_consistency(
    properties_schema: list[PropertyDefinition],
    title_field: str | None,
    state_config: StateConfig | None,
    embedding_config: EmbeddingConfig | None,
) -> None:
    """
    校验 ObjectType 的跨字段一致性（创建和更新合并后均可复用）：
    1. properties_schema 字段名不重复
    2. title_field 必须存在于 properties_schema 中
    3. state_config.field 必须是 enum 类型字段，且 initial 与 transitions 中的状态均合法
    4. embedding_config 开启时，所引用的 fields 必须均存在于 properties_schema 中
    """
    prop_map = validate_unique_property_names(properties_schema)

    if title_field is not None and title_field not in prop_map:
        raise ValueError(f"title_field '{title_field}' 不存在于 properties_schema 中")

    if state_config is not None:
        state_prop = prop_map.get(state_config.field)
        if state_prop is None:
            raise ValueError(f"state_config.field '{state_config.field}' 不存在于 properties_schema 中")
        if state_prop.type != "enum":
            raise ValueError(f"state_config.field '{state_config.field}' 必须是 enum 类型")

        allowed_states = set(state_prop.enum_values or [])
        if state_config.initial not in allowed_states:
            raise ValueError(f"state_config.initial '{state_config.initial}' 不在枚举值范围内")

        for from_state, to_states in state_config.transitions.items():
            if from_state not in allowed_states:
                raise ValueError(f"state_config.transitions 的源状态 '{from_state}' 不在枚举值范围内")
            invalid_targets = [s for s in to_states if s not in allowed_states]
            if invalid_targets:
                raise ValueError(
                    f"state_config.transitions['{from_state}'] 包含非法目标状态: {invalid_targets}"
                )

    if embedding_config is not None and embedding_config.enabled:
        missing = [f for f in embedding_config.fields if f not in prop_map]
        if missing:
            raise ValueError(f"embedding_config.fields 包含未定义字段: {missing}")


# ---------------------------------------------------------------------------
# ObjectType 请求 / 响应模型
# ---------------------------------------------------------------------------


class ObjectTypeCreate(BaseModel):
    code: str = Field(
        min_length=1,
        max_length=64,
        pattern=_CODE_PATTERN,
        description="对象类型唯一编码（小写字母开头，如 employee、house）",
    )
    name: str = Field(min_length=1, max_length=128, description="展示名")
    description: str | None = None
    title_field: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        pattern=_FIELD_NAME_PATTERN,
    )
    properties_schema: list[PropertyDefinition] = Field(default_factory=list)
    state_config: StateConfig | None = None
    embedding_config: EmbeddingConfig | None = None

    @model_validator(mode="after")
    def validate_consistency(self) -> Self:
        validate_object_type_consistency(
            self.properties_schema,
            self.title_field,
            self.state_config,
            self.embedding_config,
        )
        return self


class ObjectTypeUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = None
    title_field: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        pattern=_FIELD_NAME_PATTERN,
    )
    properties_schema: list[PropertyDefinition] | None = None
    state_config: StateConfig | None = None
    embedding_config: EmbeddingConfig | None = None
    status: SchemaStatus | None = None

    @model_validator(mode="after")
    def validate_properties_if_provided(self) -> Self:
        if self.properties_schema is not None:
            validate_unique_property_names(self.properties_schema)
        return self


class ObjectTypeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    code: str
    name: str
    description: str | None
    title_field: str | None
    properties_schema: list[PropertyDefinition]
    state_config: StateConfig | None
    embedding_config: EmbeddingConfig | None
    status: str
    created_at: datetime
    updated_at: datetime


# ---------------------------------------------------------------------------
# LinkType 请求 / 响应模型
# ---------------------------------------------------------------------------


class LinkTypeCreate(BaseModel):
    code: str = Field(
        min_length=1,
        max_length=64,
        pattern=_CODE_PATTERN,
        description="关系类型唯一编码（小写字母开头，如 employee_manages_house）",
    )
    name: str = Field(min_length=1, max_length=128, description="正向关系名称")
    reverse_name: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        description="反向关系名称",
    )
    description: str | None = None
    source_type_id: uuid.UUID = Field(description="起点对象类型 ID")
    target_type_id: uuid.UUID = Field(description="终点对象类型 ID")
    cardinality: Cardinality = "many_to_many"
    properties_schema: list[PropertyDefinition] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_properties(self) -> Self:
        validate_unique_property_names(self.properties_schema)
        return self


class LinkTypeUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    reverse_name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = None
    cardinality: Cardinality | None = None
    properties_schema: list[PropertyDefinition] | None = None
    status: SchemaStatus | None = None

    @model_validator(mode="after")
    def validate_properties_if_provided(self) -> Self:
        if self.properties_schema is not None:
            validate_unique_property_names(self.properties_schema)
        return self


class LinkTypeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    code: str
    name: str
    reverse_name: str | None
    description: str | None
    source_type_id: uuid.UUID
    target_type_id: uuid.UUID
    cardinality: str
    properties_schema: list[PropertyDefinition]
    status: str
    created_at: datetime
    updated_at: datetime
