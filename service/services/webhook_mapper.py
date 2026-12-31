"""
Webhook 入站报文解析与字段映射纯函数引擎（不依赖数据库与 FastAPI）
"""
import copy
from typing import Any

from core.exceptions import BadRequestError


def extract_by_path(payload: dict[str, Any], path: str) -> tuple[bool, Any]:
    """
    按点号路径从嵌套字典中提取值，明确区分“路径不存在”与“值为 None”。

    示例：
    - payload = {"data": {"emp_no": "E01"}}, path = "data.emp_no" -> (True, "E01")
    - payload = {"data": {"phone": None}}, path = "data.phone"   -> (True, None)
    - payload = {"data": {}}, path = "data.phone"                -> (False, None)
    """
    current: Any = payload
    for segment in path.split("."):
        if not isinstance(current, dict) or segment not in current:
            return False, None
        current = current[segment]
    return True, current


def _normalize_external_id(raw_value: Any, path: str) -> str:
    """将提取出的业务主键统一转为非空字符串（支持 str / int，拒绝 bool / dict / list）"""
    if raw_value is None or isinstance(raw_value, (bool, dict, list)):
        raise BadRequestError(f"无法从路径 '{path}' 提取有效的外部主键（必须为非空字符串或整数）")
    text = str(raw_value).strip()
    if not text:
        raise BadRequestError(f"路径 '{path}' 对应的外部主键不能为空字符串")
    if len(text) > 128:
        raise BadRequestError(f"路径 '{path}' 对应的外部主键长度不能超过 128")
    return text


def map_payload_to_object(
        external_id_path: str,
        field_mappings: list[dict[str, Any]],
        payload: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    """
    根据触发器配置将上游原始 JSON 映射为 (external_id, properties)。

    处理语义：
    1. external_id_path 必须成功提取出非空外部主键；
    2. field_mappings 逐条映射：
       - 上游未包含该路径：有 default 时填充 default；否则若 required=True 报错；否则跳过（不覆盖已有值）
       - 上游值为 None：若 required=True 报错；否则有 default 时填 default，否则保留 None
       - 上游值非空：若配了 value_map，优先按原值或 str(val) 查映射表翻译，未命中则保留原值交由后续 Schema 校验
    """
    found_ext, raw_ext = extract_by_path(payload, external_id_path)
    if not found_ext:
        raise BadRequestError(f"请求报文缺少外部主键路径 '{external_id_path}'")
    external_id = _normalize_external_id(raw_ext, external_id_path)

    mapped_props: dict[str, Any] = {}
    errors: list[dict[str, str]] = []

    for rule in field_mappings:
        source_path: str = rule["source"]
        target_field: str = rule["target"]
        value_map: dict[str, Any] | None = rule.get("value_map")
        default_val: Any = rule.get("default")
        required: bool = bool(rule.get("required", False))

        found, raw_val = extract_by_path(payload, source_path)
        if not found:
            if default_val is not None:
                mapped_props[target_field] = copy.deepcopy(default_val)
            elif required:
                errors.append(
                    {"field": source_path, "message": f"缺少必填字段（映射到 '{target_field}'）"}
                )
            continue

        if raw_val is None:
            if default_val is not None:
                mapped_props[target_field] = copy.deepcopy(default_val)
            elif required:
                errors.append(
                    {"field": source_path, "message": f"必填字段不能为空（映射到 '{target_field}'）"}
                )
            else:
                mapped_props[target_field] = None
            continue

        final_val = raw_val
        if value_map:
            if raw_val in value_map:
                final_val = copy.deepcopy(value_map[raw_val])
            elif str(raw_val) in value_map:
                final_val = copy.deepcopy(value_map[str(raw_val)])

        mapped_props[target_field] = final_val

    if errors:
        raise BadRequestError("Webhook 报文字段映射失败", data=errors)

    return external_id, mapped_props


def extract_peer_external_ids(
        payload: dict[str, Any],
        path: str,
) -> tuple[bool, list[str]]:
    """
    从上游报文中提取对端实体的 external_id 列表（支持单值标量或列表）。

    返回 (present, peer_external_ids)：
    - present=False：报文中没有该路径（说明本次推送不涉及该关系，跳过）
    - present=True, []：报文传了该路径但为 None 或空数组（配合 replace_existing=True 可实现清空旧关联）
    - present=True, ["COMM_01", ...]：提取并保序去重后的对端业务主键列表
    """
    found, raw_val = extract_by_path(payload, path)
    if not found:
        return False, []

    if raw_val is None:
        return True, []

    if isinstance(raw_val, list):
        result: list[str] = []
        seen: set[str] = set()
        for item in raw_val:
            if item is None:
                continue
            ext_id = _normalize_external_id(item, path)
            if ext_id not in seen:
                seen.add(ext_id)
                result.append(ext_id)
        return True, result

    if isinstance(raw_val, str) and not raw_val.strip():
        return True, []

    return True, [_normalize_external_id(raw_val, path)]
