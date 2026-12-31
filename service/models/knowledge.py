"""
多租户知识库（文档 + 阅读顺序分块向量 + 本体对象多对多挂载）ORM 模型
"""
import uuid
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from core.config import settings
from core.db import Base
from models.base import TenantMixin, TimestampMixin, UUIDPkMixin


class KnowledgeDocument(UUIDPkMixin, TimestampMixin, TenantMixin, Base):
    """知识库文档主表（支持文件上传或在线 Markdown，内置 MD/TXT 解析并兼容外部文档解析服务）"""

    __tablename__ = "knowledge_documents"
    __table_args__ = (
        Index("ix_knowledge_docs_tenant_status", "tenant_id", "status"),
        Index("ix_knowledge_docs_tenant_type", "tenant_id", "doc_type"),
    )

    title: Mapped[str] = mapped_column(String(255), nullable=False)
    # prd / test_report / design / manual / other
    doc_type: Mapped[str] = mapped_column(String(32), default="prd", nullable=False)
    # upload / markdown
    source_type: Mapped[str] = mapped_column(String(16), default="upload", nullable=False)

    file_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # md / txt / docx / pdf
    file_ext: Mapped[str] = mapped_column(String(16), default="md", nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    mime_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    content_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # oss / local
    storage_backend: Mapped[str] = mapped_column(String(16), default="local", nullable=False)
    storage_key: Mapped[str | None] = mapped_column(String(512), nullable=True)

    # 在线 Markdown 原文，或文档解析后归档的标准阅读顺序 Markdown
    raw_markdown: Mapped[str | None] = mapped_column(Text, nullable=True)

    # queued / parsing / embedding / ready / failed
    status: Mapped[str] = mapped_column(String(16), default="queued", nullable=False)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # 双版本零中断更新：对外检索仅查 active_version，新解析结果写入 latest_version 待向量就绪后原子切换
    active_version: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0"), nullable=False
    )
    latest_version: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0"), nullable=False
    )
    parse_job_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    tags: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    chunk_config: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        default=lambda: {"chunk_size": 800, "chunk_overlap": 120},
        nullable=False,
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(nullable=True)


class KnowledgeChunk(UUIDPkMixin, TimestampMixin, TenantMixin, Base):
    """有序文档分块与语义向量表（严格按 chunk_index 保持阅读顺序与章节面包屑）"""

    __tablename__ = "knowledge_chunks"
    __table_args__ = (
        UniqueConstraint(
            "document_id",
            "chunk_version",
            "chunk_index",
            name="uq_knowledge_chunks_doc_ver_idx",
        ),
        Index("ix_knowledge_chunks_tenant_doc", "tenant_id", "document_id"),
        Index(
            "ix_knowledge_chunks_doc_ver_idx",
            "tenant_id",
            "document_id",
            "chunk_version",
            "chunk_index",
        ),
        Index(
            "ix_knowledge_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index(
            "ix_knowledge_chunks_content_trgm",
            "content",
            postgresql_using="gin",
            postgresql_ops={"content": "gin_trgm_ops"},
        ),
        Index(
            "ix_knowledge_chunks_section_trgm",
            "section_title",
            postgresql_using="gin",
            postgresql_ops={"section_title": "gin_trgm_ops"},
        ),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_documents.id", ondelete="CASCADE"),
        nullable=False,
    )
    chunk_version: Mapped[int] = mapped_column(
        Integer, default=1, server_default=text("1"), nullable=False
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    section_title: Mapped[str | None] = mapped_column(String(512), nullable=True)
    page_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    char_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    meta: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)

    embedding: Mapped[list[float] | None] = mapped_column(
        Vector(settings.embedding_dim),
        nullable=True,
    )
    # pending / ready / failed
    embedding_status: Mapped[str] = mapped_column(
        String(16), default="pending", nullable=False
    )


class KnowledgeDocumentLink(UUIDPkMixin, TimestampMixin, TenantMixin, Base):
    """知识文档 ↔ 本体对象实例多对多挂载表（支持按产品/版本/需求作用域检索知识）"""

    __tablename__ = "knowledge_document_links"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "document_id",
            "object_id",
            name="uq_knowledge_doc_links_unique",
        ),
        Index("ix_knowledge_doc_links_tenant_object", "tenant_id", "object_id"),
        Index("ix_knowledge_doc_links_tenant_doc", "tenant_id", "document_id"),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_documents.id", ondelete="CASCADE"),
        nullable=False,
    )
    object_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("objects.id", ondelete="CASCADE"),
        nullable=False,
    )
    # primary / reference / report
    relation: Mapped[str] = mapped_column(String(32), default="primary", nullable=False)
