from typing import Any

from pydantic import BaseModel


# 统一响应
class ApiResponse[T](BaseModel):
    code: int = 0
    message: str = "ok"
    data: T | None = None


# 分页数据结构
class PageData[T](BaseModel):
    items: list[T]
    total: int
    page: int
    page_size: int


def ok[T](data: T | None = None, message: str = "ok") -> ApiResponse[T]:
    return ApiResponse(message=message, data=data)


def fail(code: int, message: str = "fail", data: Any = None) -> ApiResponse[Any]:
    return ApiResponse(code=code, message=message, data=data)
