from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from core.checkpointer import close_checkpointer, init_checkpointer
from core.config import settings
from core.exception_handler import register_exception_handlers
from core.logging import setup_logging
from core.observability import init_observability, shutdown_observability
from core.ontology_client import ontology_client
from core.tracing import TraceContextMiddleware
from routers import chat, health, internal_trigger, workflow_run

setup_logging(settings.log_level)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_checkpointer()
    init_observability()
    try:
        yield
    finally:
        shutdown_observability()
        await ontology_client.close()
        await close_checkpointer()


app = FastAPI(title="Ontology Agent Runtime", lifespan=lifespan)

allow_origins = settings.cors_origin_list
app.add_middleware(
    CORSMiddleware,
    allow_origins=allow_origins,
    allow_credentials="*" not in allow_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)
# 纯 ASGI 全链路 Trace 透传中间件（放最外层，完全不缓冲 SSE StreamingResponse）
app.add_middleware(TraceContextMiddleware)

register_exception_handlers(app)
app.include_router(health.router)
app.include_router(chat.router)
app.include_router(workflow_run.router)
app.include_router(internal_trigger.router)
