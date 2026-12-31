"""
统一文件对象存储抽象（阿里云 OSS 原生异步客户端 + 本地开发兜底适配器）

- 当 STORAGE_BACKEND=oss 或 (STORAGE_BACKEND=auto 且已配置 OSS_ENDPOINT/OSS_BUCKET/OSS_ACCESS_KEY_ID/OSS_ACCESS_KEY_SECRET)
  自动使用阿里云 OSS（标准 V1 HMAC-SHA1 签名，零 C 扩展依赖，原生 async httpx，兼容 STS 临时令牌）。
- 否则在 auto / local 模式下自动写入共享本地存储目录，便于尚未填入 OSS 凭证时完成端到端开发联调。
"""
import asyncio
import base64
import hashlib
import hmac
import logging
from email.utils import formatdate
from pathlib import Path
from urllib.parse import quote, urlparse

import httpx

from core.config import settings
from core.exceptions import ServerError

logger = logging.getLogger(__name__)


def _normalize_endpoint(endpoint: str) -> tuple[str, str]:
    """返回 (scheme, host)，兼容传入 'oss-cn-beijing.aliyuncs.com' 或 'https://oss-cn-beijing.aliyuncs.com'"""
    raw = endpoint.strip().rstrip("/")
    if not raw.startswith(("http://", "https://")):
        raw = f"https://{raw}"
    parsed = urlparse(raw)
    return parsed.scheme, parsed.netloc


class AliyunOssStorage:
    """阿里云 OSS 轻量异步客户端（支持 PUT / GET / DELETE / STS Token）"""

    backend_name = "oss"

    def __init__(
        self,
        *,
        endpoint: str,
        bucket: str,
        access_key_id: str,
        access_key_secret: str,
        security_token: str = "",
        prefix: str = "ontology-knowledge",
    ):
        self.scheme, self.endpoint_host = _normalize_endpoint(endpoint)
        self.bucket = bucket.strip()
        self.access_key_id = access_key_id.strip()
        self.access_key_secret = access_key_secret.strip()
        self.security_token = security_token.strip()
        self.prefix = prefix.strip("/")

    def build_key(self, tenant_id: str, doc_id: str, filename: str) -> str:
        safe_name = Path(filename).name.replace("/", "_").replace("\\", "_")
        parts = [p for p in (self.prefix, tenant_id, doc_id, safe_name) if p]
        return "/".join(parts)

    def _build_url_and_headers(
        self,
        method: str,
        key: str,
        *,
        content_type: str = "",
    ) -> tuple[str, dict[str, str]]:
        clean_key = key.lstrip("/")
        encoded_key = quote(clean_key, safe="/")
        host = f"{self.bucket}.{self.endpoint_host}"
        url = f"{self.scheme}://{host}/{encoded_key}"

        date_hdr = formatdate(usegmt=True)
        oss_headers: dict[str, str] = {}
        if self.security_token:
            oss_headers["x-oss-security-token"] = self.security_token

        canonical_oss_headers = "".join(
            f"{k}:{v}\n" for k, v in sorted(oss_headers.items())
        )
        canonical_resource = f"/{self.bucket}/{clean_key}"
        string_to_sign = (
            f"{method}\n\n{content_type}\n{date_hdr}\n"
            f"{canonical_oss_headers}{canonical_resource}"
        )
        sig = base64.b64encode(
            hmac.new(
                self.access_key_secret.encode("utf-8"),
                string_to_sign.encode("utf-8"),
                hashlib.sha1,
            ).digest()
        ).decode("utf-8")

        headers: dict[str, str] = {
            "Date": date_hdr,
            "Authorization": f"OSS {self.access_key_id}:{sig}",
            **oss_headers,
        }
        if content_type:
            headers["Content-Type"] = content_type
        return url, headers

    async def put_bytes(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
    ) -> None:
        url, headers = self._build_url_and_headers(
            "PUT", key, content_type=content_type
        )
        async with httpx.AsyncClient(timeout=60.0, trust_env=False) as cli:
            resp = await cli.put(url, content=data, headers=headers)
        if resp.status_code >= 400:
            logger.error("Aliyun OSS PUT failed (%s): %s", resp.status_code, resp.text[:400])
            raise ServerError(f"阿里云 OSS 上传失败 (HTTP {resp.status_code})")

    async def get_bytes(self, key: str) -> bytes:
        url, headers = self._build_url_and_headers("GET", key)
        async with httpx.AsyncClient(timeout=60.0, trust_env=False) as cli:
            resp = await cli.get(url, headers=headers)
        if resp.status_code >= 400:
            logger.error("Aliyun OSS GET failed (%s): %s", resp.status_code, resp.text[:400])
            raise ServerError(f"阿里云 OSS 读取失败 (HTTP {resp.status_code})")
        return resp.content

    async def delete_object(self, key: str) -> None:
        url, headers = self._build_url_and_headers("DELETE", key)
        async with httpx.AsyncClient(timeout=30.0, trust_env=False) as cli:
            resp = await cli.delete(url, headers=headers)
        if resp.status_code >= 400 and resp.status_code != 404:
            logger.warning("Aliyun OSS DELETE warning (%s): %s", resp.status_code, resp.text[:300])


class LocalFileStorage:
    """本地共享目录存储适配器（未配置 OSS 凭证时的开发联调兜底）"""

    backend_name = "local"

    def __init__(self, root_dir: str, prefix: str = "ontology-knowledge"):
        self.root = Path(root_dir).resolve()
        self.prefix = prefix.strip("/")

    def build_key(self, tenant_id: str, doc_id: str, filename: str) -> str:
        safe_name = Path(filename).name.replace("/", "_").replace("\\", "_")
        parts = [p for p in (self.prefix, tenant_id, doc_id, safe_name) if p]
        return "/".join(parts)

    def _resolve_path(self, key: str) -> Path:
        target = (self.root / key.lstrip("/")).resolve()
        if not str(target).startswith(str(self.root)):
            raise ServerError("非法存储路径")
        return target

    async def put_bytes(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
    ) -> None:
        target = self._resolve_path(key)

        def _write() -> None:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)

        await asyncio.to_thread(_write)

    async def get_bytes(self, key: str) -> bytes:
        target = self._resolve_path(key)
        if not target.exists():
            raise ServerError(f"本地存储文件不存在: {key}")
        return await asyncio.to_thread(target.read_bytes)

    async def delete_object(self, key: str) -> None:
        target = self._resolve_path(key)

        def _unlink() -> None:
            if target.exists():
                target.unlink()

        await asyncio.to_thread(_unlink)


def get_storage() -> AliyunOssStorage | LocalFileStorage:
    """按配置解析当前生效的对象存储后端"""
    mode = settings.storage_backend.strip().lower()
    has_oss = bool(
        settings.oss_endpoint.strip()
        and settings.oss_bucket.strip()
        and settings.oss_access_key_id.strip()
        and settings.oss_access_key_secret.strip()
    )
    if mode == "oss":
        if not has_oss:
            raise ServerError(
                "STORAGE_BACKEND=oss 但尚未配置完整的 OSS_ENDPOINT/OSS_BUCKET/OSS_ACCESS_KEY_ID/OSS_ACCESS_KEY_SECRET"
            )
        return AliyunOssStorage(
            endpoint=settings.oss_endpoint,
            bucket=settings.oss_bucket,
            access_key_id=settings.oss_access_key_id,
            access_key_secret=settings.oss_access_key_secret,
            security_token=settings.oss_security_token,
            prefix=settings.oss_prefix,
        )
    if mode == "auto" and has_oss:
        return AliyunOssStorage(
            endpoint=settings.oss_endpoint,
            bucket=settings.oss_bucket,
            access_key_id=settings.oss_access_key_id,
            access_key_secret=settings.oss_access_key_secret,
            security_token=settings.oss_security_token,
            prefix=settings.oss_prefix,
        )
    return LocalFileStorage(settings.local_storage_dir, prefix=settings.oss_prefix)
