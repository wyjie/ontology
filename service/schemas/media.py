"""
通用多租户媒体资源上传与元数据探测 Schema
"""
from pydantic import BaseModel, Field


class MediaUploadOut(BaseModel):
    """媒体图片上传成功出参（含自动探测的格式与透明通道元信息）"""

    media_id: str = Field(description="不可枚举的 32 位十六进制随机媒体标识")
    url: str = Field(description="公开只读访问路径（如 /api/media/public/{tenant_id}/{media_id}.png）")
    filename: str = Field(description="原始文件名")
    storage_backend: str = Field(description="实际落盘存储后端：local / oss")
    storage_key: str = Field(description="对象存储内部路径键")
    mime_type: str = Field(description="探测到的标准 MIME 类型")
    format: str = Field(description="探测到的图片格式：png / webp / jpeg")
    width: int = Field(description="图片宽度（像素）")
    height: int = Field(description="图片高度（像素）")
    aspect_ratio: float = Field(description="宽高比（width / height）")
    has_alpha_channel: bool = Field(description="是否包含 Alpha 透明通道或 tRNS 透明色块")
    has_alpha: bool = Field(
        description="是否检测到实际透明像素（透明底检查结果；若无法像素级解码则回退为 has_alpha_channel）"
    )
    file_size_bytes: int = Field(description="文件字节大小")
    sha256: str = Field(description="文件 SHA-256 哈希，便于去重与完整性校验")
    warnings: list[str] = Field(
        default_factory=list,
        description="非阻断式格式合规提示（如非 1:1 正方形、缺少透明像素或体积偏大）",
    )
