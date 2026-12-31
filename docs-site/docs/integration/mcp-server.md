# Streamable HTTP MCP 协议接入

企业本体平台在 `ontology-service` 内原生集成了遵循 **MCP `2025-03-26` Stateless Streamable HTTP** 规范的协议端点（`POST /mcp`，亦通过 Web Nginx 反向代理暴露），允许 Cursor、Claude Code、Antigravity 或自研 AI Agent 直接通过租户 API Key 安全连接你的企业本体。

---

## 1. 鉴权与租户隔离

- **端点地址**：`POST http://<host>:8080/mcp`（通过 Nginx 代理访问时为 `POST http://<host>:5174/mcp`）
- **鉴权方式**（任选其一）：
  - `X-API-Key: ont_...`
  - `Authorization: Bearer ont_...`
- **多租户隔离**：所有 MCP Tool 与 Resource 均按 API Key 所属 `tenant_id` 自动隔离，并按 API Key 的 `scopes` 动态过滤可见工具列表。
- **高危动作写回治理**：若某个 `ActionType` 配置了 `require_approval: true`，无状态 MCP 调用默认拒绝直接写入，避免绕过人工审批；仅当 API Key 显式授予 `action:execute_approved`（或 `*`）权限时才允许放行。

---

## 2. 内置工具与资源清单

### 资源（Resources）

| URI | 所需 Scope | 说明 |
| --- | --- | --- |
| `ontology://schema/overview` | `ontology:read` | 读取当前租户元模型总览（对象类型、关系类型与动作清单） |

### 12 个标准通用工具（Tools）

| 工具名 | 所需 Scope | 用途说明 |
| --- | --- | --- |
| `search_schema` | `ontology:read` | 按关键词或编码渐进式检索当前租户的对象类型与关系类型 |
| `get_schema_detail` | `ontology:read` | 获取指定 `object_type_code` 的完整字段、枚举、状态机与关联关系 |
| `search_ontology` | `ontology:read` | 语义向量 + JSONB 属性过滤 + 多起点 1~3 跳图谱混合检索 |
| `traverse_path` | `ontology:read` | 按指定关系类型与方向进行结构化多跳路径穿透查询 |
| `aggregate_ontology` | `ontology:read` | 按状态、属性字段执行分组聚合统计（count / sum / avg / min / max） |
| `get_object_detail` | `ontology:read` | 获取单个对象实例的完整未截断属性与元信息 |
| `query_subgraph` | `ontology:read` | 以指定对象为起点展开 1~3 跳关系子图 |
| `list_events` | `ontology:read` | 查询本体对象的变更与审计事件流 |
| `search_knowledge` | `knowledge:read` | 执行知识库双路混合 RAG 检索（支持按本体对象图谱范围穿透） |
| `upsert_knowledge_doc` | `knowledge:write` | 创建或更新结构化 Markdown 知识文档并挂载到本体实体 |
| `search_actions` | `ontology:read` + `action:execute` | 按关键词或目标对象类型发现当前租户可执行动作与 `input_schema` |
| `execute_action` | `action:execute` | 按 `action_code` 与结构化入参执行受控写回动作 |

---

## 3. MCP 客户端配置示例

1. 登录 Web 控制台，进入 **「外部集成中心 → API Key」**，新建密钥并按最小权限原则勾选所需 `scopes`（例如只读分析仅勾选 `ontology:read` + `knowledge:read`；允许沉淀草稿再勾选 `action:execute` / `knowledge:write`）。
2. 在支持 Streamable HTTP MCP 的客户端配置文件中加入：

```json
{
  "mcpServers": {
    "ontology-platform": {
      "url": "http://127.0.0.1:8080/mcp",
      "headers": {
        "X-API-Key": "ont_your_api_key_here"
      }
    }
  }
}
```

---

## 4. 推荐 Agent 调用工作流

1. **先理解元模型**：读取资源 `ontology://schema/overview`，或调用 `search_schema` / `get_schema_detail` 获取准确的对象编码、字段名与关系方向；
2. **检索与推理**：按需组合 `search_ontology`、`traverse_path`、`aggregate_ontology` 与 `search_knowledge` 获取结构化事实与文档依据；
3. **受控写回**：写入前先调用 `search_actions` 校验 `action_code` 与参数 Schema，再调用 `execute_action` 落库；需要沉淀长文规范时使用 `upsert_knowledge_doc`。
