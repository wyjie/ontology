"""
可视化流程编排配置、发布、事件触发规则、运行记录与租户元模型上下文服务（M3 Step 2）
"""
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from core.cache import get_cached_schema, set_cached_schema
from core.exceptions import BadRequestError, ConflictError, NotFoundError
from models.action import ActionType
from models.ontology import LinkType, ObjectType
from models.workflow import Workflow, WorkflowRun, WorkflowTrigger, WorkflowVersion
from schemas.action import ActionTypeOut
from schemas.ontology import LinkTypeOut, ObjectTypeOut
from schemas.workflow import (
    OntologySchemaContextOut,
    WorkflowCreate,
    WorkflowGraph,
    WorkflowPublishRequest,
    WorkflowRunCreateInternal,
    WorkflowRunUpdateInternal,
    WorkflowTriggerCreate,
    WorkflowTriggerUpdate,
    WorkflowUpdate,
    validate_graph_for_publish,
)


# ---------------------------------------------------------------------------
# Workflow CRUD 与版本发布
# ---------------------------------------------------------------------------


async def create_workflow(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        created_by: uuid.UUID,
        data: WorkflowCreate,
) -> Workflow:
    exists = await db.scalar(
        select(Workflow.id)
        .where(Workflow.tenant_id == tenant_id, Workflow.code == data.code)
        .limit(1)
    )
    if exists is not None:
        raise ConflictError(f"流程编码 '{data.code}' 已存在")

    wf = Workflow(
        tenant_id=tenant_id,
        code=data.code,
        name=data.name.strip(),
        description=data.description,
        draft_graph=data.draft_graph.model_dump(),
        status="draft",
        created_by=created_by,
    )
    db.add(wf)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise ConflictError(f"流程编码 '{data.code}' 已存在")

    await db.refresh(wf)
    return wf


async def list_workflows(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        *,
        status: str | None = None,
) -> list[Workflow]:
    stmt = select(Workflow).where(Workflow.tenant_id == tenant_id)
    if status is not None:
        stmt = stmt.where(Workflow.status == status)
    stmt = stmt.order_by(Workflow.updated_at.desc())
    return list(await db.scalars(stmt))


async def get_workflow(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        workflow_id: uuid.UUID,
) -> Workflow:
    wf: Workflow | None = await db.scalar(
        select(Workflow).where(
            Workflow.tenant_id == tenant_id,
            Workflow.id == workflow_id,
        )
    )
    if wf is None:
        raise NotFoundError("编排流程不存在")
    return wf


async def update_workflow(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        workflow_id: uuid.UUID,
        data: WorkflowUpdate,
) -> Workflow:
    wf = await get_workflow(db, tenant_id, workflow_id)
    updates = data.model_dump(exclude_unset=True)
    if not updates:
        return wf

    for non_null_field in ("name", "draft_graph", "status"):
        if non_null_field in updates and updates[non_null_field] is None:
            raise BadRequestError(f"字段 '{non_null_field}' 不能为空")

    for field, value in updates.items():
        if field == "name" and isinstance(value, str):
            value = value.strip()
        setattr(wf, field, value)

    await db.commit()
    await db.refresh(wf)
    return wf


async def delete_workflow(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        workflow_id: uuid.UUID,
) -> None:
    wf = await get_workflow(db, tenant_id, workflow_id)
    await db.delete(wf)
    await db.commit()


async def publish_workflow(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        workflow_id: uuid.UUID,
        published_by: uuid.UUID,
        data: WorkflowPublishRequest,
) -> WorkflowVersion:
    """
    发布流程当前草稿：
    1. 对 draft_graph 执行完整拓扑校验（单 start、至少一 end、无悬空边、可达性）
    2. 校验画布中所有 ontology_action 节点引用的 action_code 在当前租户存在且启用
    3. 生成递增版本号的不可变 WorkflowVersion 快照并切换 workflows.published_version_id
    """
    wf = await get_workflow(db, tenant_id, workflow_id)
    if wf.status == "archived":
        raise BadRequestError("已归档的流程不能发布，请先恢复为草稿")

    try:
        graph = WorkflowGraph.model_validate(wf.draft_graph or {})
        validate_graph_for_publish(graph)
    except ValueError as exc:
        raise BadRequestError(f"画布校验未通过，无法发布: {exc}")

    # 校验画布中引用的 ActionType 均存在且处于启用态
    action_codes = {
        node.config["action_code"].strip()
        for node in graph.nodes
        if node.type == "ontology_action"
    }
    if action_codes:
        active_codes = set(
            await db.scalars(
                select(ActionType.code).where(
                    ActionType.tenant_id == tenant_id,
                    ActionType.code.in_(action_codes),
                    ActionType.status == "active",
                )
            )
        )
        missing_actions = sorted(action_codes - active_codes)
        if missing_actions:
            raise BadRequestError(
                f"画布引用的 ActionType 不存在或已归档: {missing_actions}"
            )

    max_ver = (
        await db.scalar(
            select(func.max(WorkflowVersion.version_no)).where(
                WorkflowVersion.workflow_id == wf.id
            )
        )
        or 0
    )

    version = WorkflowVersion(
        tenant_id=tenant_id,
        workflow_id=wf.id,
        version_no=max_ver + 1,
        graph_json=graph.model_dump(),
        changelog=data.changelog,
        published_by=published_by,
    )
    db.add(version)
    await db.flush()

    wf.published_version_id = version.id
    wf.status = "published"
    await db.commit()
    await db.refresh(version)
    return version


async def list_versions(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        workflow_id: uuid.UUID,
) -> list[WorkflowVersion]:
    await get_workflow(db, tenant_id, workflow_id)
    stmt = (
        select(WorkflowVersion)
        .where(
            WorkflowVersion.tenant_id == tenant_id,
            WorkflowVersion.workflow_id == workflow_id,
        )
        .order_by(WorkflowVersion.version_no.desc())
    )
    return list(await db.scalars(stmt))


async def get_published_version(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        workflow_id: uuid.UUID,
) -> WorkflowVersion:
    """供 agent-runtime 拉取指定流程当前已发布的冻结画布版本"""
    wf = await get_workflow(db, tenant_id, workflow_id)
    if wf.status != "published" or wf.published_version_id is None:
        raise BadRequestError(f"流程 '{wf.code}' 尚未发布，无法运行")

    version: WorkflowVersion | None = await db.scalar(
        select(WorkflowVersion).where(
            WorkflowVersion.tenant_id == tenant_id,
            WorkflowVersion.id == wf.published_version_id,
        )
    )
    if version is None:
        raise NotFoundError("流程已发布版本不存在")
    return version


async def get_version_by_id(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        version_id: uuid.UUID,
) -> WorkflowVersion:
    """供 agent-runtime 在审批恢复时按原运行绑定的冻结 version_id 拉取画布"""
    version: WorkflowVersion | None = await db.scalar(
        select(WorkflowVersion).where(
            WorkflowVersion.tenant_id == tenant_id,
            WorkflowVersion.id == version_id,
        )
    )
    if version is None:
        raise NotFoundError("流程版本不存在")
    return version


# ---------------------------------------------------------------------------
# WorkflowTrigger（本体事件驱动规则）
# ---------------------------------------------------------------------------


async def _resolve_optional_object_type_id(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        object_type_code: str | None,
) -> uuid.UUID | None:
    if not object_type_code:
        return None
    obj_type: ObjectType | None = await db.scalar(
        select(ObjectType).where(
            ObjectType.tenant_id == tenant_id,
            ObjectType.code == object_type_code,
        )
    )
    if obj_type is None:
        raise NotFoundError(f"对象类型 '{object_type_code}' 不存在")
    if obj_type.status != "active":
        raise BadRequestError(f"对象类型 '{object_type_code}' 已归档")
    return obj_type.id


async def create_trigger(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        workflow_id: uuid.UUID,
        data: WorkflowTriggerCreate,
) -> WorkflowTrigger:
    await get_workflow(db, tenant_id, workflow_id)
    obj_type_id = await _resolve_optional_object_type_id(
        db, tenant_id, data.object_type_code
    )

    trigger = WorkflowTrigger(
        tenant_id=tenant_id,
        workflow_id=workflow_id,
        name=data.name.strip(),
        event_type=data.event_type,
        object_type_id=obj_type_id,
        filter_condition=data.filter_condition,
        input_mapping=data.input_mapping,
        ignore_agent_events=data.ignore_agent_events,
        enabled=data.enabled,
    )
    db.add(trigger)
    await db.commit()
    await db.refresh(trigger)
    return trigger


async def list_triggers(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        workflow_id: uuid.UUID,
) -> list[WorkflowTrigger]:
    await get_workflow(db, tenant_id, workflow_id)
    stmt = (
        select(WorkflowTrigger)
        .where(
            WorkflowTrigger.tenant_id == tenant_id,
            WorkflowTrigger.workflow_id == workflow_id,
        )
        .order_by(WorkflowTrigger.created_at.desc())
    )
    return list(await db.scalars(stmt))


async def update_trigger(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        trigger_id: uuid.UUID,
        data: WorkflowTriggerUpdate,
) -> WorkflowTrigger:
    trigger: WorkflowTrigger | None = await db.scalar(
        select(WorkflowTrigger).where(
            WorkflowTrigger.tenant_id == tenant_id,
            WorkflowTrigger.id == trigger_id,
        )
    )
    if trigger is None:
        raise NotFoundError("流程事件触发器不存在")

    updates = data.model_dump(exclude_unset=True)
    if not updates:
        return trigger

    for non_null_field in ("name", "event_type", "input_mapping", "ignore_agent_events", "enabled"):
        if non_null_field in updates and updates[non_null_field] is None:
            raise BadRequestError(f"字段 '{non_null_field}' 不能为空")

    if "object_type_code" in updates:
        code = updates.pop("object_type_code")
        trigger.object_type_id = await _resolve_optional_object_type_id(
            db, tenant_id, code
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
    trigger: WorkflowTrigger | None = await db.scalar(
        select(WorkflowTrigger).where(
            WorkflowTrigger.tenant_id == tenant_id,
            WorkflowTrigger.id == trigger_id,
        )
    )
    if trigger is None:
        raise NotFoundError("流程事件触发器不存在")
    await db.delete(trigger)
    await db.commit()


async def find_matching_triggers(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        *,
        event_type: str,
        object_type_id: uuid.UUID | None = None,
        from_state: str | None = None,
        to_state: str | None = None,
) -> list[WorkflowTrigger]:
    """
    为 M3 Step 4 事件自动触发预置的规则匹配器：
    查找所有命中 (tenant_id, event_type, object_type_id) 且满足 filter_condition 且对应流程已发布的触发器。
    """
    stmt = (
        select(WorkflowTrigger)
        .join(Workflow, Workflow.id == WorkflowTrigger.workflow_id)
        .where(
            WorkflowTrigger.tenant_id == tenant_id,
            WorkflowTrigger.event_type == event_type,
            WorkflowTrigger.enabled.is_(True),
            Workflow.status == "published",
            Workflow.published_version_id.is_not(None),
        )
    )
    candidates = list(await db.scalars(stmt))

    matched: list[WorkflowTrigger] = []
    for trigger in candidates:
        if trigger.object_type_id is not None and trigger.object_type_id != object_type_id:
            continue
        cond = trigger.filter_condition or {}
        if "from_state" in cond and cond["from_state"] != from_state:
            continue
        if "to_state" in cond and cond["to_state"] != to_state:
            continue
        matched.append(trigger)
    return matched


# ---------------------------------------------------------------------------
# WorkflowRun（运行记录管理与审批队列查询）
# ---------------------------------------------------------------------------


async def create_run(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        data: WorkflowRunCreateInternal,
) -> WorkflowRun:
    await get_workflow(db, tenant_id, data.workflow_id)
    version = await get_version_by_id(db, tenant_id, data.workflow_version_id)
    if version.workflow_id != data.workflow_id:
        raise BadRequestError("workflow_version_id 与 workflow_id 不匹配")

    run = WorkflowRun(
        tenant_id=tenant_id,
        workflow_id=data.workflow_id,
        workflow_version_id=data.workflow_version_id,
        thread_id=data.thread_id,
        trigger_type=data.trigger_type,
        triggered_by=data.triggered_by,
        status="running",
        input_data=data.input_data,
    )
    db.add(run)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise ConflictError(f"thread_id '{data.thread_id}' 已存在")

    await db.refresh(run)
    return run


async def get_run(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        run_id: uuid.UUID,
) -> WorkflowRun:
    run: WorkflowRun | None = await db.scalar(
        select(WorkflowRun).where(
            WorkflowRun.tenant_id == tenant_id,
            WorkflowRun.id == run_id,
        )
    )
    if run is None:
        raise NotFoundError("流程运行记录不存在")
    return run


async def list_runs(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        *,
        workflow_id: uuid.UUID | None = None,
        status: str | None = None,
        page: int = 1,
        page_size: int = 20,
) -> tuple[list[WorkflowRun], int]:
    conditions = [WorkflowRun.tenant_id == tenant_id]
    if workflow_id is not None:
        conditions.append(WorkflowRun.workflow_id == workflow_id)
    if status is not None:
        conditions.append(WorkflowRun.status == status)

    total = (
        await db.scalar(
            select(func.count()).select_from(WorkflowRun).where(*conditions)
        )
        or 0
    )
    if total == 0:
        return [], 0

    stmt = (
        select(WorkflowRun)
        .where(*conditions)
        .order_by(WorkflowRun.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    items = list(await db.scalars(stmt))
    return items, total


async def claim_run_for_resume(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        run_id: uuid.UUID,
) -> WorkflowRun:
    """
    原子状态机抢占：仅允许将 status='waiting_approval' 的流程运行实例转为 'resuming'，
    确保并发审批请求下全局最多只有 1 个请求能触发 LangGraph 恢复执行。
    """
    stmt = (
        update(WorkflowRun)
        .where(
            WorkflowRun.tenant_id == tenant_id,
            WorkflowRun.id == run_id,
            WorkflowRun.status == "waiting_approval",
        )
        .values(
            status="resuming",
            updated_at=datetime.now(timezone.utc),
        )
    )
    result = await db.execute(stmt)
    if (result.rowcount or 0) == 0:
        await db.rollback()
        existing = await get_run(db, tenant_id, run_id)
        raise ConflictError(
            f"该审批请求已被处理或正在恢复中（当前状态: '{existing.status}'），请勿重复提交"
        )
    await db.commit()
    return await get_run(db, tenant_id, run_id)


async def update_run_state(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        run_id: uuid.UUID,
        data: WorkflowRunUpdateInternal,
) -> WorkflowRun:
    run = await get_run(db, tenant_id, run_id)
    updates = data.model_dump(exclude_unset=True)
    finished = updates.pop("finished", False)

    for field, value in updates.items():
        if field in ("status", "node_traces") and value is None:
            continue
        setattr(run, field, value)

    if finished or run.status in ("completed", "failed", "rejected"):
        run.finished_at = datetime.now(timezone.utc)
        if run.status != "waiting_approval":
            run.pending_approval = None

    await db.commit()
    await db.refresh(run)
    return run


# ---------------------------------------------------------------------------
# 内部桥接：一次性拉取当前租户启用的完整本体元模型上下文
# ---------------------------------------------------------------------------


async def get_tenant_ontology_context(
        db: AsyncSession,
        tenant_id: uuid.UUID,
) -> tuple[list[ObjectType], list[LinkType], list[ActionType]]:
    object_types = list(
        await db.scalars(
            select(ObjectType)
            .where(ObjectType.tenant_id == tenant_id, ObjectType.status == "active")
            .order_by(ObjectType.created_at)
        )
    )
    link_types = list(
        await db.scalars(
            select(LinkType)
            .where(LinkType.tenant_id == tenant_id, LinkType.status == "active")
            .order_by(LinkType.created_at)
        )
    )
    action_types = list(
        await db.scalars(
            select(ActionType)
            .where(ActionType.tenant_id == tenant_id, ActionType.status == "active")
            .order_by(ActionType.created_at)
        )
    )
    return object_types, link_types, action_types


async def get_tenant_ontology_context_cached(
        db: AsyncSession,
        tenant_id: uuid.UUID,
) -> OntologySchemaContextOut:
    """
    带 Redis Cache-Aside 的租户元模型上下文查询：
    - 命中缓存直接反序列化返回，免去每轮 Agent 对话反复扫 3 张 Schema 表
    - 任意 ObjectType / LinkType / ActionType 变更时由对应服务同步 DEL 淘汰缓存
    """
    cached = await get_cached_schema(tenant_id)
    if cached is not None:
        try:
            return OntologySchemaContextOut.model_validate(cached)
        except Exception:
            pass

    obj_types, link_types, action_types = await get_tenant_ontology_context(db, tenant_id)
    schema_out = OntologySchemaContextOut(
        tenant_id=tenant_id,
        object_types=[ObjectTypeOut.model_validate(t) for t in obj_types],
        link_types=[LinkTypeOut.model_validate(t) for t in link_types],
        action_types=[ActionTypeOut.model_validate(t) for t in action_types],
    )
    await set_cached_schema(tenant_id, schema_out.model_dump(mode="json"))
    return schema_out
