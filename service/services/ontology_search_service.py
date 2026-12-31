"""
混合图检索服务（M2 Step 4）：pgvector 语义召回 + JSONB 结构化属性过滤 + 多起点 1~3 跳图展开
"""

import logging
import uuid
from typing import Any

from sqlalchemy import (
    Float,
    Uuid,
    and_,
    bindparam,
    case,
    cast,
    exists,
    func,
    literal,
    not_,
    or_,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from core.config import settings
from core.embedding import embed_text
from core.exceptions import BadRequestError, NotFoundError
from core.observability import trace_retrieval_span
from models.ontology import LinkType, ObjectType, OntologyLink, OntologyObject
from schemas.ontology_link import GraphDirection
from schemas.ontology_search import (
    HybridSearchRequest,
    OntologyAggregateRequest,
    PropertyFilter,
)

logger = logging.getLogger(__name__)


async def apply_pgvector_iterative_scan(db: AsyncSession) -> None:
    """
    在当前事务内开启 pgvector 0.8+ HNSW 迭代扫描（SET LOCAL），
    防止多租户 tenant_id + 强属性过滤条件下 HNSW 后过滤召回坍塌。
    使用 SAVEPOINT 兜底，兼容低版本 pgvector 不会污染外层事务。
    """
    mode = settings.pgvector_iterative_scan
    if not mode or mode == "off":
        return
    max_tuples = max(1000, int(settings.pgvector_max_scan_tuples))
    try:
        async with db.begin_nested():
            await db.execute(text(f"SET LOCAL hnsw.iterative_scan = {mode}"))
            await db.execute(text(f"SET LOCAL hnsw.max_scan_tuples = {max_tuples}"))
    except Exception as exc:
        logger.debug("pgvector hnsw.iterative_scan not applied: %s", exc)


def build_property_filter_expr(
    f: PropertyFilter, props_col: Any = OntologyObject.properties
) -> Any:
    """
    将单条 PropertyFilter 编译为安全的 SQLAlchemy JSONB 表达式：
    - eq / in 优先使用 JSONB @>（contains）命中 ix_objects_properties_gin 索引
    - 数值范围比较先校验 jsonb_typeof(...) == 'number'，防止脏值导致 PG 强转浮点报错
    """
    field = f.field
    op = f.op
    val = f.value

    if op == "eq":
        if val is None:
            return or_(
                not_(props_col.has_key(field)),
                func.jsonb_typeof(props_col[field]) == "null",
            )
        return props_col.contains({field: val})

    if op == "ne":
        if val is None:
            return and_(
                props_col.has_key(field),
                func.jsonb_typeof(props_col[field]) != "null",
            )
        return not_(props_col.contains({field: val}))

    if op == "in":
        return or_(*[props_col.contains({field: item}) for item in val])

    if op == "contains":
        # 既支持字符串子串模糊匹配，也支持 JSON 数组包含元素（走 GIN）
        str_match = props_col[field].astext.ilike(f"%{val}%")
        arr_match = props_col.contains({field: [val]})
        return or_(str_match, arr_match)

    # 范围比较：gt / gte / lt / lte
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        is_number = func.jsonb_typeof(props_col[field]) == "number"
        num_expr = cast(props_col[field].astext, Float)
        cmp_map = {
            "gt": num_expr > float(val),
            "gte": num_expr >= float(val),
            "lt": num_expr < float(val),
            "lte": num_expr <= float(val),
        }
        return and_(is_number, cmp_map[op])

    # 字符串/ISO日期范围比较
    text_expr = props_col[field].astext
    cmp_text_map = {
        "gt": text_expr > str(val),
        "gte": text_expr >= str(val),
        "lt": text_expr < str(val),
        "lte": text_expr <= str(val),
    }
    return and_(
        func.jsonb_typeof(props_col[field]) == "string",
        cmp_text_map[op],
    )


# 兼容旧内部命名引用
_build_property_filter_expr = build_property_filter_expr


async def _expand_multi_root_subgraph(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    seed_ids: list[uuid.UUID],
    *,
    depth: int,
    direction: GraphDirection,
    link_type_codes: list[str] | None,
    max_nodes: int,
) -> tuple[list[OntologyObject], list[OntologyLink]]:
    """
    单条 PostgreSQL 递归 CTE 从多个命中种子节点同时向外展开 1~3 跳关联子图，
    返回合并去重后的 (nodes, edges)，避免逐个种子循环查库。
    """
    if not seed_ids:
        return [], []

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
            # 关系过滤全未命中，仅返回种子节点本身
            seed_rows = list(
                await db.scalars(
                    select(OntologyObject).where(
                        OntologyObject.tenant_id == tenant_id,
                        OntologyObject.id.in_(seed_ids),
                    )
                )
            )
            seed_map = {n.id: n for n in seed_rows}
            return [seed_map[sid] for sid in seed_ids if sid in seed_map], []

    link_type_filter = (
        "AND l.link_type_id = ANY(:link_type_ids)" if link_type_ids is not None else ""
    )

    cte_sql = text(f"""
        WITH RECURSIVE traversal(node_id, depth, path) AS (
            SELECT seed_id, 0, ARRAY[seed_id]
            FROM unnest(CAST(:seed_ids AS uuid[])) AS seed_id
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
        """)

    bind_params = [bindparam("seed_ids", type_=ARRAY(Uuid))]
    params: dict[str, Any] = {
        "seed_ids": seed_ids,
        "tenant_id": tenant_id,
        "direction": direction,
        "max_depth": depth,
        "max_nodes": max_nodes,
    }
    if link_type_ids is not None:
        bind_params.append(bindparam("link_type_ids", type_=ARRAY(Uuid)))
        params["link_type_ids"] = link_type_ids

    cte_sql = cte_sql.bindparams(*bind_params)
    node_ids: list[uuid.UUID] = list((await db.scalars(cte_sql, params)).all())
    if not node_ids:
        return [], []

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


async def hybrid_search(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    data: HybridSearchRequest,
    *,
    query_vector: list[float] | None = None,
) -> tuple[
    list[tuple[OntologyObject, float | None]],
    tuple[list[OntologyObject], list[OntologyLink]] | None,
]:
    """
    执行「pgvector 语义召回 + JSONB 结构化属性过滤 + 1~3 跳图谱展开」混合检索。

    参数：
    - query_vector：可选预计算向量（便于单元测试或调用方复用，不传且 data.query 非空时自动调 embed_text）

    返回：(hits, graph)
    - hits：[(OntologyObject, similarity_score | None), ...]
    - graph：当 expand_depth > 0 且 hits 非空时为 (nodes, edges)，否则为 None
    """
    conditions: list[Any] = [OntologyObject.tenant_id == tenant_id]

    if data.object_type_codes:
        type_ids = list(
            await db.scalars(
                select(ObjectType.id).where(
                    ObjectType.tenant_id == tenant_id,
                    ObjectType.code.in_(data.object_type_codes),
                )
            )
        )
        if not type_ids:
            return [], None
        conditions.append(OntologyObject.object_type_id.in_(type_ids))

    if data.states:
        conditions.append(OntologyObject.state.in_(data.states))

    for prop_filter in data.property_filters:
        conditions.append(build_property_filter_expr(prop_filter))

    cleaned_query = data.query.strip() if data.query else ""
    hits: list[tuple[OntologyObject, float | None]] = []

    with trace_retrieval_span(
        "ontology_hybrid_search",
        input_data={
            "tenant_id": str(tenant_id),
            "query": cleaned_query,
            "object_type_codes": data.object_type_codes,
            "states": data.states,
            "property_filter_count": len(data.property_filters),
            "top_k": data.top_k,
            "expand_depth": data.expand_depth,
        },
        metadata={"iterative_scan": settings.pgvector_iterative_scan},
    ) as span_out:
        if cleaned_query or query_vector is not None:
            vec = (
                query_vector
                if query_vector is not None
                else await embed_text(cleaned_query)
            )
            await apply_pgvector_iterative_scan(db)
            distance_expr = OntologyObject.embedding.cosine_distance(vec)
            conditions.append(OntologyObject.embedding.is_not(None))
            if data.min_score > 0:
                conditions.append(distance_expr <= (1.0 - data.min_score))

            stmt = (
                select(OntologyObject, distance_expr.label("distance"))
                .where(*conditions)
                .order_by(distance_expr.asc())
                .limit(data.top_k)
            )
            rows = (await db.execute(stmt)).all()
            for obj, dist in rows:
                # 余弦相似度 = 1 - 余弦距离，截断到 [0, 1] 便于业务展示
                score = max(0.0, min(1.0, round(1.0 - float(dist), 6)))
                hits.append((obj, score))
        else:
            if data.min_score > 0:
                raise BadRequestError("未传 query 语义查询时不能设置 min_score > 0")
            stmt = (
                select(OntologyObject)
                .where(*conditions)
                .order_by(OntologyObject.updated_at.desc())
                .limit(data.top_k)
            )
            objs = list(await db.scalars(stmt))
            hits = [(obj, None) for obj in objs]

        if not hits or data.expand_depth == 0:
            span_out["output"] = {
                "hit_count": len(hits),
                "top_hits": [
                    {"id": str(o.id), "title": o.title, "score": s}
                    for o, s in hits[:5]
                ],
                "graph_nodes": 0,
                "graph_edges": 0,
            }
            return hits, None

        seed_ids = [obj.id for obj, _ in hits]
        nodes, edges = await _expand_multi_root_subgraph(
            db,
            tenant_id,
            seed_ids,
            depth=data.expand_depth,
            direction=data.expand_direction,
            link_type_codes=data.expand_link_type_codes,
            max_nodes=data.max_graph_nodes,
        )
        span_out["output"] = {
            "hit_count": len(hits),
            "top_hits": [
                {"id": str(o.id), "title": o.title, "score": s}
                for o, s in hits[:5]
            ],
            "graph_nodes": len(nodes),
            "graph_edges": len(edges),
        }
        return hits, (nodes, edges)


# ---------------------------------------------------------------------------
# 数据库原生安全聚合统计（Stage 1 Module C）
# ---------------------------------------------------------------------------


async def aggregate_objects(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    data: OntologyAggregateRequest,
) -> dict[str, Any]:
    """
    面向指定对象类型执行数据库原生分组与数值聚合：
    1. 严格按当前租户 ObjectType.properties_schema 做白名单校验（防 SQL 注入与幻觉字段）
    2. link_scope 采用 EXISTS 子查询，防止多对多关系导致 COUNT 翻倍
    3. group_by_link 采用 LEFT OUTER JOIN，确保未关联实体归入 '未关联' 组不漏统计
    4. count 使用 COUNT(DISTINCT objects.id)；sum/avg/min/max 用 jsonb_typeof == 'number' 保护防止脏值报错
    """
    # 1. 校验 ObjectType 存在并构建属性白名单
    obj_type: ObjectType | None = await db.scalar(
        select(ObjectType).where(
            ObjectType.tenant_id == tenant_id,
            ObjectType.code == data.object_type_code,
        )
    )
    if obj_type is None:
        raise NotFoundError(f"对象类型 '{data.object_type_code}' 不存在")

    prop_map: dict[str, dict[str, Any]] = {
        p["name"]: p
        for p in (obj_type.properties_schema or [])
        if isinstance(p, dict) and p.get("name")
    }

    group_by_fields = list(dict.fromkeys(data.group_by))
    for col in group_by_fields:
        if col != "state" and col not in prop_map:
            raise BadRequestError(
                f"分组字段 '{col}' 不在对象类型 '{data.object_type_code}' 的合法属性白名单中"
            )

    reserved_dim_keys = set(group_by_fields)
    if data.group_by_link is not None:
        reserved_dim_keys.update({"peer_id", "peer_title"})

    resolved_metrics: list[tuple[str, str, str | None]] = []
    metric_aliases: set[str] = set()
    for m in data.metrics:
        alias = m.resolved_alias()
        if alias in metric_aliases:
            raise BadRequestError(f"聚合指标别名 '{alias}' 重复，请显式指定不同的 alias")
        if alias in reserved_dim_keys:
            raise BadRequestError(f"聚合指标别名 '{alias}' 与分组列名冲突，请显式指定其他 alias")

        if m.op != "count":
            prop_def = prop_map.get(m.field or "")
            if prop_def is None:
                raise BadRequestError(
                    f"聚合字段 '{m.field}' 不在对象类型 '{data.object_type_code}' 的合法属性白名单中"
                )
            if prop_def.get("type") not in ("int", "float"):
                raise BadRequestError(
                    f"聚合字段 '{m.field}' 类型为 '{prop_def.get('type')}'，仅 int/float 数值字段支持 {m.op} 计算"
                )
        elif m.field is not None and m.field not in prop_map:
            raise BadRequestError(
                f"聚合字段 '{m.field}' 不在对象类型 '{data.object_type_code}' 的合法属性白名单中"
            )

        metric_aliases.add(alias)
        resolved_metrics.append((alias, m.op, m.field))

    order_key = data.order_by_metric or resolved_metrics[0][0]
    if order_key not in metric_aliases:
        raise BadRequestError(f"排序指标 '{order_key}' 不在本次聚合 metrics 别名列表中")

    # 2. 构造基础筛选条件
    conditions: list[Any] = [
        OntologyObject.tenant_id == tenant_id,
        OntologyObject.object_type_id == obj_type.id,
    ]
    if data.states:
        conditions.append(OntologyObject.state.in_(data.states))
    for pf in data.property_filters:
        conditions.append(build_property_filter_expr(pf, OntologyObject.properties))

    if data.link_scope is not None:
        scope_lt: LinkType | None = await db.scalar(
            select(LinkType).where(
                LinkType.tenant_id == tenant_id,
                LinkType.code == data.link_scope.link_type_code,
            )
        )
        if scope_lt is None:
            raise BadRequestError(
                f"作用域关系类型 '{data.link_scope.link_type_code}' 不存在"
            )
        scope_link = aliased(OntologyLink)
        if data.link_scope.direction == "out":
            exists_subq = select(literal(1)).where(
                scope_link.tenant_id == tenant_id,
                scope_link.link_type_id == scope_lt.id,
                scope_link.source_object_id == data.link_scope.object_id,
                scope_link.target_object_id == OntologyObject.id,
            )
        else:
            exists_subq = select(literal(1)).where(
                scope_link.tenant_id == tenant_id,
                scope_link.link_type_id == scope_lt.id,
                scope_link.target_object_id == data.link_scope.object_id,
                scope_link.source_object_id == OntologyObject.id,
            )
        conditions.append(exists(exists_subq))

    # 预校验 group_by_link 对应的关系类型（即使 total_matched == 0 也要及时暴露幻觉编码）
    gbl_lt: LinkType | None = None
    if data.group_by_link is not None:
        gbl_lt = await db.scalar(
            select(LinkType).where(
                LinkType.tenant_id == tenant_id,
                LinkType.code == data.group_by_link.link_type_code,
            )
        )
        if gbl_lt is None:
            raise BadRequestError(
                f"分组关系类型 '{data.group_by_link.link_type_code}' 不存在"
            )

    # 3. 精确计算命中实体总数（不受分组 limit 影响）
    total_matched = int(
        await db.scalar(
            select(func.count(OntologyObject.id)).where(*conditions)
        )
        or 0
    )
    if total_matched == 0:
        if not group_by_fields and data.group_by_link is None:
            empty_row = {
                alias: (0 if op == "count" else None)
                for alias, op, _ in resolved_metrics
            }
            return {
                "object_type_code": data.object_type_code,
                "total_matched": 0,
                "groups": [empty_row],
                "truncated_groups": False,
            }
        return {
            "object_type_code": data.object_type_code,
            "total_matched": 0,
            "groups": [],
            "truncated_groups": False,
        }

    # 4. 构造分组列与聚合指标表达式
    select_cols: list[Any] = []
    group_cols: list[Any] = []

    for col in group_by_fields:
        expr = OntologyObject.state if col == "state" else OntologyObject.properties[col].astext
        select_cols.append(expr.label(col))
        group_cols.append(expr)

    gbl_link = None
    peer_obj = None
    link_join_cond = None
    peer_join_cond = None
    if data.group_by_link is not None and gbl_lt is not None:
        gbl_link = aliased(OntologyLink)
        peer_obj = aliased(OntologyObject)
        if data.group_by_link.direction == "out":
            link_join_cond = and_(
                gbl_link.tenant_id == tenant_id,
                gbl_link.link_type_id == gbl_lt.id,
                gbl_link.source_object_id == OntologyObject.id,
            )
            peer_join_cond = and_(
                peer_obj.tenant_id == tenant_id,
                peer_obj.id == gbl_link.target_object_id,
            )
        else:
            link_join_cond = and_(
                gbl_link.tenant_id == tenant_id,
                gbl_link.link_type_id == gbl_lt.id,
                gbl_link.target_object_id == OntologyObject.id,
            )
            peer_join_cond = and_(
                peer_obj.tenant_id == tenant_id,
                peer_obj.id == gbl_link.source_object_id,
            )
        select_cols.append(peer_obj.id.label("peer_id"))
        select_cols.append(peer_obj.title.label("peer_title"))
        group_cols.append(peer_obj.id)
        group_cols.append(peer_obj.title)

    metric_expr_map: dict[str, tuple[Any, str]] = {}
    for alias, op, field in resolved_metrics:
        if op == "count":
            if field:
                non_null_id = case(
                    (
                        and_(
                            OntologyObject.properties.has_key(field),
                            func.jsonb_typeof(OntologyObject.properties[field]) != "null",
                        ),
                        OntologyObject.id,
                    ),
                    else_=None,
                )
                m_expr = func.count(func.distinct(non_null_id))
            else:
                m_expr = func.count(func.distinct(OntologyObject.id))
        else:
            assert field is not None
            num_expr = case(
                (
                    func.jsonb_typeof(OntologyObject.properties[field]) == "number",
                    cast(OntologyObject.properties[field].astext, Float),
                ),
                else_=None,
            )
            if op == "sum":
                m_expr = func.sum(num_expr)
            elif op == "avg":
                m_expr = func.avg(num_expr)
            elif op == "min":
                m_expr = func.min(num_expr)
            else:
                m_expr = func.max(num_expr)

        select_cols.append(m_expr.label(alias))
        metric_expr_map[alias] = (m_expr, op)

    stmt = select(*select_cols).select_from(OntologyObject)
    if gbl_link is not None and peer_obj is not None:
        stmt = stmt.outerjoin(gbl_link, link_join_cond).outerjoin(peer_obj, peer_join_cond)

    stmt = stmt.where(*conditions)
    if group_cols:
        stmt = stmt.group_by(*group_cols)

    order_expr = metric_expr_map[order_key][0]
    stmt = stmt.order_by(order_expr.desc().nullslast()).limit(data.limit + 1)

    raw_rows = (await db.execute(stmt)).mappings().all()
    truncated_groups = len(raw_rows) > data.limit
    trimmed_rows = raw_rows[: data.limit]

    groups: list[dict[str, Any]] = []
    for row in trimmed_rows:
        item: dict[str, Any] = {}
        for col in group_by_fields:
            item[col] = row[col]
        if data.group_by_link is not None:
            raw_peer_id = row["peer_id"]
            item["peer_id"] = str(raw_peer_id) if raw_peer_id is not None else None
            item["peer_title"] = row["peer_title"] if raw_peer_id is not None else "未关联"
        for alias, op, _ in resolved_metrics:
            val = row[alias]
            if op == "count":
                item[alias] = int(val or 0)
            elif val is None:
                item[alias] = None
            else:
                item[alias] = round(float(val), 4)
        groups.append(item)

    return {
        "object_type_code": data.object_type_code,
        "total_matched": total_matched,
        "groups": groups,
        "truncated_groups": truncated_groups,
    }
