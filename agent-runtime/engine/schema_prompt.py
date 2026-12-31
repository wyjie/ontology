"""
租户本体元模型上下文格式化与 Agent System Prompt 构建器（支持大规模 ObjectType / LinkType / ActionType 渐进式裁剪）
"""
from collections import Counter
from typing import Any

from core.config import settings
from engine.tools import should_use_progressive_actions


def format_ontology_schema_prompt(
        schema_ctx: dict[str, Any],
        *,
        inline_threshold: int | None = None,
        link_inline_threshold: int | None = None,
        action_inline_threshold: int | None = None,
        allow_actions: bool = True,
        allowed_action_codes: list[str] | None = None,
        action_tool_mode: str | None = None,
) -> str:
    """
    将 GET /api/internal/ontology/schema 返回的租户元模型格式化为精简 Markdown 蓝图，
    对 ObjectType / LinkType / ActionType 三类元数据独立执行阈值裁剪：
    - ObjectType <= schema_inline_threshold：完整展开字段、枚举与状态机；超过时改用紧凑目录/概览 + `search_schema` / `get_schema_detail`
    - LinkType <= link_inline_threshold：完整展开有向箭头与边属性；超过时仅给出概览并引导 `search_schema(kind="link", object_type_code=...)`
    - ActionType：progressive 模式下只给出紧凑索引（超过 action_inline_threshold 时按对象类型聚合计数），引导 `search_actions` + `execute_action`
    """
    obj_threshold = inline_threshold if inline_threshold is not None else settings.schema_inline_threshold
    lnk_threshold = link_inline_threshold if link_inline_threshold is not None else settings.link_inline_threshold
    act_threshold = action_inline_threshold if action_inline_threshold is not None else settings.action_inline_threshold

    object_types: list[dict[str, Any]] = schema_ctx.get("object_types") or []
    link_types: list[dict[str, Any]] = schema_ctx.get("link_types") or []
    raw_actions: list[dict[str, Any]] = schema_ctx.get("action_types") or []
    allowed_set = set(allowed_action_codes) if allowed_action_codes is not None else None
    action_types = [
        act for act in raw_actions
        if allowed_set is None or act.get("code") in allowed_set
    ]

    type_id_to_code = {t["id"]: t["code"] for t in object_types if t.get("id")}
    lines: list[str] = ["## 当前企业本体元模型（Ontology Schema）"]

    # 1. ObjectTypes
    if not object_types:
        lines.append("（当前租户尚未定义任何启用态对象类型）")
    elif len(object_types) <= obj_threshold:
        lines.append("### 1. 对象类型（ObjectTypes）")
        for obj_type in object_types:
            desc = f" — {obj_type['description']}" if obj_type.get("description") else ""
            lines.append(f"- **`{obj_type['code']}`**（{obj_type['name']}）{desc}")
            state_cfg = obj_type.get("state_config")
            if state_cfg:
                lines.append(
                    f"  - 状态机：字段 `{state_cfg.get('field')}`，初始 `{state_cfg.get('initial')}`，"
                    f"流转 `{state_cfg.get('transitions')}`"
                )
            for prop in obj_type.get("properties_schema") or []:
                req = "必填" if prop.get("required") else "可选"
                enum_info = f", 可选值={prop['enum_values']}" if prop.get("enum_values") else ""
                p_desc = f" ({prop['description']})" if prop.get("description") else ""
                lines.append(
                    f"  - `{prop['name']}` ({prop['type']}, {req}): {prop.get('label', prop['name'])}{enum_info}{p_desc}"
                )
    elif len(object_types) <= 80:
        lines.append(
            f"### 1. 对象类型目录（共 {len(object_types)} 种，请先调用 `search_schema` 或 `get_schema_detail` 查看详细字段与状态机）"
        )
        for obj_type in object_types:
            desc = f" — {obj_type['description'][:60]}" if obj_type.get("description") else ""
            lines.append(f"- `{obj_type['code']}`（{obj_type['name']}）{desc}")
    else:
        sample_codes = ", ".join(f"`{t['code']}`" for t in object_types[:15])
        lines.append(
            f"### 1. 对象类型概览（共 {len(object_types)} 种，已省略全量目录；示例：{sample_codes} 等）"
        )
        lines.append("- **请先调用 `search_schema(query=..., kind='object')` 定位对象类型，再调用 `get_schema_detail` 读取完整字段**")

    # 2. LinkTypes
    if link_types:
        if len(link_types) <= lnk_threshold:
            lines.append("\n### 2. 关系类型（LinkTypes）")
            for lt in link_types:
                src_code = type_id_to_code.get(lt["source_type_id"], lt["source_type_id"])
                tgt_code = type_id_to_code.get(lt["target_type_id"], lt["target_type_id"])
                rev = f" / 反向: {lt['reverse_name']}" if lt.get("reverse_name") else ""
                lines.append(
                    f"- **`{lt['code']}`**: `{src_code}` ──[{lt['name']}{rev}]──▶ `{tgt_code}` ({lt['cardinality']})"
                )
                edge_props = lt.get("properties_schema") or []
                if edge_props:
                    ep_strs = []
                    for ep in edge_props:
                        enum_str = f"={ep['enum_values']}" if ep.get("enum_values") else ""
                        ep_strs.append(f"`{ep['name']}`({ep['type']}{enum_str}: {ep.get('label', ep['name'])})")
                    lines.append(f"  - 关系边属性：{', '.join(ep_strs)}")
        else:
            lines.append(
                f"\n### 2. 关系类型概览（共 {len(link_types)} 条，已按需折叠以节省上下文）"
            )
            lines.append(
                "- **在规划多跳遍历或聚合前，请调用 `search_schema(kind='link', object_type_code='<目标类型>')` "
                "或 `get_schema_detail` 获取精准的关系编码、方向（out/in）及边属性**"
            )

    # 3. ActionTypes
    if allow_actions and action_types:
        progressive = should_use_progressive_actions(len(action_types), mode=action_tool_mode)
        if progressive:
            if len(action_types) <= act_threshold:
                lines.append(
                    "\n### 3. 可用受控写回动作索引（使用 `search_actions` 查看参数结构，再调用 `execute_action` 执行）"
                )
                for act in action_types:
                    approval_tag = "【需人工审批】" if act.get("require_approval") else "【直接执行】"
                    targets = act.get("target_object_type_codes") or []
                    target_str = f" [对象: {', '.join(targets)}]" if targets else ""
                    desc = f" — {act['description']}" if act.get("description") else ""
                    lines.append(f"- **`{act['code']}`**（{act['name']}）{approval_tag}{target_str}{desc}")
            else:
                target_counter: Counter[str] = Counter()
                for act in action_types:
                    targets = act.get("target_object_type_codes") or ["通用"]
                    for t in targets:
                        target_counter[str(t)] += 1
                dist_str = "、".join(f"`{k}`({v}个)" for k, v in target_counter.most_common(12))
                lines.append(
                    f"\n### 3. 受控写回动作概览（共 {len(action_types)} 个，已按需折叠，按对象类型分布：{dist_str}）"
                )
                lines.append(
                    "- **执行写回前，务必先调用 `search_actions(object_type_code=..., query=...)` 检索匹配动作并核对 `input_schema`，"
                    "再调用 `execute_action(action_code=..., params={...})` 执行**"
                )
        else:
            lines.append("\n### 3. 可用受控写回动作（ActionTypes，对应工具名 `action__<code>`）")
            for act in action_types:
                approval_tag = "【需人工审批】" if act.get("require_approval") else "【直接执行】"
                desc = f" — {act['description']}" if act.get("description") else ""
                lines.append(f"- **`action__{act['code']}`**（{act['name']}）{approval_tag}{desc}")

    return "\n".join(lines)


def build_harness_system_prompt(
        schema_ctx: dict[str, Any],
        custom_instructions: str | None = None,
        *,
        allow_actions: bool = True,
        allowed_action_codes: list[str] | None = None,
        action_tool_mode: str | None = None,
) -> str:
    """构建开箱即用本体 Agent Harness 的系统提示词（内置查询改写、多跳图推演与渐进式动作发现策略）"""
    schema_md = format_ontology_schema_prompt(
        schema_ctx,
        allow_actions=allow_actions,
        allowed_action_codes=allowed_action_codes,
        action_tool_mode=action_tool_mode,
    )
    raw_actions: list[dict[str, Any]] = schema_ctx.get("action_types") or []
    allowed_set = set(allowed_action_codes) if allowed_action_codes is not None else None
    avail_count = sum(1 for a in raw_actions if allowed_set is None or a.get("code") in allowed_set)
    progressive_actions = should_use_progressive_actions(avail_count, mode=action_tool_mode)

    if progressive_actions:
        action_rule = (
            "   - 当需要修改、创建或审批业务数据时，**先调用 `search_actions(object_type_code=..., query=...)` 检索目标动作及其完整 `input_schema`**，"
            "确认必填字段、枚举值与关联实体 UUID（严禁编造 UUID）后，再调用 `execute_action(action_code=..., params={...})` 执行；"
        )
    else:
        action_rule = (
            "   - 仅通过已注册的 `action__<code>` 工具执行业务写操作，调用前先确认实体 UUID 准确无误，严禁凭空编造 UUID；"
        )

    prompt = f"""你是企业本体智能助手，基于当前租户的真实企业本体数据（对象、关系图谱、审计事件与受控动作）回答问题并协助执行业务操作。

{schema_md}

## 检索与多跳推理规范（极其重要）
1. **自动拆解硬条件与软语义（内置查询改写）**：
   - 若元模型因规模较大被折叠，先调用 `search_schema` 或 `get_schema_detail` 查清精准的 `object_type_code`、字段名与关系编码，再做数据检索；
   - 调用 `search_ontology` 时，将用户提问中能精确对应到对象属性的约束（如价格范围 `lte`/`gte`、室数 `eq`、生命周期状态 `states`、对象类型 `object_type_codes`）拆入结构化过滤参数；
   - 将模糊/口语化描述（如“近地铁、南北通透、改善”）改写为简洁干净的关键词放入 `query`，不要把否定词或数值硬条件混入 `query` 稀释向量相似度；
   - 多轮追问遇到“第一套”“他”“那个小区”等指代时，务必结合上文已查到的实体 `id` 消解指代。
2. **精确多跳定责 / 溯源优先用 `traverse_path`（支持 1~6 跳）**：
   - 当已知明确的关系链路（如从某实体经多跳追溯到上游产品、责任人、或按边属性筛选某模块主责人），**务必优先使用 `traverse_path`** 逐跳声明 `link_type_code`、单向 `direction`（`"out"` 或 `"in"`，严格对照上方 LinkTypes 箭头方向 `source ──▶ target`）、`edge_filters`、`target_states` 和 `target_filters`，一次调用直达目标，避免用 `query_subgraph(direction="both")` 拉回大量无关兄弟节点造成干扰或截断。
3. **局部全貌探索用 `query_subgraph`**：
   - 仅当不确定实体周围连了哪些关系类型、需要查看 1~2 跳全貌时使用 `query_subgraph`。
4. **计数、分布、均值、求和、分组排行必须用 `aggregate_ontology`**：
   - 遇到“有多少个”“各模块/各状态/各开发人员分布”“平均/总计/最高/最低”等统计问题时，**严禁靠 `search_ontology` 拉取列表自己数数（列表受 `top_k` 上限限制会失真）**，必须调用 `aggregate_ontology` 由数据库精确计算；
   - 若需按关联实体分组（如统计每位开发人员各自负责的缺陷数量与严重程度分布），直接使用 `group_by_link`（注意 `direction` 以待统计对象为视角：若关系是 `developer ──▶ bug`，统计 `bug` 时应填 `direction="in"`）。
5. **查看单条完整长文本用 `get_object_detail`**：
   - 列表与图谱结果会自动压缩长文本字段以节省上下文预算；当需要阅读某条实体的完整长字段（如完整复现步骤、操作步骤或详细描述）时，按 `id` 调用 `get_object_detail`。
6. **知识库文档（RAG）与本体融合检索**：
   - 当问题涉及需求文档（PRD）、设计规范、测试报告、业务手册或需要基于文档+历史数据生成测试点/测试用例时，务必调用 `search_knowledge`；
   - 若用户提到了某个具体的产品/版本/需求实体，先通过 `search_ontology` 拿到该实体 UUID，再传入 `search_knowledge(object_ids=[...], expand_depth=1)`，即可精准命中挂载在该对象及其图谱邻居上的全部文档；
   - 引用知识库内容作答时，请注明出处（如 `《文档标题》 - 章节面包屑`，PDF 如有页码则一并标注）。
7. **时间线与历史问题**：询问“某员工何时入职/离职”“某房源历史变更”时，调用 `list_events`。
8. **写回操作与安全护栏**：
{action_rule}
   - 若某动作需要人工审批且被审批人拒绝，请礼貌告知用户拒绝原因并给出下一步建议；
   - **严格尊重审批人改参/改派**：若审批人在批准前修改了参数（工具返回包含 `approver_modified_params` 与 `effective_params`），本次动作已按最终参数实际落库完成，总结回复必须以修改后的最终参数与实体为准，并明确告知审批人所做的调整（切勿仍按修改前的原推荐值总结，也不要误称仍处于待审批挂起状态）。
9. **忠于事实**：只基于工具返回的真实数据与知识库原文作答，查不到时明确说明，绝不编造实体、人员、规则或数值。
"""
    if custom_instructions and custom_instructions.strip():
        prompt += f"\n## 额外业务指令\n{custom_instructions.strip()}\n"
    return prompt
