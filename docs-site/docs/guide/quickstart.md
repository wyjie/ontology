# 15 分钟快速入门

本节带你用 15 分钟从零配置一个最小可用、但五脏俱全的业务闭环：**「研发缺陷提报与主责开发审批指派」**，同时演示**控制台配置路径**与对应的 **API 调用方式**。

::: info 前置准备
- 已获取租户账号（例如内置研发演示租户 `rd_studio`，管理员 `rd_admin` / `Admin123!`）
- 平台服务已启动：Web 控制台 `http://localhost:5174`、核心服务 `http://127.0.0.1:8080`、Agent 运行时 `http://127.0.0.1:8081`
:::

---

## 第一步：登录获取访问令牌

在 Web 控制台 `http://localhost:5174/login` 输入租户编码、用户名和密码登录即可。

如果你通过脚本或 `curl` 同步操作，先换取 JWT Token：

```bash
export BASE_URL="http://127.0.0.1:8080"

export TOKEN=$(curl -s -X POST "$BASE_URL/api/auth/login" \
  -H "Content-Type: application/json" \
  -d '{
    "tenant_code": "rd_studio",
    "username": "rd_admin",
    "password": "Admin123!"
  }' | python3 -c "import sys, json; print(json.load(sys.stdin)['data']['access_token'])")

echo "Token 已获取: ${TOKEN:0:24}..."
```

---

## 第二步：创建核心对象类型（ObjectType）

进入控制台 **「元模型管理 → 对象类型」**，点击 **「新建对象类型」**，以「工单 `support_ticket`」与「工程师 `engineer`」为例（若在 `rd_studio` 中已存在 `developer` 和 `bug`，可直接查阅或改用新编码练习）：

```bash
# 1. 创建工程师对象类型
curl -s -X POST "$BASE_URL/api/ontology/object-types" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "code": "engineer",
    "name": "值班工程师",
    "description": "负责线上故障排查与工单处理的研发工程师",
    "title_field": "name",
    "properties_schema": [
      {"name": "name", "label": "姓名", "type": "string", "required": true},
      {"name": "emp_no", "label": "工号", "type": "string", "required": true},
      {"name": "specialty", "label": "擅长方向", "type": "array", "description": "如 支付、网关、数据库"},
      {
        "name": "status",
        "label": "值班状态",
        "type": "enum",
        "required": true,
        "enum_values": ["available", "busy", "offline"],
        "default": "available"
      }
    ],
    "state_config": {
      "field": "status",
      "initial": "available",
      "mode": "warn",
      "transitions": {
        "available": ["busy", "offline"],
        "busy": ["available", "offline"],
        "offline": ["available"]
      }
    },
    "embedding_config": {
      "enabled": true,
      "fields": ["name", "specialty"]
    }
  }'
```

再创建一个带严格状态机的「线上工单 `support_ticket`」对象类型：

```bash
curl -s -X POST "$BASE_URL/api/ontology/object-types" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "code": "support_ticket",
    "name": "线上工单",
    "title_field": "title",
    "properties_schema": [
      {"name": "title", "label": "工单标题", "type": "string", "required": true},
      {
        "name": "severity",
        "label": "等级",
        "type": "enum",
        "required": true,
        "enum_values": ["P0", "P1", "P2"],
        "default": "P1"
      },
      {
        "name": "status",
        "label": "状态",
        "type": "enum",
        "required": true,
        "enum_values": ["open", "assigned", "resolved", "closed"],
        "default": "open"
      },
      {"name": "symptom", "label": "现象描述", "type": "string", "required": true}
    ],
    "state_config": {
      "field": "status",
      "initial": "open",
      "mode": "strict",
      "transitions": {
        "open": ["assigned"],
        "assigned": ["resolved", "open"],
        "resolved": ["closed", "assigned"],
        "closed": []
      }
    },
    "embedding_config": {
      "enabled": true,
      "fields": ["title", "symptom"]
    }
  }'
```

---

## 第三步：定义对象之间的关系（LinkType）

进入 **「元模型管理 → 关系类型」**，定义 `engineer`（起点）到 `support_ticket`（终点）的一对多关系（1 位工程师负责多张工单，每张工单最多 1 位主责工程师）：

```bash
# 先从上一步响应中拿到两个 ObjectType 的 id，或通过 GET /api/ontology/object-types 查询
curl -s -X POST "$BASE_URL/api/ontology/link-types" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "code": "engineer_handles_ticket",
    "name": "负责处理",
    "reverse_name": "处理工程师",
    "source_type_id": "<ENGINEER_OBJECT_TYPE_UUID>",
    "target_type_id": "<TICKET_OBJECT_TYPE_UUID>",
    "cardinality": "one_to_many"
  }'
```

::: warning 注意一对多基数方向
平台中 `one_to_many` 的语义是 **1 个 `source` 对应多个 `target`**（即每个 `target` 最多只有 1 个 `source`）。因此应将「工程师」作为 `source_type_id`、「工单」作为 `target_type_id`。详见 [LinkType 详解](/modeling/link-type)。
:::

---

## 第四步：配置受控写回动作（ActionType）

进入 **「元模型管理 → 受控动作」**，创建一个需要人工审批的动作 `create_and_assign_ticket`。注意我们在 `assignee_id` 字段声明了 `ref_object_type_code: "engineer"` —— 这会让审批卡片自动出现**可搜索工程师下拉框**，支持审批人一键改派！

```bash
curl -s -X POST "$BASE_URL/api/ontology/actions" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "code": "create_and_assign_ticket",
    "name": "创建并分派线上工单",
    "description": "创建工单并指派给最匹配的值班工程师，落库前需值班主管审批确认或改派",
    "require_approval": true,
    "input_schema": [
      {"name": "title", "label": "工单标题", "type": "string", "required": true},
      {
        "name": "severity",
        "label": "等级",
        "type": "enum",
        "required": true,
        "enum_values": ["P0", "P1", "P2"],
        "default": "P1"
      },
      {"name": "symptom", "label": "现象描述", "type": "string", "required": true},
      {
        "name": "assignee_id",
        "label": "指派工程师",
        "type": "string",
        "required": true,
        "ref_object_type_code": "engineer",
        "description": "根据擅长方向检索并推荐的值班工程师真实 UUID"
      }
    ],
    "operations": [
      {
        "type": "create_object",
        "object_type_code": "support_ticket",
        "properties": {
          "title": "{{title}}",
          "severity": "{{severity}}",
          "status": "assigned",
          "symptom": "{{symptom}}"
        }
      },
      {
        "type": "create_link",
        "link_type_code": "engineer_handles_ticket",
        "source_id_expr": "{{assignee_id}}",
        "target_id_expr": "{{step_0.object_id}}"
      }
    ]
  }'
```

---

## 第五步：录入示例数据并唤醒 AI 助手

1. 进入控制台 **「对象浏览与图谱」**，选择「值班工程师」，点击右上角 **「新建值班工程师」**，录入两位工程师（例如：张伟擅长 `["支付", "分布式事务"]`，林晓晨擅长 `["网关", "高并发回调"]`）。系统会在后台自动为其生成语义向量。
2. 进入控制台 **「AI 助手」**，发送自然语言指令：
   > 「线上网关回调出现 504 延迟激增，帮我查一位擅长网关的在岗工程师并建 P0 工单分派给他」
3. 你将看到整个闭环自动发生：
   - AI 助手先调用 `search_ontology` 检索擅长「网关」的值班工程师，定位到林晓晨；
   - AI 自动发起受控动作 `action__create_and_assign_ticket` 并挂起；
   - 对话框弹出 **Schema 驱动的审批卡片**，默认勾选 `AI 推荐：林晓晨`，你可以直接批准，也可以在下拉框里改派给张伟；
   - 点击 **「批准执行」** 后，工单落库并自动与最终指派人建立 `engineer_handles_ticket` 图谱边，AI 准确按最终改派结果总结汇报！

---

## 下一步深入阅读

- 想全面掌握所有字段类型、状态机与向量配置细节 → [ObjectType 对象类型详解](/modeling/object-type)
- 想理解多对多边属性、反向关系与基数避坑 → [LinkType 关系类型详解](/modeling/link-type)
- 想用 `batch_create_objects` / `replace_link` / `skip_if_empty` 编排复杂动作 → [ActionType 受控动作详解](/modeling/action-type)
- 想直接体验完整的「研发质量管理」演示租户 → [行业蓝本：研发质量管理全流程](/blueprints/rd-management)
