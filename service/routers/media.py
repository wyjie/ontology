"""
通用多租户媒体资源路由（/api/media/*）：
- POST /api/media/upload：强鉴权（JWT 或具备写权限的 X-API-Key），上传 PNG/WebP/JPEG 并返回公开只读 URL 与格式元信息
- GET /api/media/public/{tenant_id}/{filename}：不可枚举随机 UUID 路径公开只读（长缓存，供 Web 缩略图与业务 App 直接渲染）
"""
import uuid
from typing import Annotated

from fastapi import APIRouter, File, Form, Response, UploadFile

from core.deps import MediaWritePrincipal
from schemas.media import MediaUploadOut
from schemas.response import ApiResponse, ok
from services import media_service

router = APIRouter(prefix="/api/media", tags=["通用媒体与图片资产"])


@router.post(
    "/upload",
    response_model=ApiResponse[MediaUploadOut],
    summary="上传图片资产（支持 JWT 或 X-API-Key，自动探测分辨率/透明通道/SHA-256）",
)
async def upload_media(
    principal: MediaWritePrincipal,
    file: Annotated[UploadFile, File(description="待上传图片（PNG / WebP / JPEG，最大 15MB）")],
    check_square: Annotated[bool, Form(description="是否输出非 1:1 正方形软提示")] = False,
    check_alpha: Annotated[bool, Form(description="是否输出透明底检测软提示")] = False,
):
    content_bytes = await file.read()
    result = await media_service.upload_media(
        principal.tenant_id,
        filename=file.filename or "asset.png",
        content_bytes=content_bytes,
        check_square=check_square,
        check_alpha=check_alpha,
    )
    return ok(result)


@router.get(
    "/public/{tenant_id}/{filename}",
    summary="公开只读访问已上传的媒体图片（128-bit 随机 UUID 不可枚举路径，支持长缓存）",
)
async def get_public_media(tenant_id: uuid.UUID, filename: str):
    data, mime_type = await media_service.read_public_media(tenant_id, filename)
    return Response(
        content=data,
        media_type=mime_type,
        headers={
            "Cache-Control": "public, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
        },
    )
