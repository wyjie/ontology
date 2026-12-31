# 入站 Webhook 零代码映射

企业上游系统（HR、CRM、Jira、GitLab、ERP）的 JSON 报文格式千差万别。通过平台的 **WebhookTrigger（入站映射触发器）**，租户管理员无需编写胶水代码，只需声明「字段路径映射 + 值翻译表 + 自动建边规则」，即可把任意外部 Webhook 推送自动幂等同步为本体对象与图谱关系。

**控制台路径**：`系统集成 → 入站 Webhook 触发器`  
**配置 API**：`POST /api/webhooks/triggers`（`admin` 权限）  
**外部推送端点**：`POST /api/hooks/{trigger_code}`（请求头携带 `X-API-Key: ont_...`，需具备 `webhook:write` 或 `*` 权限）

---

## 1. 核心配置结构

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `code` | `string` | 是 | 触发器唯一编码（对应推送路径 `/api/hooks/{code}`），正则 `^[a-z][a-z0-9_-]*$` |
| `name` | `string` | 是 | 展示名称（如「Jira 需求同步触发器」） |
| `target_object_type_code` | `string` | 是 | 写入的目标对象类型编码（如 `"requirement"`、`"developer"`） |
| `external_id_path` | `string` | 是 | 从上游 JSON 提取业务主键 `external_id` 的点号路径（如 `"data.issue.key"`），用于幂等 Upsert |
| `field_mappings` | `FieldMappingRule[]` | 否 | 上游字段 → 本体属性映射规则列表 |
| `link_rules` | `LinkRule[]` | 否 | 自动建边规则列表（通过上游报文中的对端业务主键自动连线） |
| `enabled` | `bool` | 否 | 是否启用，默认 `true` |

### `FieldMappingRule` 字段映射规则

| 字段 | 说明 |
| --- | --- |
| `source` | 上游 JSON 点号路径，如 `"data.fields.priority.name"` |
| `target` | 目标 `ObjectType.properties_schema` 中的属性名（不可重复） |
| `value_map` | 可选值翻译表，如 `{"高": "P0", "中": "P1", "低": "P2"}` |
| `default` | 上游未传该路径时的默认值 |
| `required` | 设为 `true` 时若未提取到非空值直接报错失败并记入投递日志 |

### `LinkRule` 自动建边规则

| 字段 | 说明 |
| --- | --- |
| `link_type_code` | 要建立的关系编码（如 `"release_includes_req"`） |
| `direction` | 以**当前同步对象**为视角：`"out"`（当前 → 对端）或 `"in"`（对端 → 当前） |
| `peer_object_type_code` | 对端对象类型编码（如 `"release"`） |
| `peer_external_id_path` | 上游报文中对端 `external_id` 的点号路径（**支持单值字符串，也支持字符串数组一次连多条边**） |
| `ignore_missing_peer` | 对端实体尚不存在时的策略：`true` 静默跳过并在响应 `skipped_links` 记录；`false` 报错失败 |
| `replace_existing` | 设为 `true` 时，自动解除当前对象在同关系类型同方向上的旧边再建新边（非常适合“需求改排期到新版本”“房源换经纪人”等 `one_to_many` 换绑场景） |

---

## 2. 完整实战示例：同步外部需求并自动挂接到版本

### Step 1：配置入站触发器 `jira-req-sync`

```bash
curl -X POST "http://127.0.0.1:8080/api/webhooks/triggers" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "code": "jira-req-sync",
    "name": "Jira 需求同步入库",
    "target_object_type_code": "requirement",
    "external_id_path": "issue.key",
    "field_mappings": [
      {"source": "issue.summary", "target": "title", "required": true},
      {"source": "issue.key", "target": "req_code", "required": true},
      {
        "source": "issue.priority",
        "target": "priority",
        "value_map": {"Highest": "P0", "High": "P1", "Medium": "P2"},
        "default": "P1"
      },
      {
        "source": "issue.status_cn",
        "target": "status",
        "value_map": {"草稿": "draft", "评审中": "reviewing", "开发中": "developing", "提测中": "testing", "已完成": "done"},
        "default": "draft"
      },
      {"source": "issue.module", "target": "module"},
      {"source": "issue.owner_name", "target": "owner"}
    ],
    "link_rules": [
      {
        "link_type_code": "release_includes_req",
        "direction": "in",
        "peer_object_type_code": "release",
        "peer_external_id_path": "issue.target_release_code",
        "ignore_missing_peer": false,
        "replace_existing": true
      }
    ],
    "enabled": true
  }'
```

### Step 2：上游系统推送原始报文（使用 API Key）

```bash
curl -X POST "http://127.0.0.1:8080/api/hooks/jira-req-sync" \
  -H "X-API-Key: ont_your_api_key_here" \
  -H "Content-Type: application/json" \
  -d '{
    "issue": {
      "key": "REQ_2509",
      "summary": "大额退款二次人脸风控拦截",
      "priority": "Highest",
      "status_cn": "提测中",
      "module": "退款核心引擎",
      "owner_name": "林致远",
      "target_release_code": "REL_PAY_V250"
    }
  }'
```

推送成功后，平台在单个请求中自动完成：
1. 翻译字段并幂等 Upsert `requirement`（`REQ_2509`）；
2. 根据 `REL_PAY_V250` 找到版本 `v2.5.0` 并自动建立 `release_includes_req` 边（若需求之前挂在其他版本上，因 `replace_existing=true` 会自动换绑）；
3. 触发异步语义向量化；
4. 若租户配置了订阅 `requirement` 提测状态的 `WorkflowTrigger`，还会继续自动拉起下游测试点生成流程！

---

## 3. 投递日志与排错

每次调用 `/api/hooks/{code}` 无论成功与否，都会记录到 `webhook_deliveries` 表（控制台 **「系统集成 → 投递日志」** 或 `GET /api/webhooks/deliveries`），完整保存：
- 原始请求报文 `request_payload`；
- 映射转换结果 `mapped_result`；
- 失败原因 `error_message` 与耗时 `duration_ms`，帮助快速定位字段路径写错、枚举值漏配或对端实体不存在等问题。
