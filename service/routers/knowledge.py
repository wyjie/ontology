"""
多租户知识库管理与语义检索路由（/api/knowledge/*）
"""
import json
import uuid
from typing import Annotated

from fastapi import APIRouter, File, Form, Query, UploadFile

from core.deps import CurrentUser, DbSession, KnowledgeReadPrincipal
from core.exceptions import BadRequestError
from schemas.knowledge import (
    DocLinkRelation,
    DocStatus,
    DocType,
    DocumentLinksBindRequest,
    KnowledgeChunkOut,
    KnowledgeDocumentOut,
    KnowledgeDocumentUpdate,
    KnowledgeSearchOut,
    KnowledgeSearchRequest,
    MarkdownDocumentCreate,
)
from schemas.response import ApiResponse, PageData, ok
from services import knowledge_service

router = APIRouter(prefix="/api/knowledge", tags=["知识库与文档检索 (RAG)"])


def _parse_str_list(raw: str | None) -> list[str]:
    if not raw or not raw.strip():
        return []
    text = raw.strip()
    if text.startswith("["):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [str(item).strip() for item in parsed if str(item).strip()]
        except json.JSONDecodeError:
            pass
    return [part.strip() for part in text.split(",") if part.strip()]


def _parse_uuid_list(raw: str | None) -> list[uuid.UUID]:
    items = _parse_str_list(raw)
    result: list[uuid.UUID] = []
    for item in items:
        try:
            result.append(uuid.UUID(item))
        except ValueError:
            raise BadRequestError(f"无效的对象 UUID: '{item}'")
    return result


@router.post(
    "/documents/upload",
    response_model=ApiResponse[KnowledgeDocumentOut],
    summary="上传 MD/TXT/DOCX/PDF 文档至知识库并异步按阅读顺序解析向量化",
)
async def upload_document(
    db: DbSession,
    user: CurrentUser,
    file: Annotated[UploadFile, File(description="待上传文档（支持 .md / .txt / .docx / .pdf，最大 30MB）")],
    title: Annotated[str | None, Form()] = None,
    doc_type: Annotated[DocType, Form()] = "prd",
    tags: Annotated[str | None, Form(description="逗号分隔或 JSON 数组字符串")] = None,
    object_ids: Annotated[str | None, Form(description="挂载的本体对象 UUID，逗号分隔或 JSON 数组")] = None,
    relation: Annotated[DocLinkRelation, Form()] = "primary",
    chunk_size: Annotated[int, Form(ge=200, le=4000)] = 800,
    chunk_overlap: Annotated[int, Form(ge=0, le=800)] = 120,
):
    content_bytes = await file.read()
    doc = await knowledge_service.upload_document(
        db,
        user.tenant_id,
        user.id,
        filename=file.filename or "untitled.txt",
        content_bytes=content_bytes,
        content_type=file.content_type,
        title=title,
        doc_type=doc_type,
        tags=_parse_str_list(tags),
        object_ids=_parse_uuid_list(object_ids),
        relation=relation,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
    )
    return ok(doc)


@router.post(
    "/documents/markdown",
    response_model=ApiResponse[KnowledgeDocumentOut],
    summary="在线创建结构化 Markdown 知识文档并异步解析向量化",
)
async def create_markdown_document(
    body: MarkdownDocumentCreate,
    db: DbSession,
    user: CurrentUser,
):
    doc = await knowledge_service.create_markdown_document(
        db,
        user.tenant_id,
        user.id,
        body,
    )
    return ok(doc)


@router.get(
    "/documents",
    response_model=ApiResponse[PageData[KnowledgeDocumentOut]],
    summary="分页查询租户知识文档列表（支持按分类/状态/挂载对象/关键词过滤）",
)
async def list_documents(
    db: DbSession,
    user: CurrentUser,
    doc_type: DocType | None = None,
    status: DocStatus | None = None,
    object_id: uuid.UUID | None = None,
    keyword: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    items, total = await knowledge_service.list_documents(
        db,
        user.tenant_id,
        doc_type=doc_type,
        status=status,
        object_id=object_id,
        keyword=keyword,
        page=page,
        page_size=page_size,
    )
    return ok(PageData(items=items, total=total, page=page, page_size=page_size))


@router.get(
    "/documents/{doc_id}",
    response_model=ApiResponse[KnowledgeDocumentOut],
    summary="获取知识文档详情（含归档 Markdown 正文与挂载对象清单）",
)
async def get_document(
    doc_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
):
    doc = await knowledge_service.get_document(db, user.tenant_id, doc_id)
    return ok(doc)


@router.patch(
    "/documents/{doc_id}",
    response_model=ApiResponse[KnowledgeDocumentOut],
    summary="更新知识文档元数据或在线 Markdown 正文",
)
async def update_document(
    doc_id: uuid.UUID,
    body: KnowledgeDocumentUpdate,
    db: DbSession,
    user: CurrentUser,
):
    doc = await knowledge_service.update_document(db, user.tenant_id, doc_id, body)
    return ok(doc)


@router.delete(
    "/documents/{doc_id}",
    response_model=ApiResponse[None],
    summary="删除知识文档及其全部分块向量、挂载记录与存储原件",
)
async def delete_document(
    doc_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
):
    await knowledge_service.delete_document(db, user.tenant_id, doc_id)
    return ok()


@router.get(
    "/documents/{doc_id}/chunks",
    response_model=ApiResponse[PageData[KnowledgeChunkOut]],
    summary="按真实阅读顺序分页预览文档解析分块及章节面包屑",
)
async def list_document_chunks(
    doc_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
):
    items, total = await knowledge_service.list_chunks(
        db,
        user.tenant_id,
        doc_id,
        page=page,
        page_size=page_size,
    )
    return ok(
        PageData(
            items=[KnowledgeChunkOut.model_validate(c) for c in items],
            total=total,
            page=page,
            page_size=page_size,
        )
    )


@router.post(
    "/documents/{doc_id}/reparse",
    response_model=ApiResponse[KnowledgeDocumentOut],
    summary="重新触发文档阅读顺序解析与向量化",
)
async def reparse_document(
    doc_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
):
    doc = await knowledge_service.reparse_document(db, user.tenant_id, doc_id)
    return ok(doc)


@router.post(
    "/documents/{doc_id}/links",
    response_model=ApiResponse[KnowledgeDocumentOut],
    summary="将知识文档挂载到一个或多个本体对象实例（产品/版本/需求等）",
)
async def bind_document_links(
    doc_id: uuid.UUID,
    body: DocumentLinksBindRequest,
    db: DbSession,
    user: CurrentUser,
):
    doc = await knowledge_service.bind_document_links(
        db,
        user.tenant_id,
        doc_id,
        body.object_ids,
        relation=body.relation,
    )
    return ok(doc)


@router.delete(
    "/documents/{doc_id}/links/{object_id}",
    response_model=ApiResponse[KnowledgeDocumentOut],
    summary="解绑知识文档与指定本体对象实例的挂载关系",
)
async def unbind_document_link(
    doc_id: uuid.UUID,
    object_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
):
    doc = await knowledge_service.unbind_document_link(
        db,
        user.tenant_id,
        doc_id,
        object_id,
    )
    return ok(doc)


@router.post(
    "/search",
    response_model=ApiResponse[KnowledgeSearchOut],
    summary="知识库语义检索（支持 JWT 或持 knowledge:read 的 X-API-Key，支持图谱范围隔离召回）",
)
async def search_knowledge(
    body: KnowledgeSearchRequest,
    db: DbSession,
    principal: KnowledgeReadPrincipal,
):
    res = await knowledge_service.search_knowledge(db, principal.tenant_id, body)
    return ok(res)
