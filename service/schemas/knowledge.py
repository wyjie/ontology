"""
多租户知识库（文档管理 + 阅读顺序分块 + 对象挂载 + 语义与图谱范围检索）DTO Schema
"""
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from schemas.ontology_link import GraphDirection

DocType = Literal["prd", "test_report", "design", "manual", "other"]
DocStatus = Literal["queued", "parsing", "embedding", "ready", "failed"]
DocSourceType = Literal["upload", "markdown"]
DocLinkRelation = Literal["primary", "reference", "report"]
KnowledgeSearchMode = Literal["hybrid", "vector", "keyword"]


class ChunkConfig(BaseModel):
    chunk_size: int = Field(default=800, ge=200, le=4000, description="单分块目标字符数")
    chunk_overlap: int = Field(default=120, ge=0, le=800, description="相邻分块重叠字符数")

    @model_validator(mode="after")
    def validate_overlap(self):
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("chunk_overlap 必须小于 chunk_size")
        return self


class MarkdownDocumentCreate(BaseModel):
    """在线新建结构化 Markdown 知识文档（POST /api/knowledge/documents/markdown）"""

    title: str = Field(min_length=1, max_length=255, description="文档标题")
    content: str = Field(min_length=1, description="结构化 Markdown 正文内容")
    doc_type: DocType = Field(default="prd", description="文档分类：prd / test_report / design / manual / other")
    tags: list[str] = Field(default_factory=list, description="可选标签列表")
    object_ids: list[uuid.UUID] = Field(
        default_factory=list,
        description="可选：创建同时挂载到的本体对象实例 UUID 列表（如产品/版本/需求）",
    )
    relation: DocLinkRelation = Field(default="primary", description="挂载关系：primary / reference / report")
    chunk_size: int = Field(default=800, ge=200, le=4000)
    chunk_overlap: int = Field(default=120, ge=0, le=800)

    @model_validator(mode="after")
    def validate_chunk_cfg(self):
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("chunk_overlap 必须小于 chunk_size")
        return self


class KnowledgeDocumentUpdate(BaseModel):
    """局部更新知识文档元数据或在线 Markdown 正文（PATCH /api/knowledge/documents/{doc_id}）"""

    title: str | None = Field(default=None, min_length=1, max_length=255)
    doc_type: DocType | None = None
    tags: list[str] | None = None
    raw_markdown: str | None = Field(
        default=None,
        description="仅 markdown 来源文档可直接更新正文，更新后自动重新触发切分与向量化",
    )
    chunk_size: int | None = Field(default=None, ge=200, le=4000)
    chunk_overlap: int | None = Field(default=None, ge=0, le=800)


class DocumentLinkOut(BaseModel):
    """文档与本体对象实例的挂载关系摘要"""

    object_id: uuid.UUID
    relation: str
    object_type_code: str | None = None
    object_type_name: str | None = None
    object_label: str | None = None
    created_at: datetime


class KnowledgeDocumentOut(BaseModel):
    """知识文档响应出参"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    title: str
    doc_type: str
    source_type: str
    file_name: str | None
    file_ext: str
    file_size: int
    mime_type: str | None
    content_sha256: str | None
    storage_backend: str
    storage_key: str | None
    raw_markdown: str | None = None
    status: str
    chunk_count: int
    active_version: int = 0
    latest_version: int = 0
    parse_job_id: str | None
    error_message: str | None
    tags: list[str]
    chunk_config: dict[str, Any]
    created_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    linked_object_ids: list[uuid.UUID] = Field(default_factory=list)
    links: list[DocumentLinkOut] = Field(default_factory=list)


class KnowledgeChunkOut(BaseModel):
    """阅读顺序文档分块响应出参"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    document_id: uuid.UUID
    chunk_index: int
    section_title: str | None
    page_no: int | None
    content: str
    char_count: int
    meta: dict[str, Any]
    embedding_status: str
    created_at: datetime


class DocumentLinksBindRequest(BaseModel):
    """为知识文档挂载一个或多个本体对象实例（POST /api/knowledge/documents/{doc_id}/links）"""

    object_ids: list[uuid.UUID] = Field(min_length=1, description="待挂载的本体对象实例 UUID 列表")
    relation: DocLinkRelation = Field(default="primary", description="挂载关系类型")


class KnowledgeSearchRequest(BaseModel):
    """
    知识库双路混合召回 + 本体图谱范围检索入参（POST /api/knowledge/search）
    - 支持 hybrid（向量+关键词 RRF 融合）/ vector / keyword 三种模式
    - 可选 rewrite_query（DeepSeek 提问重写）、use_rerank（百炼精排）、neighbor_window（相邻块上下文补全）
    - 不传 object_ids / document_ids：在当前租户全部已就绪文档中召回
    - 传入 object_ids（并可选 expand_depth=1~3）：自动沿本体图谱收集关联对象上挂载的全部文档再检索
    """

    query: str = Field(min_length=1, max_length=2000, description="检索问题或语义关键词")
    search_mode: KnowledgeSearchMode = Field(
        default="hybrid",
        description="检索模式：hybrid（双路混合 RRF，默认）/ vector（纯语义）/ keyword（纯关键词）",
    )
    rewrite_query: bool = Field(
        default=False,
        description="是否开启 DeepSeek 提问重写（拆分干净语义问句与精准关键词短语）",
    )
    use_rerank: bool = Field(
        default=False,
        description="是否对混合召回候选启用百炼 Rerank 模型精排（未配置时自动降级 RRF）",
    )
    neighbor_window: int = Field(
        default=1,
        ge=0,
        le=2,
        description="上下文补全窗口：命中分块时向前向后各扩展同章节相邻块数量（0~2，默认 1）",
    )
    object_ids: list[uuid.UUID] | None = Field(
        default=None,
        description="可选：限定仅在挂载到这些本体对象（及其图谱邻居）的文档范围内检索",
    )
    expand_depth: int = Field(
        default=0,
        ge=0,
        le=3,
        description="传入 object_ids 时，是否沿本体关系向外展开 1~3 跳并纳入关联实体挂载的文档",
    )
    expand_direction: GraphDirection = Field(default="both", description="图谱范围展开方向")
    doc_types: list[DocType] | None = Field(default=None, description="可选：按文档分类过滤")
    document_ids: list[uuid.UUID] | None = Field(default=None, description="可选：限定文档 ID 白名单")
    top_k: int = Field(default=8, ge=1, le=30, description="最多返回分块数")
    min_score: float = Field(default=0.0, ge=0.0, le=1.0, description="通用最低相似度/匹配阈值（向下兼容）")
    min_vector_score: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="可选：向量通道独立最低相似度阈值（设置后覆盖 min_score 对向量路的约束）",
    )
    min_keyword_score: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="可选：关键词通道独立最低得分阈值（设置后覆盖 min_score 对关键词路的约束）",
    )


class KnowledgeSearchHitOut(BaseModel):
    """单条知识检索命中（携带文档标题、章节面包屑、页码、各通道得分明细与相邻上下文）"""

    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    doc_type: str
    file_name: str | None
    chunk_index: int
    section_title: str | None
    page_no: int | None
    content: str
    score: float
    vector_score: float | None = None
    keyword_score: float | None = None
    rrf_score: float | None = None
    rerank_score: float | None = None
    matched_channels: list[str] = Field(default_factory=list)
    prev_context: str | None = None
    next_context: str | None = None
    expanded_content: str = ""
    meta: dict[str, Any] = Field(default_factory=dict)
    linked_object_ids: list[uuid.UUID] = Field(default_factory=list)


class KnowledgeSearchOut(BaseModel):
    """知识库检索响应（透出改写结果、精排状态与作用域元数据，便于前端调试台透明观察）"""

    hits: list[KnowledgeSearchHitOut]
    search_mode: str = "hybrid"
    rewritten_query: str | None = None
    extracted_keywords: list[str] = Field(default_factory=list)
    rerank_applied: bool = False
    rerank_note: str | None = None
    scoped_object_ids: list[uuid.UUID] = Field(default_factory=list)
    scoped_document_count: int | None = None


# ---------------------------------------------------------------------------
# 内部桥接 DTO（外部文档解析服务或内置解析器回调 /api/internal/knowledge/documents/{doc_id}/parsed）
# ---------------------------------------------------------------------------


class ParsedChunkIn(BaseModel):
    chunk_index: int = Field(ge=0)
    section_title: str | None = Field(default=None, max_length=512)
    page_no: int | None = Field(default=None, ge=1)
    content: str = Field(min_length=1)
    char_count: int | None = None
    meta: dict[str, Any] = Field(default_factory=dict)


class DocumentParsedCallbackRequest(BaseModel):
    job_id: str | None = Field(default=None, max_length=128)
    status: Literal["parsing", "parsed", "failed"] = "parsed"
    raw_markdown: str | None = None
    chunks: list[ParsedChunkIn] = Field(default_factory=list)
    error_message: str | None = None


class DocumentParsedCallbackOut(BaseModel):
    document_id: uuid.UUID
    status: str
    chunk_count: int
    chunk_version: int | None = None
