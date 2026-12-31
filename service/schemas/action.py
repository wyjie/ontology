"""
本体受控写回动作（ActionType）配置与执行请求/响应 Schema
"""
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from schemas.ontology import (
    PropertyDefinition,
    SchemaStatus,
    validate_unique_property_names,
)

_ACTION_CODE_PATTERN = r"^[a-z][a-z0-9_]*$"


def _validate_outbound_url(url: str | None) -> str | None:
    if url is None:
        return None
    cleaned = url.strip()
    if not cleaned:
        return None
    if not cleaned.startswith(("http://", "https://")):
        raise ValueError("outbound_webhook_url 必须以 http:// 或 https:// 开头")
    return cleaned


# ---------------------------------------------------------------------------
# 5 种声明式本体变更原子操作（值支持 "{{param}}" 与 "{{step_0.object_id}}" 模板占位符）
# ---------------------------------------------------------------------------


class CreateObjectOp(BaseModel):
    """在动作中新建一个对象实例（例如创建一条跟进记录/交接单）"""

    type: Literal["create_object"] = "create_object"
    object_type_code: str = Field(min_length=1, max_length=64, description="目标对象类型编码")
    external_id_expr: str | None = Field(
        default=None,
        max_length=255,
        description="可选外部业务主键模板（如 'TASK_{{house_id}}'）",
    )
    properties: dict[str, Any] = Field(
        default_factory=dict,
        description="对象属性字典，值支持模板占位符",
    )


class UpdateObjectOp(BaseModel):
    """在动作中局部更新指定对象实例的属性或推进生命周期状态"""

    type: Literal["update_object"] = "update_object"
    object_id_expr: str = Field(
        min_length=1,
        max_length=255,
        description="目标对象实例 UUID 模板（如 '{{house_id}}'）",
    )
    properties: dict[str, Any] = Field(
        min_length=1,
        description="需要更新的属性键值对，值支持模板占位符",
    )


class CreateLinkOp(BaseModel):
    """在动作中幂等建立两个对象实例之间的关系边"""

    type: Literal["create_link"] = "create_link"
    link_type_code: str = Field(min_length=1, max_length=64, description="关系类型编码")
    source_id_expr: str = Field(min_length=1, max_length=255, description="起点对象 UUID 模板")
    target_id_expr: str = Field(min_length=1, max_length=255, description="终点对象 UUID 模板")
    properties: dict[str, Any] = Field(
        default_factory=dict,
        description="关系边属性字典，值支持模板占位符",
    )
    skip_if_empty: bool = Field(
        default=False,
        description="当起点或终点模板解析为空时跳过建边（用于可选溯源关联，如可选的 test_case_id）",
    )


class ReplaceLinkOp(BaseModel):
    """
    在动作中替换当前对象在同关系类型同方向上的旧边并建立新边
    （适合换小区、换主责经纪人等 one_to_many 换绑场景）
    """

    type: Literal["replace_link"] = "replace_link"
    link_type_code: str = Field(min_length=1, max_length=64, description="关系类型编码")
    direction: Literal["out", "in"] = Field(
        default="out",
        description="以 object_id_expr 为视角：out 表示 object->peer，in 表示 peer->object",
    )
    object_id_expr: str = Field(min_length=1, max_length=255, description="当前主对象 UUID 模板（如 '{{house_id}}'）")
    peer_id_expr: str = Field(min_length=1, max_length=255, description="新对端对象 UUID 模板（如 '{{employee_id}}'）")
    properties: dict[str, Any] = Field(
        default_factory=dict,
        description="新关系边属性字典，值支持模板占位符",
    )


class DeleteLinkOp(BaseModel):
    """在动作中解除指定起终点之间的某类关系边（不存在时幂等跳过）"""

    type: Literal["delete_link"] = "delete_link"
    link_type_code: str = Field(min_length=1, max_length=64, description="关系类型编码")
    source_id_expr: str = Field(min_length=1, max_length=255, description="起点对象 UUID 模板")
    target_id_expr: str = Field(min_length=1, max_length=255, description="终点对象 UUID 模板")


class BatchCreateObjectsOp(BaseModel):
    """
    在动作中批量创建多个同类型对象实例，并可选自动与指定父对象建立关系边
    （典型场景：AI 根据 PRD + 历史缺陷生成多条测试用例，经 QA 一次审批后批量落库并挂载到需求）
    """

    type: Literal["batch_create_objects"] = "batch_create_objects"
    object_type_code: str = Field(min_length=1, max_length=64, description="目标对象类型编码（如 test_case）")
    items_expr: str = Field(
        min_length=1,
        max_length=255,
        description="对象属性数组入参模板（如 '{{test_cases}}'），解析后须为 list[dict]",
    )
    default_properties: dict[str, Any] = Field(
        default_factory=dict,
        description="可选：合并到每条新建对象底层的公共默认属性（支持模板占位符）",
    )
    external_id_field: str | None = Field(
        default=None,
        max_length=64,
        description="可选：从每条 item 中提取作为 external_id 的字段名",
    )
    link_type_code: str | None = Field(
        default=None,
        max_length=64,
        description="可选：创建后自动与父对象建立的关系类型编码（如 req_has_test_case）",
    )
    link_direction: Literal["in", "out"] = Field(
        default="in",
        description="建边方向（以新建子对象为视角）：in 表示 parent->new_obj，out 表示 new_obj->parent",
    )
    parent_object_id_expr: str | None = Field(
        default=None,
        max_length=255,
        description="可选：父对象实例 UUID 模板（如 '{{requirement_id}}'），配置 link_type_code 时必填",
    )
    link_properties: dict[str, Any] = Field(
        default_factory=dict,
        description="可选：自动建立关系边时的边属性（支持模板占位符）",
    )

    @model_validator(mode="after")
    def validate_link_binding(self) -> Self:
        if self.link_type_code and not (self.parent_object_id_expr and self.parent_object_id_expr.strip()):
            raise ValueError("配置 link_type_code 时必须同时配置 parent_object_id_expr")
        return self


ActionOperation = Annotated[
    CreateObjectOp
    | UpdateObjectOp
    | CreateLinkOp
    | ReplaceLinkOp
    | DeleteLinkOp
    | BatchCreateObjectsOp,
    Field(discriminator="type"),
]


# ---------------------------------------------------------------------------
# ActionType 配置管理请求 / 响应模型
# ---------------------------------------------------------------------------


class ActionTypeCreate(BaseModel):
    """创建 ActionType 入参（POST /api/ontology/actions）"""

    code: str = Field(
        min_length=1,
        max_length=64,
        pattern=_ACTION_CODE_PATTERN,
        description="动作唯一编码（小写字母开头，如 assign_house_agent）",
    )
    name: str = Field(min_length=1, max_length=128, description="动作展示名称")
    description: str | None = Field(
        default=None,
        description="动作业务说明（同时作为 LangGraph Agent 的 Tool 描述）",
    )
    input_schema: list[PropertyDefinition] = Field(
        default_factory=list,
        description="动作入参定义列表（复用 PropertyDefinition）",
    )
    operations: list[ActionOperation] = Field(
        min_length=1,
        description="执行该动作时按顺序触发的一组声明式本体操作（至少 1 条）",
    )
    require_approval: bool = Field(
        default=False,
        description="Agent 执行该动作前是否必须人工确认审批",
    )
    outbound_webhook_url: str | None = Field(
        default=None,
        max_length=500,
        description="可选：动作执行成功后异步 POST 回调的外部系统地址",
    )
    target_object_type_codes: list[str] = Field(
        default_factory=list,
        description="可选：关联的目标对象类型编码列表（留空时自动从 operations 与 input_schema 推导，用于精准检索）",
    )

    @field_validator("outbound_webhook_url")
    @classmethod
    def check_outbound_url(cls, value: str | None) -> str | None:
        return _validate_outbound_url(value)

    @model_validator(mode="after")
    def validate_input_schema(self) -> Self:
        validate_unique_property_names(self.input_schema)
        return self


class ActionTypeUpdate(BaseModel):
    """局部更新 ActionType 入参（PATCH /api/ontology/actions/{action_id}）"""

    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = None
    input_schema: list[PropertyDefinition] | None = None
    operations: list[ActionOperation] | None = Field(default=None, min_length=1)
    require_approval: bool | None = None
    outbound_webhook_url: str | None = Field(default=None, max_length=500)
    target_object_type_codes: list[str] | None = None
    status: SchemaStatus | None = None

    @field_validator("outbound_webhook_url")
    @classmethod
    def check_outbound_url(cls, value: str | None) -> str | None:
        return _validate_outbound_url(value)

    @model_validator(mode="after")
    def validate_input_schema_if_provided(self) -> Self:
        if self.input_schema is not None:
            validate_unique_property_names(self.input_schema)
        return self


class ActionTypeOut(BaseModel):
    """ActionType 配置响应出参"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    code: str
    name: str
    description: str | None
    input_schema: list[PropertyDefinition]
    operations: list[ActionOperation]
    require_approval: bool
    outbound_webhook_url: str | None
    target_object_type_codes: list[str] = Field(default_factory=list)
    status: str
    created_at: datetime
    updated_at: datetime


# ---------------------------------------------------------------------------
# ActionType 执行请求 / 响应模型
# ---------------------------------------------------------------------------


class ActionExecuteRequest(BaseModel):
    """执行指定动作入参（POST /api/ontology/actions/{action_code}/execute）"""

    params: dict[str, Any] = Field(
        default_factory=dict,
        description="动作参数字典，将按 ActionType.input_schema 严格校验",
    )


class ActionExecuteOut(BaseModel):
    """动作执行结果出参"""

    action_code: str = Field(description="执行的动作编码")
    action_name: str = Field(description="执行的动作展示名")
    results: list[dict[str, Any]] = Field(description="每一步声明式操作的执行结果列表")
    affected_object_ids: list[uuid.UUID] = Field(
        default_factory=list,
        description="本次动作新建或更新的对象实例 ID 列表",
    )
    outbound_webhook_dispatched: bool = Field(
        default=False,
        description="是否已安排后台异步回调 outbound_webhook_url",
    )
