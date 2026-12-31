import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from core.cache import close_redis, init_redis
from core.config import settings
from core.db import engine
from core.embedding import close_embedding_client
from core.exception_handler import register_exception_handlers
from core.logging import setup_logging
from core.observability import init_observability, shutdown_observability
from core.tracing import TraceContextMiddleware
from routers import (
    action,
    api_key,
    auth,
    health,
    internal,
    knowledge,
    mcp,
    media,
    ontology_link,
    ontology_object,
    ontology_schema,
    ontology_search,
    webhook,
    workflow,
)
from services import event_dispatcher, knowledge_service

setup_logging(settings.log_level)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_redis()
    init_observability()
    stop_event = asyncio.Event()
    outbox_task = asyncio.create_task(event_dispatcher.outbox_poller_loop(stop_event))
    chunk_gc_task = asyncio.create_task(knowledge_service.chunk_gc_loop(stop_event))
    try:
        yield  # yield 之前是启动时执行, 之后是关闭时执行
    finally:
        stop_event.set()
        for task in (outbox_task, chunk_gc_task):
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        shutdown_observability()
        await close_redis()
        await close_embedding_client()  # 释放向量模型 HTTP 连接池
        await engine.dispose()  # 关闭时释放数据库连接池


app = FastAPI(title="Ontology Service", lifespan=lifespan)

allow_origins = settings.cors_origin_list
app.add_middleware(
    CORSMiddleware,
    allow_origins=allow_origins,
    allow_credentials="*" not in allow_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)
# 纯 ASGI 链路追踪与触发深度透传中间件（放最外层，兼容流式响应且不缓冲 body）
app.add_middleware(TraceContextMiddleware)

register_exception_handlers(app)
app.include_router(health.router)
app.include_router(auth.router)
app.include_router(api_key.router)
app.include_router(ontology_schema.router)
app.include_router(ontology_object.router)
app.include_router(ontology_link.router)
app.include_router(ontology_search.router)
app.include_router(action.router)
app.include_router(webhook.router)
app.include_router(webhook.hook_router)
app.include_router(workflow.router)
app.include_router(knowledge.router)
app.include_router(media.router)
app.include_router(internal.router)
app.include_router(mcp.router)
