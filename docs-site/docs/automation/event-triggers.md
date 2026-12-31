# 本体事件驱动触发器（WorkflowTrigger）

除了人工点击运行或外部 API 触发，平台还支持**事件驱动自动化**：当本体中发生特定业务变更（例如「需求状态变为 `testing`」「新建了一条高危缺陷」「员工转正入职」）时，自动异步拉起指定的已发布 Workflow。

**控制台路径**：`流程编排 → 选择已发布流程 → 事件触发器`  
**创建 API**：`POST /api/workflows/{workflow_id}/triggers`（需要租户 `admin` 权限）

---

## 1. 支持订阅的 5 类本体事件

| `event_type` | 触发时机 | 典型自动化场景 |
| --- | --- | --- |
| `object.created` | 新建对象实例（含 Webhook 首次写入与 Action 创建） | 新缺陷录入后自动查相似历史 Bug 并推荐根因 |
| `object.updated` | 更新对象属性（非状态字段变更） | 房源总价下调超过阈值时触发「调价智能复核流」 |
| `object.state_changed` | 对象生命周期状态发生流转 | 需求从 `developing` 流转到 `testing` 时，自动触发 `prd_to_test_cases` 生成回归用例并通知 QA 审批 |
| `link.created` | 建立新的关系边 | 某开发被挂载至新产品时自动初始化入组清单 |
| `action.executed` | 某个 `ActionType` 执行完成 | 批量用例审批入库后自动触发外部测试流水线 |

---

## 2. 配置字段规范

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `name` | `string` | 是 | 触发器名称（如「需求提测自动生成用例」） |
| `event_type` | `SubscribedEventType` | 是 | 上述 5 类事件之一 |
| `object_type_code` | `string \| null` | 否 | 可选过滤：仅监听指定对象类型编码（如 `"requirement"`、`"house"`） |
| `filter_condition` | `dict \| null` | 否 | 可选精细过滤条件，仅当事件上下文满足全部键值时才触发 |
| `input_mapping` | `dict` | 否 | 将事件载荷映射为 Workflow `start` 节点 `input_data` 的模板字典 |
| `enabled` | `bool` | 否 | 是否启用，默认 `true` |

### 常用 `filter_condition` 写法

- 状态流转精准匹配（配合 `object.state_changed`）：
  ```json
  {
    "from_state": "developing",
    "to_state": "testing"
  }
  ```
- 仅关注进入某个终态（不限制源状态）：
  ```json
  {
    "to_state": "testing"
  }
  ```

---

## 3. 完整配置示例

### 示例：需求进入 `testing` 状态时自动触发 `prd_to_test_cases` 流程

```bash
curl -X POST "http://127.0.0.1:8080/api/workflows/<PRD_TO_TC_WORKFLOW_UUID>/triggers" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "需求进入提测态自动生成测试用例",
    "event_type": "object.state_changed",
    "object_type_code": "requirement",
    "filter_condition": {
      "to_state": "testing"
    },
    "input_mapping": {
      "requirement_id": "{{object_id}}",
      "focus": "{{properties.title}} {{properties.acceptance_summary}}"
    },
    "enabled": true
  }'
```

::: warning 防止事件循环触发的最佳实践
如果一个流程订阅了 `bug` 的 `object.updated` 事件，而该流程内部的 `ontology_action` 又无条件更新同一个 `bug` 的属性，可能引起循环触发。请务必：
1. 尽量订阅精准的 `object.state_changed` 并限定 `to_state`；
2. 或在流程写入端增加 `require_approval=true` 人工闸门。
:::
