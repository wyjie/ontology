# 开放 API 与鉴权规范

企业本体平台向租户提供完整、标准的 HTTP / SSE 开放接口，便于接入企业现有系统（ERP / Jira / GitLab / CI 流水线）或构建租户自有的垂直 AI 应用。

---

## 1. 服务入口说明

| 服务 | 本地默认地址 | 负责接口域 |
| --- | --- | --- |
| **Ontology Service** | `http://127.0.0.1:8080` | 认证、API Key、元模型（ObjectType / LinkType / ActionType）、实例与图谱、混合检索、知识库、Webhook 触发器、Workflow 配置与运行历史 |
| **Agent Runtime** | `http://127.0.0.1:8081` | AI 助手对话与审批恢复（JSON / SSE）、已发布 Workflow 执行与审批恢复（JSON / SSE） |

> 两个服务均提供自动生成的 OpenAPI / Swagger 交互文档：`/docs`。

---

## 2. 两种鉴权方式

### 2.1 用户 JWT（`Authorization: Bearer <token>`）
适用于 Web 前端、租户桌面端应用及代表特定员工操作/审批的场景：
1. 调用 `POST /api/auth/login` 传入 `tenant_code`、`username`、`password` 换取 `access_token`；
2. 后续所有请求在请求头携带 `Authorization: Bearer <access_token>`；
3. 平台在每次请求时会实时核验用户与所属租户均为 `active`，禁用后立即失效，无需等待 Token 过期。

### 2.2 租户 API Key（`X-API-Key: ont_...`）
适用于上游业务系统调用入站 Webhook（`POST /api/hooks/{trigger_code}`）：
1. 由租户管理员在控制台 **「系统集成 → API Key 管理」**（或 `POST /api/api-keys`）生成；
2. 原始密钥以 `ont_` 开头，**仅在创建时明文展示一次**，服务端只保存哈希值；
3. 支持按 `scopes` 精细授权（如 `["webhook:write"]`，`"*"` 表示全权限）、设置过期时间 `expires_at` 以及随时一键吊销（`POST /api/api-keys/{id}/revoke`）。

---

## 3. 统一响应信封与错误码

所有非流式 JSON 接口均返回统一信封结构：

```json
{
  "code": 0,
  "message": "ok",
  "data": { ... }
}
```

| HTTP 状态码 | 常见业务含义 | 排查方向 |
| --- | --- | --- |
| `200` (`code: 0`) | 请求成功 | 读取 `data` 字段 |
| `400` / `422` | 参数或 Schema 校验失败 | 检查 `message` 与 `data` 中的字段错误详情（如枚举越界、非法状态流转、未知属性名） |
| `401` | 未登录、JWT 过期或 API Key 无效 | 重新调用 `/api/auth/login` 或检查 `X-API-Key` |
| `403` | 权限不足 | 需要 `admin` 角色（如修改元模型/发布流程）或 API Key 缺少对应 `scope` |
| `404` | 资源不存在或不属于当前租户 | 确认 UUID 归属当前登录租户 |
| `409` | 唯一性冲突或乐观锁版本冲突 | 编码重复、边基数冲突或 `expected_version` 过期 |
| `500` | 内部异常或外部模型超时 | 检查模型 API Key、网络连通性与后端日志 |

---

## 4. 租户常用公开 API 速查表

| 模块 | 方法与路径 | 说明 |
| --- | --- | --- |
| 认证 | `POST /api/auth/login` / `POST /api/auth/me` | 登录换 JWT / 查询当前用户信息 |
| 元模型 | `GET/POST /api/ontology/object-types` | 对象类型列表与创建（`admin`） |
| 元模型 | `GET/POST /api/ontology/link-types` | 关系类型列表与创建（`admin`） |
| 受控动作 | `GET/POST /api/ontology/actions` | 动作列表与创建（`admin`） |
| 受控动作 | `POST /api/ontology/actions/{code}/execute` | 直接执行受控动作 |
| 实例图谱 | `GET/POST /api/ontology/objects`、`POST .../upsert` | 对象查询、创建与幂等同步 |
| 实例图谱 | `GET /api/ontology/graph/{object_id}` | 1~3 跳关联子图查询 |
| 混合检索 | `POST /api/ontology/search` | 语义 + JSONB 过滤 + 图展开检索 |
| 向量运维 | `POST /api/ontology/embeddings/sync` | 实体向量补偿、重试与强制重建 |
| 知识库 | `POST /api/knowledge/documents/upload` & `.../markdown` | 上传文件或创建 Markdown 知识文档 |
| 知识库 | `POST /api/knowledge/documents/{id}/links` | 将文档挂载至一个或多个本体对象 |
| 知识库 | `POST /api/knowledge/search` | 双路混合 RAG + 图谱穿透检索 |
| 流程编排 | `GET /api/workflows?status=published` | 查询租户已发布 Workflow 列表 |
| 流程执行 (`:8081`) | `POST /api/workflows/{id}/run`（及 `/stream`） | 运行已发布 Workflow |
| 审批队列 | `GET /api/workflow-runs?status=waiting_approval` | 查询全部挂起待审批运行记录 |
| 审批恢复 (`:8081`) | `POST /api/runs/{run_id}/resume` | 批准（支持改参）或拒绝挂起流程 |
| AI 对话 (`:8081`) | `POST /api/chat/stream` & `POST /api/chat/resume/stream` | SSE 流式对话与审批恢复 |
| 入站同步 | `POST /api/hooks/{trigger_code}` | 外部系统推送数据（`X-API-Key` 鉴权） |
