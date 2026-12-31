# AI 助手对话与人工审批

除了编排固定流程，租户成员还可以直接在控制台 **「AI 助手」** 中用自然语言查询图谱、检索知识库并发起受控业务操作。平台内置的 **Agent Harness** 会根据当前租户的元模型实时装配工具集，实现零硬编码适配任何行业。

---

## 1. AI 助手自动拥有的工具集

每次对话启动时，`agent-runtime` 都会读取当前租户最新的 `ObjectType`、`LinkType`（含边属性 `properties_schema`）与 `ActionType`，动态构建系统提示词并向大模型暴露以下工具：

| 工具名 | 类型 | 能力说明 |
| --- | --- | --- |
| `search_ontology` | 只读查询 | 调用本体混合检索（语义 + JSONB 过滤 + 图展开） |
| `get_object_detail` | 只读查询 | 按 UUID 读取单个实体的完整属性与状态 |
| `query_subgraph` | 只读查询 | 从指定实体出发展开 1~3 跳图谱（返回所有邻居节点与带边属性的连线） |
| `search_knowledge` | 只读查询 | 调用知识库混合 RAG + 图谱穿透检索，前端自动把命中片段渲染为可点击的**文档引用角标** |
| `action__<action_code>` | 受控写回 | 租户内每个已启用的 `ActionType` 自动注册为一个同名工具；若 `require_approval=true` 则自动触发人工审批中断 |

---

## 2. Human-in-the-Loop 审批卡片与改派机制

当 AI 决定调用一个 `require_approval=true` 的受控动作（如 `action__submit_bug`）时：

1. **状态挂起**：工具执行立即触发 LangGraph `interrupt()` 并将完整现场持久化到 PostgreSQL Checkpointer；前端工具进度条由转圈切换为琥珀色 **「待审批」** 标识。
2. **Schema 驱动表单渲染**：审批卡片根据 `ActionType.input_schema` 自动渲染：
   - 声明了 `ref_object_type_code` 的字段（如 `assignee_id` → `developer`）自动加载该类型实体下拉选择器，高亮标注 **`AI 推荐`** 选项；
   - `enum` 字段渲染枚举下拉，`bool` 字段渲染开关，长文本字段支持直接编辑修改；
   - 审批人若把指派人从 `张伟` 改派为 `林晓晨`，卡片会实时提示差异变更，并可填写审批备注（如“张伟正在处理线上紧急单，改派同组协开发林晓晨跟进”）。
3. **精准回写与防幻觉总结**：
   - 点击 **「批准执行」** 后，后端严格以审批人修改后的最终参数执行 Action；
   - `agent-runtime` 会自动对比审批前后的参数差异，解析被修改引用字段的实体可读名称，并将 **`effective_params`**（最终生效参数）与 **`approver_modified_params`**（改派明细）回传给大模型；
   - 大模型据此生成的最终回复会准确反映「审批人已改派给林晓晨并落库完成」，彻底消除大模型复述旧推荐或误报“待审批”的幻觉。

---

## 3. 审批队列统一治理

除对话内嵌审批外，所有通过 Workflow（含手动运行、事件自动触发或外部应用触发）挂起的审批单，都会汇总在：
- **Web 控制台**：`流程编排 → 待审批队列`
- **查询 API**：`GET /api/workflow-runs?status=waiting_approval`
- **恢复 API**：`POST /api/runs/{run_id}/resume`

```bash
# 审批批准并改派指派人
curl -X POST "http://127.0.0.1:8081/api/runs/<RUN_UUID>/resume" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "decision": "approve",
    "edited_params": {
      "assignee_id": "<DEV_LINXIAOCHEN_UUID>"
    },
    "comment": "改派同组协开发林晓晨跟进"
  }'
```
