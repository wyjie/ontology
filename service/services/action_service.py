"""
本体受控写回动作（ActionType）配置管理与执行引擎（M3 Step 1）
"""
import copy
import logging
import re
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from core.cache import invalidate_tenant_schema_cache
from core.exceptions import BadRequestError, ConflictError, NotFoundError
from core.ssrf import safe_http_request
from core.tracing import get_trigger_chain, get_trigger_depth
from models.action import ActionType
from models.ontology import LinkType, ObjectType, OntologyEvent, OntologyLink
from schemas.action import (
    ActionExecuteOut,
    ActionOperation,
    ActionTypeCreate,
    ActionTypeUpdate,
)
from schemas.ontology_link import LinkCreate, LinkUpdate
from schemas.ontology_object import ObjectCreate, ObjectUpdate
from services import ontology_link_service, ontology_object_service
from services.ontology_validator import validate_properties
from services.webhook_mapper import extract_by_path

logger = logging.getLogger(__name__)

_EXACT_PLACEHOLDER_RE = re.compile(r"^\{\{\s*([a-zA-Z0-9_.]+)\s*\}\}$")
_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_.]+)\s*\}\}")


# ---------------------------------------------------------------------------
# 内部辅助函数：模板渲染、配置校验、外部异步回调
# ---------------------------------------------------------------------------


def render_template(template: Any, context: dict[str, Any]) -> Any:
    """
    安全渲染动作配置中的 "{{var}}" / "{{step_0.object_id}}" 占位符（绝不使用 eval）：
    - 若字符串整体是单个占位符（如 "{{price}}"），保留原数据类型（float / int / list / None 等）
    - 若字符串混有普通文本（如 "交接备注: {{note}}"），执行字符串插值
    - 字典与列表递归渲染
    """
    if isinstance(template, str):
        exact = _EXACT_PLACEHOLDER_RE.match(template)
        if exact:
            var_path = exact.group(1)
            found, val = extract_by_path(context, var_path)
            if not found:
                raise BadRequestError(f"动作模板引用了未定义参数: '{var_path}'")
            return copy.deepcopy(val)

        def _replace(match: re.Match[str]) -> str:
            var_path = match.group(1)
            found, val = extract_by_path(context, var_path)
            if not found:
                raise BadRequestError(f"动作模板引用了未定义参数: '{var_path}'")
            return "" if val is None else str(val)

        return _PLACEHOLDER_RE.sub(_replace, template)

    if isinstance(template, dict):
        return {k: render_template(v, context) for k, v in template.items()}

    if isinstance(template, list):
        return [render_template(item, context) for item in template]

    return copy.deepcopy(template)


def _parse_uuid(raw: Any, field_label: str) -> uuid.UUID:
    if isinstance(raw, uuid.UUID):
        return raw
    if isinstance(raw, str):
        try:
            return uuid.UUID(raw.strip())
        except ValueError:
            pass
    raise BadRequestError(f"动作步骤中 '{field_label}' 不是有效的 UUID: {raw!r}")


async def _validate_action_operations(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        operations: list[ActionOperation],
) -> None:
    """配置期强校验：确保所有操作引用的对象类型和关系类型均属于当前租户且处于启用态"""
    for op in operations:
        if op.type in ("create_object", "batch_create_objects"):
            obj_type: ObjectType | None = await db.scalar(
                select(ObjectType).where(
                    ObjectType.tenant_id == tenant_id,
                    ObjectType.code == op.object_type_code,
                )
            )
            if obj_type is None:
                raise NotFoundError(f"操作引用的对象类型 '{op.object_type_code}' 不存在")
            if obj_type.status != "active":
                raise BadRequestError(f"操作引用的对象类型 '{op.object_type_code}' 已归档")
            if op.type == "batch_create_objects" and op.link_type_code:
                link_type: LinkType | None = await db.scalar(
                    select(LinkType).where(
                        LinkType.tenant_id == tenant_id,
                        LinkType.code == op.link_type_code,
                    )
                )
                if link_type is None:
                    raise NotFoundError(f"操作引用的关系类型 '{op.link_type_code}' 不存在")
                if link_type.status != "active":
                    raise BadRequestError(f"操作引用的关系类型 '{op.link_type_code}' 已归档")
        elif op.type in ("create_link", "replace_link", "delete_link"):
            link_type: LinkType | None = await db.scalar(
                select(LinkType).where(
                    LinkType.tenant_id == tenant_id,
                    LinkType.code == op.link_type_code,
                )
            )
            if link_type is None:
                raise NotFoundError(f"操作引用的关系类型 '{op.link_type_code}' 不存在")
            if link_type.status != "active":
                raise BadRequestError(f"操作引用的关系类型 '{op.link_type_code}' 已归档")


async def _resolve_target_object_type_codes(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        input_schema: list[dict[str, Any]],
        operations: list[dict[str, Any]],
        explicit_codes: list[str] | None = None,
) -> list[str]:
    """
    解析动作关联的目标对象类型编码列表（target_object_type_codes）：
    - 若显式传入非空列表：校验每个编码均在当前租户存在，去重保序返回
    - 若未显式传入或传空列表：自动从 operations、关联 LinkType 起终点、input_schema[].ref_object_type_code
      以及 `<object_type_code>_id` 参数命名约定中推导
    """
    obj_types = list(
        await db.scalars(
            select(ObjectType).where(ObjectType.tenant_id == tenant_id)
        )
    )
    code_by_id = {ot.id: ot.code for ot in obj_types}
    valid_codes = {ot.code for ot in obj_types}

    if explicit_codes:
        deduped: list[str] = []
        for raw in explicit_codes:
            code = raw.strip()
            if not code:
                continue
            if code not in valid_codes:
                raise BadRequestError(f"target_object_type_codes 包含不存在的对象类型: '{code}'")
            if code not in deduped:
                deduped.append(code)
        return deduped

    link_types = list(
        await db.scalars(
            select(LinkType).where(LinkType.tenant_id == tenant_id)
        )
    )
    lt_by_code = {lt.code: lt for lt in link_types}

    derived: list[str] = []

    def _add(code: str | None) -> None:
        if code and code in valid_codes and code not in derived:
            derived.append(code)

    for op in operations:
        op_type = op.get("type")
        if op_type in ("create_object", "batch_create_objects"):
            _add(op.get("object_type_code"))
        link_code = op.get("link_type_code")
        if link_code and link_code in lt_by_code:
            lt = lt_by_code[link_code]
            _add(code_by_id.get(lt.source_type_id))
            _add(code_by_id.get(lt.target_type_id))

    for prop in input_schema:
        _add(prop.get("ref_object_type_code"))
        name = str(prop.get("name") or "").strip()
        if name.endswith("_id") and len(name) > 3:
            stem = name[:-3]
            _add(stem)
            for prefix in ("new_", "target_", "source_"):
                if stem.startswith(prefix):
                    _add(stem[len(prefix):])

    return derived


async def dispatch_outbound_webhook(url: str, payload: dict[str, Any]) -> None:
    """后台异步向外部业务系统 POST 通知动作执行结果（经由 SSRF 安全防线，失败仅记录日志）"""
    try:
        status_code, _, body_bytes = await safe_http_request(
            "POST",
            url,
            json_body=payload,
            timeout=10.0,
        )
        if status_code >= 400:
            logger.warning(
                "Outbound action webhook %s returned HTTP %s: %s",
                url,
                status_code,
                body_bytes.decode("utf-8", errors="replace")[:300],
            )
        else:
            logger.info("Outbound action webhook %s succeeded (HTTP %s)", url, status_code)
    except BadRequestError as exc:
        logger.warning("Blocked outbound action webhook %s due to SSRF policy: %s", url, exc.message)
    except Exception:
        logger.exception("Outbound action webhook %s failed", url)


# ---------------------------------------------------------------------------
# ActionType 配置 CRUD
# ---------------------------------------------------------------------------


async def create_action_type(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        data: ActionTypeCreate,
) -> ActionType:
    """在当前租户下创建 ActionType"""
    exists = await db.scalar(
        select(ActionType.id)
        .where(ActionType.tenant_id == tenant_id, ActionType.code == data.code)
        .limit(1)
    )
    if exists is not None:
        raise ConflictError(f"动作类型编码 '{data.code}' 已存在")

    await _validate_action_operations(db, tenant_id, data.operations)
    input_schema_dicts = [prop.model_dump() for prop in data.input_schema]
    operation_dicts = [op.model_dump() for op in data.operations]
    target_codes = await _resolve_target_object_type_codes(
        db,
        tenant_id,
        input_schema_dicts,
        operation_dicts,
        explicit_codes=data.target_object_type_codes,
    )

    action = ActionType(
        tenant_id=tenant_id,
        code=data.code,
        name=data.name.strip(),
        description=data.description,
        input_schema=input_schema_dicts,
        operations=operation_dicts,
        require_approval=data.require_approval,
        outbound_webhook_url=data.outbound_webhook_url,
        target_object_type_codes=target_codes,
    )
    db.add(action)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise ConflictError(f"动作类型编码 '{data.code}' 已存在")

    await invalidate_tenant_schema_cache(tenant_id)
    await db.refresh(action)
    return action


async def list_action_types(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        *,
        status: str | None = None,
) -> list[ActionType]:
    """查询当前租户下的 ActionType 列表"""
    stmt = select(ActionType).where(ActionType.tenant_id == tenant_id)
    if status is not None:
        stmt = stmt.where(ActionType.status == status)
    stmt = stmt.order_by(ActionType.created_at)
    return list(await db.scalars(stmt))


async def get_action_type(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        action_id: uuid.UUID,
) -> ActionType:
    """按 ID 获取当前租户下的 ActionType"""
    action: ActionType | None = await db.scalar(
        select(ActionType).where(
            ActionType.tenant_id == tenant_id,
            ActionType.id == action_id,
        )
    )
    if action is None:
        raise NotFoundError("动作类型不存在")
    return action


async def update_action_type(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        action_id: uuid.UUID,
        data: ActionTypeUpdate,
) -> ActionType:
    """局部更新 ActionType，修改 operations 时重新做配置期强校验"""
    action = await get_action_type(db, tenant_id, action_id)
    updates = data.model_dump(exclude_unset=True)
    if not updates:
        return action

    for non_null_field in ("name", "input_schema", "operations", "require_approval", "status"):
        if non_null_field in updates and updates[non_null_field] is None:
            raise BadRequestError(f"字段 '{non_null_field}' 不能为空")

    if "operations" in updates and data.operations is not None:
        await _validate_action_operations(db, tenant_id, data.operations)

    explicit_target_codes = updates.pop("target_object_type_codes", None)
    has_explicit_target_field = "target_object_type_codes" in data.model_fields_set

    for field, value in updates.items():
        if field == "name" and isinstance(value, str):
            value = value.strip()
        setattr(action, field, value)

    if has_explicit_target_field or (
        ("operations" in updates or "input_schema" in updates)
        and not action.target_object_type_codes
    ):
        action.target_object_type_codes = await _resolve_target_object_type_codes(
            db,
            tenant_id,
            list(action.input_schema or []),
            list(action.operations or []),
            explicit_codes=explicit_target_codes if has_explicit_target_field else None,
        )

    await db.commit()
    await invalidate_tenant_schema_cache(tenant_id)
    await db.refresh(action)
    return action


async def delete_action_type(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        action_id: uuid.UUID,
) -> None:
    """删除 ActionType（历史 action.executed 审计日志无外键约束，不受影响）"""
    action = await get_action_type(db, tenant_id, action_id)
    await db.delete(action)
    await db.commit()
    await invalidate_tenant_schema_cache(tenant_id)


# ---------------------------------------------------------------------------
# ActionType 执行引擎
# ---------------------------------------------------------------------------


async def execute_action(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        action_code: str,
        params: dict[str, Any],
        *,
        actor_type: str,
        actor_id: str | None,
) -> tuple[ActionExecuteOut, list[uuid.UUID], str | None, list[uuid.UUID]]:
    """
    在单个数据库事务内原子执行租户定义的受控写回动作：
    1. 校验 ActionType 存在且启用
    2. 复用 validate_properties 按 input_schema 严格校验动作入参
    3. 顺序执行 operations（所有子操作 auto_commit=False，支持 {{step_i.xxx}} 链式引用）
    4. 写入高层业务语义审计事件 action.executed，并统一 commit（任一步骤异常则整笔回滚）

    返回：(ActionExecuteOut, 待异步向量化的对象 ID 列表, 可选外部回调 URL, 本次产出的待派发事件 ID 列表)
    """
    action: ActionType | None = await db.scalar(
        select(ActionType).where(
            ActionType.tenant_id == tenant_id,
            ActionType.code == action_code,
        )
    )
    if action is None:
        raise NotFoundError(f"动作类型 '{action_code}' 不存在")
    if action.status != "active":
        raise BadRequestError(f"动作类型 '{action_code}' 已归档，不能执行")

    # 提前取出标量与配置快照，避免回滚或提交后再访问 ORM 实例
    action_name = action.name
    input_schema = list(action.input_schema or [])
    operations = list(action.operations or [])
    outbound_url = action.outbound_webhook_url

    # 1. 严格校验动作入参
    cleaned_params = validate_properties(input_schema, params, partial=False)

    # 2. 按顺序执行声明式本体操作（已声明但未传入的可选入参补默认 None，防止引用可选模板报错）
    ctx: dict[str, Any] = dict(cleaned_params)
    for prop_def in input_schema:
        prop_name = prop_def.get("name")
        if prop_name and prop_name not in ctx:
            ctx[prop_name] = None
    results: list[dict[str, Any]] = []
    affected_object_ids: list[uuid.UUID] = []
    pending_embed_ids: list[uuid.UUID] = []
    emitted_event_ids: list[uuid.UUID] = []

    def _track_object(obj_id: uuid.UUID, embedding_status: str, event_id: uuid.UUID | None) -> None:
        if obj_id not in affected_object_ids:
            affected_object_ids.append(obj_id)
        if embedding_status == "pending" and obj_id not in pending_embed_ids:
            pending_embed_ids.append(obj_id)
        if event_id is not None and event_id not in emitted_event_ids:
            emitted_event_ids.append(event_id)

    def _track_event(event_id: uuid.UUID | None) -> None:
        if event_id is not None and event_id not in emitted_event_ids:
            emitted_event_ids.append(event_id)

    try:
        for idx, op in enumerate(operations):
            op_type = op["type"]
            step_result: dict[str, Any]

            if op_type == "create_object":
                rendered_ext = (
                    render_template(op["external_id_expr"], ctx)
                    if op.get("external_id_expr") is not None
                    else None
                )
                ext_id = str(rendered_ext).strip() if rendered_ext is not None else None
                if ext_id == "":
                    ext_id = None
                rendered_props = render_template(op.get("properties") or {}, ctx)
                obj = await ontology_object_service.create_object(
                    db,
                    tenant_id,
                    ObjectCreate(
                        object_type_code=op["object_type_code"],
                        external_id=ext_id,
                        properties=rendered_props,
                    ),
                    actor_type=actor_type,
                    actor_id=actor_id,
                    auto_commit=False,
                )
                _track_object(obj.id, obj.embedding_status, getattr(obj, "_last_event_id", None))
                step_result = {
                    "step": idx,
                    "type": op_type,
                    "object_id": str(obj.id),
                    "version": obj.version,
                    "state": obj.state,
                }

            elif op_type == "update_object":
                target_id = _parse_uuid(
                    render_template(op["object_id_expr"], ctx),
                    f"operations[{idx}].object_id_expr",
                )
                rendered_props = render_template(op.get("properties") or {}, ctx)
                obj = await ontology_object_service.update_object(
                    db,
                    tenant_id,
                    target_id,
                    ObjectUpdate(properties=rendered_props, expected_version=None),
                    actor_type=actor_type,
                    actor_id=actor_id,
                    auto_commit=False,
                )
                _track_object(obj.id, obj.embedding_status, getattr(obj, "_last_event_id", None))
                step_result = {
                    "step": idx,
                    "type": op_type,
                    "object_id": str(obj.id),
                    "version": obj.version,
                    "state": obj.state,
                }

            elif op_type == "create_link":
                link_type_code = op["link_type_code"]
                raw_source = render_template(op["source_id_expr"], ctx)
                raw_target = render_template(op["target_id_expr"], ctx)
                if op.get("skip_if_empty") and (
                    raw_source is None
                    or raw_target is None
                    or (isinstance(raw_source, str) and not raw_source.strip())
                    or (isinstance(raw_target, str) and not raw_target.strip())
                ):
                    step_result = {
                        "step": idx,
                        "type": op_type,
                        "link_type_code": link_type_code,
                        "skipped": True,
                    }
                    results.append(step_result)
                    ctx[f"step_{idx}"] = step_result
                    continue

                source_id = _parse_uuid(
                    raw_source,
                    f"operations[{idx}].source_id_expr",
                )
                target_id = _parse_uuid(
                    raw_target,
                    f"operations[{idx}].target_id_expr",
                )
                rendered_props = render_template(op.get("properties") or {}, ctx)

                link_type_id = await db.scalar(
                    select(LinkType.id).where(
                        LinkType.tenant_id == tenant_id,
                        LinkType.code == link_type_code,
                    )
                )
                existing_link_id = (
                    await db.scalar(
                        select(OntologyLink.id)
                        .where(
                            OntologyLink.tenant_id == tenant_id,
                            OntologyLink.link_type_id == link_type_id,
                            OntologyLink.source_object_id == source_id,
                            OntologyLink.target_object_id == target_id,
                        )
                        .limit(1)
                    )
                    if link_type_id is not None
                    else None
                )

                if existing_link_id is not None:
                    if rendered_props:
                        link = await ontology_link_service.update_link(
                            db,
                            tenant_id,
                            existing_link_id,
                            LinkUpdate(properties=rendered_props),
                            actor_type=actor_type,
                            actor_id=actor_id,
                            auto_commit=False,
                        )
                        link_id_val = link.id
                    else:
                        link_id_val = existing_link_id
                    created_flag = False
                else:
                    link = await ontology_link_service.create_link(
                        db,
                        tenant_id,
                        LinkCreate(
                            link_type_code=link_type_code,
                            source_object_id=source_id,
                            target_object_id=target_id,
                            properties=rendered_props,
                        ),
                        actor_type=actor_type,
                        actor_id=actor_id,
                        auto_commit=False,
                    )
                    _track_event(getattr(link, "_last_event_id", None))
                    link_id_val = link.id
                    created_flag = True

                step_result = {
                    "step": idx,
                    "type": op_type,
                    "link_id": str(link_id_val),
                    "created": created_flag,
                }

            elif op_type == "replace_link":
                link_type_code = op["link_type_code"]
                direction = op.get("direction", "out")
                main_id = _parse_uuid(
                    render_template(op["object_id_expr"], ctx),
                    f"operations[{idx}].object_id_expr",
                )
                peer_id = _parse_uuid(
                    render_template(op["peer_id_expr"], ctx),
                    f"operations[{idx}].peer_id_expr",
                )
                rendered_props = render_template(op.get("properties") or {}, ctx)

                link_type: LinkType | None = await db.scalar(
                    select(LinkType).where(
                        LinkType.tenant_id == tenant_id,
                        LinkType.code == link_type_code,
                    )
                )
                if link_type is None or link_type.status != "active":
                    raise BadRequestError(f"关系类型 '{link_type_code}' 不存在或已归档")
                link_type_id = link_type.id

                # 删除当前实体在同关系类型同方向上指向其他对端的旧边
                if direction == "out":
                    source_id, target_id = main_id, peer_id
                    existing_edges = list(
                        await db.scalars(
                            select(OntologyLink).where(
                                OntologyLink.tenant_id == tenant_id,
                                OntologyLink.link_type_id == link_type_id,
                                OntologyLink.source_object_id == main_id,
                            )
                        )
                    )
                    old_edge_ids = [e.id for e in existing_edges if e.target_object_id != peer_id]
                else:
                    source_id, target_id = peer_id, main_id
                    existing_edges = list(
                        await db.scalars(
                            select(OntologyLink).where(
                                OntologyLink.tenant_id == tenant_id,
                                OntologyLink.link_type_id == link_type_id,
                                OntologyLink.target_object_id == main_id,
                            )
                        )
                    )
                    old_edge_ids = [e.id for e in existing_edges if e.source_object_id != peer_id]

                for old_edge_id in old_edge_ids:
                    await ontology_link_service.delete_link(
                        db,
                        tenant_id,
                        old_edge_id,
                        actor_type=actor_type,
                        actor_id=actor_id,
                        auto_commit=False,
                    )

                # 目标边已存在则按需更新属性，否则新建
                existing_target_link_id = await db.scalar(
                    select(OntologyLink.id)
                    .where(
                        OntologyLink.tenant_id == tenant_id,
                        OntologyLink.link_type_id == link_type_id,
                        OntologyLink.source_object_id == source_id,
                        OntologyLink.target_object_id == target_id,
                    )
                    .limit(1)
                )
                if existing_target_link_id is not None:
                    if rendered_props:
                        link = await ontology_link_service.update_link(
                            db,
                            tenant_id,
                            existing_target_link_id,
                            LinkUpdate(properties=rendered_props),
                            actor_type=actor_type,
                            actor_id=actor_id,
                            auto_commit=False,
                        )
                        link_id_val = link.id
                    else:
                        link_id_val = existing_target_link_id
                else:
                    link = await ontology_link_service.create_link(
                        db,
                        tenant_id,
                        LinkCreate(
                            link_type_code=link_type_code,
                            source_object_id=source_id,
                            target_object_id=target_id,
                            properties=rendered_props,
                        ),
                        actor_type=actor_type,
                        actor_id=actor_id,
                        auto_commit=False,
                    )
                    _track_event(getattr(link, "_last_event_id", None))
                    link_id_val = link.id

                step_result = {
                    "step": idx,
                    "type": op_type,
                    "link_id": str(link_id_val),
                    "replaced_count": len(old_edge_ids),
                }

            elif op_type == "delete_link":
                link_type_code = op["link_type_code"]
                source_id = _parse_uuid(
                    render_template(op["source_id_expr"], ctx),
                    f"operations[{idx}].source_id_expr",
                )
                target_id = _parse_uuid(
                    render_template(op["target_id_expr"], ctx),
                    f"operations[{idx}].target_id_expr",
                )
                link_type_id = await db.scalar(
                    select(LinkType.id).where(
                        LinkType.tenant_id == tenant_id,
                        LinkType.code == link_type_code,
                    )
                )
                existing_link_id = (
                    await db.scalar(
                        select(OntologyLink.id)
                        .where(
                            OntologyLink.tenant_id == tenant_id,
                            OntologyLink.link_type_id == link_type_id,
                            OntologyLink.source_object_id == source_id,
                            OntologyLink.target_object_id == target_id,
                        )
                        .limit(1)
                    )
                    if link_type_id is not None
                    else None
                )
                if existing_link_id is not None:
                    await ontology_link_service.delete_link(
                        db,
                        tenant_id,
                        existing_link_id,
                        actor_type=actor_type,
                        actor_id=actor_id,
                        auto_commit=False,
                    )
                    step_result = {
                        "step": idx,
                        "type": op_type,
                        "link_id": str(existing_link_id),
                        "deleted": True,
                    }
                else:
                    step_result = {
                        "step": idx,
                        "type": op_type,
                        "link_id": None,
                        "deleted": False,
                    }

            elif op_type == "batch_create_objects":
                obj_type_code = op["object_type_code"]
                raw_items = render_template(op["items_expr"], ctx)
                if not isinstance(raw_items, list) or len(raw_items) == 0:
                    raise BadRequestError(
                        f"operations[{idx}].items_expr 必须解析为非空对象数组"
                    )
                if len(raw_items) > 100:
                    raise BadRequestError("单次 batch_create_objects 最多支持创建 100 条对象")

                default_props = render_template(op.get("default_properties") or {}, ctx)
                if not isinstance(default_props, dict):
                    default_props = {}
                ext_field = op.get("external_id_field")

                target_obj_type: ObjectType | None = await db.scalar(
                    select(ObjectType).where(
                        ObjectType.tenant_id == tenant_id,
                        ObjectType.code == obj_type_code,
                    )
                )
                if target_obj_type is None or target_obj_type.status != "active":
                    raise BadRequestError(f"对象类型 '{obj_type_code}' 不存在或已归档")
                target_props_schema = list(target_obj_type.properties_schema or [])

                # 前置全量校验每条 item，保证任何一条属性非法时整批零写入
                prepared_items: list[tuple[str | None, dict[str, Any]]] = []
                for item_idx, raw_item in enumerate(raw_items):
                    if not isinstance(raw_item, dict):
                        raise BadRequestError(
                            f"operations[{idx}] 第 {item_idx + 1} 项必须是对象字典"
                        )
                    item_dict = dict(raw_item)
                    ext_val: str | None = None
                    if ext_field and ext_field in item_dict:
                        raw_ext = item_dict.pop(ext_field)
                        ext_val = str(raw_ext).strip() if raw_ext is not None else None
                        if ext_val == "":
                            ext_val = None
                    merged_props = {**default_props, **item_dict}
                    cleaned_item_props = validate_properties(
                        target_props_schema, merged_props, partial=False
                    )
                    prepared_items.append((ext_val, cleaned_item_props))

                # 若配置了自动挂边，前置校验父对象与关系类型存在
                link_type_code = op.get("link_type_code")
                link_direction = op.get("link_direction", "in")
                parent_id: uuid.UUID | None = None
                rendered_link_props: dict[str, Any] = {}
                if link_type_code:
                    parent_id = _parse_uuid(
                        render_template(op["parent_object_id_expr"], ctx),
                        f"operations[{idx}].parent_object_id_expr",
                    )
                    await ontology_object_service.get_object(db, tenant_id, parent_id)
                    rendered_link_props = render_template(op.get("link_properties") or {}, ctx)
                    if not isinstance(rendered_link_props, dict):
                        rendered_link_props = {}

                created_ids: list[str] = []
                created_link_ids: list[str] = []
                for ext_val, cleaned_item_props in prepared_items:
                    obj = await ontology_object_service.create_object(
                        db,
                        tenant_id,
                        ObjectCreate(
                            object_type_code=obj_type_code,
                            external_id=ext_val,
                            properties=cleaned_item_props,
                        ),
                        actor_type=actor_type,
                        actor_id=actor_id,
                        auto_commit=False,
                    )
                    _track_object(obj.id, obj.embedding_status, getattr(obj, "_last_event_id", None))
                    created_ids.append(str(obj.id))

                    if link_type_code and parent_id is not None:
                        src_id, tgt_id = (
                            (parent_id, obj.id)
                            if link_direction == "in"
                            else (obj.id, parent_id)
                        )
                        link = await ontology_link_service.create_link(
                            db,
                            tenant_id,
                            LinkCreate(
                                link_type_code=link_type_code,
                                source_object_id=src_id,
                                target_object_id=tgt_id,
                                properties=rendered_link_props,
                            ),
                            actor_type=actor_type,
                            actor_id=actor_id,
                            auto_commit=False,
                        )
                        _track_event(getattr(link, "_last_event_id", None))
                        created_link_ids.append(str(link.id))

                step_result = {
                    "step": idx,
                    "type": op_type,
                    "object_type_code": obj_type_code,
                    "created_count": len(created_ids),
                    "object_ids": created_ids,
                    "link_ids": created_link_ids,
                }
            else:
                raise BadRequestError(f"不支持的动作操作类型: {op_type}")

            results.append(step_result)
            ctx[f"step_{idx}"] = step_result

        # 3. 写入高层语义审计事件 action.executed（与全部操作同事务提交）
        action_event_id = uuid.uuid4()
        db.add(
            OntologyEvent(
                id=action_event_id,
                tenant_id=tenant_id,
                event_type="action.executed",
                object_id=affected_object_ids[0] if len(affected_object_ids) == 1 else None,
                actor_type=actor_type,
                actor_id=actor_id,
                after_data={
                    "action_code": action_code,
                    "action_name": action_name,
                    "params": cleaned_params,
                    "results": results,
                },
                trigger_depth=get_trigger_depth(),
                trigger_chain=get_trigger_chain(),
                dispatch_status="pending",
            )
        )
        _track_event(action_event_id)
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    out = ActionExecuteOut(
        action_code=action_code,
        action_name=action_name,
        results=results,
        affected_object_ids=affected_object_ids,
        outbound_webhook_dispatched=bool(outbound_url),
    )
    return out, pending_embed_ids, outbound_url, emitted_event_ids
