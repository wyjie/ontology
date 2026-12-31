# Ontology Agent Runtime

独立的 LangGraph + DeepSeek 运行时服务，与 `service/`（本体核心服务）解耦运行。

## 快速开始

```bash
cd agent-runtime
uv sync
cp .env.example .env   # 或直接复用 ../service/.env 中的 DB_* / DEEPSEEK_* / INTERNAL_SERVICE_TOKEN
uv run uvicorn main:app --reload --port 8081
```

接口文档：http://localhost:8081/docs

> 注意：请确保 `service/.env` 与 `agent-runtime/.env` 中配置了相同的 `INTERNAL_SERVICE_TOKEN`（例如使用 `python -c "import secrets; print(secrets.token_urlsafe(32))"` 生成）。
