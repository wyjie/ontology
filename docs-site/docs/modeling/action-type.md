# ActionType 受控动作详解

`ActionType` 是企业本体平台的 **「受控写回闸门」**。在控制台、AI 助手对话或 Workflow 流程中，任何对本体数据的复合写操作（如“建缺陷 + 挂需求 + 指派开发”“批量入库用例”“经纪人离职房源交接”）都应封装为 `ActionType`。

这样做有 4 个关键收益：
1. **单事务原子性**：一个动作内包含的多步创建/更新/建边/换边操作，在单个数据库事务中顺序执行，任一步校验失败全部回滚，不留半截脏数据；
2. **强参数校验**：复用 `PropertyDefinition` 严格校验入参，并支持 `ref_object_type_code` 在审批时渲染实体下拉框；
3. **Human-in-the-Loop 人工审批与改派**：开启 `require_approval=true` 后，AI 或流程执行前会自动挂起，允许人工核对参数、改派指派人或拒绝执行；
4. **高层业务审计 + 异步出站回调**：写入 `action.executed` 语义审计事件，并可选异步通知外部企业系统（如同步创建 Jira 工单或发企微通知）。

---

## 1. 顶层配置字段规范

**控制台路径**：`元模型管理 → 受控动作 → 新建 / 编辑动作`（支持可视化表单与 JSON 双模式切换）  
**创建 API**：`POST /api/ontology/actions`（需要租户 `admin` 权限）  
**手动执行 API**：`POST /api/ontology/actions/{action_code}/execute`

| 字段名 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `code` | `string` | 是 | 租户内唯一动作编码，正则 `^[a-z][a-z0-9_]*$`，1~64 字符。Agent 会将其注册为工具 `action__<code>`。 |
| `name` | `string` | 是 | 动作展示名称（如「提报缺陷并指派开发」）。 |
| `description` | `string \| null` | 否 | 动作业务说明，**直接作为 AI Agent 调用该工具的 Tool Description**，务必写清何时调用及前置查询要求。 |
| `input_schema` | `PropertyDefinition[]` | 否 | 动作入参定义列表（格式与 `ObjectType.properties_schema` 完全一致，支持 `enum`、`default` 和 `ref_object_type_code`）。 |
| `operations` | `ActionOperation[]` | 是 | 顺序执行的声明式原子操作列表，**至少包含 1 条**。配置期会强校验所有引用的 `object_type_code` 与 `link_type_code` 存在且未归档。 |
| `require_approval` | `bool` | 否 | 是否强制要求人工确认审批，默认 `false`。设为 `true` 时，AI 助手或 Workflow 调用前会自动挂起等待人工审批。 |
| `outbound_webhook_url` | `string \| null` | 否 | 可选出站回调地址（须以 `http://` 或 `https://` 开头）。动作执行成功后，后端异步向该 URL 发送 JSON 回调。 |

---

## 2. 模板占位符语法（安全渲染，禁止 `eval`）

在 `operations` 的字段值、UUID 表达式或属性字典中，均支持使用双花括号占位符动态引用入参或上游步骤结果：

| 表达式格式 | 含义 | 数据类型保留规则 |
| --- | --- | --- |
| `` `{{param_name}}` `` | 引用 `input_schema` 中声明的入参值 | 若整个字符串就是单个占位符（如 `"{{test_cases}}"`、`"{{price}}"`），**原样保留数组/数值/布尔/null 类型** |
| `` `"单据_{{req_code}}"` `` | 字符串内嵌插值 | 混合普通文本时自动转为字符串拼接 |
| `` `{{step_0.object_id}}` `` | 引用第 0 步（下标从 0 起）`create_object` 或 `update_object` 的输出字段 | 支持链式引用前面任意一步的 `object_id`、`version`、`state`、`link_id`、`count` |

::: info 可选入参的安全处理
若某个字段已在 `input_schema` 中声明且 `required: false`，调用方未传该参数时，平台会自动在渲染上下文中为其补默认值 `None`（不会触发“未定义参数”报错）；但引用**从未在 `input_schema` 中声明**的拼写错误变量名时，仍会立即拦截报错。
:::

---

## 3. 六种声明式原子操作全解析

平台支持以下 6 种原子操作（通过 `type` 区分）：

### 3.1 `create_object`（新建对象实例）

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `type` | 是 | 固定 `"create_object"` |
| `object_type_code` | 是 | 目标对象类型编码（如 `"bug"`） |
| `external_id_expr` | 否 | 可选外部业务主键模板（如 `"BUG_{{req_code}}_{{seq}}"`），渲染为空串时自动视为 `null` |
| `properties` | 否 | 属性字典，值支持占位符，写入时严格按目标 `ObjectType.properties_schema` 校验 |

**本步输出（供后续 `step_i` 引用）**：`object_id`、`version`、`state`。

---

### 3.2 `update_object`（局部更新对象实例 / 推进状态）

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `type` | 是 | 固定 `"update_object"` |
| `object_id_expr` | 是 | 目标实例 UUID 模板（如 `"{{house_id}}"`） |
| `properties` | 是 | 至少 1 个待更新属性（局部合并，未列出的原属性保留）；若包含状态字段会自动触发状态机校验 |

**本步输出**：`object_id`、`version`、`state`。

---

### 3.3 `create_link`（幂等建立关系边）

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `type` | 是 | 固定 `"create_link"` |
| `link_type_code` | 是 | 关系类型编码（如 `"req_has_bug"`） |
| `source_id_expr` | 是 | 起点对象 UUID 模板 |
| `target_id_expr` | 是 | 终点对象 UUID 模板 |
| `properties` | 否 | 可选边属性字典 |
| `skip_if_empty` | 否 | 默认 `false`。设为 **`true`** 时，若起点或终点模板解析为空（`null` 或空串），**静默跳过建边而不报错**，非常适合可选溯源关联（如可选的 `test_case_id`） |

::: tip 幂等行为
若完全相同的 `(link_type_code, source_id, target_id)` 边已存在：未传 `properties` 时直接复用旧边；传了 `properties` 时自动更新该边属性，不会报重复冲突。
:::

---

### 3.4 `replace_link`（替换一对多旧边并建新边）

专为 **换绑主责人、换归属小区、改派处理人** 等 `one_to_many` 场景设计：会自动删除当前对象在同关系类型同方向上指向其他对端的旧边，再建立指向新对端的边。

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `type` | 是 | 固定 `"replace_link"` |
| `link_type_code` | 是 | 关系类型编码（如 `"employee_manages_house"`） |
| `direction` | 否 | 以 `object_id_expr` 为视角：`"out"`（`object → peer`）或 `"in"`（`peer → object`）。例如从房源视角换经纪人（关系是 `employee → house`），应填 **`"in"`** |
| `object_id_expr` | 是 | 主对象 UUID 模板（如 `"{{house_id}}"`） |
| `peer_id_expr` | 是 | 新对端对象 UUID 模板（如 `"{{new_employee_id}}"`） |
| `properties` | 否 | 可选新边属性 |

---

### 3.5 `delete_link`（幂等解除关系边）

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `type` | 是 | 固定 `"delete_link"` |
| `link_type_code` | 是 | 关系类型编码 |
| `source_id_expr` | 是 | 起点对象 UUID 模板 |
| `target_id_expr` | 是 | 终点对象 UUID 模板 |

边不存在时幂等跳过，不会报错。

---

### 3.6 `batch_create_objects`（批量创建同类型对象并自动挂边）

典型用于 **AI 一次生成多条测试用例 / 拆分子任务，经人工一次审批后单事务批量入库并全部挂载至父实体**。

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `type` | 是 | 固定 `"batch_create_objects"` |
| `object_type_code` | 是 | 批量创建的对象类型编码（如 `"test_case"`） |
| `items_expr` | 是 | 指向对象属性数组的模板（如 `"{{test_cases}}"`），解析后须为 `list[dict]` |
| `default_properties` | 否 | 合并到每条记录底层的公共默认属性（单条 item 同名字段优先覆盖） |
| `external_id_field` | 否 | 可选：从每条 item 中提取作为 `external_id` 的字段名 |
| `link_type_code` | 否 | 可选：创建后自动与父对象建立的关系编码（如 `"req_has_test_case"`） |
| `link_direction` | 否 | 以**新建子对象**为视角：`"in"` 表示 `parent → new_obj`（默认），`"out"` 表示 `new_obj → parent` |
| `parent_object_id_expr` | 条件必填 | 配置 `link_type_code` 时必填，父对象 UUID 模板（如 `"{{requirement_id}}"`） |
| `link_properties` | 否 | 自动建边时附加的边属性 |

---

## 4. Human-in-the-Loop 审批与下拉改派开发机制

将 `ActionType.require_approval` 设为 `true`，并在 `input_schema` 中为对象引用字段声明 `ref_object_type_code` 时，平台将自动解锁完整的**人机协同审批闭环**：

```mermaid
sequenceDiagram
    participant AI as AI Agent / Workflow
    participant RT as Agent Runtime (LangGraph)
    participant UI as 审批人 (Web 控制台 / 桌面端)
    participant DB as Ontology Service

    AI->>RT: 调用 action__submit_bug(assignee_id=张伟UUID, ...)
    RT-->>UI: interrupt 挂起 (携带 params + 完整 input_schema)
    Note over UI: 根据 ref_object_type_code="developer"<br/>自动加载开发人员下拉列表，标注「AI 推荐：张伟」
    UI->>RT: 改派 assignee_id=林晓晨UUID + 审批备注 → 点击「批准」
    RT->>DB: 执行 submit_bug（以最终改派参数落库）
    DB-->>RT: 创建 bug + 建边指向林晓晨
    RT-->>AI: 回传 effective_params 与 approver_modified_params（含实体可读名）
    AI-->>UI: 准确总结「已按审批人改派指派给林晓晨并落库」
```

---

## 5. 四个高价值实战案例

### 案例 1：提报缺陷并指派开发 `submit_bug`（多操作 + 可选溯源边 + 审批下拉改派）

```json
{
  "code": "submit_bug",
  "name": "提报缺陷并指派开发",
  "description": "新建缺陷单（bug）、关联对应需求（requirement）并按项目/模块关系指派负责开发人员（developer）；审批时审批人可确认模型推荐或直接下拉改派其他开发",
  "require_approval": true,
  "input_schema": [
    {
      "name": "requirement_id",
      "label": "关联需求",
      "type": "string",
      "required": true,
      "ref_object_type_code": "requirement",
      "description": "关联的 requirement 实例 UUID"
    },
    {
      "name": "assignee_id",
      "label": "指派开发人员",
      "type": "string",
      "required": true,
      "ref_object_type_code": "developer",
      "description": "请沿 requirement ← release ← product —[product_has_developer(modules)]→ developer 关系查出负责该模块的开发人员真实 UUID"
    },
    {
      "name": "test_case_id",
      "label": "来源测试用例（可选）",
      "type": "string",
      "required": false,
      "ref_object_type_code": "test_case",
      "description": "若由自动化或手工用例发现，传入 test_case UUID 以自动建立 test_case_found_bug 关系"
    },
    {"name": "title", "label": "缺陷标题", "type": "string", "required": true},
    {
      "name": "severity",
      "label": "严重程度",
      "type": "enum",
      "required": true,
      "enum_values": ["P0_blocker", "P1_critical", "P2_major", "P3_minor"],
      "default": "P1_critical"
    },
    {"name": "module", "label": "所属模块", "type": "string", "required": true},
    {"name": "repro_steps", "label": "复现步骤", "type": "string", "required": true},
    {"name": "root_cause", "label": "初步根因/备注", "type": "string"}
  ],
  "operations": [
    {
      "type": "create_object",
      "object_type_code": "bug",
      "properties": {
        "title": "{{title}}",
        "severity": "{{severity}}",
        "status": "open",
        "module": "{{module}}",
        "repro_steps": "{{repro_steps}}",
        "root_cause": "{{root_cause}}"
      }
    },
    {
      "type": "create_link",
      "link_type_code": "req_has_bug",
      "source_id_expr": "{{requirement_id}}",
      "target_id_expr": "{{step_0.object_id}}"
    },
    {
      "type": "create_link",
      "link_type_code": "developer_assigned_bug",
      "source_id_expr": "{{assignee_id}}",
      "target_id_expr": "{{step_0.object_id}}"
    },
    {
      "type": "create_link",
      "link_type_code": "test_case_found_bug",
      "source_id_expr": "{{test_case_id}}",
      "target_id_expr": "{{step_0.object_id}}",
      "skip_if_empty": true
    }
  ]
}
```

### 案例 2：批量生成并挂接测试用例 `batch_create_test_cases`

```json
{
  "code": "batch_create_test_cases",
  "name": "批量生成并挂接测试用例",
  "description": "经 QA 一次人工审批后，单事务批量创建多条 test_case 并自动挂载至目标 requirement",
  "require_approval": true,
  "input_schema": [
    {
      "name": "requirement_id",
      "label": "目标需求",
      "type": "string",
      "required": true,
      "ref_object_type_code": "requirement"
    },
    {
      "name": "test_cases",
      "label": "测试用例数组",
      "type": "array",
      "required": true,
      "description": "每项含 title、priority、case_type、preconditions、steps、expected_result、source_note"
    }
  ],
  "operations": [
    {
      "type": "batch_create_objects",
      "object_type_code": "test_case",
      "items_expr": "{{test_cases}}",
      "default_properties": {"status": "active"},
      "link_type_code": "req_has_test_case",
      "link_direction": "in",
      "parent_object_id_expr": "{{requirement_id}}"
    }
  ]
}
```

### 案例 3：房源交接换绑经纪人 `reassign_house_agent`（`replace_link` + 记录跟进）

```json
{
  "code": "reassign_house_agent",
  "name": "房源责任经纪人交接",
  "require_approval": true,
  "input_schema": [
    {"name": "house_id", "label": "目标房源", "type": "string", "required": true, "ref_object_type_code": "house"},
    {"name": "new_agent_id", "label": "新接手经纪人", "type": "string", "required": true, "ref_object_type_code": "employee"},
    {"name": "handover_note", "label": "交接备注", "type": "string", "required": true}
  ],
  "operations": [
    {
      "type": "replace_link",
      "link_type_code": "employee_manages_house",
      "direction": "in",
      "object_id_expr": "{{house_id}}",
      "peer_id_expr": "{{new_agent_id}}"
    },
    {
      "type": "create_object",
      "object_type_code": "follow_up",
      "properties": {
        "content": "责任经纪人交接：{{handover_note}}",
        "follow_type": "handover"
      }
    },
    {
      "type": "create_link",
      "link_type_code": "house_has_follow_up",
      "source_id_expr": "{{house_id}}",
      "target_id_expr": "{{step_1.object_id}}"
    }
  ]
}
```

### 案例 4：通过 API 直接执行 Action（带出站回调）

配置了 `outbound_webhook_url`（如 `https://erp.example.com/callbacks/ontology-action`）的动作在执行成功后，平台会异步 POST 一份包含 `action_code`、`tenant_id`、`params`、`results` 与 `affected_object_ids` 的通知报文。

手动通过 API 触发动作示例：

```bash
curl -X POST "http://127.0.0.1:8080/api/ontology/actions/submit_bug/execute" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "params": {
      "requirement_id": "<REQ_2501_UUID>",
      "assignee_id": "<DEV_ZHANGWEI_UUID>",
      "title": "部分退款尾款 0.01 元浮点精度丢失",
      "severity": "P0_blocker",
      "module": "退款核心引擎",
      "repro_steps": "100.01 元分 3 笔退 33.33 / 33.34 / 33.34，第 3 笔报错",
      "root_cause": "未使用整型分核算"
    }
  }'
```
