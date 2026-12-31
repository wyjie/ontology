import logging

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import text

from core.deps import DbSession
from core.exceptions import ServerError
from schemas.response import ApiResponse, ok

logger = logging.getLogger(__name__)

router = APIRouter(tags=["系统"])


class HealthOut(BaseModel):
    status: str
    database: str


@router.get("/health", response_model=ApiResponse[HealthOut])
async def health(db: DbSession):
    try:
        await db.execute(text("SELECT 1"))
    except Exception:
        logger.exception("Health check database query failed")
        raise ServerError("数据库连接异常")

    return ok(HealthOut(status="ok", database="ok"))
