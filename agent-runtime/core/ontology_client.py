"""
内网调用 ontology-service (/api/auth/me 与 /api/internal/*) 的统一异步客户端
"""
import copy
import logging
import time
import uuid
from typing import Any

import httpx

from core.config import settings
from core.exceptions import (
    BadRequestError,
    ConflictError,
    NotFoundError,
    ServerError,
    UnauthorizedError,
)
from core.observability import get_current_span_id
from core.tracing import get_trace_id, get_trigger_chain, get_trigger_depth

logger = logging.getLogger(__name__)


class OntologyServiceClient:
    """
    封装对 ontology-service 的全部 HTTP 桥接调用：
    - 复用全局 httpx.AsyncClient 连接池
    - 自动附带 X-Internal-Token / X-Tenant-Id / X-Actor-Id
    - 自动透传全链路 X-Trace-Id / X-Parent-Span-Id 与事件防环 X-Trigger-Depth / X-Trigger-Chain
    - 统一解包 ApiResponse，并映射下游 400/401/404/409 错误
    """

    def __init__(self, base_url: str | None = None, internal_token: str | None = None):
        self._base_url = (base_url or settings.ontology_service_url).rstrip("/")
        self._internal_token = internal_token if internal_token is not None else settings.internal_service_token
        self._client: httpx.AsyncClient | None = None
        self._schema_cache: dict[uuid.UUID, tuple[float, dict[str, Any]]] = {}

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=httpx.Timeout(connect=10.0, read=30.0, write=10.0, pool=10.0),
                trust_env=False,
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
        self._client = None

    def invalidate_local_schema_cache(self, tenant_id: uuid.UUID | None = None) -> None:
        if tenant_id is None:
            self._schema_cache.clear()
        else:
            self._schema_cache.pop(tenant_id, None)

    def _internal_headers(self, tenant_id: uuid.UUID, actor_id: str | None = None) -> dict[str, str]:
        token = self._internal_token.strip()
        if not token:
            raise ServerError("agent-runtime 未配置 INTERNAL_SERVICE_TOKEN，无法访问本体服务")
        headers = {
            "X-Internal-Token": token,
            "X-Tenant-Id": str(tenant_id),
        }
        if actor_id:
            headers["X-Actor-Id"] = actor_id

        trace_id = get_trace_id()
        if trace_id:
            headers["X-Trace-Id"] = trace_id
        parent_span_id = get_current_span_id()
        if parent_span_id:
            headers["X-Parent-Span-Id"] = parent_span_id

        depth = get_trigger_depth()
        if depth > 0:
            headers["X-Trigger-Depth"] = str(depth)
        chain = get_trigger_chain()
        if chain:
            headers["X-Trigger-Chain"] = ",".join(chain)
        return headers

    async def _request(
            self,
            method: str,
            path: str,
            *,
            headers: dict[str, str],
            params: dict[str, Any] | None = None,
            json_body: dict[str, Any] | None = None,
    ) -> Any:
        client = self._get_client()
        try:
            resp = await client.request(
                method,
                path,
                headers=headers,
                params=params,
                json=json_body,
            )
        except httpx.RequestError as exc:
            logger.error("Failed to connect ontology-service %s %s: %s", method, path, exc)
            raise ServerError(f"无法连接本体服务: {exc}") from exc

        try:
            payload = resp.json()
        except Exception:
            payload = {"message": resp.text[:300]}

        msg = payload.get("message") or f"本体服务请求失败 (HTTP {resp.status_code})"
        if resp.status_code == 401:
            raise UnauthorizedError(msg)
        if resp.status_code == 404:
            raise NotFoundError(msg)
        if resp.status_code == 409:
            raise ConflictError(msg, data=payload.get("data"))
        if 400 <= resp.status_code < 500:
            raise BadRequestError(msg, data=payload.get("data"))
        if resp.status_code >= 500:
            raise ServerError(msg)

        return payload.get("data")

    # ------------------------------------------------------------------
    # 用户 JWT 委托校验（零 ORM 复制，禁用实时生效）
    # ------------------------------------------------------------------

    async def verify_user_token(self, authorization: str) -> dict[str, Any]:
        headers = {"Authorization": authorization}
        trace_id = get_trace_id()
        if trace_id:
            headers["X-Trace-Id"] = trace_id
        return await self._request(
            "POST",
            "/api/auth/me",
            headers=headers,
        )

    # ------------------------------------------------------------------
    # 内部本体桥接接口 (/api/internal/*)
    # ------------------------------------------------------------------

    async def get_ontology_schema(
            self,
            tenant_id: uuid.UUID,
            *,
            bypass_cache: bool = False,
    ) -> dict[str, Any]:
        ttl = max(0, int(settings.schema_local_cache_ttl_seconds))
        now = time.monotonic()
        if not bypass_cache and ttl > 0:
            entry = self._schema_cache.get(tenant_id)
            if entry is not None and entry[0] > now:
                return copy.deepcopy(entry[1])

        data = await self._request(
            "GET",
            "/api/internal/ontology/schema",
            headers=self._internal_headers(tenant_id),
        )
        if ttl > 0 and isinstance(data, dict):
            self._schema_cache[tenant_id] = (now + ttl, copy.deepcopy(data))
        return data

    async def hybrid_search(
            self,
            tenant_id: uuid.UUID,
            search_body: dict[str, Any],
            *,
            actor_id: str | None = None,
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/api/internal/ontology/search",
            headers=self._internal_headers(tenant_id, actor_id),
            json_body=search_body,
        )

    async def traverse_path(
            self,
            tenant_id: uuid.UUID,
            traverse_body: dict[str, Any],
            *,
            actor_id: str | None = None,
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/api/internal/ontology/graph/traverse",
            headers=self._internal_headers(tenant_id, actor_id),
            json_body=traverse_body,
        )

    async def aggregate_objects(
            self,
            tenant_id: uuid.UUID,
            aggregate_body: dict[str, Any],
            *,
            actor_id: str | None = None,
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/api/internal/ontology/aggregate",
            headers=self._internal_headers(tenant_id, actor_id),
            json_body=aggregate_body,
        )

    async def search_knowledge(
            self,
            tenant_id: uuid.UUID,
            search_body: dict[str, Any],
            *,
            actor_id: str | None = None,
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/api/internal/knowledge/search",
            headers=self._internal_headers(tenant_id, actor_id),
            json_body=search_body,
        )

    async def query_subgraph(
            self,
            tenant_id: uuid.UUID,
            object_id: str,
            *,
            depth: int = 1,
            direction: str = "both",
            link_type_codes: list[str] | None = None,
            max_nodes: int = 100,
            actor_id: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "depth": depth,
            "direction": direction,
            "max_nodes": max_nodes,
        }
        if link_type_codes:
            params["link_type_codes"] = link_type_codes
        return await self._request(
            "GET",
            f"/api/internal/ontology/graph/{object_id}",
            headers=self._internal_headers(tenant_id, actor_id),
            params=params,
        )

    async def get_object(
            self,
            tenant_id: uuid.UUID,
            object_id: str,
            *,
            actor_id: str | None = None,
    ) -> dict[str, Any]:
        return await self._request(
            "GET",
            f"/api/internal/ontology/objects/{object_id}",
            headers=self._internal_headers(tenant_id, actor_id),
        )

    async def list_events(
            self,
            tenant_id: uuid.UUID,
            *,
            object_id: str | None = None,
            event_type: str | None = None,
            page: int = 1,
            page_size: int = 20,
            actor_id: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"page": page, "page_size": page_size}
        if object_id:
            params["object_id"] = object_id
        if event_type:
            params["event_type"] = event_type
        return await self._request(
            "GET",
            "/api/internal/ontology/events",
            headers=self._internal_headers(tenant_id, actor_id),
            params=params,
        )

    async def execute_action(
            self,
            tenant_id: uuid.UUID,
            action_code: str,
            params: dict[str, Any],
            *,
            actor_id: str | None = None,
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            f"/api/internal/ontology/actions/{action_code}/execute",
            headers=self._internal_headers(tenant_id, actor_id),
            json_body={"params": params},
        )

    async def get_published_workflow(
            self,
            tenant_id: uuid.UUID,
            workflow_id: uuid.UUID,
    ) -> dict[str, Any]:
        return await self._request(
            "GET",
            f"/api/internal/workflows/{workflow_id}/published",
            headers=self._internal_headers(tenant_id),
        )

    async def get_workflow_version(
            self,
            tenant_id: uuid.UUID,
            version_id: uuid.UUID,
    ) -> dict[str, Any]:
        return await self._request(
            "GET",
            f"/api/internal/workflow-versions/{version_id}",
            headers=self._internal_headers(tenant_id),
        )

    async def create_workflow_run(
            self,
            tenant_id: uuid.UUID,
            body: dict[str, Any],
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/api/internal/workflow-runs",
            headers=self._internal_headers(tenant_id),
            json_body=body,
        )

    async def get_workflow_run(
            self,
            tenant_id: uuid.UUID,
            run_id: uuid.UUID,
    ) -> dict[str, Any]:
        return await self._request(
            "GET",
            f"/api/internal/workflow-runs/{run_id}",
            headers=self._internal_headers(tenant_id),
        )

    async def claim_workflow_run_resume(
            self,
            tenant_id: uuid.UUID,
            run_id: uuid.UUID,
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            f"/api/internal/workflow-runs/{run_id}/claim-resume",
            headers=self._internal_headers(tenant_id),
        )

    async def update_workflow_run(
            self,
            tenant_id: uuid.UUID,
            run_id: uuid.UUID,
            body: dict[str, Any],
    ) -> dict[str, Any]:
        return await self._request(
            "PATCH",
            f"/api/internal/workflow-runs/{run_id}",
            headers=self._internal_headers(tenant_id),
            json_body=body,
        )

    async def create_feedback(
            self,
            tenant_id: uuid.UUID,
            body: dict[str, Any],
            *,
            actor_id: str | None = None,
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/api/internal/feedback",
            headers=self._internal_headers(tenant_id, actor_id),
            json_body=body,
        )


ontology_client = OntologyServiceClient()
