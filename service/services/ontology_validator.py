"""
本体动态校验与提取引擎（纯逻辑，不依赖数据库和 FastAPI）

提供给对象实例 service、关系实例 service、Webhook 触发器复用：
1. validate_properties：按元模型 properties_schema 严格校验并归一化属性
2. validate_state_transition：按 state_config 校验状态机流转（支持 strict / warn）
3. extract_title：按 title_field 提取实例冗余展示标题
4. build_embedding_text：按 embedding_config 拼接向量化语义文本
5. compute_diff：计算更新前后的字段与状态差异，用于判断是否空更新及写入审计事件
"""
import copy
import logging
import math
import uuid
from datetime import date, datetime
from typing import Any

from core.exceptions import BadRequestError
from models.ontology import ObjectType

logger = logging.getLogger(__name__)


def _validate_field_value(prop: dict[str, Any], value: Any) -> tuple[Any, str | None]:
    """
    按单个属性定义校验值并返回 (归一化后的值, 错误信息)。
    校验通过时错误信息为 None。
    """
    prop_type = prop["type"]

    if prop_type == "string":
        if not isinstance(value, str):
            return None, "必须是 string 类型"
        return value, None

    if prop_type == "int":
        # 注意：Python 中 bool 是 int 的子类（isinstance(True, int) == True），必须排除 bool
        if not isinstance(value, int) or isinstance(value, bool):
            return None, "必须是 int 类型"
        return value, None

    if prop_type == "float":
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return None, "必须是 float 类型"
        val = float(value)
        if not math.isfinite(val):
            return None, "必须是有限数值"
        return val, None

    if prop_type == "bool":
        if not isinstance(value, bool):
            return None, "必须是 bool 类型"
        return value, None

    if prop_type == "date":
        if not isinstance(value, str):
            return None, "必须是 ISO 日期字符串（如 2026-11-21）"
        try:
            date.fromisoformat(value)
        except ValueError:
            return None, "日期格式无效，应为 YYYY-MM-DD"
        return value, None

    if prop_type == "datetime":
        if not isinstance(value, str):
            return None, "必须是 ISO 时间字符串（如 2026-11-21T10:00:00+08:00）"
        try:
            datetime.fromisoformat(value)
        except ValueError:
            return None, "日期时间格式无效，应为 ISO 8601 格式"
        return value, None

    if prop_type == "enum":
        allowed = prop.get("enum_values") or []
        if not isinstance(value, str) or value not in allowed:
            return None, f"枚举值无效，允许范围: {allowed}"
        return value, None

    if prop_type == "array":
        if not isinstance(value, list):
            return None, "必须是 array（数组）类型"
        return value, None

    if prop_type == "json":
        if not isinstance(value, (dict, list, str, int, float, bool)):
            return None, "必须是合法 JSON 类型"
        return value, None

    return None, f"不支持的属性类型: {prop_type}"


def validate_properties(
        schema_defs: list[dict[str, Any]],
        raw_props: dict[str, Any],
        *,
        partial: bool = False,
) -> dict[str, Any]:
    """
    按照元模型的 properties_schema 对实例（或关系）属性做严格校验并归一化返回。

    参数：
    - schema_defs：元模型中定义的属性列表（ObjectType.properties_schema 或 LinkType.properties_schema）
    - raw_props：调用方提交的原始属性字典
    - partial=False：全量校验（新建实例、或局部更新合并旧值后的最终校验），自动补全 default 并检查所有 required 字段
    - partial=True：局部校验（PATCH 先校验本次传入的字段），不要求未传入的 required 字段出现，但禁止把 required 字段显式设为 None

    返回：校验并归一化后的新属性字典；存在任何错误时一次性汇总抛出 BadRequestError。
    """
    prop_map = {prop["name"]: prop for prop in schema_defs}
    errors: list[dict[str, str]] = []
    cleaned: dict[str, Any] = {}

    # 1. 严格 Schema：拦截元模型中未声明的多余字段
    for field_name in raw_props:
        if field_name not in prop_map:
            errors.append(
                {"field": field_name, "message": "未在元模型 properties_schema 中定义"}
            )

    # 2. 按元模型逐字段校验（默认值、必填项、数据类型）
    for prop in schema_defs:
        name = prop["name"]
        required = bool(prop.get("required", False))

        if name not in raw_props:
            if partial:
                continue
            default_val = prop.get("default")
            if default_val is not None:
                value = copy.deepcopy(default_val)
                normalized, err = _validate_field_value(prop, value)
                if err:
                    errors.append({"field": name, "message": err})
                else:
                    cleaned[name] = normalized
            elif required:
                errors.append({"field": name, "message": "必填字段不能为空"})
            continue

        value = raw_props[name]
        if value is None:
            if required:
                errors.append({"field": name, "message": "必填字段不能为空"})
            else:
                cleaned[name] = None
            continue

        normalized, err = _validate_field_value(prop, value)
        if err:
            errors.append({"field": name, "message": err})
        else:
            cleaned[name] = normalized

    if errors:
        raise BadRequestError("实例属性校验失败", data=errors)

    return cleaned


def _handle_invalid_transition(mode: str, old_state: str, new_state: str) -> str:
    """根据状态机模式（strict / warn）处理非法流转"""
    if mode == "strict":
        raise BadRequestError(f"不允许的状态流转: {old_state} -> {new_state}")

    warning_msg = f"非预期状态流转: {old_state} -> {new_state} (warn模式放行)"
    logger.warning(warning_msg)
    return warning_msg


def validate_state_transition(
        state_config: dict[str, Any] | None,
        old_state: str | None,
        new_state: str | None,
) -> str | None:
    """
    按 ObjectType.state_config 校验状态流转是否合法（用于 update_object / upsert_object）。

    返回：
    - None：未启用状态机、状态未变化、或流转合法
    - str：流转非法但 mode='warn' 时返回告警文案（调用方写入审计事件 diff）
    - 抛出 BadRequestError：流转非法且 mode='strict'
    """
    if state_config is None or old_state is None or new_state is None or old_state == new_state:
        return None

    transitions = state_config.get("transitions") or {}
    allowed_targets = transitions.get(old_state, [])
    if new_state not in allowed_targets:
        mode = state_config.get("mode", "strict")
        return _handle_invalid_transition(mode, old_state, new_state)

    return None


def extract_title(
        object_type: ObjectType,
        properties: dict[str, Any],
        external_id: str | None,
        fallback_id: uuid.UUID,
) -> str:
    """
    按 ObjectType.title_field 提取实例冗余展示名（写入 objects.title）。
    回退优先级：properties[title_field] -> external_id -> str(fallback_id)，最长截断 255 字符。
    """
    if object_type.title_field:
        raw_title = properties.get(object_type.title_field)
        if raw_title is not None:
            text = str(raw_title).strip()
            if text:
                return text[:255]

    if external_id and external_id.strip():
        return external_id.strip()[:255]

    return str(fallback_id)


def build_embedding_text(
        object_type: ObjectType,
        properties: dict[str, Any],
) -> tuple[str | None, str]:
    """
    按 ObjectType.embedding_config 拼接用于向量化的语义文本摘要。

    返回 (embedding_text, embedding_status)：
    - 未开启向量化或指定字段均为空 -> (None, "none")
    - 已开启且拼出有效文本 -> (text, "pending")，等待 M2 异步任务调用向量模型
    """
    embedding_config = object_type.embedding_config
    if not embedding_config or not embedding_config.get("enabled"):
        return None, "none"

    fields = embedding_config.get("fields") or []
    if not fields:
        return None, "none"

    label_map = {
        prop["name"]: prop.get("label", prop["name"])
        for prop in (object_type.properties_schema or [])
    }

    lines: list[str] = []
    for field_name in fields:
        val = properties.get(field_name)
        if val is None:
            continue
        text_val = ", ".join(str(x) for x in val) if isinstance(val, list) else str(val).strip()
        if not text_val:
            continue
        label = label_map.get(field_name, field_name)
        lines.append(f"{label}: {text_val}")

    if not lines:
        return None, "none"

    return "\n".join(lines), "pending"


def compute_diff(
        before_props: dict[str, Any],
        after_props: dict[str, Any],
        before_state: str | None,
        after_state: str | None,
        warning: str | None = None,
) -> dict[str, Any]:
    """
    对比更新前后的属性与状态，生成审计事件所需的 diff 字典。
    若无任何实质变化则返回空字典 {}（调用方可据此跳过无效更新和空事件）。
    """
    diff: dict[str, Any] = {}

    prop_diff: dict[str, dict[str, Any]] = {}
    all_keys = set(before_props.keys()) | set(after_props.keys())
    for key in sorted(all_keys):
        old_val = before_props.get(key)
        new_val = after_props.get(key)
        if old_val != new_val:
            prop_diff[key] = {"from": old_val, "to": new_val}

    if prop_diff:
        diff["properties"] = prop_diff

    if before_state != after_state:
        diff["state"] = {"from": before_state, "to": after_state}

    if warning:
        diff["warning"] = warning

    return diff
