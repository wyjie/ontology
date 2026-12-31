"""
实体异步向量化消费与回写管道（M2 Step 3）

设计要点：
1. 后台单条处理使用独立的 SessionLocal()，避免复用到请求结束后已关闭的 DbSession
2. 回写时使用 CAS 条件 `WHERE embedding_text = :snapshot_text`，防止慢请求用旧向量覆盖刚修改的新文本
3. 外部向量 API 异常时标记为 embedding_status='failed' 并记录日志，绝不影响主业务写入
"""
import logging
import uuid

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from core.db import SessionLocal
from core.embedding import embed_text, embed_texts
from core.exceptions import BadRequestError, NotFoundError
from models.ontology import ObjectType, OntologyObject
from services.ontology_validator import build_embedding_text

logger = logging.getLogger(__name__)


async def process_object_embedding(
        tenant_id: uuid.UUID,
        object_id: uuid.UUID,
) -> bool:
    """
    后台任务入口：为单个处于 pending 状态的实体异步生成向量并回写数据库。
    设计给 FastAPI BackgroundTasks 在主请求事务提交后调用（自带独立 DB 会话）。
    返回 True 表示成功写入 ready 向量，False 表示跳过或失败。
    """
    snapshot_text: str | None = None

    # 1. 短事务读取快照文本并立即释放数据库连接（绝不持连接等外部 HTTP）
    async with SessionLocal() as db:
        row = (
            await db.execute(
                select(
                    OntologyObject.embedding_text,
                    OntologyObject.embedding_status,
                ).where(
                    OntologyObject.tenant_id == tenant_id,
                    OntologyObject.id == object_id,
                )
            )
        ).first()
        if row is None:
            return False
        embedding_text, embedding_status = row
        if embedding_status != "pending" or not embedding_text:
            return False
        snapshot_text = embedding_text

    # 2. 在无数据库连接状态下调用外部向量模型接口
    try:
        vector = await embed_text(snapshot_text)
    except Exception:
        logger.exception(
            "Background embedding generation failed: tenant=%s object=%s",
            tenant_id,
            object_id,
        )
        # 标记失败（同样带 CAS，避免把期间新触发的 pending 误标成 failed）
        async with SessionLocal() as db:
            await db.execute(
                update(OntologyObject)
                .where(
                    OntologyObject.tenant_id == tenant_id,
                    OntologyObject.id == object_id,
                    OntologyObject.embedding_text == snapshot_text,
                )
                .values(embedding_status="failed", updated_at=func.now())
            )
            await db.commit()
        return False

    # 3. CAS 回写向量：仅当 embedding_text 与调用前一致时才落库，防并发旧向量覆盖新文本
    async with SessionLocal() as db:
        result = await db.execute(
            update(OntologyObject)
            .where(
                OntologyObject.tenant_id == tenant_id,
                OntologyObject.id == object_id,
                OntologyObject.embedding_text == snapshot_text,
            )
            .values(
                embedding=vector,
                embedding_status="ready",
                updated_at=func.now(),
            )
        )
        await db.commit()
        if result.rowcount == 0:
            logger.info(
                "Skipped stale embedding write for object=%s (embedding_text changed in-flight)",
                object_id,
            )
            return False
        return True


async def sync_tenant_embeddings(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        *,
        object_type_code: str | None = None,
        include_failed: bool = True,
        force_rebuild: bool = False,
        limit: int = 50,
) -> dict[str, int]:
    """
    批量补偿、重试或重建当前租户的实体向量（供运维/管理接口 POST /api/ontology/embeddings/sync 调用）。

    - 默认模式（force_rebuild=False）：捞取 pending（及可选 failed）记录批量调向量模型回写
    - 重建模式（force_rebuild=True，须指定 object_type_code）：按该 ObjectType 最新的 embedding_config
      重算该类型实体的 embedding_text 并重新生成向量（适合给已有数据的类型新开向量化或调整字段后调用）
    """
    target_type: ObjectType | None = None
    if object_type_code:
        target_type = await db.scalar(
            select(ObjectType).where(
                ObjectType.tenant_id == tenant_id,
                ObjectType.code == object_type_code,
            )
        )
        if target_type is None:
            raise NotFoundError(f"对象类型 '{object_type_code}' 不存在")

    if force_rebuild:
        if target_type is None:
            raise BadRequestError("force_rebuild=True 时必须指定 object_type_code")

        objs_to_refresh = list(
            await db.scalars(
                select(OntologyObject)
                .where(
                    OntologyObject.tenant_id == tenant_id,
                    OntologyObject.object_type_id == target_type.id,
                )
                .order_by(OntologyObject.updated_at.desc())
                .limit(limit)
            )
        )
        for obj in objs_to_refresh:
            new_text, new_status = build_embedding_text(target_type, obj.properties or {})
            obj.embedding_text = new_text
            obj.embedding_status = new_status
            if new_status == "none":
                obj.embedding = None
        await db.commit()

    # 查询待向量化的记录快照（只取 id 和 embedding_text）
    statuses = ["pending", "failed"] if include_failed else ["pending"]
    conditions = [
        OntologyObject.tenant_id == tenant_id,
        OntologyObject.embedding_status.in_(statuses),
        OntologyObject.embedding_text.is_not(None),
    ]
    if target_type is not None:
        conditions.append(OntologyObject.object_type_id == target_type.id)

    rows = (
        await db.execute(
            select(OntologyObject.id, OntologyObject.embedding_text)
            .where(*conditions)
            .order_by(OntologyObject.updated_at.asc())
            .limit(limit)
        )
    ).all()

    if not rows:
        return {"processed": 0, "succeeded": 0, "failed": 0, "skipped": 0}

    snapshots: list[tuple[uuid.UUID, str]] = [
        (obj_id, text) for obj_id, text in rows if text and text.strip()
    ]
    if not snapshots:
        return {"processed": 0, "succeeded": 0, "failed": 0, "skipped": 0}

    succeeded = 0
    failed = 0
    skipped = 0

    try:
        vectors = await embed_texts([text for _, text in snapshots])
    except Exception:
        logger.exception("Batch embedding generation failed for tenant=%s", tenant_id)
        for obj_id, snap_text in snapshots:
            await db.execute(
                update(OntologyObject)
                .where(
                    OntologyObject.tenant_id == tenant_id,
                    OntologyObject.id == obj_id,
                    OntologyObject.embedding_text == snap_text,
                )
                .values(embedding_status="failed", updated_at=func.now())
            )
        await db.commit()
        return {
            "processed": len(snapshots),
            "succeeded": 0,
            "failed": len(snapshots),
            "skipped": 0,
        }

    for (obj_id, snap_text), vec in zip(snapshots, vectors):
        result = await db.execute(
            update(OntologyObject)
            .where(
                OntologyObject.tenant_id == tenant_id,
                OntologyObject.id == obj_id,
                OntologyObject.embedding_text == snap_text,
            )
            .values(
                embedding=vec,
                embedding_status="ready",
                updated_at=func.now(),
            )
        )
        if result.rowcount == 0:
            skipped += 1
        else:
            succeeded += 1

    await db.commit()
    return {
        "processed": len(snapshots),
        "succeeded": succeeded,
        "failed": failed,
        "skipped": skipped,
    }
