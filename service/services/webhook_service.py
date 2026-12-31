"""
Webhook 触发器管理、入站执行引擎与调用日志服务（M2 Step 2）
"""
import logging
import time
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from core.exceptions import AppException, BadRequestError, ConflictError, NotFoundError
from models.integration import ApiKey, WebhookDelivery, WebhookTrigger
from models.ontology import LinkType, ObjectType, OntologyLink, OntologyObject
from schemas.ontology_link import LinkCreate
from schemas.ontology_object import ObjectUpsert
from schemas.webhook import (
    FieldMappingRule,
    LinkRule,
    WebhookInvokeOut,
    WebhookTriggerCreate,
    WebhookTriggerUpdate,
)
from services import ontology_link_service, ontology_object_service
from services.webhook_mapper import extract_peer_external_ids, map_payload_to_object

logger = logging.getLogger(__name__)


async def _get_active_object_type_by_code(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        code: str,
) -> ObjectType:
    obj_type: ObjectType | None = await db.scalar(
        select(ObjectType).where(
            ObjectType.tenant_id == tenant_id,
            ObjectType.code == code,
        )
    )
    if obj_type is None:
        raise NotFoundError(f"对象类型 '{code}' 不存在")
    if obj_type.status != "active":
        raise BadRequestError(f"对象类型 '{code}' 已归档")
    return obj_type


async def _validate_trigger_rules(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        target_object_type: ObjectType,
        field_mappings: list[FieldMappingRule],
        link_rules: list[LinkRule],
) -> None:
    """
    配置期强校验（在创建/更新触发器时执行，提前拦截错误配置）：
    1. 所有 field_mappings.target 必须存在于 target_object_type.properties_schema 中
    2. 所有 link_rules 引用的 link_type 与 peer_object_type 必须在本租户存在且启用，
       并且起点/终点对象类型与 direction（out/in）严格一致
    """
    valid_prop_names = {prop["name"] for prop in (target_object_type.properties_schema or [])}
    invalid_targets = [
        rule.target for rule in field_mappings if rule.target not in valid_prop_names
    ]
    if invalid_targets:
        raise BadRequestError(
            f"field_mappings 包含目标对象类型 '{target_object_type.code}' 未定义的字段: {invalid_targets}"
        )

    for rule in link_rules:
        link_type: LinkType | None = await db.scalar(
            select(LinkType).where(
                LinkType.tenant_id == tenant_id,
                LinkType.code == rule.link_type_code,
            )
        )
        if link_type is None:
            raise NotFoundError(f"link_rules 引用的关系类型 '{rule.link_type_code}' 不存在")
        if link_type.status != "active":
            raise BadRequestError(f"link_rules 引用的关系类型 '{rule.link_type_code}' 已归档")

        peer_type = await _get_active_object_type_by_code(
            db, tenant_id, rule.peer_object_type_code
        )

        if rule.direction == "out":
            expected_source_id, expected_target_id = target_object_type.id, peer_type.id
        else:
            expected_source_id, expected_target_id = peer_type.id, target_object_type.id

        if (
            link_type.source_type_id != expected_source_id
            or link_type.target_type_id != expected_target_id
        ):
            raise BadRequestError(
                f"link_rules 中关系 '{rule.link_type_code}'（direction='{rule.direction}'）"
                f"的起终点类型与当前对象类型 '{target_object_type.code}' / 对端 '{peer_type.code}' 不匹配"
            )


# ---------------------------------------------------------------------------
# 触发器配置 CRUD
# ---------------------------------------------------------------------------


async def create_trigger(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        data: WebhookTriggerCreate,
) -> WebhookTrigger:
    """在当前租户下创建 Webhook 映射触发器"""
    exists = await db.scalar(
        select(WebhookTrigger.id)
        .where(
            WebhookTrigger.tenant_id == tenant_id,
            WebhookTrigger.code == data.code,
        )
        .limit(1)
    )
    if exists is not None:
        raise ConflictError(f"Webhook 触发器编码 '{data.code}' 已存在")

    target_obj_type = await _get_active_object_type_by_code(
        db, tenant_id, data.target_object_type_code
    )
    await _validate_trigger_rules(
        db, tenant_id, target_obj_type, data.field_mappings, data.link_rules
    )

    trigger = WebhookTrigger(
        tenant_id=tenant_id,
        code=data.code,
        name=data.name.strip(),
        description=data.description,
        target_object_type_id=target_obj_type.id,
        external_id_path=data.external_id_path,
        field_mappings=[rule.model_dump() for rule in data.field_mappings],
        link_rules=[rule.model_dump() for rule in data.link_rules],
        enabled=data.enabled,
    )
    db.add(trigger)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise ConflictError(f"Webhook 触发器编码 '{data.code}' 已存在")

    await db.refresh(trigger)
    return trigger


async def list_triggers(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        *,
        enabled: bool | None = None,
) -> list[WebhookTrigger]:
    """查询当前租户下的 Webhook 触发器列表"""
    stmt = select(WebhookTrigger).where(WebhookTrigger.tenant_id == tenant_id)
    if enabled is not None:
        stmt = stmt.where(WebhookTrigger.enabled == enabled)
    stmt = stmt.order_by(WebhookTrigger.created_at.desc())
    return list(await db.scalars(stmt))


async def get_trigger(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        trigger_id: uuid.UUID,
) -> WebhookTrigger:
    """按 ID 获取当前租户下的 Webhook 触发器"""
    trigger: WebhookTrigger | None = await db.scalar(
        select(WebhookTrigger).where(
            WebhookTrigger.tenant_id == tenant_id,
            WebhookTrigger.id == trigger_id,
        )
    )
    if trigger is None:
        raise NotFoundError("Webhook 触发器不存在")
    return trigger


async def update_trigger(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        trigger_id: uuid.UUID,
        data: WebhookTriggerUpdate,
) -> WebhookTrigger:
    """局部更新 Webhook 触发器，并在落库前重新校验映射与建边规则"""
    trigger = await get_trigger(db, tenant_id, trigger_id)
    updates = data.model_dump(exclude_unset=True)
    if not updates:
        return trigger

    for non_null_field in ("name", "external_id_path", "field_mappings", "link_rules", "enabled"):
        if non_null_field in updates and updates[non_null_field] is None:
            raise BadRequestError(f"字段 '{non_null_field}' 不能为空")

    target_obj_type: ObjectType | None = await db.scalar(
        select(ObjectType).where(
            ObjectType.tenant_id == tenant_id,
            ObjectType.id == trigger.target_object_type_id,
        )
    )
    if target_obj_type is None:
        raise NotFoundError("触发器关联的目标对象类型不存在")

    merged_mappings = (
        data.field_mappings
        if "field_mappings" in updates and data.field_mappings is not None
        else [FieldMappingRule.model_validate(item) for item in trigger.field_mappings]
    )
    merged_links = (
        data.link_rules
        if "link_rules" in updates and data.link_rules is not None
        else [LinkRule.model_validate(item) for item in trigger.link_rules]
    )
    await _validate_trigger_rules(
        db, tenant_id, target_obj_type, merged_mappings, merged_links
    )

    for field, value in updates.items():
        if field == "name" and isinstance(value, str):
            value = value.strip()
        setattr(trigger, field, value)

    await db.commit()
    await db.refresh(trigger)
    return trigger


async def delete_trigger(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        trigger_id: uuid.UUID,
) -> None:
    """删除 Webhook 触发器（历史 webhook_deliveries 无外键约束，不受影响）"""
    trigger = await get_trigger(db, tenant_id, trigger_id)
    await db.delete(trigger)
    await db.commit()


# ---------------------------------------------------------------------------
# 外部入站执行引擎
# ---------------------------------------------------------------------------


async def _apply_link_rules(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        trigger_code: str,
        link_rules: list[dict[str, Any]],
        current_obj_id: uuid.UUID,
        payload: dict[str, Any],
) -> tuple[list[uuid.UUID], list[dict[str, Any]]]:
    """
    按触发器的 link_rules 自动维护关系边：
    - 幂等性：相同 (link_type, source, target) 已存在时直接复用，不报错
    - replace_existing=True：自动清理当前实体在同关系类型同方向上的旧边（通过 delete_link 保留审计）
    - ignore_missing_peer=True：对端实体不存在时记入 skipped_links 跳过
    """
    linked_ids: list[uuid.UUID] = []
    skipped_links: list[dict[str, Any]] = []

    for rule in link_rules:
        link_type_code: str = rule["link_type_code"]
        direction: str = rule.get("direction", "out")
        peer_type_code: str = rule["peer_object_type_code"]
        peer_path: str = rule["peer_external_id_path"]
        ignore_missing: bool = bool(rule.get("ignore_missing_peer", False))
        replace_existing: bool = bool(rule.get("replace_existing", False))

        present, peer_ext_ids = extract_peer_external_ids(payload, peer_path)
        if not present:
            continue

        link_type: LinkType | None = await db.scalar(
            select(LinkType).where(
                LinkType.tenant_id == tenant_id,
                LinkType.code == link_type_code,
            )
        )
        if link_type is None or link_type.status != "active":
            raise BadRequestError(f"关系类型 '{link_type_code}' 不存在或已归档")
        link_type_id = link_type.id

        peer_type = await _get_active_object_type_by_code(db, tenant_id, peer_type_code)
        peer_type_id = peer_type.id

        # 解析本次报文对应的全部对端对象实例
        resolved_peer_ids: list[uuid.UUID] = []
        for peer_ext_id in peer_ext_ids:
            peer_obj_id: uuid.UUID | None = await db.scalar(
                select(OntologyObject.id).where(
                    OntologyObject.tenant_id == tenant_id,
                    OntologyObject.object_type_id == peer_type_id,
                    OntologyObject.external_id == peer_ext_id,
                )
            )
            if peer_obj_id is None:
                if ignore_missing:
                    skipped_links.append(
                        {
                            "link_type_code": link_type_code,
                            "peer_object_type_code": peer_type_code,
                            "peer_external_id": peer_ext_id,
                            "reason": "对端实体不存在（ignore_missing_peer=True 已跳过）",
                        }
                    )
                    continue
                raise NotFoundError(
                    f"自动建边失败：未找到 {peer_type_code}(external_id='{peer_ext_id}')"
                )
            resolved_peer_ids.append(peer_obj_id)

        # 若开启 replace_existing，先清理同关系类型同方向上不在本次目标集合里的旧边
        if replace_existing:
            if direction == "out":
                existing_edges = list(
                    await db.scalars(
                        select(OntologyLink).where(
                            OntologyLink.tenant_id == tenant_id,
                            OntologyLink.link_type_id == link_type_id,
                            OntologyLink.source_object_id == current_obj_id,
                        )
                    )
                )
                target_set = set(resolved_peer_ids)
                old_edge_ids = [
                    edge.id for edge in existing_edges if edge.target_object_id not in target_set
                ]
            else:
                existing_edges = list(
                    await db.scalars(
                        select(OntologyLink).where(
                            OntologyLink.tenant_id == tenant_id,
                            OntologyLink.link_type_id == link_type_id,
                            OntologyLink.target_object_id == current_obj_id,
                        )
                    )
                )
                source_set = set(resolved_peer_ids)
                old_edge_ids = [
                    edge.id for edge in existing_edges if edge.source_object_id not in source_set
                ]

            for old_edge_id in old_edge_ids:
                await ontology_link_service.delete_link(
                    db,
                    tenant_id,
                    old_edge_id,
                    actor_type="webhook",
                    actor_id=trigger_code,
                    auto_commit=False,
                )

        # 逐条幂等建边（完全相同的边已存在则直接复用）
        for peer_id in resolved_peer_ids:
            if direction == "out":
                source_id, target_id = current_obj_id, peer_id
            else:
                source_id, target_id = peer_id, current_obj_id

            existing_link_id: uuid.UUID | None = await db.scalar(
                select(OntologyLink.id)
                .where(
                    OntologyLink.tenant_id == tenant_id,
                    OntologyLink.link_type_id == link_type_id,
                    OntologyLink.source_object_id == source_id,
                    OntologyLink.target_object_id == target_id,
                )
                .limit(1)
            )
            if existing_link_id is not None:
                linked_ids.append(existing_link_id)
                continue

            link = await ontology_link_service.create_link(
                db,
                tenant_id,
                LinkCreate(
                    link_type_code=link_type_code,
                    source_object_id=source_id,
                    target_object_id=target_id,
                    properties={},
                ),
                actor_type="webhook",
                actor_id=trigger_code,
                auto_commit=False,
            )
            linked_ids.append(link.id)

    return linked_ids, skipped_links


async def _save_delivery(
        db: AsyncSession,
        *,
        tenant_id: uuid.UUID,
        trigger_id: uuid.UUID | None,
        trigger_code: str,
        api_key_id: uuid.UUID,
        status: str,
        request_payload: dict[str, Any],
        mapped_result: dict[str, Any] | None,
        error_message: str | None,
        duration_ms: int,
) -> WebhookDelivery:
    delivery = WebhookDelivery(
        tenant_id=tenant_id,
        trigger_id=trigger_id,
        trigger_code=trigger_code,
        api_key_id=api_key_id,
        status=status,
        request_payload=request_payload,
        mapped_result=mapped_result,
        error_message=error_message,
        duration_ms=duration_ms,
    )
    db.add(delivery)
    await db.commit()
    await db.refresh(delivery)
    return delivery


async def invoke_webhook(
        db: AsyncSession,
        api_key: ApiKey,
        trigger_code: str,
        payload: dict[str, Any],
) -> WebhookInvokeOut:
    """
    执行入站 Webhook 触发器：
    1. 按 api_key.tenant_id + trigger_code 定位启用的触发器
    2. 按 field_mappings 映射上游报文 -> 调用 upsert_object 幂等同步实体
    3. 按 link_rules 自动维护关联关系
    4. 无论成功还是失败，均记录 WebhookDelivery 日志供联调排查
    """
    start = time.perf_counter()
    # 提前提取标量 ID，避免 rollback 后访问 ORM 过期属性触发异步延迟加载报错
    tenant_id = api_key.tenant_id
    api_key_id = api_key.id
    trigger_id: uuid.UUID | None = None
    mapped_result: dict[str, Any] | None = None

    try:
        trigger: WebhookTrigger | None = await db.scalar(
            select(WebhookTrigger).where(
                WebhookTrigger.tenant_id == tenant_id,
                WebhookTrigger.code == trigger_code,
            )
        )
        if trigger is None:
            raise NotFoundError(f"Webhook 触发器 '{trigger_code}' 不存在")
        trigger_id = trigger.id
        if not trigger.enabled:
            raise BadRequestError(f"Webhook 触发器 '{trigger_code}' 已停用")

        external_id_path = trigger.external_id_path
        field_mappings = list(trigger.field_mappings or [])
        link_rules = list(trigger.link_rules or [])
        target_object_type_id = trigger.target_object_type_id

        target_obj_type: ObjectType | None = await db.scalar(
            select(ObjectType).where(
                ObjectType.tenant_id == tenant_id,
                ObjectType.id == target_object_type_id,
            )
        )
        if target_obj_type is None or target_obj_type.status != "active":
            raise BadRequestError("触发器关联的目标对象类型不存在或已归档")
        target_type_code = target_obj_type.code

        external_id, mapped_props = map_payload_to_object(
            external_id_path,
            field_mappings,
            payload,
        )

        obj, created = await ontology_object_service.upsert_object(
            db,
            tenant_id,
            ObjectUpsert(
                object_type_code=target_type_code,
                external_id=external_id,
                properties=mapped_props,
            ),
            actor_type="webhook",
            actor_id=trigger_code,
            auto_commit=False,
        )
        obj_id = obj.id
        obj_embedding_status = obj.embedding_status
        obj_event_id: uuid.UUID | None = getattr(obj, "_last_event_id", None)

        # 同一事务内完成对象同步 + 自动建边 + Delivery 日志写入；若任意建边失败则整笔回滚，避免脏对象残留
        mapped_result = {
            "object_type_code": target_type_code,
            "external_id": external_id,
            "object_id": str(obj_id),
            "created": created,
            "embedding_status": obj_embedding_status,
            "event_id": str(obj_event_id) if obj_event_id else None,
            "properties": mapped_props,
            "linked_ids": [],
            "skipped_links": [],
        }

        linked_ids, skipped_links = await _apply_link_rules(
            db, tenant_id, trigger_code, link_rules, obj_id, payload
        )

        mapped_result["linked_ids"] = [str(lid) for lid in linked_ids]
        mapped_result["skipped_links"] = skipped_links
        duration_ms = int((time.perf_counter() - start) * 1000)

        delivery = await _save_delivery(
            db,
            tenant_id=tenant_id,
            trigger_id=trigger_id,
            trigger_code=trigger_code,
            api_key_id=api_key_id,
            status="success",
            request_payload=payload,
            mapped_result=mapped_result,
            error_message=None,
            duration_ms=duration_ms,
        )

        return WebhookInvokeOut(
            delivery_id=delivery.id,
            trigger_code=trigger_code,
            object_id=obj_id,
            external_id=external_id,
            created=created,
            embedding_status=obj_embedding_status,
            event_id=obj_event_id,
            linked_ids=linked_ids,
            skipped_links=skipped_links,
        )

    except Exception as exc:
        duration_ms = int((time.perf_counter() - start) * 1000)
        error_msg = exc.message if isinstance(exc, AppException) else str(exc)

        try:
            await db.rollback()
            await _save_delivery(
                db,
                tenant_id=tenant_id,
                trigger_id=trigger_id,
                trigger_code=trigger_code,
                api_key_id=api_key_id,
                status="failed",
                request_payload=payload,
                mapped_result=mapped_result,
                error_message=error_msg,
                duration_ms=duration_ms,
            )
        except Exception:
            logger.exception("Failed to record webhook failure delivery for '%s'", trigger_code)

        raise


# ---------------------------------------------------------------------------
# 调用日志查询
# ---------------------------------------------------------------------------


async def list_deliveries(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        *,
        trigger_code: str | None = None,
        status: str | None = None,
        page: int = 1,
        page_size: int = 20,
) -> tuple[list[WebhookDelivery], int]:
    """分页倒序查询当前租户的 Webhook 调用日志"""
    conditions = [WebhookDelivery.tenant_id == tenant_id]
    if trigger_code:
        conditions.append(WebhookDelivery.trigger_code == trigger_code)
    if status:
        conditions.append(WebhookDelivery.status == status)

    total = (
        await db.scalar(
            select(func.count()).select_from(WebhookDelivery).where(*conditions)
        )
        or 0
    )
    if total == 0:
        return [], 0

    stmt = (
        select(WebhookDelivery)
        .where(*conditions)
        .order_by(WebhookDelivery.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    items = list(await db.scalars(stmt))
    return items, total
