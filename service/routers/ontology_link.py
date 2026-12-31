import uuid

from fastapi import APIRouter, BackgroundTasks, Query

from core.deps import CurrentUser, DbSession, ReadPrincipal
from schemas.ontology_link import (
    EventOut,
    GraphDirection,
    GraphOut,
    LinkCreate,
    LinkOut,
    LinkUpdate,
)
from schemas.ontology_object import ObjectOut
from schemas.ontology_traverse import PathTraverseOut, PathTraverseRequest
from schemas.response import ApiResponse, PageData, ok
from services import event_dispatcher, ontology_link_service

router = APIRouter(prefix="/api/ontology", tags=["本体关系与图谱"])


# ---------------------------------------------------------------------------
# 关系实例接口
# ---------------------------------------------------------------------------


@router.post("/links", response_model=ApiResponse[LinkOut], summary="创建关系实例")
async def create_link(
        body: LinkCreate,
        background_tasks: BackgroundTasks,
        db: DbSession,
        user: CurrentUser,
):
    link = await ontology_link_service.create_link(
        db,
        user.tenant_id,
        body,
        actor_type="user",
        actor_id=str(user.id),
    )
    last_event_id = getattr(link, "_last_event_id", None)
    if last_event_id is not None:
        background_tasks.add_task(
            event_dispatcher.dispatch_event_by_id,
            user.tenant_id,
            last_event_id,
        )
    return ok(LinkOut.model_validate(link))


@router.get("/links", response_model=ApiResponse[PageData[LinkOut]], summary="分页查询关系实例")
async def list_links(
        db: DbSession,
        principal: ReadPrincipal,
        link_type_code: str | None = None,
        source_object_id: uuid.UUID | None = None,
        target_object_id: uuid.UUID | None = None,
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=20, ge=1, le=100),
):
    items, total = await ontology_link_service.list_links(
        db,
        principal.tenant_id,
        link_type_code=link_type_code,
        source_object_id=source_object_id,
        target_object_id=target_object_id,
        page=page,
        page_size=page_size,
    )
    return ok(
        PageData(
            items=[LinkOut.model_validate(item) for item in items],
            total=total,
            page=page,
            page_size=page_size,
        )
    )


@router.get("/links/{link_id}", response_model=ApiResponse[LinkOut], summary="关系实例详情")
async def get_link(link_id: uuid.UUID, db: DbSession, principal: ReadPrincipal):
    link = await ontology_link_service.get_link(db, principal.tenant_id, link_id)
    return ok(LinkOut.model_validate(link))


@router.patch("/links/{link_id}", response_model=ApiResponse[LinkOut], summary="局部更新关系属性")
async def update_link(
        link_id: uuid.UUID,
        body: LinkUpdate,
        db: DbSession,
        user: CurrentUser,
):
    link = await ontology_link_service.update_link(
        db,
        user.tenant_id,
        link_id,
        body,
        actor_type="user",
        actor_id=str(user.id),
    )
    return ok(LinkOut.model_validate(link))


@router.delete("/links/{link_id}", response_model=ApiResponse[None], summary="删除关系实例")
async def delete_link(link_id: uuid.UUID, db: DbSession, user: CurrentUser):
    await ontology_link_service.delete_link(
        db,
        user.tenant_id,
        link_id,
        actor_type="user",
        actor_id=str(user.id),
    )
    return ok()


# ---------------------------------------------------------------------------
# N 跳图谱子图查询与定向路径管道接口
# ---------------------------------------------------------------------------


@router.post(
    "/graph/traverse",
    response_model=ApiResponse[PathTraverseOut],
    summary="1~6 跳定向多跳路径查询（支持每跳边/点剪枝与单跳熔断）",
)
async def traverse_path(
        body: PathTraverseRequest,
        db: DbSession,
        principal: ReadPrincipal,
):
    result = await ontology_link_service.traverse_path(db, principal.tenant_id, body)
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


@router.get("/graph/{object_id}", response_model=ApiResponse[GraphOut], summary="1~3 跳关系子图查询")
async def query_subgraph(
        object_id: uuid.UUID,
        db: DbSession,
        principal: ReadPrincipal,
        depth: int = Query(default=1, ge=1, le=3, description="展开跳数（1~3）"),
        direction: GraphDirection = Query(default="both", description="遍历方向：out / in / both"),
        link_type_codes: list[str] | None = Query(default=None, description="可选：仅沿指定关系编码展开"),
        max_nodes: int = Query(default=100, ge=1, le=500, description="最多返回节点数"),
):
    nodes, edges = await ontology_link_service.query_subgraph(
        db,
        principal.tenant_id,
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
            nodes=[ObjectOut.model_validate(node) for node in nodes],
            edges=[LinkOut.model_validate(edge) for edge in edges],
        )
    )


# ---------------------------------------------------------------------------
# 审计事件查询接口
# ---------------------------------------------------------------------------


@router.get("/events", response_model=ApiResponse[PageData[EventOut]], summary="分页查询本体变更审计事件")
async def list_events(
        db: DbSession,
        principal: ReadPrincipal,
        object_id: uuid.UUID | None = None,
        object_type_id: uuid.UUID | None = None,
        link_id: uuid.UUID | None = None,
        event_type: str | None = None,
        actor_type: str | None = None,
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=20, ge=1, le=100),
):
    items, total = await ontology_link_service.list_events(
        db,
        principal.tenant_id,
        object_id=object_id,
        object_type_id=object_type_id,
        link_id=link_id,
        event_type=event_type,
        actor_type=actor_type,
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
