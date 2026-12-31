"""
本体元模型（ObjectType / LinkType）业务逻辑
"""
import uuid

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from core.cache import invalidate_tenant_schema_cache
from core.exceptions import BadRequestError, ConflictError, NotFoundError
from models.integration import WebhookTrigger
from models.ontology import LinkType, ObjectType, OntologyLink, OntologyObject
from models.workflow import WorkflowTrigger
from schemas.ontology import (
    EmbeddingConfig,
    ObjectTypeCreate,
    ObjectTypeUpdate,
    PropertyDefinition,
    StateConfig,
    validate_object_type_consistency,
    LinkTypeCreate, LinkTypeUpdate
)


async def create_object_type(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        data: ObjectTypeCreate,
) -> ObjectType:
    """在当前租户下创建对象类型"""
    # 1. 租户内 code 判重
    exists = await db.scalar(
        select(ObjectType.id).where(
            ObjectType.tenant_id == tenant_id,
            ObjectType.code == data.code,
        )
    )
    if exists is not None:
        raise ConflictError(f"对象类型编码 '{data.code}' 已存在")

    # 2. 构造 ORM 实例（JSONB 字段需把嵌套 Pydantic 模型转为纯 list / dict）
    obj = ObjectType(
        tenant_id=tenant_id,
        code=data.code,
        name=data.name,
        description=data.description,
        title_field=data.title_field,
        properties_schema=[prop.model_dump() for prop in data.properties_schema],
        state_config=data.state_config.model_dump() if data.state_config is not None else None,
        embedding_config=data.embedding_config.model_dump() if data.embedding_config is not None else None,
    )
    db.add(obj)

    # 3. 提交事务（兜底处理并发同时插入相同 code 触发的唯一索引冲突）
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise ConflictError(f"对象类型编码 '{data.code}' 已存在")

    # 4. 刷新数据库自动生成的字段（如 created_at / updated_at）并清理租户元模型缓存
    await db.refresh(obj)
    await invalidate_tenant_schema_cache(tenant_id)
    return obj


async def list_object_types(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        status: str | None = None,
) -> list[ObjectType]:
    stmt = select(ObjectType).where(ObjectType.tenant_id == tenant_id)
    if status is not None:
        stmt = stmt.where(ObjectType.status == status)
    stmt = stmt.order_by(ObjectType.created_at)

    return list(await db.scalars(stmt))


async def get_object_type(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        type_id: uuid.UUID,
) -> ObjectType:
    stmt = select(ObjectType).where(
        ObjectType.tenant_id == tenant_id,
        ObjectType.id == type_id,
    )
    obj = await db.scalar(stmt)
    if obj is None:
        raise NotFoundError("对象类型不存在")

    return obj


async def update_object_type(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        type_id: uuid.UUID,
        data: ObjectTypeUpdate,
) -> ObjectType:
    """局部更新对象类型，并在落库前重新校验跨字段一致性"""
    # 1. 复用 get_object_type，确保对象存在且属于当前租户
    obj = await get_object_type(db, tenant_id, type_id)

    # 2. 只提取前端显式传入的字段（区分“没传”和“显式传 null”）
    updates = data.model_dump(exclude_unset=True)
    if not updates:
        return obj

    # 3. 拦截对非空字段显式传 null 的情况
    for non_null_field in ("name", "properties_schema", "status"):
        if non_null_field in updates and updates[non_null_field] is None:
            raise BadRequestError(f"字段 '{non_null_field}' 不能为空")

    # 4. 合并旧值与新值，重新校验 title_field / state_config / embedding_config 一致性
    merged_props = (
        data.properties_schema
        if "properties_schema" in updates and data.properties_schema is not None
        else [PropertyDefinition.model_validate(p) for p in obj.properties_schema]
    )
    merged_title = updates["title_field"] if "title_field" in updates else obj.title_field
    merged_state = (
        data.state_config
        if "state_config" in updates
        else (StateConfig.model_validate(obj.state_config) if obj.state_config is not None else None)
    )
    merged_embedding = (
        data.embedding_config
        if "embedding_config" in updates
        else (EmbeddingConfig.model_validate(obj.embedding_config) if obj.embedding_config is not None else None)
    )

    try:
        validate_object_type_consistency(
            merged_props,
            merged_title,
            merged_state,
            merged_embedding,
        )
    except ValueError as exc:
        raise BadRequestError(str(exc))

    # 5. 直接修改 ORM 对象属性，SQLAlchemy 会自动追踪脏字段并生成 UPDATE
    for field, value in updates.items():
        setattr(obj, field, value)

    await db.commit()
    await db.refresh(obj)
    await invalidate_tenant_schema_cache(tenant_id)
    return obj


async def delete_object_type(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        type_id: uuid.UUID,
) -> None:
    """删除对象类型（若已被关系类型或实例引用则拒绝删除）"""
    obj = await get_object_type(db, tenant_id, type_id)

    # 1. 检查是否被 LinkType 引用
    link_type_ref = await db.scalar(
        select(LinkType.id)
        .where(
            LinkType.tenant_id == tenant_id,
            or_(LinkType.source_type_id == type_id, LinkType.target_type_id == type_id),
        )
        .limit(1)
    )
    if link_type_ref is not None:
        raise ConflictError("该对象类型已被关系类型引用，请先删除相关关系类型或将其改为归档")

    # 2. 检查是否仍存在对象实例
    object_ref = await db.scalar(
        select(OntologyObject.id)
        .where(
            OntologyObject.tenant_id == tenant_id,
            OntologyObject.object_type_id == type_id,
        )
        .limit(1)
    )
    if object_ref is not None:
        raise ConflictError("该对象类型下仍存在对象实例，请先清理实例或将其改为归档")

    # 3. 检查是否被 WebhookTrigger 或 WorkflowTrigger 引用
    trigger_ref = await db.scalar(
        select(WebhookTrigger.id)
        .where(
            WebhookTrigger.tenant_id == tenant_id,
            WebhookTrigger.target_object_type_id == type_id,
        )
        .limit(1)
    )
    if trigger_ref is not None:
        raise ConflictError("该对象类型已被 Webhook 触发器引用，请先删除相关触发器或将其改为归档")

    wf_trigger_ref = await db.scalar(
        select(WorkflowTrigger.id)
        .where(
            WorkflowTrigger.tenant_id == tenant_id,
            WorkflowTrigger.object_type_id == type_id,
        )
        .limit(1)
    )
    if wf_trigger_ref is not None:
        raise ConflictError("该对象类型已被流程事件触发器引用，请先删除相关触发器或将其改为归档")

    # 4. 执行删除（IntegrityError 兜底并发场景下的 RESTRICT 外键冲突）
    await db.delete(obj)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise ConflictError("该对象类型正在被引用，无法删除，请先清理引用或将其改为归档")
    await invalidate_tenant_schema_cache(tenant_id)


async def create_link_type(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        data: LinkTypeCreate,
) -> LinkType:
    """在当前租户下创建关系类型"""
    # 1. 租户内 code 判重
    exists = await db.scalar(
        select(LinkType.id)
        .where(LinkType.tenant_id == tenant_id, LinkType.code == data.code)
        .limit(1)
    )
    if exists is not None:
        raise ConflictError(f"关系类型编码 '{data.code}' 已存在")

    # 2. 校验起点和终点对象类型均属于当前租户且处于启用状态（允许自环关系，即起终点相同）
    source_type = await get_object_type(db, tenant_id, data.source_type_id)
    target_type = (
        source_type
        if data.target_type_id == data.source_type_id
        else await get_object_type(db, tenant_id, data.target_type_id)
    )
    if source_type.status != "active" or target_type.status != "active":
        raise BadRequestError("已归档的对象类型不能作为关系的起点或终点")

    # 3. 构造 ORM 实例并提交
    obj = LinkType(
        tenant_id=tenant_id,
        **data.model_dump(),
    )
    db.add(obj)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise ConflictError(f"关系类型编码 '{data.code}' 已存在")

    await db.refresh(obj)
    await invalidate_tenant_schema_cache(tenant_id)
    return obj


async def list_link_types(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        status: str | None = None,
) -> list[LinkType]:
    stmt = select(LinkType).where(LinkType.tenant_id == tenant_id)
    if status is not None:
        stmt = stmt.where(LinkType.status == status)
    stmt = stmt.order_by(LinkType.created_at)

    return list(await db.scalars(stmt))


async def get_link_type(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        link_type_id: uuid.UUID,
) -> LinkType:
    stmt = select(LinkType).where(
        LinkType.tenant_id == tenant_id,
        LinkType.id == link_type_id,
    )
    obj = await db.scalar(stmt)
    if obj is None:
        raise NotFoundError("关系类型不存在")

    return obj


async def update_link_type(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        link_type_id: uuid.UUID,
        data: LinkTypeUpdate,
) -> LinkType:
    """局部更新关系类型"""
    link_obj = await get_link_type(db, tenant_id, link_type_id)
    updates = data.model_dump(exclude_unset=True)
    if not updates:
        return link_obj

    # 拦截对非空字段显式传 null 的情况
    for non_null_field in ("name", "cardinality", "properties_schema", "status"):
        if non_null_field in updates and updates[non_null_field] is None:
            raise BadRequestError(f"字段 '{non_null_field}' 不能为空")

    for field, value in updates.items():
        setattr(link_obj, field, value)

    await db.commit()
    await db.refresh(link_obj)
    await invalidate_tenant_schema_cache(tenant_id)
    return link_obj


async def delete_link_type(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        link_type_id: uuid.UUID,
) -> None:
    """删除关系类型（若仍存在关系实例则拒绝删除）"""
    link_obj = await get_link_type(db, tenant_id, link_type_id)

    link_ref = await db.scalar(
        select(OntologyLink.id)
        .where(
            OntologyLink.tenant_id == tenant_id,
            OntologyLink.link_type_id == link_type_id,
        )
        .limit(1)
    )
    if link_ref is not None:
        raise ConflictError("该关系类型下仍存在关系实例，请先清理关系或将其改为归档")

    await db.delete(link_obj)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise ConflictError("该关系类型正在被引用，无法删除，请先清理关系或将其改为归档")
    await invalidate_tenant_schema_cache(tenant_id)
