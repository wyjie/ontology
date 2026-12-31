# ObjectType 对象类型详解

`ObjectType` 是企业本体中最基础的构建块，用于定义一类业务实体的**数据结构（Schema）**、**展示标题规则**、**生命周期状态机**以及**语义向量化策略**。

一旦在租户中创建了某个 `ObjectType`，平台将**零硬编码自动派生**以下能力：
- 对象浏览与录入页面的动态表单与严格字段校验；
- 列表状态筛选与图谱节点色彩标识；
- 异步语义文本拼接与 `pgvector` 向量索引；
- 注入到 AI Agent 的 System Prompt，让大模型准确理解实体字段含义。

---

## 1. 顶层配置字段规范

**控制台路径**：`元模型管理 → 对象类型 → 新建 / 编辑对象类型`  
**创建 API**：`POST /api/ontology/object-types`（需要租户 `admin` 权限）  
**更新 API**：`PATCH /api/ontology/object-types/{object_type_id}`

| 字段名 | 类型 | 必填 | 说明与校验规则 |
| --- | --- | --- | --- |
| `code` | `string` | 是 | 租户内唯一对象类型编码，正则 `^[a-z][a-z0-9_]*$`，长度 1~64。**创建后不可修改**。 |
| `name` | `string` | 是 | 中文/业务展示名（如「需求」「开发人员」），长度 1~128。 |
| `description` | `string \| null` | 否 | 业务含义说明。**会直接注入 AI Agent 提示词**，建议写清职责与关联上下文。 |
| `title_field` | `string \| null` | 否 | 指定 `properties_schema` 中哪个字段作为实例冗余展示标题（写入 `objects.title`）。若配置，必须存在于 `properties_schema` 中。 |
| `properties_schema` | `PropertyDefinition[]` | 否 | 实例属性定义列表，字段名不可重复，默认 `[]`。 |
| `state_config` | `StateConfig \| null` | 否 | 可选生命周期状态机配置；不配表示该对象无状态机约束。 |
| `embedding_config` | `EmbeddingConfig \| null` | 否 | 可选语义向量化配置；不配或 `enabled=false` 时不生成向量。 |
| `status` | `"active" \| "archived"` | 更新可用 | 对象类型状态，新建默认 `active`。归档后禁止再以此类型创建实例或配置新 Action。 |

::: tip `title_field` 的自动回退顺序
创建或更新实例时，平台自动按以下优先级提取展示标题 `objects.title`（最长截断 255 字符）：
1. `properties[title_field]`（非空字符串时优先使用）
2. 实例的 `external_id`
3. 实例自身的 UUID
:::

---

## 2. 属性定义 `properties_schema` 与 9 种数据类型

`properties_schema` 是一个 `PropertyDefinition` 对象数组，每个字段定义如下：

| 字段名 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `name` | `string` | 是 | 属性字段名，正则 `^[a-zA-Z_][a-zA-Z0-9_]*$`，1~64 字符，类型内唯一。 |
| `label` | `string` | 是 | 表单与表格展示中文名，1~128 字符。 |
| `type` | `PropertyType` | 是 | 数据类型，严格限定为下方 9 种之一。 |
| `required` | `bool` | 否 | 是否必填，默认 `false`。若为 `true` 且未设置 `default`，新建实例时必须提供且不能为 `null`。 |
| `enum_values` | `string[] \| null` | 条件必填 | **仅当 `type="enum"` 时必填**，非空、无空串、无重复值；其他类型严禁设置此字段。 |
| `default` | `any` | 否 | 新建实例未传该字段时自动填充的默认值。若为 `enum`，`default` 必须在 `enum_values` 内。 |
| `ref_object_type_code` | `string \| null` | 否 | **仅当 `type="string"` 时可用**。声明该字段存储某类本体对象实例的 UUID（如 `developer`），前端表单与审批卡片会自动渲染可搜索对象下拉框。 |
| `description` | `string \| null` | 否 | 字段业务说明（最长 500 字符），供控制台表单提示与 AI Agent 理解。 |

### 9 种 `PropertyType` 严格校验规则

平台写入实例时采用 **严格 Schema 校验**：**未在 `properties_schema` 中声明的多余字段会被直接拒绝（HTTP 400）**，避免脏字段污染 JSONB。

| `type` | 合法输入格式 | 平台校验细则与常见坑点 | 适用场景 |
| --- | --- | --- | --- |
| `string` | 字符串 `"abc"` | 必须为 JSON 字符串，不自动把数字转字符串 | 名称、编码、描述、复现步骤、实体 UUID 引用 |
| `int` | 整数 `100` | 必须为整数；**显式排除 `bool`**（`true/false` 不会通过 `int` 校验） | 房间数、重试次数、分位金额 `cents` |
| `float` | 数值 `125.5` 或 `100` | 必须为有限数值（拒绝 `NaN`/`Infinity` 与 `bool`），自动归一化为 `float` | 面积、价格、评分 |
| `bool` | 布尔 `true` / `false` | 严格布尔值，不接受 `"true"` 或 `1` | 是否近地铁、是否核心链路 |
| `date` | ISO 日期 `"2026-12-05"` | 严格 `YYYY-MM-DD` 格式（`date.fromisoformat` 校验） | 计划发版日、入职日期 |
| `datetime` | ISO 时间 `"2026-11-25T10:00:00+08:00"` | 严格 ISO 8601 格式（`datetime.fromisoformat` 校验） | 故障发生时间、评审时间 |
| `enum` | 枚举字符串 `"P0"` | 必须严格命中 `enum_values` 列表之一 | 优先级、缺陷严重程度、生命周期状态 |
| `array` | JSON 数组 `["Go", "MySQL"]` | 必须为 JSON 数组；写入向量文本时会自动以逗号拼接 | 技能栈 `skills`、标签、负责模块 |
| `json` | 任意合法 JSON（对象/数组/标量） | 适合存放非固定结构的扩展元数据 | 第三方原始扩展参数、压测指标对象 |

---

## 3. 生命周期状态机 `state_config`

当一类业务实体具有明确的阶段流转规则（如需求、版本、缺陷、工单、房源）时，建议配置 `state_config`。平台会将状态值同步冗余到数据库索引列 `objects.state`，实现高速筛选并自动拦截/记录非法跃迁。

### 配置字段

| 字段名 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `field` | `string` | 否 | 对应的状态属性名，默认 `"status"`。**必须指向 `properties_schema` 中一个 `type="enum"` 的字段**。 |
| `initial` | `string` | 是 | 初始状态，必须在对应枚举的 `enum_values` 中。 |
| `mode` | `"strict" \| "warn"` | 否 | 默认 `"strict"`。详见下方对比。 |
| `transitions` | `Record<string, string[]>` | 否 | 允许的状态跃迁表：`{ "源状态": ["允许到达的目标状态1", ...] }`。所有源状态与目标状态必须在 `enum_values` 内；终态填 `[]`。 |

### `strict` 模式 vs `warn` 模式如何选？

| 模式 | 发生未声明的状态跃迁时 | 推荐场景 |
| --- | --- | --- |
| **`strict`（强拦截）** | 直接抛出 HTTP 400 `不允许的状态流转: A -> B`，拒绝写入数据库 | 内部强合规流程：如迭代版本 `release`（`planning → developing → testing → released`）、财务审批单 |
| **`warn`（告警放行）** | 允许写入并更新状态，但在后端日志与审计事件 `events.diff.warning` 中记录告警 | 外部系统同步或柔性协作：如需求 `requirement`、缺陷 `bug`（上游 Jira/HR 可能跳过中间态直接关闭，避免 Webhook 同步卡死） |

### 状态机可视化示例（研发需求 `requirement`）

```mermaid
stateDiagram-v2
    [*] --> draft
    draft --> reviewing
    reviewing --> approved
    reviewing --> draft
    approved --> developing
    developing --> testing
    testing --> done
    testing --> developing
    done --> [*]
```

---

## 4. 语义向量化配置 `embedding_config`

开启 `embedding_config` 后，每当实例创建、更新或 Webhook Upsert 导致指定字段变化时，平台会：
1. 自动按 `字段中文名: 值` 拼接成 `embedding_text`（数组类型自动用 `, ` 拼接）；
2. 将 `embedding_status` 置为 `pending`，后台异步调用向量模型（默认阿里云百炼 `text-embedding-v4`，1024 维）生成向量并 CAS 安全回写为 `ready`；
3. 支持在「对象浏览 → 混合语义检索」或 AI 助手中使用自然语言召回该对象。

| 字段名 | 类型 | 说明 |
| --- | --- | --- |
| `enabled` | `bool` | 是否开启异步向量化，默认 `false`。 |
| `fields` | `string[]` | 参与拼接语义文本的字段名列表；`enabled=true` 时不能为空，且所有字段必须存在于 `properties_schema` 中、不可重复。 |

::: tip 提升语义召回区分度的实战建议
- **只选高语义信息量字段**：例如缺陷 `bug` 选 `["title", "module", "repro_steps", "root_cause"]`；开发人员 `developer` 优先选 `["skills", "name"]`，**避免把邮箱、工号、纯日期混入**，以免稀释短词查询时的余弦相似度区分度。
- **修改 `embedding_config` 后如何刷新历史数据？** 修改 `ObjectType` 不会自动重算历史存量实例的向量，请调用批量重建接口（或在控制台点击「同步向量」）：
  ```bash
  curl -X POST "http://127.0.0.1:8080/api/ontology/embeddings/sync" \
    -H "Authorization: Bearer $TOKEN" \
    -H "Content-Type: application/json" \
    -d '{
      "object_type_code": "developer",
      "force_rebuild": true,
      "include_failed": true,
      "limit": 100
    }'
  ```
:::

---

## 5. 完整配置示例（研发管理主线）

### 示例 A：需求 `requirement`（完整状态机 + 语义向量化）

```json
{
  "code": "requirement",
  "name": "需求",
  "description": "业务与技术需求条目（可挂载结构化 PRD 知识文档）",
  "title_field": "title",
  "properties_schema": [
    {"name": "title", "label": "需求标题", "type": "string", "required": true},
    {"name": "req_code", "label": "需求编号", "type": "string", "required": true},
    {
      "name": "priority",
      "label": "优先级",
      "type": "enum",
      "required": true,
      "enum_values": ["P0", "P1", "P2"],
      "default": "P1"
    },
    {
      "name": "status",
      "label": "需求状态",
      "type": "enum",
      "required": true,
      "enum_values": ["draft", "reviewing", "approved", "developing", "testing", "done"],
      "default": "draft"
    },
    {"name": "module", "label": "所属模块", "type": "string"},
    {"name": "owner", "label": "需求负责人", "type": "string"},
    {"name": "acceptance_summary", "label": "核心验收摘要", "type": "string"}
  ],
  "state_config": {
    "field": "status",
    "initial": "draft",
    "mode": "warn",
    "transitions": {
      "draft": ["reviewing"],
      "reviewing": ["approved", "draft"],
      "approved": ["developing"],
      "developing": ["testing"],
      "testing": ["done", "developing"],
      "done": []
    }
  },
  "embedding_config": {
    "enabled": true,
    "fields": ["title", "req_code", "module", "acceptance_summary"]
  }
}
```

### 示例 B：开发人员 `developer`（数组技能栈 + 在岗状态）

```json
{
  "code": "developer",
  "name": "开发人员",
  "description": "研发工程师档案，通过多对多关系挂载至一个或多个产品并声明各自负责的模块与角色",
  "title_field": "name",
  "properties_schema": [
    {"name": "name", "label": "姓名", "type": "string", "required": true},
    {"name": "emp_no", "label": "工号", "type": "string", "required": true},
    {
      "name": "status",
      "label": "在岗状态",
      "type": "enum",
      "required": true,
      "enum_values": ["active", "busy", "on_leave"],
      "default": "active"
    },
    {"name": "skills", "label": "擅长领域/技术栈", "type": "array"},
    {"name": "email", "label": "企业邮箱", "type": "string"}
  ],
  "state_config": {
    "field": "status",
    "initial": "active",
    "mode": "warn",
    "transitions": {
      "active": ["busy", "on_leave"],
      "busy": ["active", "on_leave"],
      "on_leave": ["active"]
    }
  },
  "embedding_config": {
    "enabled": true,
    "fields": ["name", "skills"]
  }
}
```

### 示例 C：测试用例 `test_case`（供 AI 批量生成 & 外部自动化 Agent 拉取）

```json
{
  "code": "test_case",
  "name": "测试用例",
  "description": "功能、边界、并发、安全与回归测试用例（支持 AI 审批后批量生成入库）",
  "title_field": "title",
  "properties_schema": [
    {"name": "title", "label": "用例标题", "type": "string", "required": true},
    {
      "name": "priority",
      "label": "优先级",
      "type": "enum",
      "required": true,
      "enum_values": ["P0", "P1", "P2"],
      "default": "P1"
    },
    {
      "name": "case_type",
      "label": "测试类型",
      "type": "enum",
      "required": true,
      "enum_values": ["functional", "boundary", "concurrency", "security", "regression"],
      "default": "functional"
    },
    {
      "name": "status",
      "label": "用例状态",
      "type": "enum",
      "required": true,
      "enum_values": ["draft", "active", "deprecated"],
      "default": "active"
    },
    {"name": "preconditions", "label": "前置条件", "type": "string"},
    {"name": "steps", "label": "测试步骤", "type": "string", "required": true},
    {"name": "expected_result", "label": "预期结果", "type": "string", "required": true},
    {"name": "source_note", "label": "生成依据（PRD/历史缺陷）", "type": "string"}
  ],
  "state_config": {
    "field": "status",
    "initial": "active",
    "mode": "warn",
    "transitions": {
      "draft": ["active"],
      "active": ["deprecated"],
      "deprecated": ["active"]
    }
  },
  "embedding_config": {
    "enabled": true,
    "fields": ["title", "case_type", "steps", "expected_result", "source_note"]
  }
}
```

---

## 6. 更新与归档注意事项

- 通过 `PATCH /api/ontology/object-types/{object_type_id}` 更新 `properties_schema`、`title_field`、`state_config` 或 `embedding_config` 时，平台会将新值与原有配置合并后重新执行**跨字段一致性校验**（例如不能删掉仍被 `title_field`、`state_config.field` 或 `embedding_config.fields` 引用的属性）。
- 归档对象类型（`status: "archived"`）不会物理删除历史实例数据，确保审计轨迹完整，但禁止继续新建实例或在其上配置新动作。
