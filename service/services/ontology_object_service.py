"""
本体对象实例（OntologyObject）业务逻辑与审计事件落库
"""
import uuid
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from core.exceptions import BadRequestError, ConflictError, NotFoundError
from core.tracing import get_trigger_chain, get_trigger_depth
from models.ontology import ObjectType, OntologyEvent, OntologyObject
from schemas.ontology_object import ObjectCreate, ObjectUpdate, ObjectUpsert
from services import ontology_schema_service
from services.ontology_validator import (
    build_embedding_text,
    compute_diff,
    extract_title,
    validate_properties,
    validate_state_transition,
)


async def _get_active_object_type_by_code(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        code: str,
) -> ObjectType:
    """按编码获取当前租户下处于启用状态的 ObjectType"""
    object_type: ObjectType | None = await db.scalar(
        select(ObjectType).where(
            ObjectType.tenant_id == tenant_id,
            ObjectType.code == code,
        )
    )
    if object_type is None:
        raise NotFoundError(f"对象类型 '{code}' 不存在")
    if object_type.status != "active":
        raise BadRequestError(f"对象类型 '{code}' 已归档，不能创建或更新实例")

    return object_type


def _snapshot(obj: OntologyObject) -> dict[str, Any]:
    """提取对象实例的关键快照，写入审计事件的 before_data / after_data"""
    return {
        "id": str(obj.id),
        "external_id": obj.external_id,
        "title": obj.title,
        "state": obj.state,
        "properties": obj.properties,
        "version": obj.version,
    }


def _add_event(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        *,
        event_type: str,
        object_type_id: uuid.UUID,
        object_id: uuid.UUID,
        actor_type: str,
        actor_id: str | None,
        before_data: dict[str, Any] | None = None,
        after_data: dict[str, Any] | None = None,
        diff: dict[str, Any] | None = None,
) -> uuid.UUID:
    """
    向当前事务追加一条领域审计事件（只 db.add，不单独 commit，确保与主业务同事务提交/回滚）
    同时自动记录当前上下文中的 trigger_depth / trigger_chain 与 Outbox dispatch_status。
    """
    event_id = uuid.uuid4()
    dispatch_status = (
        "pending"
        if event_type in ("object.created", "object.updated", "object.state_changed")
        else "skipped"
    )
    event = OntologyEvent(
        id=event_id,
        tenant_id=tenant_id,
        event_type=event_type,
        object_type_id=object_type_id,
        object_id=object_id,
        actor_type=actor_type,
        actor_id=actor_id,
        before_data=before_data,
        after_data=after_data,
        diff=diff,
        trigger_depth=get_trigger_depth(),
        trigger_chain=get_trigger_chain(),
        dispatch_status=dispatch_status,
    )
    db.add(event)
    return event_id


async def create_object(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        data: ObjectCreate,
        *,
        actor_type: str,
        actor_id: str | None,
        auto_commit: bool = True,
) -> OntologyObject:
    """在当前租户下创建对象实例，并同事务记录 object.created 审计事件"""
    # 1. 校验对象类型存在且未归档
    obj_type = await _get_active_object_type_by_code(
        db, tenant_id, data.object_type_code
    )

    # 2. 若配置了状态机且调用方未传状态值，自动补齐初始状态
    raw_props = dict(data.properties)
    state_field: str | None = None
    if obj_type.state_config:
        state_field = obj_type.state_config["field"]
        if raw_props.get(state_field) is None:
            raw_props[state_field] = obj_type.state_config["initial"]

    # 3. 按元模型 properties_schema 严格全量校验
    cleaned_props = validate_properties(
        obj_type.properties_schema,
        raw_props,
        partial=False,
    )

    # 4. 若提供 external_id，先在租户 + 类型维度判重
    if data.external_id is not None:
        exists = await db.scalar(
            select(OntologyObject.id)
            .where(
                OntologyObject.tenant_id == tenant_id,
                OntologyObject.object_type_id == obj_type.id,
                OntologyObject.external_id == data.external_id,
            )
            .limit(1)
        )
        if exists is not None:
            raise ConflictError(f"外部主键 '{data.external_id}' 已存在")

    # 5. 提前生成 UUID，计算 title / state / embedding_text 等冗余字段
    obj_id = uuid.uuid4()
    state = cleaned_props.get(state_field) if state_field else None
    title = extract_title(obj_type, cleaned_props, data.external_id, obj_id)
    embedding_text, embedding_status = build_embedding_text(obj_type, cleaned_props)

    # 6. 构造实体对象并同事务挂入审计事件（显式传 version=1，确保快照里已有版本号）
    obj = OntologyObject(
        id=obj_id,
        tenant_id=tenant_id,
        object_type_id=obj_type.id,
        external_id=data.external_id,
        title=title,
        state=state,
        properties=cleaned_props,
        embedding_text=embedding_text,
        embedding_status=embedding_status,
        version=1,
    )

    # 7. 提交或 flush（auto_commit=False 时使用 SAVEPOINT，防止 IntegrityError 回滚外层大事务）
    if auto_commit:
        db.add(obj)
        event_id = _add_event(
            db,
            tenant_id,
            event_type="object.created",
            object_type_id=obj_type.id,
            object_id=obj.id,
            actor_type=actor_type,
            actor_id=actor_id,
            after_data=_snapshot(obj),
        )
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            raise ConflictError(f"外部主键 '{data.external_id}' 已存在")
    else:
        try:
            async with db.begin_nested():
                db.add(obj)
                event_id = _add_event(
                    db,
                    tenant_id,
                    event_type="object.created",
                    object_type_id=obj_type.id,
                    object_id=obj.id,
                    actor_type=actor_type,
                    actor_id=actor_id,
                    after_data=_snapshot(obj),
                )
                await db.flush()
        except IntegrityError:
            raise ConflictError(f"外部主键 '{data.external_id}' 已存在")

    await db.refresh(obj)
    obj._last_event_id = event_id  # type: ignore[attr-defined]
    return obj


async def get_object(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        object_id: uuid.UUID,
        *,
        for_update: bool = False,
) -> OntologyObject:
    """按 ID 获取当前租户下的对象实例，不存在抛出 NotFoundError"""
    stmt = select(OntologyObject).where(
        OntologyObject.tenant_id == tenant_id,
        OntologyObject.id == object_id,
    )
    if for_update:
        stmt = stmt.with_for_update()
    obj: OntologyObject | None = await db.scalar(stmt)
    if obj is None:
        raise NotFoundError("对象实例不存在")

    return obj


async def list_objects(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        *,
        object_type_code: str | None = None,
        state: str | None = None,
        keyword: str | None = None,
        page: int = 1,
        page_size: int = 20,
) -> tuple[list[OntologyObject], int]:
    """分页筛选当前租户下的对象实例，返回 (当前页列表, 符合条件总条数)"""
    conditions = [OntologyObject.tenant_id == tenant_id]

    if object_type_code:
        obj_type_id = await db.scalar(
            select(ObjectType.id).where(
                ObjectType.tenant_id == tenant_id,
                ObjectType.code == object_type_code,
            )
        )
        if obj_type_id is None:
            return [], 0
        conditions.append(OntologyObject.object_type_id == obj_type_id)

    if state:
        conditions.append(OntologyObject.state == state)

    if keyword and keyword.strip():
        pattern = f"%{keyword.strip()}%"
        conditions.append(
            or_(
                OntologyObject.title.ilike(pattern),
                OntologyObject.external_id.ilike(pattern),
            )
        )

    total = (
        await db.scalar(
            select(func.count()).select_from(OntologyObject).where(*conditions)
        )
        or 0
    )
    if total == 0:
        return [], 0

    stmt = (
        select(OntologyObject)
        .where(*conditions)
        .order_by(OntologyObject.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    items = list(await db.scalars(stmt))
    return items, total


async def update_object(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        object_id: uuid.UUID,
        data: ObjectUpdate,
        *,
        actor_type: str,
        actor_id: str | None,
        auto_commit: bool = True,
) -> OntologyObject:
    """
    局部更新对象实例：
    - 严格按元模型校验属性
    - 校验状态流转（strict 拦截 / warn 放行留痕）
    - 支持 expected_version 原子乐观锁防并发覆盖；
      未传 expected_version（如后台 Webhook/Action）时自动加短行锁 FOR UPDATE 防止并发局部更新丢字段
    - 同事务记录 object.updated 或 object.state_changed 审计事件
    """
    # 1. 查询对象实例及其所属 ObjectType（未传 expected_version 时加行锁避免并发 JSONB 合并覆盖）
    obj = await get_object(
        db,
        tenant_id,
        object_id,
        for_update=(data.expected_version is None),
    )
    obj_type = await ontology_schema_service.get_object_type(
        db, tenant_id, obj.object_type_id
    )
    if obj_type.status != "active":
        raise BadRequestError(f"对象类型 '{obj_type.code}' 已归档，不能修改实例")

    before_snap = _snapshot(obj)

    # 2. 先局部校验本次入参，再合并旧属性做全量校验，确保最终数据完整合规
    patch_props = validate_properties(
        obj_type.properties_schema,
        data.properties,
        partial=True,
    )
    merged_raw = {**(obj.properties or {}), **patch_props}
    new_props = validate_properties(
        obj_type.properties_schema,
        merged_raw,
        partial=False,
    )

    # 3. 提取目标状态并校验状态流转
    new_state = (
        new_props.get(obj_type.state_config["field"])
        if obj_type.state_config
        else None
    )
    warning = validate_state_transition(obj_type.state_config, obj.state, new_state)

    # 4. 计算差异；若无任何实质变化则直接返回，不刷版本号、不写空事件
    diff = compute_diff(
        obj.properties or {},
        new_props,
        obj.state,
        new_state,
        warning=warning,
    )
    if not diff:
        obj._last_event_id = None  # type: ignore[attr-defined]
        return obj

    # 5. 重算冗余展示名与向量化文本（文本未变时保留原向量状态，避免重复计费）
    new_title = extract_title(obj_type, new_props, obj.external_id, obj.id)
    new_embed_text, new_embed_status = build_embedding_text(obj_type, new_props)
    if new_embed_text == obj.embedding_text and obj.embedding_status in ("ready", "pending"):
        new_embed_status = obj.embedding_status

    # 6. 原子乐观锁 UPDATE（WHERE 中校验版本号，防止读后写并发覆盖）
    stmt = update(OntologyObject).where(
        OntologyObject.id == object_id,
        OntologyObject.tenant_id == tenant_id,
    )
    if data.expected_version is not None:
        stmt = stmt.where(OntologyObject.version == data.expected_version)

    values: dict[str, Any] = {
        "title": new_title,
        "state": new_state,
        "properties": new_props,
        "embedding_text": new_embed_text,
        "embedding_status": new_embed_status,
        "version": OntologyObject.version + 1,
        "updated_at": func.now(),
    }
    if new_embed_text != obj.embedding_text and new_embed_status == "none":
        values["embedding"] = None

    result = await db.execute(stmt.values(**values))
    if result.rowcount == 0:
        if auto_commit:
            await db.rollback()
        raise ConflictError("对象已被他人修改，请刷新后重试")

    # 7. 同一事务内刷新 obj 拿到新 version 与 updated_at，写入审计事件后一起提交或 flush
    await db.refresh(obj)
    event_type = "object.state_changed" if "state" in diff else "object.updated"
    event_id = _add_event(
        db,
        tenant_id,
        event_type=event_type,
        object_type_id=obj.object_type_id,
        object_id=obj.id,
        actor_type=actor_type,
        actor_id=actor_id,
        before_data=before_snap,
        after_data=_snapshot(obj),
        diff=diff,
    )

    if auto_commit:
        await db.commit()
    else:
        await db.flush()
    obj._last_event_id = event_id  # type: ignore[attr-defined]
    return obj


async def upsert_object(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        data: ObjectUpsert,
        *,
        actor_type: str,
        actor_id: str | None,
        auto_commit: bool = True,
) -> tuple[OntologyObject, bool]:
    """
    按 (tenant_id, object_type_code, external_id) 幂等创建或更新对象实例。
    返回 (obj, created)：True 表示新建，False 表示更新。
    """
    obj_type = await _get_active_object_type_by_code(
        db, tenant_id, data.object_type_code
    )
    existing_id = await db.scalar(
        select(OntologyObject.id).where(
            OntologyObject.tenant_id == tenant_id,
            OntologyObject.object_type_id == obj_type.id,
            OntologyObject.external_id == data.external_id,
        )
    )

    if existing_id is None:
        try:
            obj = await create_object(
                db,
                tenant_id,
                ObjectCreate(
                    object_type_code=data.object_type_code,
                    external_id=data.external_id,
                    properties=data.properties,
                ),
                actor_type=actor_type,
                actor_id=actor_id,
                auto_commit=auto_commit,
            )
            return obj, True
        except ConflictError:
            # 并发兜底：两个相同 external_id 请求同时到达时，后者回退为更新
            existing_id = await db.scalar(
                select(OntologyObject.id).where(
                    OntologyObject.tenant_id == tenant_id,
                    OntologyObject.object_type_id == obj_type.id,
                    OntologyObject.external_id == data.external_id,
                )
            )
            if existing_id is None:
                raise

    obj = await update_object(
        db,
        tenant_id,
        existing_id,
        ObjectUpdate(properties=data.properties, expected_version=None),
        actor_type=actor_type,
        actor_id=actor_id,
        auto_commit=auto_commit,
    )
    return obj, False


async def delete_object(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        object_id: uuid.UUID,
        *,
        actor_type: str,
        actor_id: str | None,
        auto_commit: bool = True,
) -> None:
    """删除对象实例（同事务记录 object.deleted 快照，关联边由外键 CASCADE 自动清理）"""
    obj = await get_object(db, tenant_id, object_id)

    _add_event(
        db,
        tenant_id,
        event_type="object.deleted",
        object_type_id=obj.object_type_id,
        object_id=obj.id,
        actor_type=actor_type,
        actor_id=actor_id,
        before_data=_snapshot(obj),
    )

    await db.delete(obj)
    if auto_commit:
        await db.commit()
    else:
        await db.flush()
