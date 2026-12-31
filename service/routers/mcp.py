"""
内嵌 Streamable HTTP MCP 协议路由（POST /mcp，遵循 MCP 2025-03-26 Stateless Streamable HTTP 规范）：
- 鉴权：X-API-Key: ont_... 或 Authorization: Bearer ont_...（按密钥自动绑定租户与 scopes）
- 支持标准 JSON-RPC 2.0 单请求与批量请求（initialize / ping / notifications/* / tools/list / tools/call / resources/list / resources/read）
- GET /mcp 按规范返回 405 Method Not Allowed（无状态 JSON 响应模式）；DELETE /mcp 返回 200 OK
"""
import logging
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Request, Response
from fastapi.responses import JSONResponse

from core.deps import CurrentApiKey, DbSession
from core.exceptions import AppException
from services import mcp_service

logger = logging.getLogger(__name__)

router = APIRouter(tags=["MCP 跨项目协同接入 (Streamable HTTP)"])


def _rpc_result(req_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _rpc_error(req_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


async def _handle_single_rpc(
    msg: Any,
    *,
    db: DbSession,
    api_key: CurrentApiKey,
    background_tasks: BackgroundTasks,
) -> dict[str, Any] | None:
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        return _rpc_error(
            msg.get("id") if isinstance(msg, dict) else None,
            -32600,
            "Invalid JSON-RPC 2.0 Request",
        )

    method: str = msg["method"]
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
    has_id = "id" in msg and msg["id"] is not None
    req_id = msg.get("id")

    # JSON-RPC 通知消息（如 notifications/initialized、notifications/cancelled）无需返回体
    if not has_id or method.startswith("notifications/"):
        return None

    try:
        if method == "initialize":
            client_proto = str(params.get("protocolVersion") or mcp_service.MCP_SUPPORTED_PROTOCOL_VERSION)
            negotiated_proto = (
                client_proto
                if client_proto in ("2024-11-05", "2025-03-26", "2025-06-18")
                else mcp_service.MCP_SUPPORTED_PROTOCOL_VERSION
            )
            return _rpc_result(
                req_id,
                {
                    "protocolVersion": negotiated_proto,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"subscribe": False, "listChanged": False},
                    },
                    "serverInfo": {
                        "name": mcp_service.MCP_SERVER_NAME,
                        "version": mcp_service.MCP_SERVER_VERSION,
                    },
                    "instructions": mcp_service.MCP_SERVER_INSTRUCTIONS,
                },
            )

        if method == "ping":
            return _rpc_result(req_id, {})

        if method == "tools/list":
            return _rpc_result(req_id, {"tools": mcp_service.list_mcp_tools(api_key)})

        if method == "tools/call":
            tool_name = params.get("name")
            if not isinstance(tool_name, str) or not tool_name.strip():
                return _rpc_error(req_id, -32602, "Missing required param 'name'")
            arguments = params.get("arguments")
            text_out, is_error = await mcp_service.call_mcp_tool(
                db,
                api_key,
                background_tasks,
                tool_name.strip(),
                arguments if isinstance(arguments, dict) else {},
            )
            return _rpc_result(
                req_id,
                {
                    "content": [{"type": "text", "text": text_out}],
                    "isError": is_error,
                },
            )

        if method == "resources/list":
            return _rpc_result(req_id, {"resources": mcp_service.list_mcp_resources(api_key)})

        if method == "resources/read":
            uri = params.get("uri")
            if not isinstance(uri, str) or not uri.strip():
                return _rpc_error(req_id, -32602, "Missing required param 'uri'")
            res = await mcp_service.read_mcp_resource(db, api_key, uri.strip())
            return _rpc_result(req_id, res)

        return _rpc_error(req_id, -32601, f"Method not found: {method}")

    except AppException as exc:
        return _rpc_error(req_id, -32000, exc.message, data=exc.data)
    except Exception as exc:
        logger.exception("Unhandled MCP JSON-RPC error on method '%s'", method)
        return _rpc_error(req_id, -32603, f"Internal error: {str(exc)[:300]}")


@router.post("/mcp", summary="Streamable HTTP MCP 服务端点（需携带 X-API-Key 或 Bearer ont_...）")
async def mcp_post(
    request: Request,
    background_tasks: BackgroundTasks,
    db: DbSession,
    api_key: CurrentApiKey,
):
    try:
        payload = await request.json()
    except Exception:
        return JSONResponse(
            status_code=400,
            content=_rpc_error(None, -32700, "Parse error: invalid JSON body"),
        )

    headers = {"MCP-Protocol-Version": mcp_service.MCP_SUPPORTED_PROTOCOL_VERSION}

    if isinstance(payload, list):
        if not payload:
            return JSONResponse(
                status_code=400,
                content=_rpc_error(None, -32600, "Invalid Request: empty batch"),
            )
        responses: list[dict[str, Any]] = []
        for item in payload:
            resp = await _handle_single_rpc(
                item, db=db, api_key=api_key, background_tasks=background_tasks
            )
            if resp is not None:
                responses.append(resp)
        if not responses:
            return Response(status_code=202, headers=headers)
        return JSONResponse(content=responses, headers=headers)

    resp = await _handle_single_rpc(
        payload, db=db, api_key=api_key, background_tasks=background_tasks
    )
    if resp is None:
        return Response(status_code=202, headers=headers)
    return JSONResponse(content=resp, headers=headers)


@router.get("/mcp", summary="Streamable HTTP MCP SSE 探针（无状态模式返回 405）")
async def mcp_get():
    return Response(
        status_code=405,
        headers={"Allow": "POST, DELETE"},
    )


@router.delete("/mcp", summary="Streamable HTTP MCP 会话关闭（无状态模式幂等返回 200）")
async def mcp_delete(api_key: CurrentApiKey):
    return JSONResponse(content={"ok": True})
