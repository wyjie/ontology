"""
安全相关工具: 密码哈希与 JWT 令牌
"""

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone

import jwt
from pwdlib import PasswordHash
from pwdlib.hashers.bcrypt import BcryptHasher

from core.config import settings

JWT_ALGORITHM = "HS256"

_password_hash = PasswordHash((BcryptHasher(),))

# 用户不存在时也拿它做一次校验, 让响应耗时一致, 防止通过耗时判断用户名是否存在
_DUMMY_HASH = _password_hash.hash("dummy-password-for-timing")


def hash_password(password: str) -> str:
    return _password_hash.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    if password_hash is None:
        _password_hash.verify(password, _DUMMY_HASH)
        return False
    return _password_hash.verify(password, password_hash)


def create_access_token(user_id: uuid.UUID, tenant_id: uuid.UUID) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),  # 用户 ID
        "tid": str(tenant_id),  # 租户 ID
        "iat": now,
        "exp": now + timedelta(minutes=settings.token_expire_time),
    }
    return jwt.encode(payload, settings.token_secret, algorithm=JWT_ALGORITHM)


def decode_access_token(token: str) -> dict:
    """校验签名和过期时间, 失败抛出 jwt.InvalidTokenError"""
    return jwt.decode(
        token,
        settings.token_secret,
        algorithms=[JWT_ALGORITHM],
        options={"require": ["sub", "tid", "exp"]},
    )


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def generate_api_key() -> tuple[str, str, str]:
    raw_key = f"ont_{secrets.token_urlsafe(32)}"
    key_prefix = raw_key[:12]
    key_hash = hash_api_key(raw_key)
    return raw_key, key_prefix, key_hash
