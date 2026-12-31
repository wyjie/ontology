# 行业蓝本一：研发质量管理全流程（`rd_studio`）

本蓝本完整展示一个研发团队如何用企业本体平台打通 **「产品规划 → 迭代版本 → 需求与评审 → 结构化 PRD/压测知识库 → 测试用例批量生成 → 自动化执行与缺陷归因指派」** 全链路闭环。

> 演示租户编码：`rd_studio` ｜ 管理员：`rd_admin / Admin123!` ｜ 质量负责人：`qa_lead / Qa123456!`

---

## 1. 完整业务图谱架构（ER 模型）

```mermaid
erDiagram
    product ||--o{ release : "product_has_release (1:N)"
    release ||--o{ requirement : "release_includes_req (1:N)"
    requirement ||--o{ review_record : "req_has_review (1:N)"
    requirement ||--o{ test_case : "req_has_test_case (1:N)"
    requirement }o--o{ bug : "req_has_bug (M:N)"
    test_case }o--o{ bug : "test_case_found_bug (M:N)"
    product }o--o{ developer : "product_has_developer (M:N, 边属性: modules, role)"
    developer ||--o{ bug : "developer_assigned_bug (1:N)"
```

---

## 2. 元模型清单

### 7 个 ObjectType

| 编码 `code` | 名称 | 状态机 (`state_config`) | 语义向量字段 (`embedding_config`) |
| --- | --- | --- | --- |
| `product` | 产品 | 无 | `name`, `domain`, `description` |
| `release` | 迭代版本 | `strict`: `planning → developing → testing → released` | `version_name`, `release_notes` |
| `requirement` | 需求 | `warn`: `draft → reviewing → approved → developing → testing → done` | `title`, `req_code`, `module`, `acceptance_summary` |
| `review_record` | 评审记录 | 无 | `title`, `notes` |
| `test_case` | 测试用例 | `warn`: `draft → active ↔ deprecated` | `title`, `case_type`, `steps`, `expected_result`, `source_note` |
| `bug` | 缺陷 | `warn`: `open → fixing → verifying → closed → archived` | `title`, `module`, `repro_steps`, `root_cause` |
| `developer` | 开发人员 | `warn`: `active ↔ busy ↔ on_leave` | `name`, `skills` |

### 8 个 LinkType

| 编码 | 正向 → 反向 | 基数 | 边属性 |
| --- | --- | --- | --- |
| `product_has_release` | `product` 包含版本 → `release` 所属产品 | `one_to_many` | 无 |
| `release_includes_req` | `release` 纳入需求 → `requirement` 所属版本 | `one_to_many` | 无 |
| `req_has_review` | `requirement` 包含评审 → `review_record` 关联需求 | `one_to_many` | 无 |
| `req_has_test_case` | `requirement` 覆盖用例 → `test_case` 验证需求 | `one_to_many` | 无 |
| `req_has_bug` | `requirement` 关联缺陷 → `bug` 来源需求 | `many_to_many` | 无 |
| `test_case_found_bug` | `test_case` 发现缺陷 → `bug` 由用例发现 | `many_to_many` | 无 |
| `product_has_developer` | `product` 参研开发 → `developer` 参与产品 | `many_to_many` | **`modules` (array), `role` (`owner`/`contributor`)** |
| `developer_assigned_bug` | `developer` 负责修复 → `bug` 指派开发 | `one_to_many` | 无 |

---

## 3. 知识库文档挂载拓扑

- **《星云支付引擎 V2.5 退款幂等与部分退款 PRD》**（`doc_type: prd`）→ 以 `relation: primary` 挂载至需求 `REQ-2501` 与版本 `v2.5.0`。
- **《V2.4 支付链路压测与故障复盘测试报告》**（`doc_type: test_report`）→ 以 `relation: report` 挂载至产品 `星云支付引擎`。

因此从 `REQ-2501` 出发做 `expand_depth=2` 的知识库混合检索时，系统能同时命中当期 PRD 的错误码表与历史 V2.4 压测的 3 类线上故障复盘经验。

---

## 4. 两条端到端智能闭环

### 闭环 A：PRD + 历史高危 Bug → 自动生成测试用例（`prd_to_test_cases`）
1. 测试人员在流程运行页选择目标需求 `REQ-2501` 与测试关注重点；
2. `knowledge_search` 2 跳穿透召回 PRD + 压测报告；`ontology_query` 召回已归档的 `BUG-2401`、`BUG-2402`、`BUG-2403`；
3. `llm` 节点融合生成 4 条高价值结构化用例；
4. `ontology_action` 调用 `batch_create_test_cases` 挂起待 QA 审批，批准后批量入库并自动挂接 `req_has_test_case`。

### 闭环 B：自动化测试失败 → 自动归因与审批改派指派开发（`test_failure_to_bug`）
1. 租户自建的自动化测试 Agent（基于公开 REST API + Playwright）拉取用例并驱动浏览器执行，发现真实业务故障；
2. 触发已发布流程 `test_failure_to_bug`；
3. 只读 `triage_agent` 沿 `test_case ← requirement ← release ← product —[product_has_developer]→ developer` 自动识别模块主责开发 **张伟**（同时查出协开发林晓晨）；
4. `submit_bug` 挂起审批，审批人既可直接确认张伟，也可在下拉框中一键改派给 **林晓晨**，批准后自动落库缺陷并建立 `req_has_bug`、`developer_assigned_bug`、`test_case_found_bug` 三条边。
