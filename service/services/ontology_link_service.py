"""
本体关系实例（OntologyLink）、N 跳子图遍历（Graph）与审计事件查询（OntologyEvent）业务逻辑
"""
import uuid
from typing import Any

from sqlalchemy import Uuid, and_, bindparam, func, or_, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from core.exceptions import BadRequestError, ConflictError, NotFoundError
from core.tracing import get_trigger_chain, get_trigger_depth
from models.ontology import LinkType, OntologyEvent, OntologyLink, OntologyObject
from schemas.ontology_link import GraphDirection, LinkCreate, LinkUpdate
from schemas.ontology_traverse import PathTraverseRequest, TraverseHopStat
from services import ontology_object_service, ontology_schema_service
from services.ontology_search_service import build_property_filter_expr
from services.ontology_validator import compute_diff, validate_properties


async def _get_active_link_type_by_code(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        code: str,
) -> LinkType:
    """按编码获取当前租户下处于启用状态的 LinkType"""
    link_type: LinkType | None = await db.scalar(
        select(LinkType).where(
            LinkType.tenant_id == tenant_id,
            LinkType.code == code,
        )
    )
    if link_type is None:
        raise NotFoundError(f"关系类型 '{code}' 不存在")
    if link_type.status != "active":
        raise BadRequestError(f"关系类型 '{code}' 已归档，不能创建关系")
    return link_type


def _link_snapshot(link: OntologyLink) -> dict[str, Any]:
    """提取关系实例的关键快照，写入审计事件的 before_data / after_data"""
    return {
        "id": str(link.id),
        "link_type_id": str(link.link_type_id),
        "source_object_id": str(link.source_object_id),
        "target_object_id": str(link.target_object_id),
        "properties": link.properties,
    }


def _add_link_event(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        *,
        event_type: str,
        link_id: uuid.UUID,
        actor_type: str,
        actor_id: str | None,
        before_data: dict[str, Any] | None = None,
        after_data: dict[str, Any] | None = None,
        diff: dict[str, Any] | None = None,
) -> uuid.UUID:
    """向当前事务追加一条关系审计事件（只 db.add，不单独 commit），同时写入 Outbox 与防循环链路"""
    event_id = uuid.uuid4()
    dispatch_status = "pending" if event_type == "link.created" else "skipped"
    db.add(
        OntologyEvent(
            id=event_id,
            tenant_id=tenant_id,
            event_type=event_type,
            link_id=link_id,
            actor_type=actor_type,
            actor_id=actor_id,
            before_data=before_data,
            after_data=after_data,
            diff=diff,
            trigger_depth=get_trigger_depth(),
            trigger_chain=get_trigger_chain(),
            dispatch_status=dispatch_status,
        )
    )
    return event_id


async def _lock_link_endpoints(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        source_id: uuid.UUID,
        target_id: uuid.UUID,
) -> tuple[OntologyObject, OntologyObject]:
    """
    按 UUID 升序加行级悲观锁（FOR UPDATE）读取起点与终点对象实例：
    1. 固定加锁顺序避免并发反向建边发生死锁
    2. 保护后续 one_to_one / one_to_many 基数检查不被并发请求穿透
    3. 天然支持自环关系（source_id == target_id 时只锁 1 行）
    """
    endpoint_ids = sorted({source_id, target_id})
    endpoints = list(
        await db.scalars(
            select(OntologyObject)
            .where(
                OntologyObject.tenant_id == tenant_id,
                OntologyObject.id.in_(endpoint_ids),
            )
            .order_by(OntologyObject.id)
            .with_for_update()
        )
    )
    endpoint_map = {obj.id: obj for obj in endpoints}
    source = endpoint_map.get(source_id)
    target = endpoint_map.get(target_id)
    if source is None or target is None:
        raise NotFoundError("起点或终点对象实例不存在")
    return source, target


# ---------------------------------------------------------------------------
# 关系实例 CRUD
# ---------------------------------------------------------------------------


async def create_link(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        data: LinkCreate,
        *,
        actor_type: str,
        actor_id: str | None,
        auto_commit: bool = True,
) -> OntologyLink:
    """
    在当前租户下建立两个对象实例之间的关系边：
    - 校验关系类型启用、起终点实例存在且类型匹配
    - 严格按 LinkType.properties_schema 校验边属性
    - 结合行锁校验唯一性与 one_to_one / one_to_many 基数约束
    - 同事务记录 link.created 审计事件
    """
    link_type = await _get_active_link_type_by_code(db, tenant_id, data.link_type_code)
    source, target = await _lock_link_endpoints(
        db, tenant_id, data.source_object_id, data.target_object_id
    )

    if (
        source.object_type_id != link_type.source_type_id
        or target.object_type_id != link_type.target_type_id
    ):
        raise BadRequestError("起点或终点对象类型与关系定义不匹配")

    cleaned_props = validate_properties(
        link_type.properties_schema, data.properties, partial=False
    )

    # 1. 判重：同租户、同关系类型、同起终点只能有一条边
    existing_link_id = await db.scalar(
        select(OntologyLink.id)
        .where(
            OntologyLink.tenant_id == tenant_id,
            OntologyLink.link_type_id == link_type.id,
            OntologyLink.source_object_id == source.id,
            OntologyLink.target_object_id == target.id,
        )
        .limit(1)
    )
    if existing_link_id is not None:
        raise ConflictError("该关系已存在")

    # 2. 基数约束检查（仅约束当前 link_type_id 下的边）
    if link_type.cardinality == "one_to_one":
        # 一对一：起点不能已有出边，终点也不能已有入边
        conflict_id = await db.scalar(
            select(OntologyLink.id)
            .where(
                OntologyLink.tenant_id == tenant_id,
                OntologyLink.link_type_id == link_type.id,
                or_(
                    OntologyLink.source_object_id == source.id,
                    OntologyLink.target_object_id == target.id,
                ),
            )
            .limit(1)
        )
        if conflict_id is not None:
            raise ConflictError("违反一对一关系约束：起点或终点已存在同类型关系")

    elif link_type.cardinality == "one_to_many":
        # 一对多（1 source -> N target）：每个终点最多只能被 1 个起点关联
        existing_target_link_id = await db.scalar(
            select(OntologyLink.id)
            .where(
                OntologyLink.tenant_id == tenant_id,
                OntologyLink.link_type_id == link_type.id,
                OntologyLink.target_object_id == target.id,
            )
            .limit(1)
        )
        if existing_target_link_id is not None:
            raise ConflictError("违反一对多关系约束：目标对象已关联其他起点")

    # 3. 写入关系与审计事件（auto_commit=False 时走 SAVEPOINT + flush，支持外层原子事务）
    link_id = uuid.uuid4()
    link = OntologyLink(
        id=link_id,
        tenant_id=tenant_id,
        link_type_id=link_type.id,
        source_object_id=source.id,
        target_object_id=target.id,
        properties=cleaned_props,
    )
    if auto_commit:
        db.add(link)
        event_id = _add_link_event(
            db,
            tenant_id,
            event_type="link.created",
            link_id=link_id,
            actor_type=actor_type,
            actor_id=actor_id,
            after_data=_link_snapshot(link),
        )
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            raise ConflictError("该关系已存在")
    else:
        try:
            async with db.begin_nested():
                db.add(link)
                event_id = _add_link_event(
                    db,
                    tenant_id,
                    event_type="link.created",
                    link_id=link_id,
                    actor_type=actor_type,
                    actor_id=actor_id,
                    after_data=_link_snapshot(link),
                )
                await db.flush()
        except IntegrityError:
            raise ConflictError("该关系已存在")

    await db.refresh(link)
    link._last_event_id = event_id  # type: ignore[attr-defined]
    return link


async def get_link(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        link_id: uuid.UUID,
) -> OntologyLink:
    """按 ID 获取当前租户下的关系实例"""
    link: OntologyLink | None = await db.scalar(
        select(OntologyLink).where(
            OntologyLink.tenant_id == tenant_id,
            OntologyLink.id == link_id,
        )
    )
    if link is None:
        raise NotFoundError("关系实例不存在")
    return link


async def list_links(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        *,
        link_type_code: str | None = None,
        source_object_id: uuid.UUID | None = None,
        target_object_id: uuid.UUID | None = None,
        page: int = 1,
        page_size: int = 20,
) -> tuple[list[OntologyLink], int]:
    """分页筛选当前租户下的关系实例，返回 (当前页列表, 总条数)"""
    conditions = [OntologyLink.tenant_id == tenant_id]

    if link_type_code:
        link_type_id = await db.scalar(
            select(LinkType.id).where(
                LinkType.tenant_id == tenant_id,
                LinkType.code == link_type_code,
            )
        )
        if link_type_id is None:
            return [], 0
        conditions.append(OntologyLink.link_type_id == link_type_id)

    if source_object_id is not None:
        conditions.append(OntologyLink.source_object_id == source_object_id)

    if target_object_id is not None:
        conditions.append(OntologyLink.target_object_id == target_object_id)

    total = (
        await db.scalar(
            select(func.count()).select_from(OntologyLink).where(*conditions)
        )
        or 0
    )
    if total == 0:
        return [], 0

    stmt = (
        select(OntologyLink)
        .where(*conditions)
        .order_by(OntologyLink.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    items = list(await db.scalars(stmt))
    return items, total


async def update_link(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        link_id: uuid.UUID,
        data: LinkUpdate,
        *,
        actor_type: str,
        actor_id: str | None,
        auto_commit: bool = True,
) -> OntologyLink:
    """局部更新关系边属性，并同事务记录 link.updated 审计事件"""
    link = await get_link(db, tenant_id, link_id)
    link_type = await ontology_schema_service.get_link_type(
        db, tenant_id, link.link_type_id
    )
    if link_type.status != "active":
        raise BadRequestError(f"关系类型 '{link_type.code}' 已归档，不能修改关系属性")

    before_snap = _link_snapshot(link)

    patch_props = validate_properties(
        link_type.properties_schema, data.properties, partial=True
    )
    merged_raw = {**(link.properties or {}), **patch_props}
    new_props = validate_properties(
        link_type.properties_schema, merged_raw, partial=False
    )

    diff = compute_diff(link.properties or {}, new_props, None, None)
    if not diff:
        return link

    # 赋新字典（禁止原地修改 JSONB 字典，确保 SQLAlchemy 感知变更）
    link.properties = new_props
    event_id = _add_link_event(
        db,
        tenant_id,
        event_type="link.updated",
        link_id=link.id,
        actor_type=actor_type,
        actor_id=actor_id,
        before_data=before_snap,
        after_data=_link_snapshot(link),
        diff=diff,
    )

    if auto_commit:
        await db.commit()
    else:
        await db.flush()
    await db.refresh(link)
    link._last_event_id = event_id  # type: ignore[attr-defined]
    return link


async def delete_link(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        link_id: uuid.UUID,
        *,
        actor_type: str,
        actor_id: str | None,
        auto_commit: bool = True,
) -> None:
    """删除关系实例，并同事务记录 link.deleted 审计事件"""
    link = await get_link(db, tenant_id, link_id)
    _add_link_event(
        db,
        tenant_id,
        event_type="link.deleted",
        link_id=link.id,
        actor_type=actor_type,
        actor_id=actor_id,
        before_data=_link_snapshot(link),
    )

    await db.delete(link)
    if auto_commit:
        await db.commit()
    else:
        await db.flush()


# ---------------------------------------------------------------------------
# 1~3 跳图谱子图查询（PostgreSQL 递归 CTE）
# ---------------------------------------------------------------------------


async def query_subgraph(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        root_object_id: uuid.UUID,
        *,
        depth: int = 1,
        direction: GraphDirection = "both",
        link_type_codes: list[str] | None = None,
        max_nodes: int = 100,
) -> tuple[list[OntologyObject], list[OntologyLink]]:
    """
    以 root_object_id 为起点，通过 PostgreSQL 递归 CTE 展开 1~3 跳关联子图：
    - 同时利用 links 表上的正/反向图遍历索引
    - 使用 path 数组彻底防止环路死循环
    - 按跳数由近到远截断 max_nodes，返回 (nodes, edges)
    """
    if not 1 <= depth <= 3:
        raise BadRequestError("图查询跳数 depth 必须在 1 到 3 之间")

    root_obj = await ontology_object_service.get_object(db, tenant_id, root_object_id)

    # 若指定了 link_type_codes，先解析为当前租户下的 link_type_id 列表
    link_type_ids: list[uuid.UUID] | None = None
    if link_type_codes:
        link_type_ids = list(
            await db.scalars(
                select(LinkType.id).where(
                    LinkType.tenant_id == tenant_id,
                    LinkType.code.in_(link_type_codes),
                )
            )
        )
        if not link_type_ids:
            return [root_obj], []

    link_type_filter = (
        "AND l.link_type_id = ANY(:link_type_ids)" if link_type_ids is not None else ""
    )

    cte_sql = text(
        f"""
        WITH RECURSIVE traversal(node_id, depth, path) AS (
            SELECT CAST(:root_id AS uuid), 0, ARRAY[CAST(:root_id AS uuid)]
            UNION ALL
            SELECT
                CASE
                    WHEN l.source_object_id = t.node_id THEN l.target_object_id
                    ELSE l.source_object_id
                END AS next_id,
                t.depth + 1,
                t.path || CASE
                    WHEN l.source_object_id = t.node_id THEN l.target_object_id
                    ELSE l.source_object_id
                END
            FROM traversal t
            JOIN links l
              ON l.tenant_id = :tenant_id
             AND (
                 (:direction IN ('out', 'both') AND l.source_object_id = t.node_id)
                 OR (:direction IN ('in', 'both') AND l.target_object_id = t.node_id)
             )
             {link_type_filter}
            WHERE t.depth < :max_depth
              AND NOT (
                  CASE
                      WHEN l.source_object_id = t.node_id THEN l.target_object_id
                      ELSE l.source_object_id
                  END = ANY(t.path)
              )
        )
        SELECT node_id
        FROM (
            SELECT node_id, MIN(depth) AS min_depth
            FROM traversal
            GROUP BY node_id
        ) visited
        ORDER BY min_depth, node_id
        LIMIT :max_nodes
        """
    )

    params: dict[str, Any] = {
        "root_id": root_object_id,
        "tenant_id": tenant_id,
        "direction": direction,
        "max_depth": depth,
        "max_nodes": max_nodes,
    }
    if link_type_ids is not None:
        cte_sql = cte_sql.bindparams(bindparam("link_type_ids", type_=ARRAY(Uuid)))
        params["link_type_ids"] = link_type_ids

    node_ids: list[uuid.UUID] = list((await db.scalars(cte_sql, params)).all())
    if not node_ids:
        return [root_obj], []

    # 1. 拉取子图节点，并按 BFS 跳数顺序排列（起点排第一）
    node_rows = list(
        await db.scalars(
            select(OntologyObject).where(
                OntologyObject.tenant_id == tenant_id,
                OntologyObject.id.in_(node_ids),
            )
        )
    )
    node_map = {node.id: node for node in node_rows}
    ordered_nodes = [node_map[nid] for nid in node_ids if nid in node_map]

    # 2. 拉取子图诱导边（起终点都在命中节点集合内的边）
    edge_conditions = [
        OntologyLink.tenant_id == tenant_id,
        OntologyLink.source_object_id.in_(node_ids),
        OntologyLink.target_object_id.in_(node_ids),
    ]
    if link_type_ids is not None:
        edge_conditions.append(OntologyLink.link_type_id.in_(link_type_ids))

    edges = list(
        await db.scalars(
            select(OntologyLink)
            .where(*edge_conditions)
            .order_by(OntologyLink.created_at)
        )
    )
    return ordered_nodes, edges


# ---------------------------------------------------------------------------
# 1~6 跳定向多跳路径遍历管道（每跳精准剪枝 + 单跳熔断）
# ---------------------------------------------------------------------------


async def traverse_path(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        data: PathTraverseRequest,
) -> dict[str, Any]:
    """
    按声明的 steps 逐跳执行定向路径遍历（支持 1~6 跳）：
    1. 一次性校验所有 steps 的 link_type_code 存在且为 active（防止幻觉编码静默返回空）
    2. 每跳严格单向命中 links 复合索引（ix_links_tenant_src_type 或 ix_links_tenant_tgt_type）
    3. 每跳将 edge_filters / target_states / target_filters 直接下推到 SQL 层剪枝
    4. 每跳按去重后的下一跳节点数检查 per_hop_limit，超限立即熔断中止后续展开
    """
    # 1. 预查所有步骤涉及的 LinkType
    needed_codes = list(dict.fromkeys(step.link_type_code for step in data.steps))
    link_types = list(
        await db.scalars(
            select(LinkType).where(
                LinkType.tenant_id == tenant_id,
                LinkType.code.in_(needed_codes),
            )
        )
    )
    lt_by_code = {lt.code: lt for lt in link_types}
    for code in needed_codes:
        lt = lt_by_code.get(code)
        if lt is None or lt.status != "active":
            raise BadRequestError(f"关系类型 '{code}' 不存在或已归档")

    # 2. 校验起始对象归属当前租户（保持入参顺序去重）
    requested_starts = list(dict.fromkeys(data.start_object_ids))
    valid_start_set = set(
        await db.scalars(
            select(OntologyObject.id).where(
                OntologyObject.tenant_id == tenant_id,
                OntologyObject.id.in_(requested_starts),
            )
        )
    )
    valid_start_ids = [oid for oid in requested_starts if oid in valid_start_set]
    if not valid_start_ids:
        return {
            "start_object_ids": [],
            "nodes": [],
            "edges": [],
            "terminal_object_ids": [],
            "hop_stats": [],
            "truncated": False,
            "truncated_reason": None,
        }

    # 3. 初始化全局收集容器
    frontier_ids: list[uuid.UUID] = list(valid_start_ids)
    ordered_node_ids: list[uuid.UUID] = list(valid_start_ids) if data.return_intermediate else []
    seen_node_ids: set[uuid.UUID] = set(ordered_node_ids)
    all_edges_by_id: dict[uuid.UUID, OntologyLink] = {}
    hop_stats: list[TraverseHopStat] = []
    truncated = False
    truncated_reason: str | None = None
    completed_all_steps = True

    # 单跳最多拉取的边行数上限：既兼容多对一收敛，又防止极端扇出把上万条边读入内存
    edge_row_cap = max(data.per_hop_limit * 4, 200)

    # 4. 逐跳精准索引查询与下推剪枝
    for idx, step in enumerate(data.steps):
        if not frontier_ids:
            hop_stats.append(
                TraverseHopStat(
                    step_index=idx,
                    link_type_code=step.link_type_code,
                    direction=step.direction,
                    matched_edges=0,
                    matched_nodes=0,
                    overflowed=False,
                )
            )
            completed_all_steps = False
            break

        lt = lt_by_code[step.link_type_code]
        if step.direction == "out":
            join_cond = and_(
                OntologyObject.id == OntologyLink.target_object_id,
                OntologyObject.tenant_id == tenant_id,
            )
            next_id_col = OntologyLink.target_object_id
            conditions: list[Any] = [
                OntologyLink.tenant_id == tenant_id,
                OntologyLink.link_type_id == lt.id,
                OntologyLink.source_object_id.in_(frontier_ids),
            ]
        else:
            join_cond = and_(
                OntologyObject.id == OntologyLink.source_object_id,
                OntologyObject.tenant_id == tenant_id,
            )
            next_id_col = OntologyLink.source_object_id
            conditions = [
                OntologyLink.tenant_id == tenant_id,
                OntologyLink.link_type_id == lt.id,
                OntologyLink.target_object_id.in_(frontier_ids),
            ]

        for ef in step.edge_filters:
            conditions.append(build_property_filter_expr(ef, OntologyLink.properties))
        if step.target_states:
            conditions.append(OntologyObject.state.in_(step.target_states))
        for tf in step.target_filters:
            conditions.append(build_property_filter_expr(tf, OntologyObject.properties))

        stmt = (
            select(OntologyLink, next_id_col.label("next_id"))
            .join(OntologyObject, join_cond)
            .where(*conditions)
            .order_by(OntologyLink.created_at.asc(), OntologyLink.id.asc())
            .limit(edge_row_cap + 1)
        )
        rows = (await db.execute(stmt)).all()

        edges_overflowed = len(rows) > edge_row_cap
        effective_rows = rows[:edge_row_cap]

        next_ids = list(dict.fromkeys(nid for _, nid in effective_rows))
        nodes_overflowed = len(next_ids) > data.per_hop_limit

        if nodes_overflowed or edges_overflowed:
            kept_next_ids = next_ids[: data.per_hop_limit]
            kept_next_set = set(kept_next_ids)
            kept_edges = [link for link, nid in effective_rows if nid in kept_next_set]

            hop_stats.append(
                TraverseHopStat(
                    step_index=idx,
                    link_type_code=step.link_type_code,
                    direction=step.direction,
                    matched_edges=len(kept_edges),
                    matched_nodes=len(kept_next_ids),
                    overflowed=True,
                )
            )
            truncated = True
            completed_all_steps = False
            if nodes_overflowed:
                truncated_reason = (
                    f"第 {idx + 1} 跳（{step.link_type_code} {step.direction}）命中超过 "
                    f"{data.per_hop_limit} 个节点，已中止后续展开，请补充过滤条件或改用 aggregate_ontology"
                )
            else:
                truncated_reason = (
                    f"第 {idx + 1} 跳（{step.link_type_code} {step.direction}）命中边数超过单跳上限 "
                    f"{edge_row_cap}，已中止后续展开，请补充过滤条件或改用 aggregate_ontology"
                )

            if data.return_intermediate:
                for link in kept_edges:
                    all_edges_by_id[link.id] = link
                for nid in kept_next_ids:
                    if nid not in seen_node_ids:
                        seen_node_ids.add(nid)
                        ordered_node_ids.append(nid)
            break

        is_last_step = idx == len(data.steps) - 1
        hop_stats.append(
            TraverseHopStat(
                step_index=idx,
                link_type_code=step.link_type_code,
                direction=step.direction,
                matched_edges=len(effective_rows),
                matched_nodes=len(next_ids),
                overflowed=False,
            )
        )

        if data.return_intermediate or is_last_step:
            for link, _ in effective_rows:
                all_edges_by_id[link.id] = link

        if data.return_intermediate:
            for nid in next_ids:
                if nid not in seen_node_ids:
                    seen_node_ids.add(nid)
                    ordered_node_ids.append(nid)

        frontier_ids = next_ids

    # 5. 确定终点与待回查节点集合，一次性批量查询 objects
    terminal_ids: list[uuid.UUID] = (
        list(frontier_ids) if (completed_all_steps and not truncated) else []
    )
    final_node_ids = ordered_node_ids if data.return_intermediate else list(terminal_ids)

    ordered_nodes: list[OntologyObject] = []
    if final_node_ids:
        node_rows = list(
            await db.scalars(
                select(OntologyObject).where(
                    OntologyObject.tenant_id == tenant_id,
                    OntologyObject.id.in_(final_node_ids),
                )
            )
        )
        node_map = {n.id: n for n in node_rows}
        ordered_nodes = [node_map[nid] for nid in final_node_ids if nid in node_map]

    return {
        "start_object_ids": valid_start_ids,
        "nodes": ordered_nodes,
        "edges": list(all_edges_by_id.values()),
        "terminal_object_ids": terminal_ids,
        "hop_stats": hop_stats,
        "truncated": truncated,
        "truncated_reason": truncated_reason,
    }


# ---------------------------------------------------------------------------
# 审计事件查询
# ---------------------------------------------------------------------------


async def list_events(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        *,
        object_id: uuid.UUID | None = None,
        object_type_id: uuid.UUID | None = None,
        link_id: uuid.UUID | None = None,
        event_type: str | None = None,
        actor_type: str | None = None,
        page: int = 1,
        page_size: int = 20,
) -> tuple[list[OntologyEvent], int]:
    """分页倒序查询当前租户的本体变更审计事件流"""
    conditions = [OntologyEvent.tenant_id == tenant_id]

    if object_id is not None:
        conditions.append(OntologyEvent.object_id == object_id)
    if object_type_id is not None:
        conditions.append(OntologyEvent.object_type_id == object_type_id)
    if link_id is not None:
        conditions.append(OntologyEvent.link_id == link_id)
    if event_type:
        conditions.append(OntologyEvent.event_type == event_type)
    if actor_type:
        conditions.append(OntologyEvent.actor_type == actor_type)

    total = (
        await db.scalar(
            select(func.count()).select_from(OntologyEvent).where(*conditions)
        )
        or 0
    )
    if total == 0:
        return [], 0

    stmt = (
        select(OntologyEvent)
        .where(*conditions)
        .order_by(OntologyEvent.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    items = list(await db.scalars(stmt))
    return items, total
