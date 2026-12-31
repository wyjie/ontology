# 元模型设计总览与规范

配置一个高质量的企业本体，核心在于合理拆解 **`ObjectType`（对象）**、**`LinkType`（关系）** 与 **`ActionType`（动作）**。本页总结了平台通用的命名规范、建模五步法与常见反模式，建议在正式建模型前先通读一遍。

---

## 1. 命名与编码规范（强校验约束）

平台对各类编码在 API 与数据库层面都施加了严格的正则校验，统一使用 **`snake_case` 小写下划线风格**：

| 要素 | 字段 | 正则约束 | 长度 | 推荐示例 | 反例 |
| --- | --- | --- | --- | --- | --- |
| 对象类型编码 | `ObjectType.code` | `^[a-z][a-z0-9_]*$` | 1~64 | `requirement`、`test_case`、`developer` | `TestCase`、`1_bug`、`test-case` |
| 关系类型编码 | `LinkType.code` | `^[a-z][a-z0-9_]*$` | 1~64 | `product_has_developer`、`req_has_bug` | `HasBug`、`prod-dev` |
| 受控动作编码 | `ActionType.code` | `^[a-z][a-z0-9_]*$` | 1~64 | `submit_bug`、`batch_create_test_cases` | `SubmitBug`、`submit-bug` |
| 属性字段名 | `PropertyDefinition.name` | `^[a-zA-Z_][a-zA-Z0-9_]*$` | 1~64 | `req_code`、`total_price`、`assignee_id` | `req-code`、`2nd_owner` |
| 流程/Webhook 编码 | `Workflow.code` / `WebhookTrigger.code` | `^[a-z][a-z0-9_-]*$` | 1~64 | `prd_to_test_cases`、`hr-sync` | `PrdFlow` |

::: tip 命名最佳实践
- **ObjectType** 用**单数名词**：`product`、`release`、`bug`（不要用复数 `bugs`）。
- **LinkType** 用 **`起点_动词_终点`**：`release_includes_req`、`developer_assigned_bug`，一眼就能看清方向，降低后续配置 `ActionType` 和写 Prompt 的心智负担。
- **ActionType** 用 **`动词_宾语`**：`submit_bug`、`reassign_house_agent`、`batch_create_test_cases`，因为 Agent 会将其注册为工具 `action__<code>`，清晰的动词结构能显著提升大模型调用准确率。
- **每个 `description` 都认真写**：`ObjectType`、`LinkType`、`ActionType` 以及每个字段的 `description` 都会被动态编译进 AI Agent 的 System Prompt！写清业务含义与取值规范，相当于直接给 AI 编写操作说明书。
:::

---

## 2. 本体建模五步法

```mermaid
flowchart LR
    S1["Step 1\n盘点核心名词\n确定 ObjectType"] --> S2["Step 2\n画出实体连线\n确定 LinkType 与基数"]
    S2 --> S3["Step 3\n识别关系专属属性\n沉淀至边 properties_schema"]
    S3 --> S4["Step 4\n梳理状态机与检索字段\n配置 state_config & embedding"]
    S4 --> S5["Step 5\n封装高频写回场景\n设计 ActionType 与审批"]
```

### 如何区分「对象属性」「边属性」「独立对象」与「知识文档」？

这是新租户最常遇到的设计分叉，可按以下决策矩阵快速判断：

| 业务信息 | 应该建在哪里？ | 研发管理场景举例 |
| --- | --- | --- |
| 描述实体自身的固有特征或状态 | **`ObjectType.properties_schema`** | 需求的 `priority`、`status`；开发人员的 `emp_no`、`skills` |
| 只在「A 与 B 建立的这段关系」中才成立的上下文 | **`LinkType.properties_schema`（边属性）** | 开发张伟在「星云支付引擎」负责 `["退款核心引擎"]`（`owner`），在「星云风控中台」负责 `["交易风控规则"]`（`contributor`） |
| 有独立生命周期、会被多处引用或需单独审计统计 | **拆分为独立 `ObjectType`** | 评审记录 `review_record`、测试用例 `test_case`、缺陷 `bug` |
| 多页长文、含章节表格、图表、接口契约或历史复盘报告 | **知识库 `KnowledgeDocument` + 挂载至实体** | 《V2.5 退款幂等 PRD》挂载至 `REQ-2501`；《V2.4 压测复盘报告》挂载至 `星云支付引擎` |

---

## 3. 常见建模反模式（避坑清单）

::: warning 避坑 1：把多对多归属硬塞进字符串字段
- **反例**：在 `developer` 对象上加一个字符串字段 `project_and_modules: "支付引擎-退款模块, 风控中台-规则模块"`。
- **后果**：无法做结构化图谱遍历，产品改名或换人时极易脏数据，AI 很难精准定位某产品的某模块主责人。
- **正解**：建 `product` 和 `developer` 两个对象，用多对多关系 `product_has_developer` 连接，并在**边属性**声明 `modules`（数组）和 `role`（`owner` / `contributor`）。
:::

::: warning 避坑 2：在对象属性里存裸 UUID 却不建 LinkType
- **反例**：只在 `bug` 上加 `requirement_id` 和 `assignee_id` 字段，不建 `req_has_bug` 和 `developer_assigned_bug` 关系边。
- **后果**：图谱视图变成孤岛，无法使用 1~3 跳子图穿透，知识库也无法沿 `bug → requirement → PRD` 自动扩展检索范围。
- **正解**：实体之间的强关联必须建为 `LinkType` 关系边；在 **`ActionType.input_schema`** 中使用 `ref_object_type_code` 接收目标对象 UUID，并在 `operations` 中通过 `create_link` / `replace_link` 落库为真正的图谱边。
:::

::: warning 避坑 3：把所有字段都塞进 `embedding_config.fields`
- **反例**：把 `emp_no`、`email`、`created_date` 等无语义区分度的字段全勾进向量化。
- **后果**：稀释核心业务描述的向量权重，导致语义搜索分数趋同、区分度下降。
- **正解**：只勾选真正承载业务语义的文本/数组字段（如 `title`、`skills`、`repro_steps`、`root_cause`）。
:::

---

## 4. 继续深入了解三要素

- [ObjectType 对象类型详解 →](/modeling/object-type)
- [LinkType 关系类型详解 →](/modeling/link-type)
- [ActionType 受控动作详解 →](/modeling/action-type)
