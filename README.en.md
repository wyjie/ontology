# Enterprise Ontology Platform

[简体中文](./README.md) | **English**

A multi-tenant enterprise platform for **dynamic ontology modeling, hybrid graph search, graph-scoped knowledge RAG, controlled write-back actions, native Streamable HTTP MCP, and LangGraph AI workflow orchestration** (inspired by Palantir Foundry + AIP).

Built on a **100% metamodel-driven (zero domain hardcoding)** architecture with strict **`tenant_id` isolation**, the same core platform supports R&D quality management, real-estate operations, incident/ticket management, digital asset governance, and virtually any other enterprise domain — enabling structured governance alongside safe, auditable AI Agent read/write loops.

---

## Architecture

```mermaid
flowchart TB
    subgraph Clients["Clients & External Ecosystem"]
        WEB["Web Studio (web :5174)\nReact 19 + Tailwind + React Flow"]
        DOCS["Tenant Docs Site (docs-site :5175)\nVitePress + Mermaid + Local Search"]
        MCP["External AI Clients (MCP)\nCursor / Claude Code / IDE Agents"]
        EXT["Upstream Enterprise Systems\nERP / HR / Jira / CI"]
    end

    subgraph Core["Open-Source Core Services"]
        SVC["ontology-service (service :8080)\nFastAPI · Metamodel / Graph / Hybrid Search / Actions / Webhooks / Knowledge / Media / MCP"]
        RT["agent-runtime (agent-runtime :8081)\nFastAPI + LangGraph · AI Assistant / 10-Node Workflows / Human-in-the-Loop"]
    end

    subgraph Infra["Infrastructure & Optional Extensions"]
        PG["PostgreSQL 17 (:5435)\nJSONB + pgvector HNSW + pg_trgm + langgraph schema"]
        REDIS["Redis 7 (:6379)\nSchema Cache / Rate Limiting / API Key Throttling"]
        OSS["Object Storage\nAliyun OSS / Local Directory Fallback"]
        MODELS["External Model APIs (OpenAI-Compatible)\nLLM (e.g. DeepSeek) · Embedding · Optional Rerank"]
        OBS["Optional Extensions\nLangfuse v3+/v5 Observability · External Doc Parser"]
    end

    WEB -- "/api/*" --> SVC
    WEB -- "/agent-api/* (SSE)" --> RT
    MCP -- "POST /mcp (X-API-Key)" --> SVC
    EXT -- "Inbound Webhook (X-API-Key)" --> SVC

    SVC <--> RT
    SVC --> PG
    SVC --> REDIS
    SVC --> OSS
    SVC --> MODELS
    SVC -. "Optional Trace / Parse Callback" .-> OBS
    RT --> PG
    RT --> MODELS
    RT -. "Optional Trace" .-> OBS
```

---

## Repository Modules

| Module | Role | Core Stack | Default Port |
| --- | --- | --- | --- |
| [`service/`](./service) | Core Ontology Backend Service | Python 3.12+ + FastAPI + SQLAlchemy 2 (async) + psycopg 3 + Alembic + pgvector | `8080` |
| [`agent-runtime/`](./agent-runtime) | Agent & Visual Workflow Runtime | Python 3.12+ + FastAPI + LangGraph (`AsyncPostgresSaver`) + LangChain OpenAI | `8081` |
| [`web/`](./web) | Ontology Studio Web Workbench | React 19 + TypeScript + Vite 6 + Tailwind CSS + shadcn/ui + `@xyflow/react` | `5174` |
| [`docs-site/`](./docs-site) | Tenant Modeling & Integration Docs | VitePress + Mermaid + Local Full-Text Search | `5175` |

> **Document Parsing & Optional Components**:
> - **Out-of-the-box Knowledge Base**: When `DOC_PARSER_BASE_URL` is left empty, `service` uses its built-in zero-dependency Python reading-order parser ([text_chunker.py](./service/core/text_chunker.py)), supporting **MD / TXT file uploads and online Markdown editing** with heading breadcrumbs and atomic protection for code blocks and GFM tables.
> - **Optional PDF / DOCX External Parser**: To parse PDF / DOCX files, deploy any external parser service implementing the `POST /internal/parse-jobs` dispatch and `POST /api/internal/knowledge/documents/{doc_id}/parsed` callback contract, and set `DOC_PARSER_BASE_URL`.
> - **Optional Langfuse Observability**: [`docker-compose.langfuse.yml`](./docker-compose.langfuse.yml) provides a self-hosted template. When `LANGFUSE_*` keys are unset, observability cleanly degrades to no-op.

---

## Key Features

### 1. Dynamic Metamodel & Multi-Hop Graph Engine
- **`ObjectType`**: Supports 9 strongly typed property types (`string` / `int` / `float` / `bool` / `date` / `datetime` / `enum` / `array` / `json`), entity reference fields (`ref_object_type_code`), finite state machines (`strict` / `warn`), and per-type vectorization configs (`embedding_config`).
- **`LinkType`**: Directed relations with cardinality constraints (`one_to_one` / `one_to_many` / `many_to_many`) and **edge properties (`properties_schema`)** to capture rich context on many-to-many relationships.
- **Instance & Graph Engine**: JSONB GIN indexes, optimistic locking (`version`), idempotent `external_id` upserts, single-SQL recursive CTE 1–3 hop subgraph expansion, structured path traversal (`traverse_path`), grouped aggregations (`aggregate_ontology`), and full mutation audit events.

### 2. Hybrid Semantic Search & Graph-Scoped Knowledge RAG
- **Ontology Hybrid Search**: `pgvector` HNSW iterative scan (preventing multi-tenant post-filter recall collapse) + 8 JSONB property filter operators + multi-root 1–3 hop merged subgraphs.
- **Knowledge Base Hybrid RAG**: Mount documents many-to-many onto ontology object instances; searches automatically expand across 1–3 graph hops to scope relevant documents, combining `pgvector` semantic search + `pg_trgm` keyword search via **RRF fusion**, optional LLM Query Rewrite, optional Rerank, and `neighbor_window` adjacent-chunk stitching.

### 3. Controlled Write-Back Actions (`ActionType`) & Human-in-the-Loop
- Declarative atomic write operations (`create_object`, `update_object`, `create_link` with `skip_if_empty`, `replace_link`, `delete_link`, `batch_create_objects`) with safe chained templates (`{{param}}`, `{{step_i.object_id}}`, zero `eval`).
- Setting `require_approval=true` automatically suspends execution via LangGraph `interrupt()`. The Web UI renders schema-driven entity selectors via `ref_object_type_code`, allowing approvers to edit parameters or reassign owners — feeding final effective parameters back to the LLM to prevent hallucination.

### 4. LangGraph Agent Runtime & 10-Node Visual Workflow Studio
- **Built-in Ontology Agent**: Persistent multi-turn memory and approval checkpoints via `AsyncPostgresSaver`; **progressive action discovery (`ACTION_TOOL_MODE=progressive`)** via `search_actions` + `execute_action` scales to hundreds of tenant actions without bloating tool schemas; structured character-budget graph projector controls token usage.
- **Visual Workflow Canvas**: Built with `@xyflow/react`, supporting **10 node types** (`start`, `llm`, `agent`, `ontology_query`, `knowledge_search`, `ontology_action`, `condition`, `human_approval`, `http`, `end`), immutable frozen versions (`WorkflowVersion`), ontology event triggers (`WorkflowTrigger`), Transactional Outbox delivery, and max-depth anti-loop guards.

### 5. Native Streamable HTTP MCP Server & Open Ecosystem
- **Built-in MCP Endpoint (`POST /mcp`)**: Implements MCP `2025-03-26` Stateless Streamable HTTP authenticated via tenant API Keys (`X-API-Key` or `Authorization: Bearer ont_...`) with scope-filtered tool visibility, exposing **12 general-purpose tools** and the `ontology://schema/overview` resource. Approval-gated actions are blocked from stateless direct execution by default.
- **Inbound Webhooks**: Zero-code JSON dot-path mapping, `value_map` translation, automatic link creation/replacement, and delivery inspection logs.
- **Multi-Tenant Media Hosting (`/api/media`)**: Dual Local / Aliyun OSS backend with pure-Python image magic-byte, dimension, and alpha transparency inspection.

### 6. Enterprise Security & End-to-End Observability
- **Tenant Isolation & Auth**: JWT validation re-verifies tenant and user active status on every request; API Keys use SHA-256 hashing and fine-grained scopes; internal service calls use constant-time comparison on `X-Internal-Token`.
- **SSRF Defense**: Resolves DNS and blocks private, loopback, and cloud metadata IPs (`169.254.169.254`), pins connections to the validated IP while preserving `Host` and TLS SNI against DNS rebinding, disables redirects, and caps response sizes.
- **Tracing & Observability**: Propagates `X-Trace-Id` and `X-Parent-Span-Id` across services with optional **Langfuse v3+/v5** integration and automatic PII/secret masking.

---

## Quick Start

### 1. Prerequisites

- **Docker** (recommended for PostgreSQL `pgvector:pg17`, Redis 7, or full-stack containers)
- **Python 3.12+** and [`uv`](https://docs.astral.sh/uv/)
- **Node.js 22+** and `npm`
- **Model API Keys** (OpenAI-compatible):
  - **LLM**: e.g. DeepSeek (`DEEPSEEK_API_KEY`, default `deepseek-chat`, or any OpenAI-compatible chat endpoint)
  - **Embedding**: e.g. Aliyun DashScope (`EMBEDDING_API_KEY`, default `text-embedding-v4`, dimension `1024`)
  - **Rerank (optional)**: e.g. Aliyun DashScope `gte-rerank-v2` (falls back to RRF when empty)

### 2. Configure Environment Variables

Copy the templates and fill in your credentials:

```bash
cp service/.env.example service/.env
cp agent-runtime/.env.example agent-runtime/.env
```

Required settings:
1. Generate strong random secrets for `TOKEN_SECRET` and `INTERNAL_SERVICE_TOKEN` (`INTERNAL_SERVICE_TOKEN` must match across `service/.env` and `agent-runtime/.env`):
   ```bash
   python3 -c "import secrets; print(secrets.token_urlsafe(32))"
   ```
2. Set `DB_PASSWORD`, `DEEPSEEK_API_KEY`, and `EMBEDDING_API_KEY`.

### 3. Start Infrastructure (PostgreSQL + Redis) & Run Migrations

```bash
# Start PostgreSQL (:5435) and Redis (:6379)
docker compose up -d postgres redis

# Install backend dependencies and run Alembic migrations
cd service
uv sync
uv run alembic upgrade head
```

### 4. Create a Tenant or Seed Demo Data

**Option A: Create a clean tenant & admin user** (recommended for production)

```bash
cd service
uv run python -m scripts.create_tenant --code acme --name "Acme Corp" --admin admin
```

**Option B: Seed built-in demo tenants** (idempotent, safe to re-run)

```bash
cd service
# Demo Tenant 1: Real-estate ontology & price review workflow (realty_demo)
uv run python scripts/seed_demo.py

# Demo Tenant 2: R&D quality management, knowledge base PRD/report & bug workflow (rd_studio)
# Uses the built-in reading-order parser to chunk & embed the sample Markdown documents automatically
uv run python scripts/seed_rd_demo.py
```

### 5. Start Application Services

**Local Development Mode** (run in separate terminals):

```bash
# 1. Core Ontology Service (:8080)
cd service && uv run uvicorn main:app --host 127.0.0.1 --port 8080 --reload

# 2. Agent Runtime (:8081)
cd agent-runtime && uv sync
uv run uvicorn main:app --host 127.0.0.1 --port 8081 --reload

# 3. Web Studio (:5174)
cd web && npm install && npm run dev

# 4. Tenant Docs Site (:5175, optional)
cd docs-site && npm install && npm run dev
```

**Docker Compose Full-Stack Deployment** (after configuring `service/.env`):

```bash
docker compose up -d --build
# Run database migrations on first launch
docker exec ontology-service uv run --no-sync alembic upgrade head
```

> **Note**: Quick-fill demo account buttons on `/login` are shown by default during local development (`npm run dev`) and **hidden in production builds** (`npm run build` / Docker). Set `VITE_ENABLE_DEMO_LOGIN=true` at build time if you want to enable them on a public demo instance.

Access URLs:
- **Web Studio**: http://localhost:5174/login
- **Tenant Docs Site**: http://localhost:5175
- **Ontology Service Swagger**: http://127.0.0.1:8080/docs
- **Agent Runtime Swagger**: http://127.0.0.1:8081/docs

---

## Built-In Demo Accounts

After running the seed scripts, sign in at http://localhost:5174/login:

| Scenario | Tenant Code | Admin Account | Member Account |
| --- | --- | --- | --- |
| **R&D Quality Studio** | `rd_studio` | `rd_admin` / `Admin123!` | `qa_lead` / `Qa123456!` |
| **Real-Estate Operations** | `realty_demo` | `demo_admin` / `Admin123!` | `broker_li` / `Broker123!` |

> **Production Warning**: Never run seed scripts in production environments, and always rotate or disable default demo accounts.

---

## Connecting External MCP Clients

Create an API Key in **Web Studio → Integrations → API Keys** with the desired scopes (e.g., `ontology:read`, `knowledge:read`, `action:execute`), then register the Streamable HTTP endpoint in your MCP client (Cursor, Claude Code, etc.):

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

## Optional: Langfuse Full-Chain Observability

To trace agent runs, LLM tokens/latency, tool calls, and retrieval spans:

```bash
# 1. Replace default secrets marked `# CHANGEME` in docker-compose.langfuse.yml before starting
docker compose -f docker-compose.langfuse.yml up -d

# 2. Create a project in Langfuse (http://localhost:3000) and configure service/.env & agent-runtime/.env:
#    LANGFUSE_ENABLED=true
#    LANGFUSE_PUBLIC_KEY=pk-lf-...
#    LANGFUSE_SECRET_KEY=sk-lf-...
#    LANGFUSE_HOST=http://localhost:3000
```

---

## Security Guidelines

1. **Never commit `.env` files or real secrets**: Only `.env.example` templates are tracked; always generate high-entropy secrets for `TOKEN_SECRET`, `INTERNAL_SERVICE_TOKEN`, and `DB_PASSWORD`.
2. **Keep SSRF protection enabled**: Leave `SSRF_ALLOW_PRIVATE_URLS=false` in production.
3. **Follow least-privilege API Key scopes**: Grant only required scopes with expiration dates; treat `action:execute_approved` and `*` with extra caution.

---

## Contributing & License

- Issues and Pull Requests are welcome!
- Released under the [MIT License](./LICENSE).
