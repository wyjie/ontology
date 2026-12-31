"""
内部服务桥接路由（仅供独立 agent-runtime 服务通过内网调用）

鉴权方式：请求头 X-Internal-Token + X-Tenant-Id (+ 可选 X-Actor-Id)
边界原则：agent-runtime 不直连业务表，所有本体读/写、画布读取与运行状态上报统一走此层。
"""
import uuid

from fastapi import APIRouter, BackgroundTasks, Query

from core.deps import DbSession, InternalAgent
from schemas.action import ActionExecuteOut, ActionExecuteRequest, ActionTypeOut
from schemas.feedback import AgentFeedbackCreate, AgentFeedbackOut
from schemas.knowledge import (
    DocumentParsedCallbackOut,
    DocumentParsedCallbackRequest,
    KnowledgeSearchOut,
    KnowledgeSearchRequest,
)
from schemas.ontology import LinkTypeOut, ObjectTypeOut
from schemas.ontology_link import EventOut, GraphDirection, GraphOut, LinkOut
from schemas.ontology_object import ObjectOut
from schemas.ontology_search import (
    HybridGraphOut,
    HybridSearchOut,
    HybridSearchRequest,
    OntologyAggregateOut,
    OntologyAggregateRequest,
    SearchHitOut,
)
from schemas.ontology_traverse import PathTraverseOut, PathTraverseRequest
from schemas.response import ApiResponse, PageData, ok
from schemas.workflow import (
    OntologySchemaContextOut,
    WorkflowRunCreateInternal,
    WorkflowRunOut,
    WorkflowRunUpdateInternal,
    WorkflowVersionOut,
)
from services import (
    action_service,
    embedding_service,
    event_dispatcher,
    feedback_service,
    knowledge_service,
    ontology_link_service,
    ontology_object_service,
    ontology_search_service,
    workflow_service,
)

router = APIRouter(prefix="/api/internal", tags=["内部服务桥接 (agent-runtime)"])


@router.get(
    "/ontology/schema",
    response_model=ApiResponse[OntologySchemaContextOut],
    summary="拉取租户完整启用态本体元模型（带 Redis Cache-Aside 缓存，供 LLM 注入上下文）",
)
async def get_ontology_schema(db: DbSession, ctx: InternalAgent):
    schema_out = await workflow_service.get_tenant_ontology_context_cached(
        db, ctx.tenant_id
    )
    return ok(schema_out)


@router.post(
    "/ontology/search",
    response_model=ApiResponse[HybridSearchOut],
    summary="内部执行本体混合图谱检索",
)
async def internal_hybrid_search(
        body: HybridSearchRequest,
        db: DbSession,
        ctx: InternalAgent,
):
    hits, graph = await ontology_search_service.hybrid_search(db, ctx.tenant_id, body)
    hit_items = [
        SearchHitOut(object=ObjectOut.model_validate(obj), score=score)
        for obj, score in hits
    ]
    graph_out = (
        HybridGraphOut(
            nodes=[ObjectOut.model_validate(n) for n in graph[0]],
            edges=[LinkOut.model_validate(e) for e in graph[1]],
        )
        if graph is not None
        else None
    )
    return ok(HybridSearchOut(hits=hit_items, graph=graph_out))


@router.post(
    "/ontology/aggregate",
    response_model=ApiResponse[OntologyAggregateOut],
    summary="内部执行本体数据库原生聚合统计",
)
async def internal_aggregate_objects(
        body: OntologyAggregateRequest,
        db: DbSession,
        ctx: InternalAgent,
):
    result = await ontology_search_service.aggregate_objects(db, ctx.tenant_id, body)
    return ok(OntologyAggregateOut(**result))


@router.post(
    "/ontology/graph/traverse",
    response_model=ApiResponse[PathTraverseOut],
    summary="内部执行 1~6 跳定向路径查询管道",
)
async def internal_traverse_path(
        body: PathTraverseRequest,
        db: DbSession,
        ctx: InternalAgent,
):
    result = await ontology_link_service.traverse_path(db, ctx.tenant_id, body)
    return ok(
        PathTraverseOut(
            start_object_ids=result["start_object_ids"],
            nodes=[ObjectOut.model_validate(n) for n in result["nodes"]],
            edges=[LinkOut.model_validate(e) for e in result["edges"]],
            terminal_object_ids=result["terminal_object_ids"],
            hop_stats=result["hop_stats"],
            truncated=result["truncated"],
            truncated_reason=result["truncated_reason"],
        )
    )


@router.get(
    "/ontology/graph/{object_id}",
    response_model=ApiResponse[GraphOut],
    summary="内部执行 1~3 跳子图遍历",
)
async def internal_query_subgraph(
        object_id: uuid.UUID,
        db: DbSession,
        ctx: InternalAgent,
        depth: int = Query(default=1, ge=1, le=3),
        direction: GraphDirection = Query(default="both"),
        link_type_codes: list[str] | None = Query(default=None),
        max_nodes: int = Query(default=100, ge=1, le=500),
):
    nodes, edges = await ontology_link_service.query_subgraph(
        db,
        ctx.tenant_id,
        object_id,
        depth=depth,
        direction=direction,
        link_type_codes=link_type_codes,
        max_nodes=max_nodes,
    )
    return ok(
        GraphOut(
            root_id=object_id,
            depth=depth,
            nodes=[ObjectOut.model_validate(n) for n in nodes],
            edges=[LinkOut.model_validate(e) for e in edges],
        )
    )


@router.post(
    "/ontology/actions/{action_code}/execute",
    response_model=ApiResponse[ActionExecuteOut],
    summary="内部代表 Agent 执行受控 ActionType",
)
async def internal_execute_action(
        action_code: str,
        body: ActionExecuteRequest,
        background_tasks: BackgroundTasks,
        db: DbSession,
        ctx: InternalAgent,
):
    out, pending_embed_ids, outbound_url, emitted_event_ids = await action_service.execute_action(
        db,
        ctx.tenant_id,
        action_code,
        body.params,
        actor_type=ctx.actor_type,
        actor_id=ctx.actor_id,
    )
    for obj_id in pending_embed_ids:
        background_tasks.add_task(
            embedding_service.process_object_embedding,
            ctx.tenant_id,
            obj_id,
        )
    for event_id in emitted_event_ids:
        background_tasks.add_task(
            event_dispatcher.dispatch_event_by_id,
            ctx.tenant_id,
            event_id,
        )
    if outbound_url:
        background_tasks.add_task(
            action_service.dispatch_outbound_webhook,
            outbound_url,
            {
                "event": "action.executed",
                "tenant_id": str(ctx.tenant_id),
                "actor_type": ctx.actor_type,
                "actor_id": ctx.actor_id,
                "action_code": out.action_code,
                "action_name": out.action_name,
                "params": body.params,
                "results": out.results,
            },
        )
    return ok(out)


@router.get(
    "/workflows/{workflow_id}/published",
    response_model=ApiResponse[WorkflowVersionOut],
    summary="拉取流程当前已发布冻结画布",
)
async def internal_get_published_workflow(
        workflow_id: uuid.UUID,
        db: DbSession,
        ctx: InternalAgent,
):
    version = await workflow_service.get_published_version(
        db, ctx.tenant_id, workflow_id
    )
    return ok(WorkflowVersionOut.model_validate(version))


@router.get(
    "/workflow-versions/{version_id}",
    response_model=ApiResponse[WorkflowVersionOut],
    summary="按版本 ID 拉取冻结画布（用于审批恢复）",
)
async def internal_get_workflow_version(
        version_id: uuid.UUID,
        db: DbSession,
        ctx: InternalAgent,
):
    version = await workflow_service.get_version_by_id(db, ctx.tenant_id, version_id)
    return ok(WorkflowVersionOut.model_validate(version))


@router.post(
    "/workflow-runs",
    response_model=ApiResponse[WorkflowRunOut],
    summary="登记一次流程运行记录",
)
async def internal_create_run(
        body: WorkflowRunCreateInternal,
        db: DbSession,
        ctx: InternalAgent,
):
    run = await workflow_service.create_run(db, ctx.tenant_id, body)
    return ok(WorkflowRunOut.model_validate(run))


@router.get(
    "/ontology/objects/{object_id}",
    response_model=ApiResponse[ObjectOut],
    summary="内部获取单个对象实例详情",
)
async def internal_get_object(
        object_id: uuid.UUID,
        db: DbSession,
        ctx: InternalAgent,
):
    obj = await ontology_object_service.get_object(db, ctx.tenant_id, object_id)
    return ok(ObjectOut.model_validate(obj))


@router.get(
    "/ontology/events",
    response_model=ApiResponse[PageData[EventOut]],
    summary="内部查询本体变更历史事件（供 Agent 回答时间线/履历问题）",
)
async def internal_list_events(
        db: DbSession,
        ctx: InternalAgent,
        object_id: uuid.UUID | None = None,
        object_type_id: uuid.UUID | None = None,
        event_type: str | None = None,
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=20, ge=1, le=50),
):
    items, total = await ontology_link_service.list_events(
        db,
        ctx.tenant_id,
        object_id=object_id,
        object_type_id=object_type_id,
        event_type=event_type,
        page=page,
        page_size=page_size,
    )
    return ok(
        PageData(
            items=[EventOut.model_validate(item) for item in items],
            total=total,
            page=page,
            page_size=page_size,
        )
    )


@router.get(
    "/workflow-runs/{run_id}",
    response_model=ApiResponse[WorkflowRunOut],
    summary="内部查询流程运行记录（审批恢复前校验租户归属与绑定版本）",
)
async def internal_get_run(
        run_id: uuid.UUID,
        db: DbSession,
        ctx: InternalAgent,
):
    run = await workflow_service.get_run(db, ctx.tenant_id, run_id)
    return ok(WorkflowRunOut.model_validate(run))


@router.post(
    "/workflow-runs/{run_id}/claim-resume",
    response_model=ApiResponse[WorkflowRunOut],
    summary="原子抢占待审批流程运行实例（waiting_approval -> resuming，防并发重复恢复）",
)
async def internal_claim_run_resume(
        run_id: uuid.UUID,
        db: DbSession,
        ctx: InternalAgent,
):
    run = await workflow_service.claim_run_for_resume(db, ctx.tenant_id, run_id)
    return ok(WorkflowRunOut.model_validate(run))


@router.patch(
    "/workflow-runs/{run_id}",
    response_model=ApiResponse[WorkflowRunOut],
    summary="上报流程状态变更（含人工审批挂起、节点轨迹与最终输出）",
)
async def internal_update_run(
        run_id: uuid.UUID,
        body: WorkflowRunUpdateInternal,
        db: DbSession,
        ctx: InternalAgent,
):
    run = await workflow_service.update_run_state(db, ctx.tenant_id, run_id, body)
    return ok(WorkflowRunOut.model_validate(run))


@router.post(
    "/knowledge/documents/{doc_id}/parsed",
    response_model=ApiResponse[DocumentParsedCallbackOut],
    summary="内部接收外部文档解析服务结果并触发后台批量向量化（双版本零停机）",
)
async def internal_knowledge_parsed(
        doc_id: uuid.UUID,
        body: DocumentParsedCallbackRequest,
        background_tasks: BackgroundTasks,
        db: DbSession,
        ctx: InternalAgent,
):
    doc, should_embed, target_version = await knowledge_service.handle_parse_callback(
        db, ctx.tenant_id, doc_id, body
    )
    if should_embed:
        background_tasks.add_task(
            knowledge_service.embed_document_chunks,
            ctx.tenant_id,
            doc.id,
            target_version,
        )
    return ok(
        DocumentParsedCallbackOut(
            document_id=doc.id,
            status=doc.status,
            chunk_count=doc.chunk_count,
            chunk_version=target_version,
        )
    )


@router.post(
    "/feedback",
    response_model=ApiResponse[AgentFeedbackOut],
    summary="内部持久化用户对 Agent 回答的质量反馈并同步写入 Langfuse Score",
)
async def internal_create_feedback(
        body: AgentFeedbackCreate,
        db: DbSession,
        ctx: InternalAgent,
):
    actor_uid: uuid.UUID | None = None
    if ctx.actor_id:
        try:
            actor_uid = uuid.UUID(ctx.actor_id)
        except ValueError:
            actor_uid = None
    fb = await feedback_service.create_feedback(
        db, ctx.tenant_id, body, actor_user_id=actor_uid
    )
    return ok(AgentFeedbackOut.model_validate(fb))


@router.post(
    "/knowledge/search",
    response_model=ApiResponse[KnowledgeSearchOut],
    summary="内部执行知识库语义与本体图谱作用域检索（供 agent-runtime 调用）",
)
async def internal_knowledge_search(
        body: KnowledgeSearchRequest,
        db: DbSession,
        ctx: InternalAgent,
):
    res = await knowledge_service.search_knowledge(db, ctx.tenant_id, body)
    return ok(res)
