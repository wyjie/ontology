"""
多租户知识库核心业务逻辑：
- 文档上传（OSS / 本地兜底）与在线 Markdown 文档管理
- 支持内置阅读顺序解析器（MD / TXT 开箱即用）或派发至外部文档解析服务（DOCX / PDF）
- 双版本分块落库并后台批量调用 Embedding 模型向量化
- 本体对象多对多挂载与解绑
- pgvector 语义召回 + 可选本体 1~3 跳图谱作用域知识检索
"""
import asyncio
import hashlib
import logging
import mimetypes
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import and_, case, delete, exists, func, literal, or_, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from core.db import SessionLocal
from core.embedding import embed_text, embed_texts
from core.exceptions import BadRequestError, NotFoundError
from core.observability import trace_retrieval_span
from core.query_rewrite import rewrite_search_query
from core.rerank import rerank_documents
from core.storage import get_storage
from core.text_chunker import decode_text_bytes, parse_and_chunk_text
from core.tracing import get_trace_id
from models.knowledge import KnowledgeChunk, KnowledgeDocument, KnowledgeDocumentLink
from models.ontology import ObjectType, OntologyObject
from schemas.knowledge import (
    DocLinkRelation,
    DocType,
    DocumentLinkOut,
    DocumentParsedCallbackRequest,
    KnowledgeDocumentOut,
    KnowledgeDocumentUpdate,
    KnowledgeSearchHitOut,
    KnowledgeSearchOut,
    KnowledgeSearchRequest,
    MarkdownDocumentCreate,
    ParsedChunkIn,
)
from services.ontology_search_service import (
    _expand_multi_root_subgraph,
    apply_pgvector_iterative_scan,
)

logger = logging.getLogger(__name__)

_ALLOWED_EXTS: dict[str, str] = {
    "md": "md",
    "markdown": "md",
    "txt": "txt",
    "docx": "docx",
    "pdf": "pdf",
}
_BUILTIN_TEXT_EXTS: set[str] = {"md", "txt"}
_MAX_UPLOAD_BYTES = 30 * 1024 * 1024  # 30 MB
_MAX_EMBED_CHARS = 6000
_BACKGROUND_TASKS: set[asyncio.Task[Any]] = set()


def _spawn_bg_task(coro: Any) -> asyncio.Task[Any]:
    task = asyncio.create_task(coro)
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)
    return task


def _normalize_tags(tags: list[str] | None) -> list[str]:
    if not tags:
        return []
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in tags:
        val = raw.strip()
        if val and val not in seen:
            seen.add(val)
            cleaned.append(val)
    return cleaned


def _resolve_object_label(obj: OntologyObject, obj_type: ObjectType | None) -> str:
    if obj.title and obj.title.strip():
        return obj.title.strip()
    props = obj.properties or {}
    if obj_type and obj_type.title_field:
        val = props.get(obj_type.title_field)
        if val is not None and str(val).strip():
            return str(val).strip()
    for fallback_key in ("title", "name", "code"):
        val = props.get(fallback_key)
        if val is not None and str(val).strip():
            return str(val).strip()
    return obj.external_id or str(obj.id)[:8]


async def _validate_tenant_object_ids(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    object_ids: list[uuid.UUID],
) -> list[uuid.UUID]:
    deduped = list(dict.fromkeys(object_ids))
    if not deduped:
        return []
    found = set(
        await db.scalars(
            select(OntologyObject.id).where(
                OntologyObject.tenant_id == tenant_id,
                OntologyObject.id.in_(deduped),
            )
        )
    )
    missing = [str(oid) for oid in deduped if oid not in found]
    if missing:
        raise NotFoundError(f"部分待挂载的本体对象不存在或不属于当前租户: {', '.join(missing[:5])}")
    return deduped


async def _attach_document_links_bulk(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    docs: list[KnowledgeDocument],
    *,
    include_raw_markdown: bool = False,
) -> list[KnowledgeDocumentOut]:
    if not docs:
        return []

    doc_ids = [d.id for d in docs]
    rows = (
        await db.execute(
            select(
                KnowledgeDocumentLink,
                OntologyObject,
                ObjectType,
            )
            .join(
                OntologyObject,
                OntologyObject.id == KnowledgeDocumentLink.object_id,
            )
            .join(
                ObjectType,
                ObjectType.id == OntologyObject.object_type_id,
            )
            .where(
                KnowledgeDocumentLink.tenant_id == tenant_id,
                KnowledgeDocumentLink.document_id.in_(doc_ids),
            )
            .order_by(KnowledgeDocumentLink.created_at.asc())
        )
    ).all()

    links_by_doc: dict[uuid.UUID, list[DocumentLinkOut]] = {did: [] for did in doc_ids}
    for link, obj, obj_type in rows:
        links_by_doc[link.document_id].append(
            DocumentLinkOut(
                object_id=link.object_id,
                relation=link.relation,
                object_type_code=obj_type.code,
                object_type_name=obj_type.name,
                object_label=_resolve_object_label(obj, obj_type),
                created_at=link.created_at,
            )
        )

    results: list[KnowledgeDocumentOut] = []
    for doc in docs:
        doc_links = links_by_doc.get(doc.id, [])
        out = KnowledgeDocumentOut.model_validate(doc)
        if not include_raw_markdown:
            out.raw_markdown = None
        out.links = doc_links
        out.linked_object_ids = [item.object_id for item in doc_links]
        results.append(out)
    return results


async def _parse_inline_text_document(
    db: AsyncSession,
    doc: KnowledgeDocument,
) -> KnowledgeDocument:
    """当未配置外部文档解析服务（DOC_PARSER_BASE_URL）时，使用内置阅读顺序解析器直接切分 MD / TXT"""
    if doc.file_ext not in _BUILTIN_TEXT_EXTS:
        doc.status = "failed"
        doc.error_message = (
            f"当前未配置外部文档解析服务 (DOC_PARSER_BASE_URL)，暂无法解析 .{doc.file_ext} 文件；"
            "内置解析器直接支持 MD / TXT 文档，如需解析 DOCX / PDF 请配置外部解析服务后重新解析。"
        )
        await db.commit()
        await db.refresh(doc)
        return doc

    job_id = f"builtin-{uuid.uuid4().hex[:12]}"
    doc.parse_job_id = job_id
    doc.status = "parsing"
    doc.error_message = None
    await db.commit()
    await db.refresh(doc)

    chunk_cfg = doc.chunk_config or {"chunk_size": 800, "chunk_overlap": 120}
    chunk_size = int(chunk_cfg.get("chunk_size", 800))
    chunk_overlap = int(chunk_cfg.get("chunk_overlap", 120))

    try:
        if doc.source_type == "markdown" and doc.raw_markdown is not None:
            raw_text = doc.raw_markdown
        elif doc.storage_key:
            raw_bytes = await get_storage().get_bytes(doc.storage_key)
            raw_text = decode_text_bytes(raw_bytes)
        else:
            raise ValueError("文档缺少可解析的文本内容或存储键")

        raw_chunks, canonical_md = parse_and_chunk_text(
            raw_text,
            file_ext=doc.file_ext,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            doc_title=doc.title,
        )
        callback_body = DocumentParsedCallbackRequest(
            job_id=job_id,
            status="parsed",
            raw_markdown=canonical_md,
            chunks=[ParsedChunkIn(**item) for item in raw_chunks],
        )
    except Exception as exc:
        logger.exception("Built-in text parser failed for doc=%s", doc.id)
        callback_body = DocumentParsedCallbackRequest(
            job_id=job_id,
            status="failed",
            error_message=f"内置解析器解析失败: {str(exc)[:500]}",
        )

    doc, need_embed, target_version = await handle_parse_callback(
        db,
        doc.tenant_id,
        doc.id,
        callback_body,
    )
    if need_embed:
        _spawn_bg_task(embed_document_chunks(doc.tenant_id, doc.id, target_version))
    return doc


async def enqueue_parse_job(
    db: AsyncSession,
    doc: KnowledgeDocument,
) -> KnowledgeDocument:
    """提交文档解析任务：配置了 DOC_PARSER_BASE_URL 时派发给外部解析服务，否则使用内置解析器处理 MD / TXT"""
    parser_base = settings.doc_parser_base_url.strip().rstrip("/")
    if not parser_base:
        return await _parse_inline_text_document(db, doc)

    chunk_cfg = doc.chunk_config or {"chunk_size": 800, "chunk_overlap": 120}
    payload: dict[str, Any] = {
        "tenant_id": str(doc.tenant_id),
        "document_id": str(doc.id),
        "title": doc.title,
        "file_name": doc.file_name,
        "file_ext": doc.file_ext,
        "source_type": doc.source_type,
        "storage_backend": doc.storage_backend,
        "storage_key": doc.storage_key,
        # 已有 storage_key 时严禁将大体积 raw_markdown 写入外部队列，防止内存膨胀
        "raw_markdown": None if doc.storage_key else (doc.raw_markdown if doc.source_type == "markdown" else None),
        "chunk_size": int(chunk_cfg.get("chunk_size", 800)),
        "chunk_overlap": int(chunk_cfg.get("chunk_overlap", 120)),
    }
    headers: dict[str, str] = {}
    if settings.internal_service_token.strip():
        headers["X-Internal-Token"] = settings.internal_service_token.strip()
    trace_id = get_trace_id()
    if trace_id:
        headers["X-Trace-Id"] = trace_id

    url = f"{parser_base}/internal/parse-jobs"
    try:
        async with httpx.AsyncClient(timeout=15.0, trust_env=False) as cli:
            resp = await cli.post(url, json=payload, headers=headers)
        if resp.status_code >= 400:
            err_msg = f"外部文档解析服务拒收任务 (HTTP {resp.status_code}): {resp.text[:300]}"
            logger.error(err_msg)
            doc.status = "failed"
            doc.error_message = err_msg
        else:
            body = resp.json()
            data = body.get("data") if isinstance(body, dict) and "data" in body else body
            job_id = data.get("job_id") if isinstance(data, dict) else None
            doc.parse_job_id = str(job_id) if job_id else None
            doc.status = "queued"
            doc.error_message = None
    except Exception as exc:
        err_msg = f"无法连接文档解析服务 ({parser_base}): {exc}"
        logger.error(err_msg)
        doc.status = "failed"
        doc.error_message = err_msg

    await db.commit()
    await db.refresh(doc)
    return doc


# ---------------------------------------------------------------------------
# 文档上传 / 在线新建 / 查询 / 更新 / 删除 / 重解析
# ---------------------------------------------------------------------------


async def upload_document(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID | None,
    *,
    filename: str,
    content_bytes: bytes,
    content_type: str | None = None,
    title: str | None = None,
    doc_type: DocType = "prd",
    tags: list[str] | None = None,
    object_ids: list[uuid.UUID] | None = None,
    relation: DocLinkRelation = "primary",
    chunk_size: int = 800,
    chunk_overlap: int = 120,
) -> KnowledgeDocumentOut:
    if not content_bytes:
        raise BadRequestError("上传文件不能为空")
    if len(content_bytes) > _MAX_UPLOAD_BYTES:
        raise BadRequestError("单文件大小不能超过 30MB")
    if chunk_overlap >= chunk_size:
        raise BadRequestError("chunk_overlap 必须小于 chunk_size")

    safe_name = Path(filename or "document.txt").name.strip() or "document.txt"
    raw_ext = Path(safe_name).suffix.lstrip(".").lower()
    if raw_ext not in _ALLOWED_EXTS:
        raise BadRequestError(
            f"不支持的文件格式 '.{raw_ext or 'unknown'}'，目前支持：MD / TXT / DOCX / PDF"
        )
    file_ext = _ALLOWED_EXTS[raw_ext]
    if file_ext not in _BUILTIN_TEXT_EXTS and not settings.doc_parser_base_url.strip():
        raise BadRequestError(
            f"当前未配置外部文档解析服务 (DOC_PARSER_BASE_URL)，暂不支持上传 '.{file_ext}'；"
            "内置解析器直接支持 MD / TXT 文档，如需解析 DOCX / PDF 请配置外部解析服务"
        )

    valid_obj_ids = await _validate_tenant_object_ids(db, tenant_id, object_ids or [])
    resolved_title = (title or Path(safe_name).stem).strip()[:255] or safe_name
    mime = content_type or mimetypes.guess_type(safe_name)[0] or "application/octet-stream"
    sha256_hex = hashlib.sha256(content_bytes).hexdigest()

    doc_id = uuid.uuid4()
    storage = get_storage()
    storage_key = storage.build_key(str(tenant_id), str(doc_id), safe_name)
    await storage.put_bytes(storage_key, content_bytes, content_type=mime)

    doc = KnowledgeDocument(
        id=doc_id,
        tenant_id=tenant_id,
        title=resolved_title,
        doc_type=doc_type,
        source_type="upload",
        file_name=safe_name,
        file_ext=file_ext,
        file_size=len(content_bytes),
        mime_type=mime,
        content_sha256=sha256_hex,
        storage_backend=storage.backend_name,
        storage_key=storage_key,
        raw_markdown=None,
        status="queued",
        chunk_count=0,
        tags=_normalize_tags(tags),
        chunk_config={"chunk_size": chunk_size, "chunk_overlap": chunk_overlap},
        created_by=user_id,
    )
    db.add(doc)
    for oid in valid_obj_ids:
        db.add(
            KnowledgeDocumentLink(
                tenant_id=tenant_id,
                document_id=doc_id,
                object_id=oid,
                relation=relation,
            )
        )
    await db.commit()
    await db.refresh(doc)

    doc = await enqueue_parse_job(db, doc)
    enriched = await _attach_document_links_bulk(db, tenant_id, [doc], include_raw_markdown=False)
    return enriched[0]


async def create_markdown_document(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID | None,
    data: MarkdownDocumentCreate,
) -> KnowledgeDocumentOut:
    valid_obj_ids = await _validate_tenant_object_ids(db, tenant_id, data.object_ids)
    raw_bytes = data.content.encode("utf-8")
    sha256_hex = hashlib.sha256(raw_bytes).hexdigest()

    doc_id = uuid.uuid4()
    safe_file_name = f"{data.title.strip()[:80]}.md".replace("/", "_").replace("\\", "_")
    storage = get_storage()
    storage_key = storage.build_key(str(tenant_id), str(doc_id), safe_file_name)
    await storage.put_bytes(storage_key, raw_bytes, content_type="text/markdown; charset=utf-8")

    doc = KnowledgeDocument(
        id=doc_id,
        tenant_id=tenant_id,
        title=data.title.strip(),
        doc_type=data.doc_type,
        source_type="markdown",
        file_name=safe_file_name,
        file_ext="md",
        file_size=len(raw_bytes),
        mime_type="text/markdown",
        content_sha256=sha256_hex,
        storage_backend=storage.backend_name,
        storage_key=storage_key,
        raw_markdown=data.content,
        status="queued",
        chunk_count=0,
        tags=_normalize_tags(data.tags),
        chunk_config={"chunk_size": data.chunk_size, "chunk_overlap": data.chunk_overlap},
        created_by=user_id,
    )
    db.add(doc)
    for oid in valid_obj_ids:
        db.add(
            KnowledgeDocumentLink(
                tenant_id=tenant_id,
                document_id=doc_id,
                object_id=oid,
                relation=data.relation,
            )
        )
    await db.commit()
    await db.refresh(doc)

    doc = await enqueue_parse_job(db, doc)
    enriched = await _attach_document_links_bulk(db, tenant_id, [doc], include_raw_markdown=True)
    return enriched[0]


async def _get_doc_orm(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    doc_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> KnowledgeDocument:
    stmt = select(KnowledgeDocument).where(
        KnowledgeDocument.tenant_id == tenant_id,
        KnowledgeDocument.id == doc_id,
    )
    if for_update:
        stmt = stmt.with_for_update()
    doc: KnowledgeDocument | None = await db.scalar(stmt)
    if doc is None:
        raise NotFoundError("知识文档不存在")
    return doc


async def list_documents(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    *,
    doc_type: str | None = None,
    status: str | None = None,
    object_id: uuid.UUID | None = None,
    keyword: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[KnowledgeDocumentOut], int]:
    conditions: list[Any] = [KnowledgeDocument.tenant_id == tenant_id]
    if doc_type:
        conditions.append(KnowledgeDocument.doc_type == doc_type)
    if status:
        conditions.append(KnowledgeDocument.status == status)
    if keyword and keyword.strip():
        kw = f"%{keyword.strip()}%"
        conditions.append(
            or_(
                KnowledgeDocument.title.ilike(kw),
                KnowledgeDocument.file_name.ilike(kw),
            )
        )
    if object_id is not None:
        linked_subq = select(KnowledgeDocumentLink.document_id).where(
            KnowledgeDocumentLink.tenant_id == tenant_id,
            KnowledgeDocumentLink.object_id == object_id,
        )
        conditions.append(KnowledgeDocument.id.in_(linked_subq))

    total = int(
        (await db.scalar(select(func.count(KnowledgeDocument.id)).where(*conditions))) or 0
    )
    docs = list(
        await db.scalars(
            select(KnowledgeDocument)
            .where(*conditions)
            .order_by(KnowledgeDocument.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    items = await _attach_document_links_bulk(db, tenant_id, docs, include_raw_markdown=False)
    return items, total


async def get_document(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    doc_id: uuid.UUID,
) -> KnowledgeDocumentOut:
    doc = await _get_doc_orm(db, tenant_id, doc_id)
    enriched = await _attach_document_links_bulk(db, tenant_id, [doc], include_raw_markdown=True)
    return enriched[0]


async def update_document(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    doc_id: uuid.UUID,
    data: KnowledgeDocumentUpdate,
) -> KnowledgeDocumentOut:
    doc = await _get_doc_orm(db, tenant_id, doc_id)
    updates = data.model_dump(exclude_unset=True)
    need_reparse = False

    if "title" in updates and data.title is not None:
        doc.title = data.title.strip()
    if "doc_type" in updates and data.doc_type is not None:
        doc.doc_type = data.doc_type
    if "tags" in updates and data.tags is not None:
        doc.tags = _normalize_tags(data.tags)

    if "chunk_size" in updates or "chunk_overlap" in updates:
        cfg = dict(doc.chunk_config or {"chunk_size": 800, "chunk_overlap": 120})
        if data.chunk_size is not None:
            cfg["chunk_size"] = data.chunk_size
        if data.chunk_overlap is not None:
            cfg["chunk_overlap"] = data.chunk_overlap
        if cfg["chunk_overlap"] >= cfg["chunk_size"]:
            raise BadRequestError("chunk_overlap 必须小于 chunk_size")
        doc.chunk_config = cfg
        need_reparse = True

    if "raw_markdown" in updates and data.raw_markdown is not None:
        if doc.source_type != "markdown":
            raise BadRequestError("仅在线创建的 Markdown 文档支持直接编辑正文，上传文件请重新上传")
        doc.raw_markdown = data.raw_markdown
        raw_bytes = data.raw_markdown.encode("utf-8")
        doc.file_size = len(raw_bytes)
        doc.content_sha256 = hashlib.sha256(raw_bytes).hexdigest()
        if doc.storage_key:
            storage = get_storage()
            await storage.put_bytes(
                doc.storage_key,
                raw_bytes,
                content_type="text/markdown; charset=utf-8",
            )
        need_reparse = True

    await db.commit()
    await db.refresh(doc)

    if need_reparse:
        doc = await enqueue_parse_job(db, doc)

    enriched = await _attach_document_links_bulk(db, tenant_id, [doc], include_raw_markdown=True)
    return enriched[0]


async def delete_document(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    doc_id: uuid.UUID,
) -> None:
    doc = await _get_doc_orm(db, tenant_id, doc_id)
    storage_key = doc.storage_key
    storage_backend = doc.storage_backend

    await db.delete(doc)
    await db.commit()

    if storage_key:
        try:
            storage = get_storage()
            if storage.backend_name == storage_backend:
                await storage.delete_object(storage_key)
        except Exception:
            logger.warning("Failed to delete storage object %s", storage_key, exc_info=True)


async def reparse_document(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    doc_id: uuid.UUID,
) -> KnowledgeDocumentOut:
    doc = await _get_doc_orm(db, tenant_id, doc_id)
    doc.status = "queued"
    doc.error_message = None
    await db.commit()
    await db.refresh(doc)
    doc = await enqueue_parse_job(db, doc)
    enriched = await _attach_document_links_bulk(db, tenant_id, [doc], include_raw_markdown=True)
    return enriched[0]


async def list_chunks(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    doc_id: uuid.UUID,
    *,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[KnowledgeChunk], int]:
    doc = await _get_doc_orm(db, tenant_id, doc_id)
    display_version = doc.active_version if doc.active_version > 0 else max(doc.latest_version, 1)
    conditions = [
        KnowledgeChunk.tenant_id == tenant_id,
        KnowledgeChunk.document_id == doc_id,
        KnowledgeChunk.chunk_version == display_version,
    ]
    total = int(
        (await db.scalar(select(func.count(KnowledgeChunk.id)).where(*conditions))) or 0
    )
    chunks = list(
        await db.scalars(
            select(KnowledgeChunk)
            .where(*conditions)
            .order_by(KnowledgeChunk.chunk_index.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    return chunks, total


# ---------------------------------------------------------------------------
# 本体对象挂载 / 解绑
# ---------------------------------------------------------------------------


async def bind_document_links(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    doc_id: uuid.UUID,
    object_ids: list[uuid.UUID],
    relation: DocLinkRelation = "primary",
) -> KnowledgeDocumentOut:
    doc = await _get_doc_orm(db, tenant_id, doc_id)
    valid_ids = await _validate_tenant_object_ids(db, tenant_id, object_ids)

    existing_rows = list(
        await db.scalars(
            select(KnowledgeDocumentLink).where(
                KnowledgeDocumentLink.tenant_id == tenant_id,
                KnowledgeDocumentLink.document_id == doc_id,
                KnowledgeDocumentLink.object_id.in_(valid_ids),
            )
        )
    )
    existing_map = {row.object_id: row for row in existing_rows}

    for oid in valid_ids:
        if oid in existing_map:
            existing_map[oid].relation = relation
        else:
            db.add(
                KnowledgeDocumentLink(
                    tenant_id=tenant_id,
                    document_id=doc_id,
                    object_id=oid,
                    relation=relation,
                )
            )
    await db.commit()
    enriched = await _attach_document_links_bulk(db, tenant_id, [doc], include_raw_markdown=False)
    return enriched[0]


async def unbind_document_link(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    doc_id: uuid.UUID,
    object_id: uuid.UUID,
) -> KnowledgeDocumentOut:
    doc = await _get_doc_orm(db, tenant_id, doc_id)
    await db.execute(
        delete(KnowledgeDocumentLink).where(
            KnowledgeDocumentLink.tenant_id == tenant_id,
            KnowledgeDocumentLink.document_id == doc_id,
            KnowledgeDocumentLink.object_id == object_id,
        )
    )
    await db.commit()
    enriched = await _attach_document_links_bulk(db, tenant_id, [doc], include_raw_markdown=False)
    return enriched[0]


# ---------------------------------------------------------------------------
# 文档解析回调落库 & 后台批量向量化
# ---------------------------------------------------------------------------


async def handle_parse_callback(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    doc_id: uuid.UUID,
    body: DocumentParsedCallbackRequest,
) -> tuple[KnowledgeDocument, bool, int | None]:
    """
    零停机双版本文档解析回调处理：
    1. SELECT ... FOR UPDATE 锁住文档行，校验 job_id 防旧任务乱序回调覆盖新版本
    2. status == 'parsed' 时不删除当前 active_version 的在线分块，而是写入新版本 target_version = max(latest, active) + 1
    3. 新版本向量化全部完成后由 embed_document_chunks 原子切换 active_version，期间在线检索 0 真空期
    """
    doc = await _get_doc_orm(db, tenant_id, doc_id, for_update=True)

    # 乱序回调保护：若回调携带的 job_id 与当前最新任务不符，直接忽略
    if body.job_id and doc.parse_job_id and body.job_id != doc.parse_job_id:
        logger.warning(
            "Ignoring stale parse callback for doc=%s: callback_job=%s current_job=%s",
            doc_id,
            body.job_id,
            doc.parse_job_id,
        )
        return doc, False, None

    if body.job_id and not doc.parse_job_id:
        doc.parse_job_id = body.job_id

    if body.status == "parsing":
        doc.status = "parsing"
        doc.error_message = None
        await db.commit()
        await db.refresh(doc)
        return doc, False, None

    if body.status == "failed":
        # 保留现有 active_version 不被清空，使历史生效版本仍可继续检索
        doc.status = "failed"
        doc.error_message = (body.error_message or "文档解析失败")[:2000]
        await db.commit()
        await db.refresh(doc)
        return doc, False, None

    # status == "parsed" -> 分配新版本号，不删旧 active_version 分块
    target_version = max(int(doc.latest_version or 0), int(doc.active_version or 0)) + 1
    await db.execute(
        delete(KnowledgeChunk).where(
            KnowledgeChunk.tenant_id == tenant_id,
            KnowledgeChunk.document_id == doc_id,
            KnowledgeChunk.chunk_version == target_version,
        )
    )

    sorted_chunks = sorted(body.chunks, key=lambda c: c.chunk_index)
    valid_count = 0
    for ch in sorted_chunks:
        text_val = ch.content.strip()
        if not text_val:
            continue
        db.add(
            KnowledgeChunk(
                tenant_id=tenant_id,
                document_id=doc_id,
                chunk_version=target_version,
                chunk_index=valid_count,
                section_title=ch.section_title[:512] if ch.section_title else None,
                page_no=ch.page_no,
                content=text_val,
                char_count=ch.char_count if ch.char_count is not None else len(text_val),
                meta=ch.meta or {},
                embedding=None,
                embedding_status="pending",
            )
        )
        valid_count += 1

    if body.raw_markdown is not None:
        doc.raw_markdown = body.raw_markdown
    doc.latest_version = target_version
    doc.error_message = None

    if valid_count == 0:
        doc.active_version = target_version
        doc.chunk_count = 0
        doc.status = "ready"
        await db.commit()
        await db.refresh(doc)
        return doc, False, target_version

    # 若尚无历史生效版本，提前更新 chunk_count 便于前端显示；否则待原子切换时同步更新
    if doc.active_version == 0:
        doc.chunk_count = valid_count
    doc.status = "embedding"
    await db.commit()
    await db.refresh(doc)
    return doc, True, target_version


async def embed_document_chunks(
    tenant_id: uuid.UUID,
    doc_id: uuid.UUID,
    target_version: int | None = None,
) -> bool:
    """
    独立后台任务：为文档指定 chunk_version 的分块批量生成 1024 维向量并落库，
    全部成功后在单事务内原子切换 KnowledgeDocument.active_version = target_version。
    严格不在持数据库连接期间发外部 HTTP 请求。
    """
    chunk_snapshots: list[tuple[uuid.UUID, str]] = []
    async with SessionLocal() as db:
        if target_version is None:
            doc_ver = await db.scalar(
                select(KnowledgeDocument.latest_version).where(
                    KnowledgeDocument.tenant_id == tenant_id,
                    KnowledgeDocument.id == doc_id,
                )
            )
            if doc_ver is None:
                return False
            target_version = int(doc_ver)

        rows = (
            await db.execute(
                select(
                    KnowledgeChunk.id,
                    KnowledgeChunk.section_title,
                    KnowledgeChunk.content,
                )
                .where(
                    KnowledgeChunk.tenant_id == tenant_id,
                    KnowledgeChunk.document_id == doc_id,
                    KnowledgeChunk.chunk_version == target_version,
                )
                .order_by(KnowledgeChunk.chunk_index.asc())
            )
        ).all()
        for cid, sec_title, content in rows:
            embed_input = f"{sec_title}\n\n{content}" if sec_title else content
            chunk_snapshots.append((cid, embed_input[:_MAX_EMBED_CHARS]))

    if not chunk_snapshots:
        async with SessionLocal() as db:
            doc = await db.scalar(
                select(KnowledgeDocument)
                .where(
                    KnowledgeDocument.tenant_id == tenant_id,
                    KnowledgeDocument.id == doc_id,
                )
                .with_for_update()
            )
            if doc is not None and target_version >= int(doc.active_version or 0):
                doc.active_version = target_version
                doc.chunk_count = 0
                doc.status = "ready"
                doc.error_message = None
                await db.commit()
        return True

    try:
        vectors = await embed_texts([text for _, text in chunk_snapshots])
    except Exception as exc:
        logger.exception(
            "Knowledge chunk embedding failed: tenant=%s doc=%s version=%s",
            tenant_id,
            doc_id,
            target_version,
        )
        async with SessionLocal() as db:
            await db.execute(
                update(KnowledgeChunk)
                .where(
                    KnowledgeChunk.tenant_id == tenant_id,
                    KnowledgeChunk.document_id == doc_id,
                    KnowledgeChunk.chunk_version == target_version,
                )
                .values(embedding_status="failed", updated_at=func.now())
            )
            await db.execute(
                update(KnowledgeDocument)
                .where(
                    KnowledgeDocument.tenant_id == tenant_id,
                    KnowledgeDocument.id == doc_id,
                )
                .values(
                    status="failed",
                    error_message=f"分块向量化失败 (v{target_version}): {str(exc)[:500]}",
                    updated_at=func.now(),
                )
            )
            await db.commit()
        return False

    async with SessionLocal() as db:
        for (cid, _), vec in zip(chunk_snapshots, vectors):
            await db.execute(
                update(KnowledgeChunk)
                .where(
                    KnowledgeChunk.tenant_id == tenant_id,
                    KnowledgeChunk.id == cid,
                )
                .values(
                    embedding=vec,
                    embedding_status="ready",
                    updated_at=func.now(),
                )
            )
        doc = await db.scalar(
            select(KnowledgeDocument)
            .where(
                KnowledgeDocument.tenant_id == tenant_id,
                KnowledgeDocument.id == doc_id,
            )
            .with_for_update()
        )
        if doc is not None:
            if target_version >= int(doc.active_version or 0):
                doc.active_version = target_version
                doc.chunk_count = len(chunk_snapshots)
                doc.status = "ready"
                doc.error_message = None
            else:
                logger.info(
                    "Skipping active_version flip for doc=%s: embedded v%d < active v%d",
                    doc_id,
                    target_version,
                    doc.active_version,
                )
        await db.commit()
    return True


async def cleanup_expired_chunk_versions(grace_seconds: int | None = None) -> int:
    """
    延迟清理已淘汰的历史版本分块（chunk_version < active_version 且超过宽限期），
    避免版本切换瞬间误删正在进行的并发检索所引用的旧块。
    """
    grace = (
        settings.chunk_gc_grace_seconds
        if grace_seconds is None
        else max(0, int(grace_seconds))
    )
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=grace)
    stale_doc_exists = exists(
        select(literal(1)).where(
            and_(
                KnowledgeDocument.id == KnowledgeChunk.document_id,
                KnowledgeDocument.active_version > KnowledgeChunk.chunk_version,
            )
        )
    )
    async with SessionLocal() as db:
        result = await db.execute(
            delete(KnowledgeChunk).where(
                stale_doc_exists,
                KnowledgeChunk.created_at <= cutoff,
            )
        )
        await db.commit()
        deleted = int(result.rowcount or 0)
    if deleted > 0:
        logger.info("Garbage-collected %d expired knowledge chunks (grace=%ds)", deleted, grace)
    return deleted


async def chunk_gc_loop(stop_event: asyncio.Event) -> None:
    """后台定期清理已过期旧版本知识分块"""
    interval = max(30.0, float(settings.chunk_gc_grace_seconds) / 2.0)
    logger.info("Knowledge chunk version GC loop started (interval=%.0fs)", interval)
    while not stop_event.is_set():
        try:
            await cleanup_expired_chunk_versions()
        except Exception:
            logger.exception("Knowledge chunk GC iteration failed")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
        except asyncio.TimeoutError:
            pass
    logger.info("Knowledge chunk version GC loop stopped")


# ---------------------------------------------------------------------------
# 知识库双路混合召回（pgvector 语义 + PG 关键词/pg_trgm）+ RRF + 可选 Rerank + 相邻上下文
# ---------------------------------------------------------------------------

_RRF_K = 60
_CODE_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./:-]{1,}")
_CJK_SPAN_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
_CN_STOP_SPLIT_RE = re.compile(
    r"(?:请问|请帮我|帮我|告诉我|查一下|查询|一下|什么是|是什么|有哪些|哪些|怎么|如何|以及|或者|关于|针对|对于|里面|中的|的是|的|了|吗|呢|啊|在|和|与)"
)


def _extract_lexical_tokens(
    raw_query: str,
    extra_keywords: list[str] | None = None,
) -> list[str]:
    """
    中英混排研发词法切词器：
    1. 优先保留显式改写关键词与代码/错误码/接口路径/编号（如 ERR_DUP_409、REQ-2501、/api/refund）
    2. 按常见中文虚词/疑问词切出干净中文短语（2~8 字），长短语补充核心 2-gram 提升中文召回
    """
    tokens: list[str] = []
    seen: set[str] = set()

    def _add(tok: str) -> None:
        cleaned = tok.strip()
        key = cleaned.lower()
        if len(cleaned) >= 2 and key not in seen:
            seen.add(key)
            tokens.append(cleaned)

    for kw in extra_keywords or []:
        _add(kw)

    for m in _CODE_TOKEN_RE.findall(raw_query):
        _add(m)

    for span in _CJK_SPAN_RE.findall(raw_query):
        for seg in _CN_STOP_SPLIT_RE.split(span):
            seg = seg.strip()
            if len(seg) < 2:
                continue
            if len(seg) <= 6:
                _add(seg)
            else:
                # 长中文短语拆出不重叠的 2~4 字核心片，提升子串匹配命中率
                _add(seg[:4])
                for i in range(0, len(seg) - 1, 2):
                    _add(seg[i : i + 2])
                    if len(tokens) >= 12:
                        break

    if not tokens and len(raw_query.strip()) >= 2:
        _add(raw_query.strip()[:32])
    return tokens[:10]


def _stitch_adjacent_texts(parts: list[str]) -> str:
    """按阅读顺序拼接相邻分块，并自动去重分块边界的重叠尾部/头部"""
    non_empty = [p.strip() for p in parts if p and p.strip()]
    if not non_empty:
        return ""
    merged = non_empty[0]
    for nxt in non_empty[1:]:
        max_check = min(220, len(merged), len(nxt))
        overlap_len = 0
        for size in range(max_check, 15, -1):
            if merged.endswith(nxt[:size]):
                overlap_len = size
                break
        if overlap_len > 0:
            merged = merged + nxt[overlap_len:]
        else:
            merged = merged + "\n\n" + nxt
    return merged


async def search_knowledge(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    req: KnowledgeSearchRequest,
    *,
    query_vector: list[float] | None = None,
) -> KnowledgeSearchOut:
    cleaned_query = req.query.strip()
    if not cleaned_query:
        raise BadRequestError("检索词 query 不能为空")

    with trace_retrieval_span(
        "knowledge_hybrid_search",
        input_data={
            "tenant_id": str(tenant_id),
            "query": cleaned_query,
            "search_mode": req.search_mode,
            "rewrite_query": req.rewrite_query,
            "use_rerank": req.use_rerank,
            "neighbor_window": req.neighbor_window,
            "top_k": req.top_k,
        },
        metadata={"iterative_scan": settings.pgvector_iterative_scan},
    ) as span_out:
        res = await _search_knowledge_impl(db, tenant_id, req, cleaned_query, query_vector=query_vector)
        span_out["output"] = {
            "hit_count": len(res.hits),
            "rewritten_query": res.rewritten_query,
            "extracted_keywords": res.extracted_keywords,
            "rerank_applied": res.rerank_applied,
            "top_hits": [
                {
                    "document_title": h.document_title,
                    "section_title": h.section_title,
                    "chunk_index": h.chunk_index,
                    "score": h.score,
                    "channels": h.matched_channels,
                }
                for h in res.hits[:5]
            ],
        }
        return res


async def _search_knowledge_impl(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    req: KnowledgeSearchRequest,
    cleaned_query: str,
    *,
    query_vector: list[float] | None = None,
) -> KnowledgeSearchOut:
    # 1. 可选 Query Rewrite（默认关闭保低延迟；开启后提炼干净语义问句与精准关键词）
    semantic_query = cleaned_query
    rewritten_query: str | None = None
    extracted_keywords: list[str] = []
    if req.rewrite_query:
        rw = await rewrite_search_query(cleaned_query)
        if rw.applied:
            semantic_query = rw.semantic_query
            rewritten_query = rw.semantic_query
            extracted_keywords = rw.keywords

    # 2. 本体对象与 1~3 跳图谱范围解析
    scoped_object_ids: list[uuid.UUID] = []
    candidate_doc_ids: set[uuid.UUID] | None = None

    if req.document_ids:
        candidate_doc_ids = set(req.document_ids)

    if req.object_ids:
        seed_ids = list(dict.fromkeys(req.object_ids))
        if req.expand_depth > 0:
            nodes, _ = await _expand_multi_root_subgraph(
                db,
                tenant_id,
                seed_ids,
                depth=req.expand_depth,
                direction=req.expand_direction,
                link_type_codes=None,
                max_nodes=200,
            )
            scoped_object_ids = [n.id for n in nodes]
            seen_s = set(scoped_object_ids)
            for sid in seed_ids:
                if sid not in seen_s:
                    scoped_object_ids.append(sid)
                    seen_s.add(sid)
        else:
            scoped_object_ids = seed_ids

        linked_doc_ids = set(
            await db.scalars(
                select(KnowledgeDocumentLink.document_id).where(
                    KnowledgeDocumentLink.tenant_id == tenant_id,
                    KnowledgeDocumentLink.object_id.in_(scoped_object_ids),
                )
            )
        )
        if candidate_doc_ids is None:
            candidate_doc_ids = linked_doc_ids
        else:
            candidate_doc_ids = candidate_doc_ids & linked_doc_ids

        if not candidate_doc_ids:
            return KnowledgeSearchOut(
                hits=[],
                search_mode=req.search_mode,
                rewritten_query=rewritten_query,
                extracted_keywords=extracted_keywords,
                scoped_object_ids=scoped_object_ids,
                scoped_document_count=0,
            )

    if candidate_doc_ids is not None and not candidate_doc_ids:
        return KnowledgeSearchOut(
            hits=[],
            search_mode=req.search_mode,
            rewritten_query=rewritten_query,
            extracted_keywords=extracted_keywords,
            scoped_object_ids=scoped_object_ids,
            scoped_document_count=0,
        )

    # 双版本零停机检索：只读取各文档已生效的 active_version 分块，即使新版本正在重解析/向量化也 0 真空期
    base_conditions: list[Any] = [
        KnowledgeChunk.tenant_id == tenant_id,
        KnowledgeDocument.tenant_id == tenant_id,
        KnowledgeDocument.active_version > 0,
        KnowledgeChunk.chunk_version == KnowledgeDocument.active_version,
    ]
    if candidate_doc_ids is not None:
        base_conditions.append(KnowledgeChunk.document_id.in_(list(candidate_doc_ids)))
    if req.doc_types:
        base_conditions.append(KnowledgeDocument.doc_type.in_(req.doc_types))

    eff_min_vector = (
        req.min_vector_score if req.min_vector_score is not None else req.min_score
    )
    eff_min_keyword = (
        req.min_keyword_score if req.min_keyword_score is not None else req.min_score
    )

    candidate_limit = max(req.top_k * 3, 24)
    chunk_map: dict[uuid.UUID, tuple[KnowledgeChunk, KnowledgeDocument]] = {}
    vector_ranks: dict[uuid.UUID, tuple[int, float]] = {}
    keyword_ranks: dict[uuid.UUID, tuple[int, float]] = {}

    # 3. 路 1：pgvector 稠密语义向量召回（启用 HNSW 迭代扫描防多租户召回坍塌）
    if req.search_mode in ("hybrid", "vector"):
        vec = query_vector if query_vector is not None else await embed_text(semantic_query)
        await apply_pgvector_iterative_scan(db)
        distance_expr = KnowledgeChunk.embedding.cosine_distance(vec)
        vec_conditions = [*base_conditions, KnowledgeChunk.embedding.is_not(None)]
        if req.search_mode == "vector" and eff_min_vector > 0:
            vec_conditions.append(distance_expr <= (1.0 - eff_min_vector))

        vec_stmt = (
            select(KnowledgeChunk, KnowledgeDocument, distance_expr.label("distance"))
            .join(KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.document_id)
            .where(*vec_conditions)
            .order_by(distance_expr.asc())
            .limit(candidate_limit)
        )
        vec_rows = (await db.execute(vec_stmt)).all()
        for rank_idx, (chunk, doc, dist) in enumerate(vec_rows, start=1):
            sim = max(0.0, min(1.0, round(1.0 - float(dist), 4)))
            chunk_map[chunk.id] = (chunk, doc)
            vector_ranks[chunk.id] = (rank_idx, sim)

    # 4. 路 2：PostgreSQL 关键词 + pg_trgm 词法召回
    lexical_tokens = _extract_lexical_tokens(cleaned_query, extracted_keywords)
    if not extracted_keywords:
        extracted_keywords = lexical_tokens

    if req.search_mode in ("hybrid", "keyword") and lexical_tokens:
        trgm_query = " ".join(lexical_tokens[:5])[:120]
        section_non_null = func.coalesce(KnowledgeChunk.section_title, "")
        trgm_content = func.word_similarity(trgm_query, KnowledgeChunk.content)
        trgm_section = func.word_similarity(trgm_query, section_non_null)
        trgm_best = func.greatest(trgm_content, trgm_section)

        token_match_filters: list[Any] = []
        token_score_terms: list[Any] = []
        for tok in lexical_tokens:
            like_pattern = f"%{tok}%"
            content_hit = KnowledgeChunk.content.ilike(like_pattern)
            section_hit = KnowledgeChunk.section_title.ilike(like_pattern)
            token_match_filters.append(content_hit)
            token_match_filters.append(section_hit)
            # 命中正文计 1.0，命中章节标题额外加 0.5 权重
            token_score_terms.append(case((content_hit, 1.0), else_=0.0))
            token_score_terms.append(case((section_hit, 0.5), else_=0.0))

        token_sum_expr = token_score_terms[0]
        for term in token_score_terms[1:]:
            token_sum_expr = token_sum_expr + term
        max_possible = max(1.0, len(lexical_tokens) * 1.2)
        normalized_token_score = func.least(1.0, token_sum_expr / literal(max_possible))
        # 综合词法得分：70% 精确词命中 + 30% pg_trgm 模糊词相似度
        kw_score_expr = (normalized_token_score * 0.7 + trgm_best * 0.3).label("kw_score")

        kw_conditions = [
            *base_conditions,
            or_(
                *token_match_filters,
                trgm_content >= 0.22,
                trgm_section >= 0.28,
            ),
        ]
        kw_stmt = (
            select(KnowledgeChunk, KnowledgeDocument, kw_score_expr)
            .join(KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.document_id)
            .where(*kw_conditions)
            .order_by(kw_score_expr.desc())
            .limit(candidate_limit)
        )
        kw_rows = (await db.execute(kw_stmt)).all()
        for rank_idx, (chunk, doc, kw_raw) in enumerate(kw_rows, start=1):
            kw_val = max(0.0, min(1.0, round(float(kw_raw or 0.0), 4)))
            if req.search_mode == "keyword" and eff_min_keyword > 0 and kw_val < eff_min_keyword:
                continue
            chunk_map[chunk.id] = (chunk, doc)
            keyword_ranks[chunk.id] = (rank_idx, kw_val)

    if not chunk_map:
        return KnowledgeSearchOut(
            hits=[],
            search_mode=req.search_mode,
            rewritten_query=rewritten_query,
            extracted_keywords=extracted_keywords,
            scoped_object_ids=scoped_object_ids,
            scoped_document_count=len(candidate_doc_ids) if candidate_doc_ids is not None else None,
        )

    # 5. 双路 RRF 倒数排名融合（向量/关键词通道独立阈值过滤）
    max_rrf_theoretical = 2.0 / (_RRF_K + 1)
    fused_candidates: list[dict[str, Any]] = []
    for cid, (chunk, doc) in chunk_map.items():
        v_entry = vector_ranks.get(cid)
        k_entry = keyword_ranks.get(cid)
        v_score = v_entry[1] if v_entry else None
        k_score = k_entry[1] if k_entry else None

        if req.search_mode == "hybrid" and (eff_min_vector > 0 or eff_min_keyword > 0):
            v_ok = v_score is not None and v_score >= eff_min_vector
            k_ok = k_score is not None and k_score >= eff_min_keyword
            if not (v_ok or k_ok):
                continue

        rrf_raw = (
            (1.0 / (_RRF_K + v_entry[0]) if v_entry else 0.0)
            + (1.0 / (_RRF_K + k_entry[0]) if k_entry else 0.0)
        )
        rrf_norm = round(min(1.0, rrf_raw / max_rrf_theoretical), 4)

        channels: list[str] = []
        if v_entry:
            channels.append("vector")
        if k_entry:
            channels.append("keyword")

        if req.search_mode == "vector":
            primary_score = v_score or 0.0
            sort_key = (primary_score, 0.0)
        elif req.search_mode == "keyword":
            primary_score = k_score or 0.0
            sort_key = (primary_score, 0.0)
        else:
            primary_score = rrf_norm
            sort_key = (rrf_raw, max(v_score or 0.0, k_score or 0.0))

        fused_candidates.append(
            {
                "chunk": chunk,
                "doc": doc,
                "score": primary_score,
                "vector_score": v_score,
                "keyword_score": k_score,
                "rrf_score": rrf_norm if req.search_mode == "hybrid" else None,
                "rerank_score": None,
                "matched_channels": channels,
                "_sort_key": sort_key,
            }
        )

    fused_candidates.sort(key=lambda item: item["_sort_key"], reverse=True)

    # 6. 可选阿里云百炼 Rerank 精排（未配置或异常时自动平滑降级保留 RRF 排序）
    rerank_applied = False
    rerank_note: str | None = None
    if req.use_rerank and fused_candidates:
        rerank_pool = fused_candidates[: max(req.top_k * 3, 20)]
        doc_texts = [
            f"[{c['doc'].title} / {c['chunk'].section_title or ''}]\n{c['chunk'].content}"
            for c in rerank_pool
        ]
        ranked_pairs, note = await rerank_documents(
            semantic_query, doc_texts, top_n=req.top_k
        )
        if ranked_pairs is not None:
            reranked_list: list[dict[str, Any]] = []
            for pool_idx, rel_score in ranked_pairs:
                entry = rerank_pool[pool_idx]
                entry["rerank_score"] = rel_score
                entry["score"] = rel_score
                reranked_list.append(entry)
            selected = reranked_list[: req.top_k]
            rerank_applied = True
        else:
            rerank_note = note
            selected = fused_candidates[: req.top_k]
    else:
        selected = fused_candidates[: req.top_k]

    # 7. 同版本相邻上下文窗口补全（按 (document_id, chunk_version, chunk_index) 锁定版本）
    neighbor_map: dict[tuple[uuid.UUID, int, int], KnowledgeChunk] = {}
    for item in selected:
        ch: KnowledgeChunk = item["chunk"]
        neighbor_map[(ch.document_id, ch.chunk_version, ch.chunk_index)] = ch

    if req.neighbor_window > 0 and selected:
        needed_triples: set[tuple[uuid.UUID, int, int]] = set()
        for item in selected:
            ch = item["chunk"]
            for offset in range(-req.neighbor_window, req.neighbor_window + 1):
                if offset == 0:
                    continue
                target_idx = ch.chunk_index + offset
                if target_idx >= 0:
                    needed_triples.add((ch.document_id, ch.chunk_version, target_idx))
        if needed_triples:
            nb_rows = list(
                await db.scalars(
                    select(KnowledgeChunk).where(
                        KnowledgeChunk.tenant_id == tenant_id,
                        tuple_(
                            KnowledgeChunk.document_id,
                            KnowledgeChunk.chunk_version,
                            KnowledgeChunk.chunk_index,
                        ).in_(list(needed_triples)),
                    )
                )
            )
            for nb in nb_rows:
                neighbor_map[(nb.document_id, nb.chunk_version, nb.chunk_index)] = nb

    # 8. 批量拉取命中文档挂载的本体对象 ID
    hit_doc_ids = list({item["doc"].id for item in selected})
    doc_to_obj_ids: dict[uuid.UUID, list[uuid.UUID]] = {did: [] for did in hit_doc_ids}
    if hit_doc_ids:
        link_rows = (
            await db.execute(
                select(
                    KnowledgeDocumentLink.document_id,
                    KnowledgeDocumentLink.object_id,
                ).where(
                    KnowledgeDocumentLink.tenant_id == tenant_id,
                    KnowledgeDocumentLink.document_id.in_(hit_doc_ids),
                )
            )
        ).all()
        for did, oid in link_rows:
            doc_to_obj_ids[did].append(oid)

    # 9. 相邻窗口 Merge Intervals 区间去重合并：
    # 当同文档同章节内多条命中块的 [start, end] 扩展窗口发生重叠时，合并为一个不重复的连续区间
    def _compute_window_bounds(ch: KnowledgeChunk) -> tuple[int, int]:
        if req.neighbor_window <= 0:
            return ch.chunk_index, ch.chunk_index
        lo = ch.chunk_index
        hi = ch.chunk_index
        for offset in range(-1, -req.neighbor_window - 1, -1):
            nb = neighbor_map.get((ch.document_id, ch.chunk_version, ch.chunk_index + offset))
            if nb and (ch.section_title is None or nb.section_title == ch.section_title):
                lo = nb.chunk_index
            else:
                break
        for offset in range(1, req.neighbor_window + 1):
            nb = neighbor_map.get((ch.document_id, ch.chunk_version, ch.chunk_index + offset))
            if nb and (ch.section_title is None or nb.section_title == ch.section_title):
                hi = nb.chunk_index
            else:
                break
        return lo, hi

    if req.neighbor_window > 0 and len(selected) > 1:
        grouped: dict[tuple[uuid.UUID, int, str | None], list[tuple[int, int, int, dict[str, Any]]]] = {}
        for rank_pos, item in enumerate(selected):
            ch = item["chunk"]
            lo, hi = _compute_window_bounds(ch)
            key = (ch.document_id, ch.chunk_version, ch.section_title)
            grouped.setdefault(key, []).append((lo, hi, rank_pos, item))

        merged_records: list[tuple[int, int, int, dict[str, Any], list[int]]] = []
        for entries in grouped.values():
            entries.sort(key=lambda e: (e[0], e[1]))
            cur_lo, cur_hi, best_rank, best_item = entries[0]
            covered_hits = [best_item["chunk"].chunk_index]
            for lo, hi, rank_pos, item in entries[1:]:
                if lo <= cur_hi:
                    # 重叠区间合并：保留区间并集与得分最高的代表命中
                    cur_hi = max(cur_hi, hi)
                    covered_hits.append(item["chunk"].chunk_index)
                    if rank_pos < best_rank:
                        best_rank = rank_pos
                        best_item = item
                else:
                    merged_records.append((best_rank, cur_lo, cur_hi, best_item, sorted(set(covered_hits))))
                    cur_lo, cur_hi, best_rank, best_item = lo, hi, rank_pos, item
                    covered_hits = [item["chunk"].chunk_index]
            merged_records.append((best_rank, cur_lo, cur_hi, best_item, sorted(set(covered_hits))))

        merged_records.sort(key=lambda r: r[0])
    else:
        merged_records = []
        for rank_pos, item in enumerate(selected):
            ch = item["chunk"]
            lo, hi = _compute_window_bounds(ch)
            merged_records.append((rank_pos, lo, hi, item, [ch.chunk_index]))

    hits: list[KnowledgeSearchHitOut] = []
    for _, lo, hi, item, covered_hits in merged_records:
        chunk: KnowledgeChunk = item["chunk"]
        doc: KnowledgeDocument = item["doc"]

        prev_parts: list[str] = []
        next_parts: list[str] = []
        full_parts: list[str] = []
        for idx in range(lo, hi + 1):
            nb = neighbor_map.get((chunk.document_id, chunk.chunk_version, idx))
            if nb is None:
                continue
            full_parts.append(nb.content)
            if idx < chunk.chunk_index:
                prev_parts.append(nb.content)
            elif idx > chunk.chunk_index:
                next_parts.append(nb.content)

        prev_ctx = _stitch_adjacent_texts(prev_parts) if prev_parts else None
        next_ctx = _stitch_adjacent_texts(next_parts) if next_parts else None
        expanded = _stitch_adjacent_texts(full_parts) if full_parts else chunk.content
        merged_meta = dict(chunk.meta or {})
        if len(covered_hits) > 1 or lo != hi:
            merged_meta["window_range"] = [lo, hi]
            merged_meta["merged_hit_indices"] = covered_hits

        hits.append(
            KnowledgeSearchHitOut(
                chunk_id=chunk.id,
                document_id=doc.id,
                document_title=doc.title,
                doc_type=doc.doc_type,
                file_name=doc.file_name,
                chunk_index=chunk.chunk_index,
                section_title=chunk.section_title,
                page_no=chunk.page_no,
                content=chunk.content,
                score=item["score"],
                vector_score=item["vector_score"],
                keyword_score=item["keyword_score"],
                rrf_score=item["rrf_score"],
                rerank_score=item["rerank_score"],
                matched_channels=item["matched_channels"],
                prev_context=prev_ctx,
                next_context=next_ctx,
                expanded_content=expanded,
                meta=merged_meta,
                linked_object_ids=doc_to_obj_ids.get(doc.id, []),
            )
        )

    return KnowledgeSearchOut(
        hits=hits,
        search_mode=req.search_mode,
        rewritten_query=rewritten_query,
        extracted_keywords=extracted_keywords,
        rerank_applied=rerank_applied,
        rerank_note=rerank_note,
        scoped_object_ids=scoped_object_ids,
        scoped_document_count=len(candidate_doc_ids) if candidate_doc_ids is not None else None,
    )
