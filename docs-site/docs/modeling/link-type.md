# LinkType 关系类型详解

`LinkType` 定义两类本体对象之间的**有向业务关系**、**基数约束（Cardinality）**以及**关系边属性（Edge Properties）**。它是本体平台区别于传统平表数据库的核心——通过显式图谱连线，AI 与编排流程可以在毫秒级内完成 1~3 跳上下文穿透。

---

## 1. 顶层配置字段规范

**控制台路径**：`元模型管理 → 关系类型 → 新建 / 编辑关系类型`  
**创建 API**：`POST /api/ontology/link-types`（需要租户 `admin` 权限）  
**更新 API**：`PATCH /api/ontology/link-types/{link_type_id}`

| 字段名 | 类型 | 必填 | 说明与校验规则 |
| --- | --- | --- | --- |
| `code` | `string` | 是 | 租户内唯一关系编码，正则 `^[a-z][a-z0-9_]*$`，长度 1~64。**创建后不可修改**。 |
| `name` | `string` | 是 | 正向关系展示名（从 `source` 读向 `target`，如「包含版本」「参研开发」）。 |
| `reverse_name` | `string \| null` | 否 | 反向关系展示名（从 `target` 读回 `source`，如「所属产品」「参与产品」），强烈建议填写，图谱和 AI 反向推理会更自然。 |
| `description` | `string \| null` | 否 | 关系的业务语义与遍历说明，会注入 AI Agent 提示词。 |
| `source_type_id` | `UUID` | 是 | 起点对象类型 ID（必须属于当前租户且启用）。**创建后不可修改**。 |
| `target_type_id` | `UUID` | 是 | 终点对象类型 ID（必须属于当前租户且启用，允许与起点相同形成自引用如「员工汇报给上级」）。**创建后不可修改**。 |
| `cardinality` | `Cardinality` | 否 | 基数约束：`one_to_one` / `one_to_many` / `many_to_many`（默认 `many_to_many`）。 |
| `properties_schema` | `PropertyDefinition[]` | 否 | **关系边自身携带的属性定义**（复用与 `ObjectType` 完全相同的 9 种属性类型与校验引擎）。 |
| `status` | `"active" \| "archived"` | 更新可用 | 归档后禁止再新建该类型的关系边。 |

---

## 2. 方向性与三种基数约束（最易踩坑点）

平台底层为每条关系边同时建立了**正向索引 `(tenant_id, source_object_id, link_type_id)`** 和 **反向索引 `(tenant_id, target_object_id, link_type_id)`**，因此无论从起点查出边（`direction="out"`）还是从终点反查入边（`direction="in"`）都是索引级查询。

但**写入关系边时的基数校验严格依赖方向**，请务必对照下表确认 `source` 与 `target`：

| `cardinality` | 精确语义 | 写入时的数据库约束 | 典型业务例子 |
| --- | --- | --- | --- |
| **`one_to_one`** | 1 个 `source` ↔ 最多 1 个 `target` | 该 `source` 在此关系下不能再连其他 `target`；**且**该 `target` 也不能再被其他 `source` 连接 | 员工 `employee` ↔ 工位 `desk`；订单 `order` ↔ 发票 `invoice` |
| **`one_to_many`** | **1 个 `source` → 多个 `target`**（即每个 `target` 最多只能属于 1 个 `source`） | 同一个 `source` 可连无数个 `target`；**但同一个 `target` 只能被 1 个 `source` 连接**（若需换绑请使用 `ActionType` 的 `replace_link`） | 产品 → 迭代版本（`product_has_release`）；开发人员 → 缺陷（`developer_assigned_bug`）；经纪人 → 房源（`employee_manages_house`） |
| **`many_to_many`** | 多个 `source` ↔ 多个 `target` | 只要同一对 `(source, target, link_type)` 不重复即可任意建边 | 产品 ↔ 开发人员（`product_has_developer`）；需求 ↔ 缺陷（`req_has_bug`）；测试用例 ↔ 缺陷（`test_case_found_bug`） |

::: danger 高频踩坑提醒：`one_to_many` 千万别配反！
假设业务规则是「一名开发可以修复多条缺陷，但每条缺陷只指派给一名主责开发」：
- **正确配置**：`source = developer`，`target = bug`，`cardinality = one_to_many`（1 名开发 → 多条缺陷）。
- **错误配置**：把 `source = bug`，`target = developer`，`cardinality = one_to_many`——这样会变成「1 条缺陷指派多名开发，且每名开发全生命周期只能修 1 条缺陷」，创建第 2 条缺陷指派同一开发时会立刻报基数冲突错误！
:::

---

## 3. 关系边属性 `properties_schema`（核心进阶能力）

在真实企业业务中，很多关键属性**既不属于起点对象，也不属于终点对象，而只属于「这两者之间的这段关系」**。

以研发管理中的「产品 ↔ 开发人员」为例：
- 开发人员 **张伟** 同时参与「星云支付引擎」和「星云风控中台」两个项目；
- 在「星云支付引擎」里，张伟是 `退款核心引擎` 的 **主责开发（`owner`）**；
- 在「星云风控中台」里，张伟是 `交易风控规则` 的 **协开发（`contributor`）**；
- 另一位开发 **林晓晨** 在「星云支付引擎」里负责 `["渠道网关与回调", "退款核心引擎"]`（`contributor`），在「星云风控中台」则是 `["反洗钱监测"]` 的 **`owner`**。

如果把 `modules` 写在 `developer` 节点上，系统根本分不清哪个模块属于哪个产品！把 `modules` 和 `role` 建在 `product_has_developer` 这条**关系边**上，整个结构立刻清晰无歧义：

```mermaid
flowchart LR
    P1["产品：星云支付引擎"] -- "product_has_developer\nmodules: [退款核心引擎]\nrole: owner" --> D1["开发：张伟 (RD-1001)"]
    P1 -- "product_has_developer\nmodules: [渠道网关与回调, 退款核心引擎]\nrole: contributor" --> D3["开发：林晓晨 (RD-1003)"]
    P1 -- "product_has_developer\nmodules: [资金对账中心]\nrole: owner" --> D2["开发：陈思源 (RD-1002)"]
    P2["产品：星云风控中台"] -- "product_has_developer\nmodules: [交易风控规则]\nrole: contributor" --> D1
    P2 -- "product_has_developer\nmodules: [反洗钱监测]\nrole: owner" --> D3
```

### AI Agent 如何自动利用边属性？
- 平台在编译 Agent 提示词时，会自动把所有 `LinkType` 的 `properties_schema` 注入上下文；
- 当 AI 调用 `query_subgraph` 查出 `REQ-2501`（所属模块 `退款核心引擎`）沿 `release → product → developer` 展开的子图时，每条边都会完整返回 `properties: {"modules": [...], "role": "..."}`；
- AI 因此能 100% 精准推导出：「`退款核心引擎` 的 `owner` 是 **张伟**，`contributor` 是 **林晓晨**」，并在发起 `submit_bug` 审批时默认推荐张伟，同时列出林晓晨供审批人备选改派。

---

## 4. 完整配置示例

### 示例 A：带边属性的多对多关系 `product_has_developer`

```bash
curl -X POST "http://127.0.0.1:8080/api/ontology/link-types" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "code": "product_has_developer",
    "name": "参研开发",
    "reverse_name": "参与产品",
    "description": "多对多关系：一个产品有多个开发，每个开发可参与多个产品并在边属性中声明负责模块与角色",
    "source_type_id": "<PRODUCT_TYPE_UUID>",
    "target_type_id": "<DEVELOPER_TYPE_UUID>",
    "cardinality": "many_to_many",
    "properties_schema": [
      {
        "name": "modules",
        "label": "负责模块列表",
        "type": "array",
        "required": true,
        "description": "该开发在此产品中负责的模块名称列表，如 [\"退款核心引擎\"]"
      },
      {
        "name": "role",
        "label": "职责角色",
        "type": "enum",
        "required": true,
        "enum_values": ["owner", "contributor"],
        "default": "owner",
        "description": "owner=模块主责开发，contributor=协开发/备岗"
      }
    ]
  }'
```

### 创建带边属性的关系实例

在控制台 **「对象详情抽屉 → 关联关系 → 添加关联」** 中，选择 `product_has_developer` 时界面会自动渲染 `modules` 和 `role` 表单。通过 API 创建示例如下：

```bash
curl -X POST "http://127.0.0.1:8080/api/ontology/links" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "link_type_code": "product_has_developer",
    "source_object_id": "<PRODUCT_NEBULA_PAY_UUID>",
    "target_object_id": "<DEV_ZHANGWEI_UUID>",
    "properties": {
      "modules": ["退款核心引擎"],
      "role": "owner"
    }
  }'
```

### 示例 B：一对多指派关系 `developer_assigned_bug`

```json
{
  "code": "developer_assigned_bug",
  "name": "负责修复",
  "reverse_name": "指派开发",
  "description": "一对多关系：每条缺陷指派给一名主责开发人员修复",
  "source_type_id": "<DEVELOPER_TYPE_UUID>",
  "target_type_id": "<BUG_TYPE_UUID>",
  "cardinality": "one_to_many"
}
```

### 示例 C：跨行业对照（房产交易场景）

| 关系编码 | 起点 → 终点 | 基数 | 业务含义 |
| --- | --- | --- | --- |
| `community_has_house` | `community` → `house` | `one_to_many` | 一个小区包含多套房源，每套房源只归属一个小区 |
| `employee_manages_house` | `employee` → `house` | `one_to_many` | 一名经纪人负责多套房源，每套房源只配一名主责经纪人（离职交接时用 `replace_link` 换绑） |
| `house_has_follow_up` | `house` → `follow_up` | `one_to_many` | 一套房源下挂多条带看/调价跟进记录 |
