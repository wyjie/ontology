"""
SSRF 防护与安全外部 HTTP 请求封装：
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
    request_url: str  # 使用校验后的 IP 构造的直连 URL（防 DNS Rebinding）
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
        raise BadRequestError("SSRF 防护拦截：URL 不允许携带用户名或密码凭据")

    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise BadRequestError("SSRF 防护拦截：URL 缺少合法主机名")

    port = parsed.port or (443 if scheme == "https" else 80)
    if not 1 <= port <= 65535:
        raise BadRequestError("SSRF 防护拦截：端口非法")

    allow_priv = settings.ssrf_allow_private_urls if allow_private is None else allow_private
    whitelist = settings.ssrf_allowed_host_set if allowed_hosts is None else allowed_hosts
    is_whitelisted = hostname in whitelist

    try:
        loop = asyncio.get_running_loop()
        addrinfos = await loop.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise BadRequestError(f"目标域名无法解析: {hostname}") from exc

    resolved_ips: list[str] = []
    for _family, _type, _proto, _canon, sockaddr in addrinfos:
        ip_str = str(sockaddr[0])
        if ip_str not in resolved_ips:
            resolved_ips.append(ip_str)

    if not resolved_ips:
        raise BadRequestError(f"目标域名未解析出有效 IP: {hostname}")

    if not allow_priv and not is_whitelisted:
        for ip_str in resolved_ips:
            if _is_forbidden_ip(ip_str):
                raise BadRequestError(
                    f"SSRF 防护拦截：禁止访问内网、回环或云元数据地址 ({hostname} -> {ip_str})"
                )

    chosen_ip = resolved_ips[0]
    ip_host = f"[{chosen_ip}]" if ":" in chosen_ip else chosen_ip
    default_port = 443 if scheme == "https" else 80
    host_header = hostname if port == default_port else f"{hostname}:{port}"

    path_part = parsed.path or "/"
    if parsed.query:
        path_part = f"{path_part}?{parsed.query}"
    request_url = f"{scheme}://{ip_host}:{port}{path_part}"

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
    timeout: float = 10.0,
    max_bytes: int = _MAX_RESPONSE_BYTES,
) -> tuple[int, str, bytes]:
    """
    执行带 SSRF 防护的外部 HTTP 请求：
    - 校验目标 IP 非内网/回环/元数据
    - 直连校验后的 IP + 保留 Host 与 TLS SNI（防 DNS Rebinding）
    - 禁止自动跟随重定向（follow_redirects=False）
    - 流式读取响应并截断/限制最大字节数防 OOM
    返回: (status_code, content_type, body_bytes)
    """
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
