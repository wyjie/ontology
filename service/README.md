# Ontology Service

多租户企业本体平台的核心后端服务，所有业务数据表均通过 `tenant_id` 强隔离。

技术栈：Python 3.12+、FastAPI、SQLAlchemy 2（异步）、psycopg 3、PostgreSQL + `pgvector` + `pg_trgm`、Redis（可选缓存与限流）、Alembic，依赖使用 [`uv`](https://docs.astral.sh/uv/) 管理。

## 目录结构

```
service/
├── core/                 # 基础设施与公共组件
│   ├── config.py         #   读取 .env 配置
│   ├── db.py             #   异步数据库引擎、Session、ORM 基类
│   ├── security.py       #   密码哈希、JWT 签发与 API Key 生成
│   ├── deps.py           #   FastAPI 鉴权依赖（JWT / API Key / 内部服务 Token）
│   ├── cache.py          #   Redis 缓存与限流（不可用时自动平滑降级）
│   ├── embedding.py      #   OpenAI 兼容 Embedding 异步客户端
│   ├── rerank.py         #   可选 Rerank 精排客户端
│   ├── query_rewrite.py  #   可选知识库检索提问重写器
│   ├── storage.py        #   阿里云 OSS / 本地目录双后端对象存储
│   ├── text_chunker.py   #   内置阅读顺序 MD / TXT 文档解析与分片器
│   ├── ssrf.py           #   SSRF 防护与防 DNS Rebinding 外部 HTTP 客户端
│   ├── tracing.py        #   全链路 Trace 中间件与敏感字段脱敏
│   └── observability.py  #   可选 Langfuse v3+/v5 观测集成
├── models/               # ORM 模型（新模型需在 __init__.py 中导出）
├── schemas/              # Pydantic 请求/响应模型
├── services/             # 业务逻辑（本体、知识库、动作、Webhook、Workflow、媒体、MCP）
├── routers/              # HTTP 接口与 Streamable HTTP MCP 路由 (/mcp)
├── scripts/              # 运维与演示数据初始化脚本
├── alembic/              # 数据库迁移
└── main.py               # FastAPI 应用入口
```

所有命令都在 `service/` 目录下执行，代码中的导入以此目录为根（如 `from core.config import settings`）。

## 快速开始

### 1. 安装依赖

```bash
uv sync
```

国内网络环境如需临时使用镜像源：

```bash
UV_DEFAULT_INDEX=https://mirrors.aliyun.com/pypi/simple/ uv sync
```

### 2. 配置 `.env`

复制模板文件并填写密钥（**切勿将 `.env` 提交到仓库**）：

```bash
cp .env.example .env
```

核心环境变量一览（完整列表见 [`.env.example`](./.env.example)）：

| 变量 | 说明 |
| --- | --- |
| `DB_HOST` / `DB_PORT` / `DB_NAME` / `DB_USER` / `DB_PASSWORD` | PostgreSQL 连接信息（需支持 `pgvector` 与 `pg_trgm`） |
| `SERVER_PORT` / `LOG_LEVEL` / `CORS_ORIGINS` | 服务端口（默认 `8080`）、日志级别、跨域白名单 |
| `TOKEN_HEADER` / `TOKEN_SECRET` / `TOKEN_EXPIRE_TIME` | JWT 鉴权配置（`TOKEN_SECRET` 必填，请生成随机高强度密钥） |
| `INTERNAL_SERVICE_TOKEN` / `AGENT_RUNTIME_BASE_URL` | 内部服务间共享密钥与 `agent-runtime` 地址 |
| `DOC_PARSER_BASE_URL` | 可选：外部文档解析服务地址；**留空时内置解析器直接支持 MD / TXT** |
| `REDIS_URL` | 可选：Redis 连接地址（用于 Schema 缓存与限流，不可用时自动降级） |
| `STORAGE_BACKEND` / `OSS_*` | 文件与媒体存储（`auto` 模式下未配置 OSS 自动落本地目录） |
| `DEEPSEEK_API_KEY` / `DEEPSEEK_BASE_URL` / `DEEPSEEK_MODEL` | LLM 接口（OpenAI 兼容，用于可选 Query Rewrite） |
| `EMBEDDING_API_KEY` / `EMBEDDING_BASE_URL` / `EMBEDDING_MODEL` / `EMBEDDING_DIM` | 向量模型配置（默认 `1024` 维，须与数据库向量列维度一致） |
| `RERANK_API_KEY` / `RERANK_BASE_URL` / `RERANK_MODEL` | 可选：Rerank 精排配置，留空自动走双路 RRF 融合 |
| `SSRF_ALLOW_PRIVATE_URLS` / `SSRF_ALLOWED_HOSTS` | SSRF 防护配置（生产环境保持 `false`） |
| `LANGFUSE_ENABLED` / `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` / `LANGFUSE_HOST` | 可选：Langfuse 全链路追踪配置 |

### 3. 初始化数据库

```bash
uv run alembic upgrade head
```

### 4. 创建租户或初始化演示数据

```bash
# 生产推荐：创建空白租户与管理员（交互式输入至少 8 位密码）
uv run python -m scripts.create_tenant --code acme --name "Acme Corp" --admin admin

# 可选：初始化内置演示租户（rd_studio / realty_demo）
uv run python scripts/seed_rd_demo.py
uv run python scripts/seed_demo.py
```

### 5. 启动服务

```bash
uv run uvicorn main:app --reload --port 8080
```

- OpenAPI 交互文档：http://127.0.0.1:8080/docs
- Streamable HTTP MCP 入口：`POST http://127.0.0.1:8080/mcp`

## 开发约定

### 多租户隔离
- 业务表继承 `models.base.TenantMixin`，自带 `tenant_id` 外键与索引。
- 接口仅从 JWT (`CurrentUser`)、API Key (`CurrentApiKey`) 或内部凭证 (`InternalAgent`) 解析 `tenant_id`，不接受客户端伪造。
- 管理员接口使用 `AdminUser` 依赖。

### 数据库迁移

```bash
uv run alembic revision --autogenerate -m "描述变更"
uv run alembic upgrade head
uv run alembic downgrade -1
```

请勿使用 `Base.metadata.create_all`，表结构变更一律通过 Alembic 管理。
