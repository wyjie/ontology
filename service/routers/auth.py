from fastapi import APIRouter

from core.config import settings
from core.deps import DbSession, CurrentUser
from core.exceptions import UnauthorizedError
from core.security import create_access_token
from schemas.auth import LoginRequest, TokenResponse, UserOut
from schemas.response import ApiResponse, ok
from services import auth_service

router = APIRouter(prefix="/api/auth", tags=["认证"])


@router.post("/login", response_model=ApiResponse[TokenResponse])
async def login(body: LoginRequest, db: DbSession):
    user = await auth_service.authenticate(
        db, body.tenant_code.strip(), body.username.strip(), body.password
    )
    if user is None:
        raise UnauthorizedError('租户编码、用户名或密码错误')
    return ok(
        TokenResponse(
            access_token=create_access_token(user.id, user.tenant_id),
            expires_in=settings.token_expire_time * 60,
        )
    )


@router.post("/me", response_model=ApiResponse[UserOut])
async def me(user: CurrentUser):
    return ok(UserOut.model_validate(user))
