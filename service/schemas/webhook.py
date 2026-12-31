"""
Webhook 映射触发器（WebhookTrigger）与调用日志（WebhookDelivery）请求/响应 Schema
"""
import uuid
from datetime import datetime
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

LinkDirection = Literal["out", "in"]
DeliveryStatus = Literal["success", "failed"]

_TRIGGER_CODE_PATTERN = r"^[a-z][a-z0-9_-]*$"
_FIELD_NAME_PATTERN = r"^[a-zA-Z_][a-zA-Z0-9_]*$"


def _validate_dot_path(path: str) -> str:
    cleaned = path.strip()
    if not cleaned:
        raise ValueError("字段路径不能为空")
    segments = cleaned.split(".")
    if any(not seg.strip() for seg in segments):
        raise ValueError(f"字段路径格式无效（不能包含空段或首尾点号）: '{path}'")
    return cleaned


class FieldMappingRule(BaseModel):
    """单条入站字段映射规则：上游 JSON 路径 -> 本体属性名"""

    source: str = Field(
        min_length=1,
        max_length=128,
        description="上游报文中的点号取值路径（如 emp_name 或 data.employee.name）",
    )
    target: str = Field(
        min_length=1,
        max_length=64,
        pattern=_FIELD_NAME_PATTERN,
        description="映射写入的目标本体属性名（须存在于目标 ObjectType.properties_schema 中）",
    )
    value_map: dict[str, Any] | None = Field(
        default=None,
        description="可选值翻译表（如 {'签约中': 'signing', '已入职': 'active'}）",
    )
    default: Any = Field(
        default=None,
        description="上游报文未传该路径时使用的默认值（可选）",
    )
    required: bool = Field(
        default=False,
        description="是否在入站报文中强制要求提取到非空值",
    )

    @field_validator("source")
    @classmethod
    def check_source_path(cls, value: str) -> str:
        return _validate_dot_path(value)


class LinkRule(BaseModel):
    """单条入站自动建边规则：根据上游报文中的对端业务主键自动关联实体"""

    link_type_code: str = Field(
        min_length=1,
        max_length=64,
        description="要建立的关系类型编码（如 community_has_house、employee_manages_house）",
    )
    direction: LinkDirection = Field(
        default="out",
        description="关系方向（以当前同步对象为视角）：out 表示 当前->对端，in 表示 对端->当前",
    )
    peer_object_type_code: str = Field(
        min_length=1,
        max_length=64,
        description="对端对象类型编码（如 community、district、employee）",
    )
    peer_external_id_path: str = Field(
        min_length=1,
        max_length=128,
        description="上游报文中对端业务主键路径（支持单个值或数组，如 community_code 或 data.community.id）",
    )
    ignore_missing_peer: bool = Field(
        default=False,
        description="对端实体尚不存在时是否静默跳过；False 时报错失败",
    )
    replace_existing: bool = Field(
        default=False,
        description="是否替换当前实体在同关系类型同方向上的旧连线（适合换小区、换主责经纪人等 one_to_many 场景）",
    )

    @field_validator("peer_external_id_path")
    @classmethod
    def check_peer_path(cls, value: str) -> str:
        return _validate_dot_path(value)


def _ensure_unique_mapping_targets(mappings: list[FieldMappingRule]) -> None:
    seen: set[str] = set()
    for rule in mappings:
        if rule.target in seen:
            raise ValueError(f"field_mappings 中目标字段 '{rule.target}' 重复定义")
        seen.add(rule.target)


class WebhookTriggerCreate(BaseModel):
    """创建入站 Webhook 触发器入参（POST /api/webhooks/triggers）"""

    code: str = Field(
        min_length=1,
        max_length=64,
        pattern=_TRIGGER_CODE_PATTERN,
        description="租户内唯一触发器编码（小写字母开头，支持数字/下划线/短横线，对应 /api/hooks/{code}）",
    )
    name: str = Field(min_length=1, max_length=128, description="触发器展示名称")
    description: str | None = None
    target_object_type_code: str = Field(
        min_length=1,
        max_length=64,
        description="写入的目标对象类型编码（如 employee、house）",
    )
    external_id_path: str = Field(
        min_length=1,
        max_length=128,
        description="上游报文中提取 external_id 的点号路径（如 emp_no 或 data.id）",
    )
    field_mappings: list[FieldMappingRule] = Field(default_factory=list)
    link_rules: list[LinkRule] = Field(default_factory=list)
    enabled: bool = True

    @field_validator("external_id_path")
    @classmethod
    def check_external_id_path(cls, value: str) -> str:
        return _validate_dot_path(value)

    @model_validator(mode="after")
    def validate_rules(self) -> Self:
        _ensure_unique_mapping_targets(self.field_mappings)
        return self


class WebhookTriggerUpdate(BaseModel):
    """局部更新 Webhook 触发器入参（PATCH /api/webhooks/triggers/{trigger_id}）"""

    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = None
    external_id_path: str | None = Field(default=None, min_length=1, max_length=128)
    field_mappings: list[FieldMappingRule] | None = None
    link_rules: list[LinkRule] | None = None
    enabled: bool | None = None

    @field_validator("external_id_path")
    @classmethod
    def check_external_id_path(cls, value: str | None) -> str | None:
        return _validate_dot_path(value) if value is not None else None

    @model_validator(mode="after")
    def validate_rules_if_provided(self) -> Self:
        if self.field_mappings is not None:
            _ensure_unique_mapping_targets(self.field_mappings)
        return self


class WebhookTriggerOut(BaseModel):
    """Webhook 触发器响应出参"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    code: str
    name: str
    description: str | None
    target_object_type_id: uuid.UUID
    external_id_path: str
    field_mappings: list[FieldMappingRule]
    link_rules: list[LinkRule]
    enabled: bool
    created_at: datetime
    updated_at: datetime


class WebhookInvokeOut(BaseModel):
    """外部系统调用 POST /api/hooks/{trigger_code} 的执行结果"""

    delivery_id: uuid.UUID = Field(description="本次调用日志 ID（可用于排查追溯）")
    trigger_code: str = Field(description="命中的触发器编码")
    object_id: uuid.UUID = Field(description="新建或更新后的本体实例 ID")
    external_id: str = Field(description="提取到的外部业务主键")
    created: bool = Field(description="True 表示新建实体，False 表示更新已有实体")
    embedding_status: str = Field(default="none", description="实体当前向量化状态（none / pending / ready / failed）")
    event_id: uuid.UUID | None = Field(default=None, description="本次实体变更生成的审计事件 ID（无实质变化时为 null）")
    linked_ids: list[uuid.UUID] = Field(
        default_factory=list,
        description="本次生效（新建或幂等复用）的关系实例 ID 列表",
    )
    skipped_links: list[dict[str, Any]] = Field(
        default_factory=list,
        description="因对端实体缺失且配置 ignore_missing_peer=True 而跳过的关系明细",
    )


class WebhookDeliveryOut(BaseModel):
    """Webhook 调用日志响应出参（GET /api/webhooks/deliveries）"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    trigger_id: uuid.UUID | None
    trigger_code: str
    api_key_id: uuid.UUID | None
    status: str
    request_payload: dict[str, Any]
    mapped_result: dict[str, Any] | None
    error_message: str | None
    duration_ms: int
    created_at: datetime
