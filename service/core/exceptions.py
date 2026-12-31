from enum import IntEnum
from http import HTTPStatus
from typing import Any


class ErrorCode(IntEnum):
    OK = 0
    BAD_REQUEST = 40000
    UNAUTHORIZED = 40100
    FORBIDDEN = 40300
    NOT_FOUND = 40400
    CONFLICT = 40900
    VALIDATION_ERROR = 42200
    INTERNAL_ERROR = 50000


class AppException(Exception):
    def __init__(
            self,
            message: str,
            code: int,
            status_code: int,
            data: Any = None,
            headers: dict[str, str] | None = None,
    ):
        self.message = message
        self.code = code
        self.status_code = status_code
        self.data = data
        self.headers = headers
        super().__init__(message)


class BadRequestError(AppException):
    def __init__(self, message: str = "请求参数错误", data: Any = None):
        super().__init__(
            message,
            code=ErrorCode.BAD_REQUEST,
            status_code=HTTPStatus.BAD_REQUEST,
            data=data,
        )


class UnauthorizedError(AppException):
    def __init__(self, message: str = "未登录或登录已过期", data: Any = None):
        super().__init__(
            message,
            code=ErrorCode.UNAUTHORIZED,
            status_code=HTTPStatus.UNAUTHORIZED,
            data=data,
            headers={"WWW-Authenticate": "Bearer"},
        )


class ForbiddenError(AppException):
    def __init__(self, message: str = "无权访问", data: Any = None):
        super().__init__(
            message,
            code=ErrorCode.FORBIDDEN,
            status_code=HTTPStatus.FORBIDDEN,
            data=data,
        )


class NotFoundError(AppException):
    def __init__(self, message: str = "资源不存在", data: Any = None):
        super().__init__(
            message,
            code=ErrorCode.NOT_FOUND,
            status_code=HTTPStatus.NOT_FOUND,
            data=data,
        )


class ConflictError(AppException):
    def __init__(self, message: str = "资源冲突", data: Any = None):
        super().__init__(
            message,
            code=ErrorCode.CONFLICT,
            status_code=HTTPStatus.CONFLICT,
            data=data,
        )


class ServerError(AppException):
    def __init__(self, message: str = "服务器内部错误", data: Any = None):
        super().__init__(
            message,
            code=ErrorCode.INTERNAL_ERROR,
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            data=data,
        )
