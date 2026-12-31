# 实例维护、图谱探索与审计

元模型定义完成后，租户可以通过 **Web 控制台**、**REST API** 或 **入站 Webhook** 持续写入业务实体与关系边。本页详解对象实例生命周期、幂等同步、图谱遍历与审计追溯。

---

## 1. 对象实例 CRUD 与乐观锁保护

**控制台路径**：`对象浏览与图谱 → 常规浏览`

| 接口 | 说明 |
| --- | --- |
| `POST /api/ontology/objects` | 新建对象实例（按 `ObjectType.properties_schema` 强校验并自动提取 `title`、`state`、`embedding_text`） |
| `POST /api/ontology/objects/upsert` | 按 `(object_type_code, external_id)` 幂等创建或更新，非常适合批量脚本与上游同步 |
| `GET /api/ontology/objects` | 分页列表查询，支持 `object_type_code`、`state`、`keyword`（按标题模糊匹配）筛选 |
| `GET /api/ontology/objects/{object_id}` | 查看单个实体完整详情 |
| `PATCH /api/ontology/objects/{object_id}` | 局部更新属性（仅传需变更字段，自动校验状态机流转并支持乐观锁） |
| `DELETE /api/ontology/objects/{object_id}` | 删除实例并级联清理其关联关系边（审计事件永久保留） |

### 乐观锁防并发覆盖（`expected_version`）

每个实例都有自增的 `version` 字段（新建为 `1`，每次实质变更后 `+1`）。多人或多线程同时编辑同一实体时，在 `PATCH` 请求中带上读取时的 `expected_version`：

```bash
curl -X PATCH "http://127.0.0.1:8080/api/ontology/objects/<OBJECT_UUID>" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "expected_version": 2,
    "properties": {
      "status": "testing"
    }
  }'
```

若此时数据库中版本已被他人更新为 `3`，接口会返回 **HTTP 409 Conflict**，提示刷新最新数据后再提交；传入 `expected_version: null` 则跳过版本冲突检查。

### 幂等同步（Upsert）示例

当外部系统周期性推送同一份数据（如需求或开发档案）时，务必携带唯一业务主键 `external_id` 并调用 Upsert：

```bash
curl -X POST "http://127.0.0.1:8080/api/ontology/objects/upsert" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "object_type_code": "developer",
    "external_id": "DEV_ZHANGWEI",
    "properties": {
      "name": "张伟",
      "emp_no": "RD-1001",
      "status": "active",
      "skills": ["Go", "分布式事务", "退款幂等", "MySQL行锁"],
      "email": "zhangwei@rd-studio.demo"
    }
  }'
```

- 首次调用：创建新实例并返回 `created: true`；
- 再次调用且属性无任何实质变化：跳过无意义的写库与审计事件（零噪声）；
- 属性有变化：自动执行增量更新、版本自增并写入字段级 `diff` 审计。

---

## 2. 1~3 跳关联子图查询

在控制台点击任意实体卡片即可打开右侧 **「详情与图谱抽屉」**，支持切换 1~3 跳可视化关系图，并可直接在抽屉内新增/删除关联边或编辑边属性。

对应的公开 API 为 `GET /api/ontology/graph/{object_id}`：

| 查询参数 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `depth` | `int` | `1` | 展开跳数，范围 `1 ~ 3` |
| `direction` | `"out" \| "in" \| "both"` | `"both"` | 遍历方向：`out`（仅出边）、`in`（仅入边）、`both`（双向） |
| `link_type_codes` | `string[]` | 全部 | 可选，仅沿指定关系类型编码遍历（可传多个参数） |
| `max_nodes` | `int` | `100` | 返回节点总数上限（`1 ~ 500`） |

**示例：从一条失败的测试用例反向 3 跳查出「需求 → 版本 → 产品 → 参研开发（含边属性）」**

```bash
curl -G "http://127.0.0.1:8080/api/ontology/graph/<TEST_CASE_UUID>" \
  -H "Authorization: Bearer $TOKEN" \
  --data-urlencode "depth=3" \
  --data-urlencode "direction=both"
```

底层使用单条 PostgreSQL `WITH RECURSIVE` 递归 CTE 与环路检测（`NOT (next_id = ANY(path))`），即使业务图谱存在闭环也不会死循环。

---

## 3. 全链路变更审计事件

所有对本体对象、关系边与受控动作的变更都会自动记录在 `events` 审计表中，可通过控制台「对象详情抽屉 → 变更记录」或 API `GET /api/ontology/events` 查询。

| 事件类型 `event_type` | 触发时机 | `diff` / 载荷内容 |
| --- | --- | --- |
| `object.created` | 新建实例 | 初始属性与状态快照 |
| `object.updated` | 更新非状态属性 | 每个变更字段的 `{"from": 旧值, "to": 新值}` |
| `object.state_changed` | 生命周期状态变化 | `state: {"from": "developing", "to": "testing"}`（若为 `warn` 模式非法跃迁还附带 `warning`） |
| `object.deleted` | 删除实例 | 删除前快照 |
| `link.created` / `link.updated` / `link.deleted` | 建边、更新边属性或解绑 | 起终点 ID、关系编码与边属性变更 |
| `action.executed` | 执行 `ActionType` | `action_code`、入参、受影响对象 ID 与每步结果 |

::: tip 审计事件同时驱动自动化
上述 5 类核心事件不仅用于合规留痕，还可以直接作为 **WorkflowTrigger（事件触发器）** 的订阅源，实现例如“需求流转到 `testing` 时自动生成测试用例”的无人值守闭环。详见 [本体事件驱动触发器](/automation/event-triggers)。
:::
