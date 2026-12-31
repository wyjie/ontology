"""
SSRF 防护与安全外部 HTTP 请求封装（供画布 http 节点使用）：
1. 仅允许 http / https 协议，拒绝嵌入账号凭据
2. 异步解析 DNS 后校验全部 A/AAAA IP，拦截私网、回环、链路本地（含云元数据 169.254.169.254）、
   组播、保留地址及 IPv4-mapped IPv6
3. 固定连接校验通过的 IP 并保留 Host 与 TLS SNI，彻底防范 DNS Rebinding
4. 默认禁止自动跟随 301/302 重定向，强制限制超时与响应体最大字节数（2MB）
"""
import asyncio
import ipaddress
import socket
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx

from core.config import settings
from core.exceptions import BadRequestError

_MAX_RESPONSE_BYTES = 2 * 1024 * 1024  # 2 MB
_ALLOWED_SCHEMES = {"http", "https"}


@dataclass(frozen=True)
class ValidatedTarget:
    original_url: str
    scheme: str
    hostname: str
    port: int
    resolved_ip: str
    request_url: str
    host_header: str


def _is_forbidden_ip(ip_str: str) -> bool:
    ip_obj = ipaddress.ip_address(ip_str)
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    return (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


async def validate_url_target(
    url: str,
    *,
    allow_private: bool | None = None,
    allowed_hosts: set[str] | None = None,
) -> ValidatedTarget:
    raw = (url or "").strip()
    parsed = urlparse(raw)
    scheme = (parsed.scheme or "").lower()
    if scheme not in _ALLOWED_SCHEMES:
        raise BadRequestError(f"SSRF 防护拦截：仅允许 http/https 协议，收到 '{scheme or 'empty'}'")
    if parsed.username or parsed.password:
        raise BadRequestError("SSRF 防护拦截：禁止在 URL 中嵌入用户名或密码")
    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise BadRequestError("SSRF 防护拦截：URL 缺少合法主机名")

    port = parsed.port or (443 if scheme == "https" else 80)
    allow_priv = settings.ssrf_allow_private_urls if allow_private is None else allow_private
    whitelist = settings.ssrf_allowed_host_set if allowed_hosts is None else allowed_hosts
    if whitelist and hostname not in whitelist:
        raise BadRequestError(f"SSRF 防护拦截：主机 '{hostname}' 不在租户允许的外部域名白名单中")

    loop = asyncio.get_running_loop()
    try:
        addr_infos = await loop.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise BadRequestError(f"SSRF 防护拦截：域名 '{hostname}' DNS 解析失败 ({exc})") from exc

    resolved_ips: list[str] = []
    for info in addr_infos:
        sockaddr = info[4]
        ip_str = sockaddr[0]
        if ip_str not in resolved_ips:
            resolved_ips.append(ip_str)

    if not resolved_ips:
        raise BadRequestError(f"SSRF 防护拦截：域名 '{hostname}' 未解析到任何 IP 地址")

    if not allow_priv:
        for ip_str in resolved_ips:
            if _is_forbidden_ip(ip_str):
                raise BadRequestError(
                    f"SSRF 防护拦截：禁止访问内网/回环/元数据地址 ({hostname} -> {ip_str})"
                )

    chosen_ip = resolved_ips[0]
    ip_host = f"[{chosen_ip}]" if ":" in chosen_ip else chosen_ip
    default_port = 443 if scheme == "https" else 80
    path_and_query = parsed.path or "/"
    if parsed.query:
        path_and_query = f"{path_and_query}?{parsed.query}"

    request_url = f"{scheme}://{ip_host}:{port}{path_and_query}"
    host_header = hostname if port == default_port else f"{hostname}:{port}"

    return ValidatedTarget(
        original_url=raw,
        scheme=scheme,
        hostname=hostname,
        port=port,
        resolved_ip=chosen_ip,
        request_url=request_url,
        host_header=host_header,
    )


async def safe_http_request(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    json_body: Any = None,
    timeout: float = 15.0,
    max_bytes: int = _MAX_RESPONSE_BYTES,
) -> tuple[int, str, bytes]:
    target = await validate_url_target(url)

    req_headers: dict[str, str] = {}
    if isinstance(headers, dict):
        for k, v in headers.items():
            if str(k).lower() != "host":
                req_headers[str(k)] = str(v)
    req_headers["Host"] = target.host_header

    extensions: dict[str, Any] = {}
    if target.scheme == "https":
        extensions["sni_hostname"] = target.hostname

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(timeout),
        follow_redirects=False,
        trust_env=False,
    ) as client:
        req = client.build_request(
            method.upper(),
            target.request_url,
            headers=req_headers,
            json=json_body if isinstance(json_body, (dict, list)) else None,
            extensions=extensions,
        )
        async with client.stream(
            req.method,
            req.url,
            headers=req.headers,
            content=req.content,
            extensions=extensions,
        ) as resp:
            if 300 <= resp.status_code < 400:
                raise BadRequestError(
                    f"SSRF 防护拦截：目标返回 HTTP {resp.status_code} 重定向，已禁止自动跳转"
                )
            chunks: list[bytes] = []
            total = 0
            async for chunk in resp.aiter_bytes():
                total += len(chunk)
                if total > max_bytes:
                    raise BadRequestError(f"外部响应体超过最大限制 ({max_bytes} bytes)")
                chunks.append(chunk)
            content_type = resp.headers.get("content-type", "")
            return resp.status_code, content_type, b"".join(chunks)
