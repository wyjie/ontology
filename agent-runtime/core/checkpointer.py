"""
LangGraph PostgreSQL Checkpointer 生命周期管理

隔离策略：
- 复用同一个 PostgreSQL 实例，但将 LangGraph 自动创建的 checkpoints / checkpoint_blobs /
  checkpoint_writes / checkpoint_migrations 表完全隔离在独立的 `langgraph` schema 中
- ontology-service 的 Alembic 仅管理 public schema，两者 100% 零冲突！
"""
import logging
import re

import psycopg
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from core.config import settings

logger = logging.getLogger(__name__)

_SCHEMA_NAME_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")

_pool: AsyncConnectionPool | None = None
_checkpointer: BaseCheckpointSaver | None = None


async def init_checkpointer() -> BaseCheckpointSaver:
    """在 FastAPI lifespan 启动阶段创建独立 schema、初始化连接池与 checkpoint 表"""
    global _pool, _checkpointer

    schema_name = settings.checkpoint_schema.strip()
    if not _SCHEMA_NAME_RE.match(schema_name):
        raise ValueError(f"Invalid CHECKPOINT_SCHEMA: {schema_name!r}")

    # 1. 先确保独立 schema 存在
    base_conninfo = make_conninfo(
        host=settings.db_host,
        port=settings.db_port,
        dbname=settings.db_name,
        user=settings.db_user,
        password=settings.db_password,
    )
    async with await psycopg.AsyncConnection.connect(base_conninfo, autocommit=True) as conn:
        await conn.execute(f"CREATE SCHEMA IF NOT EXISTS {schema_name}")

    # 2. 创建指向独立 search_path 的连接池（autocommit=True 与 dict_row 是 AsyncPostgresSaver 官方要求）
    _pool = AsyncConnectionPool(
        conninfo=settings.postgres_conninfo,
        min_size=1,
        max_size=10,
        open=False,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    )
    await _pool.open()

    saver = AsyncPostgresSaver(_pool)
    await saver.setup()
    _checkpointer = saver
    logger.info("LangGraph AsyncPostgresSaver initialized in schema '%s'", schema_name)
    return saver


async def close_checkpointer() -> None:
    """在 FastAPI lifespan 关闭阶段释放连接池"""
    global _pool, _checkpointer
    _checkpointer = None
    if _pool is not None:
        await _pool.close()
        _pool = None


def get_checkpointer() -> BaseCheckpointSaver:
    if _checkpointer is None:
        raise RuntimeError("Checkpointer 尚未初始化，请确保通过 FastAPI lifespan 启动")
    return _checkpointer


def set_checkpointer_for_test(saver: BaseCheckpointSaver) -> None:
    """测试专用：允许注入自定义 checkpointer"""
    global _checkpointer
    _checkpointer = saver
