from fastapi import APIRouter
from pydantic import BaseModel

from core.checkpointer import get_checkpointer
from core.exception_handler import ApiResponse, ok

router = APIRouter(tags=["系统"])


class HealthOut(BaseModel):
    status: str
    checkpointer: str


@router.get("/health", response_model=ApiResponse[HealthOut], summary="Agent Runtime 健康检查")
async def health():
    saver = get_checkpointer()
    return ok(HealthOut(status="ok", checkpointer=type(saver).__name__))
