# Enterprise Ontology Platform（多租户企业本体与 AI 编排平台）

**简体中文** | [English](./README.en.md)

面向多租户的企业级**动态本体建模、图谱混合检索、知识库 RAG、受控写回动作、MCP 开放协议与 LangGraph 智能编排平台**（设计理念参考 Palantir Foundry + AIP）。

平台彻底采用 **元模型驱动（零硬编码）** 与 **`tenant_id` 强隔离** 架构，同一套底座即可承载研发质量管理、房产交易协作、工单运营、数字资产管理等任意行业场景，让业务数据既能被结构化治理，又能安全可控地被 AI Agent 读取与写回。

---

## 系统架构

```mermaid
flowchart TB
    subgraph Clients["客户端与外部生态"]
        WEB["Web 工作台 (web :5174)\nReact 19 + Tailwind + React Flow"]
        DOCS["租户文档站 (docs-site :5175)\nVitePress + Mermaid + 中文搜索"]
        MCP["外部 AI 客户端 (MCP)\nCursor / Claude / IDE Agent"]
        EXT["外部上游系统\nERP / HR / Jira / CI"]
    end

    subgraph Core["开源核心服务"]
        SVC["ontology-service (service :8080)\nFastAPI · 元模型 / 图谱 / 混合检索 / Action / Webhook / 知识库 / 媒体 / MCP"]
        RT["agent-runtime (agent-runtime :8081)\nFastAPI + LangGraph · AI 助手 / 10 类节点 Workflow / 人工审批"]
    end

    subgraph Infra["基础设施与可选扩展"]
        PG["PostgreSQL 17 (:5435)\nJSONB + pgvector HNSW + pg_trgm + langgraph schema"]
        REDIS["Redis 7 (:6379)\nSchema 缓存 / 触发限流 / API Key 节流"]
        OSS["对象存储\n阿里云 OSS / 本地目录兜底"]
        MODELS["外部模型服务 (OpenAI 兼容)\nLLM (如 DeepSeek) · Embedding · 可选 Rerank"]
        OBS["可选扩展组件\nLangfuse v3+/v5 可观测 · 外部文档解析服务"]
    end

    WEB -- "/api/*" --> SVC
    WEB -- "/agent-api/* (SSE)" --> RT
    MCP -- "POST /mcp (X-API-Key)" --> SVC
    EXT -- "入站 Webhook (X-API-Key)" --> SVC

    SVC <--> RT
    SVC --> PG
    SVC --> REDIS
    SVC --> OSS
    SVC --> MODELS
    SVC -. "可选 Trace / 解析回调" .-> OBS
    RT --> PG
    RT --> MODELS
    RT -. "可选 Trace" .-> OBS
```

---

## 开源模块总览

| 模块目录 | 角色定位 | 核心技术栈 | 默认端口 |
| --- | --- | --- | --- |
| [`service/`](./service) | 本体核心后端服务 | Python 3.12+ + FastAPI + SQLAlchemy 2 (async) + psycopg 3 + Alembic + pgvector | `8080` |
| [`agent-runtime/`](./agent-runtime) | 智能体与可视化流程运行时 | Python 3.12+ + FastAPI + LangGraph (`AsyncPostgresSaver`) + LangChain OpenAI | `8081` |
| [`web/`](./web) | Ontology Studio Web 工作台 | React 19 + TypeScript + Vite 6 + Tailwind CSS + shadcn/ui + `@xyflow/react` | `5174` |
| [`docs-site/`](./docs-site) | 面向租户的配置与集成文档站 | VitePress + Mermaid + 本地中文全文搜索 | `5175` |

> **关于知识库文档解析与可选运维组件**：
> - **知识库开箱即用**：未配置 `DOC_PARSER_BASE_URL` 时，`service` 内置纯 Python 阅读顺序解析器（[text_chunker.py](./service/core/text_chunker.py)），直接支持 **MD / TXT 上传与在线 Markdown 编辑**、标题面包屑提取及表格/代码块原子保护。
> - **可选 PDF / DOCX 外部解析扩展**：如需解析 PDF / DOCX，只需部署符合 `POST /internal/parse-jobs` 派发与 `POST /api/internal/knowledge/documents/{doc_id}/parsed` 回调契约的外部解析服务，并将地址填入 `DOC_PARSER_BASE_URL`。
> - **可选 Langfuse 可观测**：[`docker-compose.langfuse.yml`](./docker-compose.langfuse.yml) 提供自托管模板；未配置 `LANGFUSE_*` 时平台默认平滑降级为 no-op。

---

## 核心特性

### 1. 动态元模型与多跳图谱底座
- **`ObjectType`（对象类型）**：支持 9 种强类型字段（`string` / `int` / `float` / `bool` / `date` / `datetime` / `enum` / `array` / `json`）、引用对象声明（`ref_object_type_code`）、有限状态机（`strict` / `warn`）及语义向量化字段配置（`embedding_config`）。
- **`LinkType`（关系类型）**：支持显式有向关系、基数约束（`one_to_one` / `one_to_many` / `many_to_many`）与**关系边属性（`properties_schema`）**，精准表达多对多关系上的上下文属性。
- **实例与图谱引擎**：JSONB GIN 索引、乐观锁 `version`、`external_id` 幂等 Upsert、单 SQL 递归 CTE 1~3 跳子图展开、结构化路径穿透（`traverse_path`）、聚合统计（`aggregate_ontology`）以及全量变更审计事件。

### 2. 语义混合检索 & 图谱作用域知识库 RAG
- **本体混合检索**：`pgvector` HNSW 迭代扫描（防多租户后过滤召回坍塌）+ 8 种 JSONB 属性过滤操作符 + 多起点 1~3 跳合并图谱。
- **知识库混合 RAG**：支持将知识文档多对多挂载至本体对象实例，检索时沿图谱 1~3 跳自动扩展文档作用域，融合 `pgvector` 语义召回 + `pg_trgm` 关键词 **RRF 融合**、可选 LLM Query Rewrite、可选 Rerank 精排与 `neighbor_window` 邻近上下文窗口拼接。

### 3. 受控写回动作（`ActionType`）与 Human-in-the-Loop 审批
- 支持 6 种声明式原子写回操作（`create_object`、`update_object`、`create_link` 含 `skip_if_empty`、`replace_link`、`delete_link`、`batch_create_objects`）及 `{{param}}` / `{{step_i.object_id}}` 安全链式模板（无 `eval`）。
- 开启 `require_approval=true` 后自动通过 LangGraph `interrupt()` 挂起等待人工审批；Web 端按 `input_schema` 与 `ref_object_type_code` 自动渲染实体选择器，支持审批人修改参数或改派对象，并将最终生效结果回传 LLM 避免幻觉。

### 4. LangGraph Agent Runtime 与 10 类节点可视化 Workflow
- **开箱即用本体 Agent**：基于 `AsyncPostgresSaver` 持久化多轮会话与审批断点；内置 **渐进式动作发现（`ACTION_TOOL_MODE=progressive`）**，通过 `search_actions` + `execute_action` 支撑租户定义上百个动作而不膨胀 Function Calling 上下文；内置结构化字符预算投影器控制图谱 Token 消耗。
- **可视化流程编排画布**：基于 `@xyflow/react` 支持 **10 类标准节点**（`start` / `llm` / `agent` / `ontology_query` / `knowledge_search` / `ontology_action` / `condition` / `human_approval` / `http` / `end`），支持草稿与不可变发布版本（`WorkflowVersion`）、本体事件自动触发器（`WorkflowTrigger`）、Transactional Outbox 可靠投递与最大触发深度防死循环。

### 5. 内嵌 Streamable HTTP MCP 服务端 & 开放生态
- **原生 MCP 协议（`POST /mcp`）**：遵循 MCP `2025-03-26` Stateless Streamable HTTP 规范，使用租户 API Key（`X-API-Key` 或 `Authorization: Bearer ont_...`）按 `scopes` 自动鉴权与隔离，对外暴露 **12 个通用工具**与 `ontology://schema/overview` 只读资源；高危审批动作默认禁止无状态 MCP 直写，确保数据安全。
- **入站 Webhook**：零代码配置 JSON 点号路径映射、`value_map` 字典翻译与自动建边/换边规则，提供投递日志排查与在线调试。
- **多租户媒体托管（`/api/media`）**：支持本地目录 / 阿里云 OSS 双后端，内置纯 Python 零依赖图片魔数、宽高与透明像素探测。

### 6. 企业级安全与全链路可观测
- **多租户与鉴权**：JWT 登录态每次请求实时复核租户与用户启用状态；API Key 采用 SHA-256 哈希落库与细粒度 Scope 鉴权；内部服务接口通过常量时间比对 `X-Internal-Token` 校验。
- **SSRF 安全防线**：针对外部 HTTP 节点与回调强制校验 DNS 解析后的全部 IP，阻断私网/回环/云元数据地址（`169.254.169.254`），直连校验后 IP 并保留 Host/TLS SNI 防 DNS Rebinding，禁用自动重定向并限制响应体积。
- **全链路追踪与观测**：透传 `X-Trace-Id` 与 `X-Parent-Span-Id`，可选无缝接入 **Langfuse v3+/v5**（自动脱敏 JWT / API Key / 手机号）。

---

## 快速开始

### 1. 环境准备

- **Docker**（推荐，用于一键启动 PostgreSQL `pgvector:pg17` 与 Redis 7，或全栈容器部署）
- **Python 3.12+** 与 [`uv`](https://docs.astral.sh/uv/)
- **Node.js 22+** 与 `npm`
- **模型 API Key**（兼容 OpenAI 接口协议）：
  - **LLM**：如 DeepSeek（`DEEPSEEK_API_KEY`，默认 `deepseek-chat`，也可替换为任意 OpenAI 兼容模型）
  - **Embedding**：如阿里云百炼 DashScope（`EMBEDDING_API_KEY`，默认 `text-embedding-v4`，维度 `1024`）
  - **Rerank（可选）**：如阿里云百炼 `gte-rerank-v2`，留空自动走双路 RRF 融合

### 2. 配置环境变量

复制各服务的环境变量模板并填入密钥：

```bash
cp service/.env.example service/.env
cp agent-runtime/.env.example agent-runtime/.env
```

关键必填项说明：
1. 生成高强度 `TOKEN_SECRET` 与内部共享密钥 `INTERNAL_SERVICE_TOKEN`（`service/.env` 与 `agent-runtime/.env` 中的 `INTERNAL_SERVICE_TOKEN` 必须保持一致）：
   ```bash
   python3 -c "import secrets; print(secrets.token_urlsafe(32))"
   ```
2. 填写 `DB_PASSWORD`、`DEEPSEEK_API_KEY` 与 `EMBEDDING_API_KEY`。

### 3. 启动基础依赖（PostgreSQL + Redis）与数据库迁移

```bash
# 仅启动 PostgreSQL (:5435) 与 Redis (:6379)
docker compose up -d postgres redis

# 安装后端依赖并执行 Alembic 数据库迁移
cd service
uv sync
uv run alembic upgrade head
```

### 4. 创建租户或初始化演示数据

**方式 A：创建全新的空白租户与管理员**（推荐生产环境）

```bash
cd service
uv run python -m scripts.create_tenant --code acme --name "Acme Corp" --admin admin
```

**方式 B：初始化内置演示租户（幂等，可重复执行）**

```bash
cd service
# 演示租户 1：星河房产交易本体与调价复核流程（realty_demo）
uv run python scripts/seed_demo.py

# 演示租户 2：星云研发质量管理、知识库 PRD/压测报告与缺陷流程（rd_studio）
# 内置阅读顺序解析器会直接解析 2 篇示例 Markdown 文档并异步向量化，无需额外服务
uv run python scripts/seed_rd_demo.py
```

### 5. 启动各应用模块

**本地开发模式**（分别在不同终端启动）：

```bash
# 1. 本体核心服务 (:8080)
cd service && uv run uvicorn main:app --host 127.0.0.1 --port 8080 --reload

# 2. Agent 运行时 (:8081)
cd agent-runtime && uv sync
uv run uvicorn main:app --host 127.0.0.1 --port 8081 --reload

# 3. Web 控制台 (:5174)
cd web && npm install && npm run dev

# 4. 租户文档站 (:5175，可选)
cd docs-site && npm install && npm run dev
```

**Docker Compose 一键全栈启动**（需先完成 `service/.env` 配置）：

```bash
docker compose up -d --build
# 首次启动后执行数据库迁移（如尚未迁移）
docker exec ontology-service uv run --no-sync alembic upgrade head
```

> **提示**：前端登录页的一键填充演示账号按钮在本地 `npm run dev` 开发模式下默认显示，在生产构建（`npm run build` / Docker）下**默认隐藏**；如需在公开演示站开启，构建时传入 `VITE_ENABLE_DEMO_LOGIN=true` 即可。

启动完成后访问：
- **Web 控制台**：http://localhost:5174/login
- **租户文档站**：http://localhost:5175
- **Ontology Service API 文档**：http://127.0.0.1:8080/docs
- **Agent Runtime API 文档**：http://127.0.0.1:8081/docs

---

## 内置演示租户账号

运行演示初始化脚本后，可在 http://localhost:5174/login 直接体验：

| 演示场景 | 租户编码 (`tenant_code`) | 管理员账号 | 普通成员账号 |
| --- | --- | --- | --- |
| **星云研发管理中心** | `rd_studio` | `rd_admin` / `Admin123!` | `qa_lead` / `Qa123456!` |
| **星河房产协作演示** | `realty_demo` | `demo_admin` / `Admin123!` | `broker_li` / `Broker123!` |

> **生产部署警告**：请勿在生产环境执行演示种子脚本，并务必修改或删除任何默认演示账号。

---

## 接入外部 MCP 客户端示例

在控制台 **「外部集成中心 → API Key」** 创建具备对应权限（如 `ontology:read`、`knowledge:read`、`action:execute`）的密钥后，即可在支持 Streamable HTTP 的 MCP 客户端（如 Cursor / Claude Code 等）中直接连接：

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

## 可选：开启 Langfuse 全链路可观测

如需观测 Agent 推理轨迹、LLM Token/延迟、工具调用与检索 Span：

```bash
# 1. 请先修改 docker-compose.langfuse.yml 中标注为 # CHANGEME 的默认密钥后启动
docker compose -f docker-compose.langfuse.yml up -d

# 2. 在 Langfuse (http://localhost:3000) 创建项目并获取公钥/私钥，填入 service/.env 与 agent-runtime/.env：
#    LANGFUSE_ENABLED=true
#    LANGFUSE_PUBLIC_KEY=pk-lf-...
#    LANGFUSE_SECRET_KEY=sk-lf-...
#    LANGFUSE_HOST=http://localhost:3000
```

---

## 安全注意事项

1. **严禁提交 `.env` 文件与任何真实密钥**：仓库仅包含 `.env.example` 模板，请在部署前为 `TOKEN_SECRET`、`INTERNAL_SERVICE_TOKEN`、`DB_PASSWORD` 生成高强度随机值。
2. **默认禁用内网访问（SSRF 防护）**：`SSRF_ALLOW_PRIVATE_URLS` 默认为 `false`，生产环境请勿放开。
3. **API Key 最小权限原则**：对外签发 Webhook 或 MCP 密钥时，按需勾选 `scopes` 并设置过期时间，谨慎授予 `action:execute_approved` 或 `*` 全权限。

---

## 参与贡献与开源协议

- 欢迎提交 Issue 与 Pull Request，共同完善企业本体建模与 AI 编排生态。
- 本项目基于 [MIT License](./LICENSE) 开源。
