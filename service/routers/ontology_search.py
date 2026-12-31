from fastapi import APIRouter

from core.deps import AdminUser, DbSession, ReadPrincipal
from schemas.ontology_link import LinkOut
from schemas.ontology_object import ObjectOut
from schemas.ontology_search import (
    EmbeddingSyncOut,
    EmbeddingSyncRequest,
    HybridGraphOut,
    HybridSearchOut,
    HybridSearchRequest,
    OntologyAggregateOut,
    OntologyAggregateRequest,
    SearchHitOut,
)
from schemas.response import ApiResponse, ok
from services import embedding_service, ontology_search_service

router = APIRouter(prefix="/api/ontology", tags=["本体语义与混合检索"])


@router.post("/search", response_model=ApiResponse[HybridSearchOut], summary="语义 + 属性 + 图谱混合检索")
async def hybrid_search(body: HybridSearchRequest, db: DbSession, principal: ReadPrincipal):
    hits, graph = await ontology_search_service.hybrid_search(
        db, principal.tenant_id, body
    )
    hit_items = [
        SearchHitOut(object=ObjectOut.model_validate(obj), score=score)
        for obj, score in hits
    ]
    graph_out = (
        HybridGraphOut(
            nodes=[ObjectOut.model_validate(node) for node in graph[0]],
            edges=[LinkOut.model_validate(edge) for edge in graph[1]],
        )
        if graph is not None
        else None
    )
    return ok(HybridSearchOut(hits=hit_items, graph=graph_out))


@router.post(
    "/aggregate",
    response_model=ApiResponse[OntologyAggregateOut],
    summary="数据库原生安全聚合统计（分组计数 / 数值求和均值最值 / 按邻居分组）",
)
async def aggregate_objects(
        body: OntologyAggregateRequest,
        db: DbSession,
        principal: ReadPrincipal,
):
    result = await ontology_search_service.aggregate_objects(db, principal.tenant_id, body)
    return ok(OntologyAggregateOut(**result))


@router.post(
    "/embeddings/sync",
    response_model=ApiResponse[EmbeddingSyncOut],
    summary="批量同步、重试或重建实体向量",
)
async def sync_embeddings(body: EmbeddingSyncRequest, db: DbSession, user: AdminUser):
    stats = await embedding_service.sync_tenant_embeddings(
        db,
        user.tenant_id,
        object_type_code=body.object_type_code,
        include_failed=body.include_failed,
        force_rebuild=body.force_rebuild,
        limit=body.limit,
    )
    return ok(EmbeddingSyncOut(**stats))
