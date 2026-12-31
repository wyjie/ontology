"""
安全模板变量提取与渲染工具（与 ontology-service 语义完全一致，不使用 eval）
"""
import copy
import re
from typing import Any

_EXACT_PLACEHOLDER_RE = re.compile(r"^\{\{\s*([a-zA-Z0-9_.]+)\s*\}\}$")
_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_.]+)\s*\}\}")


def extract_by_path(data: dict[str, Any], path: str) -> tuple[bool, Any]:
    """按点号路径从嵌套字典取值，区分“路径不存在”与“值为 None”"""
    current: Any = data
    for segment in path.split("."):
        if isinstance(current, dict) and segment in current:
            current = current[segment]
        else:
            return False, None
    return True, current


def render_template(template: Any, context: dict[str, Any], *, strict: bool = False) -> Any:
    """
    渲染模板中的 "{{path}}" 占位符：
    - 完整单占位符字符串保留原类型（float/int/list/dict/None）
    - 混合文本执行字符串插值
    - strict=False 时未命中变量保留空串或 None（适合画布可选参数）
    """
    if isinstance(template, str):
        exact = _EXACT_PLACEHOLDER_RE.match(template)
        if exact:
            var_path = exact.group(1)
            found, val = extract_by_path(context, var_path)
            if not found:
                if strict:
                    raise ValueError(f"模板引用了未定义变量: '{var_path}'")
                return None
            return copy.deepcopy(val)

        def _replace(match: re.Match[str]) -> str:
            var_path = match.group(1)
            found, val = extract_by_path(context, var_path)
            if not found:
                if strict:
                    raise ValueError(f"模板引用了未定义变量: '{var_path}'")
                return ""
            return "" if val is None else str(val)

        return _PLACEHOLDER_RE.sub(_replace, template)

    if isinstance(template, dict):
        return {k: render_template(v, context, strict=strict) for k, v in template.items()}

    if isinstance(template, list):
        return [render_template(item, context, strict=strict) for item in template]

    return copy.deepcopy(template)
