# Workflow 10 类节点编排指南

当一项业务流程需要**确定性地串联**多个步骤（例如“召回 PRD 与压测报告 → 召回历史高危 Bug → 大模型提炼测试点 → QA 审批批量入库”），应当使用 **Workflow Studio 可视化画布** 将其固化为可版本管理、可审计、可被事件或外部 API 触发的标准编排流程。

**控制台路径**：`流程编排 → 新建流程 → 进入可视化画布`（右侧配置面板支持拖拽调节宽度，双击分隔线恢复默认）

---

## 1. 草稿、发布校验与版本冻结机制

- **草稿态（`draft_graph`）**：编辑期间可随时保存半成品画布，不影响线上运行。
- **发布强校验（`POST /api/workflows/{id}/publish`）**：
  1. 节点 ID 不能重复；
  2. 必须**有且仅有 1 个 `start` 节点**，**至少 1 个 `end` 节点**；
  3. 所有连线起终点必须存在，禁止指回 `start`、禁止 `end` 发出连线、禁止自环；
  4. 从 `start` 出发 BFS 必须至少能到达 1 个 `end` 节点；
  5. `ontology_action` 必须配置 `action_code`，`http` 必须配置 `url`。
- **版本冻结（`WorkflowVersion`）**：每次发布都会生成一份不可变的冻结快照（`v1`、`v2`...）。**重要保障**：即使后续修改并发布了 `v2`，所有在 `v1` 上启动且正处于 `waiting_approval` 挂起态的审批单，在人工点击批准恢复时仍严格按原 `v1` 图结构继续跑完，绝不会因改画布导致审批崩溃！

---

## 2. 模板表达式与运行上下文

节点配置中的模板表达式支持统一读取运行状态：
- `` `{{input.字段名}}` ``：读取 `start` 节点收到的流程入参；
- `` `{{vars.output_key}}` `` 或 `` `{{vars.output_key.子字段}}` ``：读取上游任意节点写入 `vars` 的输出（支持点号路径深入 JSON 对象）；
- `` `{{approval_decision}}` ``：读取最近一次审批节点的结论（`"approved"` / `"rejected"`）。

---

## 3. 十类标准画布节点全参数手册

| 节点 `type` | 名称 | 核心用途 | 关键 `config` 配置项 |
| --- | --- | --- | --- |
| `start` | 开始节点 | 定义流程运行页的动态业务入参表单 | `input_fields`: 数组，每项含 `name`、`label`、`type`（`string`/`number`/`bool`/`object_picker`）、`object_type_code`、`required`、`default`、`description` |
| `knowledge_search` | 知识库检索 | 执行混合 RAG + 图谱穿透召回文档分块 | `query_expr`、`object_ids_expr`、`expand_depth`（0~3）、`search_mode`（`hybrid`/`vector`/`keyword`）、`rewrite_query`、`use_rerank`、`neighbor_window`（0~2）、`top_k`、`output_key` |
| `ontology_query` | 本体检索 | 执行 pgvector 语义 + JSONB 过滤 + 图展开 | `query_expr`、`object_type_codes`、`states`、`property_filters`、`top_k`、`min_score`、`expand_depth`、`expand_direction`、`output_key`（也支持 `query_plan_var` 读取上游 LLM 生成的检索计划） |
| `llm` | 大模型节点 | 单步结构化生成、归因、分类或 JSON 抽取 | `system_prompt`、`user_prompt`、`output_format`（`"text"` 或 `"json"`）、`temperature`、`inject_ontology_schema`（是否注入元模型）、`output_key` |
| `agent` | 嵌入 Agent 节点 | 在确定性画布中嵌入一个自主多步本体探查子循环 | `prompt`、`system_prompt`、`allow_actions`（推荐在画布中设 `false` 仅做只读多跳探查，再交由下游 `ontology_action` 审批写回）、`allowed_action_codes`、`max_steps`、`output_key` |
| `ontology_action` | 本体受控动作 | 执行已定义的 `ActionType`，自动支持审批挂起 | `action_code`、`params`（支持 `` `{{...}}` `` 映射）、`require_approval`（与动作自身 `require_approval` 取逻辑或）、`output_key` |
| `condition` | 条件分支 | 按上游变量路由到不同下游分支（通过连线 `condition_key` 匹配） | `variable`（如 `vars.review.risk_level`）、`cases`（支持字典映射或数组规则 `eq`/`ne`/`gt`/`gte`/`lt`/`lte`/`contains`/`truthy`/`falsy`）、`default_route` |
| `human_approval` | 纯人工审批节点 | 在不直接绑定 Action 时单独插入审批关口，分流 `approved` / `rejected` 两条出边 | `title`、`description`、`payload_expr`、`output_key` |
| `http` | 外部 HTTP 调用 | 向租户自有业务系统发 GET / POST 请求 | `method`、`url`（支持模板）、`headers`、`body`、`timeout_seconds`、`output_key` |
| `end` | 结束节点 | 汇总并映射流程最终输出 `output_data` | `output_mapping`: 键值字典（如 `{"summary": "{{vars.qa_plan.summary}}"}`） |

---

## 4. 两个经典实战编排案例（`rd_studio`）

### 案例一：`prd_to_test_cases`（PRD + 历史缺陷生成测试点与用例审批流）

```mermaid
flowchart LR
    S["start\n选择目标需求 REQ-2501\n与测试关注重点"] --> KB["knowledge_search\n按需求 2 跳穿透召回\nPRD + V2.4 压测报告"]
    KB --> OQ["ontology_query\n召回历史已归档高危 Bug\n(states: archived/closed)"]
    OQ --> LLM["llm (JSON)\n提炼测试点并输出\n4 条结构化 test_case"]
    LLM --> ACT["ontology_action\nbatch_create_test_cases\n(QA 人工审批)"]
    ACT --> E["end\n输出验收摘要与入库结果"]
```

**设计亮点**：
- `start` 使用 `type: "object_picker"` + `object_type_code: "requirement"`，让测试同学运行流程时直接下拉选需求，无需手贴 UUID；
- `knowledge_search` 设 `expand_depth: 2`，自动从需求穿透拿到同产品的历史压测报告；
- `ontology_action` 触发 `batch_create_test_cases` 挂起待 QA 审批，批准后单事务批量创建全部 `test_case` 并自动建立 `req_has_test_case` 边。

### 案例二：`test_failure_to_bug`（自动化测试失败归因与缺陷指派审批流）

```mermaid
flowchart LR
    S["start\n接收失败用例 ID\n错误日志与复现步骤"] --> AG["agent (只读)\n沿 test_case←req←release\n←product→developer 定责"]
    AG --> LLM["llm (JSON)\n抽取标准 submit_bug 入参\n与严重程度定级"]
    LLM --> ACT["ontology_action\nsubmit_bug\n(审批支持下拉改派开发)"]
    ACT --> E["end\n输出缺陷单与归因报告"]
```

::: tip 为什么推荐 `agent(只读)` → `llm(JSON)` → `ontology_action` 组合？
把「多跳图谱自由推理」交给只读 `agent` 节点，再用 `llm(output_format="json")` 做严格 JSON 参数清洗，最后交给确定性的 `ontology_action` 节点触发挂起审批。这种“先探查、再收敛、后受控写回”的黄金模式，既保留了 Agent 的图谱理解力，又保证了审批表单字段 100% 规范、执行轨迹清晰可观测。
:::

---

## 5. 通过公开 API 执行与审批恢复流程

| 接口（`agent-runtime :8081`） | 说明 |
| --- | --- |
| `POST /api/workflows/{workflow_id}/run` | 同步 JSON 方式触发已发布流程，返回 `WorkflowRun`（可能直接 `completed` 或挂起为 `waiting_approval`） |
| `POST /api/workflows/{workflow_id}/run/stream` | SSE 流式执行，实时推送 `run_started` / `node_end` / `token` / `approval_required` / `done` / `error` |
| `POST /api/runs/{run_id}/resume` | 审批并恢复处于 `waiting_approval` 的运行实例（支持 `decision: "approve" \| "reject"`、`edited_params`、`comment`） |

```bash
# 触发流程
curl -X POST "http://127.0.0.1:8081/api/workflows/<WORKFLOW_UUID>/run" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "input_data": {
      "test_case_id": "<TEST_CASE_UUID>",
      "failure_summary": "第 3 笔部分退款因浮点精度报错 ERR_REFUND_EXCEED_422",
      "repro_steps": "对 100.01 元订单依次退款 33.33 / 33.34 / 33.34 元"
    }
  }'
```
