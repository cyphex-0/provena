from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any, NoReturn

import httpcore
import httpx
from httpcore._backends.auto import AutoBackend

from provena.core.errors import SSRFBlockedError

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterable

    from provena.core.config import Settings

HostResolver = Callable[[str, int], Awaitable[list[str]]]


def _blocked(message: str) -> NoReturn:
    raise SSRFBlockedError(message)


IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

_REDIRECT_STATUS_CODES: frozenset[int] = frozenset({301, 302, 303, 307, 308})
_DEFAULT_PORTS: dict[str, int] = {"http": 80, "https": 443}
_MAX_PORT = 65535
_MAX_TIMEOUT_SECONDS = 300.0

# Always blocked even when ALLOW_PRIVATE_CUSTOM_ENDPOINTS=true (cloud metadata & invalid ranges).
_ALWAYS_BLOCKED_V4: tuple[ipaddress.IPv4Network, ...] = (
    ipaddress.IPv4Network("0.0.0.0/8"),
    ipaddress.IPv4Network("100.100.100.200/32"),
    ipaddress.IPv4Network("169.254.0.0/16"),
    ipaddress.IPv4Network("192.0.0.0/24"),
    ipaddress.IPv4Network("192.0.2.0/24"),
    ipaddress.IPv4Network("198.18.0.0/15"),
    ipaddress.IPv4Network("198.51.100.0/24"),
    ipaddress.IPv4Network("203.0.113.0/24"),
    ipaddress.IPv4Network("224.0.0.0/4"),
    ipaddress.IPv4Network("240.0.0.0/4"),
)

_PRIVATE_V4: tuple[ipaddress.IPv4Network, ...] = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("100.64.0.0/10"),
    ipaddress.IPv4Network("127.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
)

_ALWAYS_BLOCKED_V6: tuple[ipaddress.IPv6Network, ...] = (
    ipaddress.IPv6Network("::/128"),
    ipaddress.IPv6Network("100::/64"),
    ipaddress.IPv6Network("2001:db8::/32"),
    ipaddress.IPv6Network("ff00::/8"),
)

_PRIVATE_V6: tuple[ipaddress.IPv6Network, ...] = (
    ipaddress.IPv6Network("::1/128"),
    ipaddress.IPv6Network("fc00::/7"),
    ipaddress.IPv6Network("fe80::/10"),
)

_IPV4_COMPAT_PREFIX = ipaddress.IPv6Network("::/96")
_NAT64_WELL_KNOWN = ipaddress.IPv6Network("64:ff9b::/96")
_NAT64_LOCAL = ipaddress.IPv6Network("64:ff9b:1::/48")


def _extract_embedded_ipv4(ip: ipaddress.IPv6Address) -> ipaddress.IPv4Address | None:
    if ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    if ip.sixtofour is not None:
        return ip.sixtofour
    if ip.teredo is not None:
        # teredo returns (server, client); validate client embedded address.
        return ip.teredo[1]
    if ip in _NAT64_WELL_KNOWN or ip in _NAT64_LOCAL:
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    if ip in _IPV4_COMPAT_PREFIX and ip not in {
        ipaddress.IPv6Address("::"),
        ipaddress.IPv6Address("::1"),
    }:
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return None


def _check_ipv4(ip: ipaddress.IPv4Address, *, allow_private: bool) -> None:
    if any(ip in net for net in _ALWAYS_BLOCKED_V4):
        _blocked("Outbound IP address is blocked by SSRF policy.")
    if not allow_private and (any(ip in net for net in _PRIVATE_V4) or not ip.is_global):
        _blocked("Private or non-global IPv4 address is blocked by SSRF policy.")


def _check_ipv6(ip: ipaddress.IPv6Address, *, allow_private: bool) -> None:
    embedded_v4 = _extract_embedded_ipv4(ip)
    if embedded_v4 is not None:
        _check_ipv4(embedded_v4, allow_private=allow_private)
        return
    if any(ip in net for net in _ALWAYS_BLOCKED_V6):
        _blocked("Outbound IPv6 address is blocked by SSRF policy.")
    if not allow_private and (any(ip in net for net in _PRIVATE_V6) or not ip.is_global):
        _blocked("Private or non-global IPv6 address is blocked by SSRF policy.")


def validate_ip_address(raw_ip: str, *, allow_private: bool = False) -> IPAddress:
    """Validate an IPv4/IPv6 string, unwrapping IPv4-mapped, 6to4, teredo, and NAT64 forms."""
    candidate = raw_ip.strip()
    if "%" in candidate:
        if not allow_private:
            _blocked("Scoped IPv6 zone addresses are blocked by SSRF policy.")
        candidate = candidate.split("%", 1)[0]
    try:
        parsed = ipaddress.ip_address(candidate)
    except ValueError as exc:
        msg = "Invalid IP address returned during outbound validation."
        raise SSRFBlockedError(msg) from exc

    if isinstance(parsed, ipaddress.IPv4Address):
        _check_ipv4(parsed, allow_private=allow_private)
    else:
        _check_ipv6(parsed, allow_private=allow_private)
    return parsed


def validate_outbound_url(
    url: str | httpx.URL,
    *,
    allow_private: bool = False,
    allow_http: bool = False,
) -> httpx.URL:
    """Enforce scheme, host presence, no userinfo, no control chars, and valid port."""
    raw = str(url)
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in raw):  # noqa: PLR2004
        _blocked("Outbound URL contains invalid whitespace or control characters.")

    parsed = httpx.URL(url) if isinstance(url, str) else url
    allowed_schemes = {"https", "http"} if allow_http else {"https"}
    if parsed.scheme.lower() not in allowed_schemes:
        _blocked("Outbound URL scheme is blocked (HTTPS required unless explicitly allowed).")
    if parsed.username or parsed.password:
        _blocked("Embedded credentials in outbound URLs are forbidden.")
    if not parsed.host:
        _blocked("Outbound URL must include a valid hostname.")

    port = parsed.port if parsed.port is not None else _DEFAULT_PORTS[parsed.scheme.lower()]
    if not (1 <= port <= _MAX_PORT):
        _blocked("Outbound URL port is out of range.")

    # Fast-fail raw IP literals before DNS resolution.
    try:
        ipaddress.ip_address(parsed.host.strip("[]"))
    except ValueError:
        pass
    else:
        validate_ip_address(parsed.host.strip("[]"), allow_private=allow_private)

    return parsed


async def _default_host_resolver(host: str, port: int) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    ips: list[str] = []
    seen: set[str] = set()
    for info in infos:
        sockaddr = info[4]
        raw_ip = str(sockaddr[0])
        if raw_ip not in seen:
            seen.add(raw_ip)
            ips.append(raw_ip)
    return ips


async def resolve_and_validate_host(
    host: str,
    port: int,
    *,
    allow_private: bool = False,
    resolver: HostResolver | None = None,
) -> list[str]:
    """Resolve hostname once and fail closed if empty or if ANY returned IP is blocked."""
    clean_host = host.strip("[]")
    active_resolver = _default_host_resolver if resolver is None else resolver
    try:
        raw_ips = await active_resolver(clean_host, port)
    except OSError as exc:
        msg = "DNS resolution failed for outbound endpoint."
        raise SSRFBlockedError(msg) from exc

    if not raw_ips:
        _blocked("DNS resolution returned no addresses for outbound endpoint.")

    validated: list[str] = []
    for raw_ip in raw_ips:
        checked = validate_ip_address(raw_ip, allow_private=allow_private)
        validated.append(str(checked))
    return validated


class SSRFGuardedNetworkBackend(httpcore.AsyncNetworkBackend):
    """DNS-pinning AsyncNetworkBackend preventing DNS rebinding and Unix socket escapes."""

    def __init__(
        self,
        *,
        allow_private: bool = False,
        resolver: HostResolver | None = None,
        inner_backend: httpcore.AsyncNetworkBackend | None = None,
    ) -> None:
        self._allow_private = allow_private
        self._resolver = resolver
        self._inner = AutoBackend() if inner_backend is None else inner_backend

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,  # noqa: ASYNC109
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        # Resolve DNS ONCE and validate EVERY returned address before dialing.
        validated_ips = await resolve_and_validate_host(
            host,
            port,
            allow_private=self._allow_private,
            resolver=self._resolver,
        )
        last_exc: Exception | None = None
        for pinned_ip in validated_ips:
            try:
                return await self._inner.connect_tcp(
                    pinned_ip,
                    port,
                    timeout=timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except (httpcore.ConnectError, OSError) as exc:
                last_exc = exc
        if last_exc is not None:
            raise last_exc
        _blocked("No reachable validated IP address for outbound endpoint.")

    async def connect_unix_socket(
        self,
        path: str,  # noqa: ARG002
        timeout: float | None = None,  # noqa: ARG002, ASYNC109
        socket_options: Iterable[Any] | None = None,  # noqa: ARG002
    ) -> httpcore.AsyncNetworkStream:
        _blocked("Unix domain socket connections are forbidden.")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


class _CoreAsyncByteStream(httpx.AsyncByteStream):
    def __init__(self, core_stream: Any) -> None:
        self._core_stream = core_stream

    async def __aiter__(self) -> AsyncIterator[bytes]:
        async for chunk in self._core_stream:
            yield chunk

    async def aclose(self) -> None:
        await self._core_stream.aclose()


class SSRFGuardedTransport(httpx.AsyncBaseTransport):
    """Hardened AsyncBaseTransport pinning DNS, preserving SNI/Host, and blocking redirects."""

    def __init__(  # noqa: PLR0913
        self,
        *,
        allow_private: bool = False,
        allow_http: bool = False,
        resolver: HostResolver | None = None,
        inner_backend: httpcore.AsyncNetworkBackend | None = None,
        max_connections: int = 20,
        max_keepalive_connections: int = 10,
        keepalive_expiry: float = 5.0,
    ) -> None:
        self._allow_private = allow_private
        self._allow_http = allow_http
        ssl_context = httpx.create_ssl_context()
        self._pool = httpcore.AsyncConnectionPool(
            ssl_context=ssl_context,
            max_connections=max_connections,
            max_keepalive_connections=max_keepalive_connections,
            keepalive_expiry=keepalive_expiry,
            network_backend=SSRFGuardedNetworkBackend(
                allow_private=allow_private,
                resolver=resolver,
                inner_backend=inner_backend,
            ),
        )

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        validate_outbound_url(
            request.url,
            allow_private=self._allow_private,
            allow_http=self._allow_http,
        )
        core_request = httpcore.Request(
            method=request.method,
            url=httpcore.URL(
                scheme=request.url.raw_scheme,
                host=request.url.raw_host,
                port=request.url.port,
                target=request.url.raw_path,
            ),
            headers=request.headers.raw,
            content=request.stream,
            extensions=request.extensions,
        )
        core_response = await self._pool.handle_async_request(core_request)
        if core_response.status in _REDIRECT_STATUS_CODES:
            await core_response.aclose()
            _blocked("Outbound HTTP redirect blocked by SSRF policy.")

        return httpx.Response(
            status_code=core_response.status,
            headers=core_response.headers,
            stream=_CoreAsyncByteStream(core_response.stream),
            extensions=core_response.extensions,
            request=request,
        )

    async def aclose(self) -> None:
        await self._pool.aclose()


def _validate_timeout(value: float, name: str) -> float:
    if value <= 0 or value > _MAX_TIMEOUT_SECONDS:
        msg = f"{name} must satisfy 0 < {name} <= {_MAX_TIMEOUT_SECONDS}."
        raise ValueError(msg)
    return value


def create_ssrf_safe_client(  # noqa: PLR0913
    *,
    allow_private: bool = False,
    allow_http: bool = False,
    connect_timeout: float = 5.0,
    read_timeout: float = 30.0,
    write_timeout: float = 15.0,
    pool_timeout: float = 5.0,
    resolver: HostResolver | None = None,
    inner_backend: httpcore.AsyncNetworkBackend | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> httpx.AsyncClient:
    """Create an async httpx client locked to follow_redirects=False and trust_env=False."""
    timeout = httpx.Timeout(
        connect=_validate_timeout(connect_timeout, "connect_timeout"),
        read=_validate_timeout(read_timeout, "read_timeout"),
        write=_validate_timeout(write_timeout, "write_timeout"),
        pool=_validate_timeout(pool_timeout, "pool_timeout"),
    )
    active_transport = (
        transport
        if transport is not None
        else SSRFGuardedTransport(
            allow_private=allow_private,
            allow_http=allow_http,
            resolver=resolver,
            inner_backend=inner_backend,
        )
    )
    return httpx.AsyncClient(
        transport=active_transport,
        timeout=timeout,
        follow_redirects=False,
        trust_env=False,
    )


def create_ssrf_safe_client_from_settings(
    settings: Settings,
    *,
    connect_timeout: float = 5.0,
    read_timeout: float = 30.0,
) -> httpx.AsyncClient:
    """Build an SSRF-safe client honoring ALLOW_PRIVATE / ALLOW_HTTP settings flags."""
    return create_ssrf_safe_client(
        allow_private=settings.ALLOW_PRIVATE_CUSTOM_ENDPOINTS,
        allow_http=settings.ALLOW_HTTP_CUSTOM_ENDPOINTS,
        connect_timeout=connect_timeout,
        read_timeout=read_timeout,
    )
