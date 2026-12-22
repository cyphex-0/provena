from __future__ import annotations

import httpcore
import pytest

from provena.core.errors import SSRFBlockedError
from provena.core.http_client import (
    SSRFGuardedNetworkBackend,
    SSRFGuardedTransport,
    create_ssrf_safe_client,
    resolve_and_validate_host,
    validate_ip_address,
    validate_outbound_url,
)


class _FakeStream(httpcore.AsyncNetworkStream):
    def __init__(self, payload: bytes) -> None:
        self._payload = payload
        self._sent = False
        self.closed = False

    async def read(self, max_bytes: int, timeout: float | None = None) -> bytes:  # noqa: ARG002, ASYNC109
        if self._sent:
            return b""
        self._sent = True
        return self._payload[:max_bytes]

    async def write(self, buffer: bytes, timeout: float | None = None) -> None:  # noqa: ARG002, ASYNC109
        return None

    async def aclose(self) -> None:
        self.closed = True

    def get_extra_info(self, info: str) -> object:  # noqa: ARG002
        return None


class _RecordingBackend(httpcore.AsyncNetworkBackend):
    def __init__(
        self,
        *,
        fail_hosts: set[str] | None = None,
        response_bytes: bytes = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok",
    ) -> None:
        self.fail_hosts = fail_hosts or set()
        self.response_bytes = response_bytes
        self.connect_calls: list[tuple[str, int]] = []
        self.last_stream: _FakeStream | None = None

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,  # noqa: ARG002, ASYNC109
        local_address: str | None = None,  # noqa: ARG002
        socket_options: object = None,  # noqa: ARG002
    ) -> httpcore.AsyncNetworkStream:
        self.connect_calls.append((host, port))
        if host in self.fail_hosts:
            msg = f"refused {host}"
            raise httpcore.ConnectError(msg)
        stream = _FakeStream(self.response_bytes)
        self.last_stream = stream
        return stream

    async def connect_unix_socket(
        self,
        path: str,  # noqa: ARG002
        timeout: float | None = None,  # noqa: ARG002, ASYNC109
        socket_options: object = None,  # noqa: ARG002
    ) -> httpcore.AsyncNetworkStream:
        msg = "unix socket must never be reached"
        raise AssertionError(msg)

    async def sleep(self, seconds: float) -> None:  # noqa: ARG002
        return None


@pytest.mark.unit
@pytest.mark.parametrize(
    "blocked_ip",
    [
        "127.0.0.1",
        "127.0.0.2",
        "0.0.0.0",  # noqa: S104
        "10.0.0.1",
        "172.16.0.1",
        "192.168.1.10",
        "100.64.0.1",
        "100.100.100.200",
        "169.254.169.254",
        "192.0.2.1",
        "224.0.0.1",
        "240.0.0.1",
        "::1",
        "::",
        "fc00::1",
        "fd12:3456::1",
        "fe80::1",
        "ff02::1",
        "::ffff:127.0.0.1",
        "::ffff:169.254.169.254",
        "::ffff:10.0.0.1",
        "::ffff:192.168.1.1",
        "::127.0.0.1",
        "64:ff9b::127.0.0.1",
        "2002:7f00:0001::",
    ],
)
def test_validate_ip_address_blocks_private_metadata_and_mapped_ipv6(blocked_ip: str) -> None:
    with pytest.raises(SSRFBlockedError):
        validate_ip_address(blocked_ip, allow_private=False)


@pytest.mark.unit
def test_validate_ip_address_allows_public_and_gates_private() -> None:
    assert str(validate_ip_address("93.184.216.34", allow_private=False)) == "93.184.216.34"
    assert str(validate_ip_address("127.0.0.1", allow_private=True)) == "127.0.0.1"
    assert str(validate_ip_address("192.168.1.5", allow_private=True)) == "192.168.1.5"
    assert str(validate_ip_address("::1", allow_private=True)) == "::1"

    # Cloud metadata stays blocked even when allow_private=True.
    with pytest.raises(SSRFBlockedError):
        validate_ip_address("169.254.169.254", allow_private=True)
    with pytest.raises(SSRFBlockedError):
        validate_ip_address("::ffff:169.254.169.254", allow_private=True)


@pytest.mark.unit
def test_validate_outbound_url_scheme_and_userinfo_guards() -> None:
    assert validate_outbound_url("https://api.example.com/v1").host == "api.example.com"

    with pytest.raises(SSRFBlockedError):
        validate_outbound_url("http://api.example.com/v1", allow_http=False)
    assert validate_outbound_url("http://api.example.com/v1", allow_http=True).scheme == "http"

    for bad_url in [
        "file:///etc/passwd",
        "ftp://api.example.com/file",
        "gopher://127.0.0.1:6379/_INFO",
        "https://user:pass@api.example.com/v1",
        "https:///no-host",
    ]:
        with pytest.raises(SSRFBlockedError):
            validate_outbound_url(bad_url, allow_http=True)


@pytest.mark.unit
async def test_resolve_and_validate_rejects_mixed_public_private_and_empty() -> None:
    async def mixed_resolver(_host: str, _port: int) -> list[str]:
        return ["93.184.216.34", "127.0.0.1"]

    with pytest.raises(SSRFBlockedError):
        await resolve_and_validate_host(
            "rebind.example.test", 443, allow_private=False, resolver=mixed_resolver
        )

    async def empty_resolver(_host: str, _port: int) -> list[str]:
        return []

    with pytest.raises(SSRFBlockedError):
        await resolve_and_validate_host(
            "empty.example.test", 443, allow_private=False, resolver=empty_resolver
        )


@pytest.mark.unit
async def test_network_backend_pins_dns_once_iterates_validated_ips_and_blocks_unix() -> None:
    dns_calls = 0

    async def resolver(host: str, _port: int) -> list[str]:
        nonlocal dns_calls
        dns_calls += 1
        assert host == "api.example.test"
        return ["2606:2800:220:1:248:1893:25c8:1946", "93.184.216.34"]

    inner = _RecordingBackend(fail_hosts={"2606:2800:220:1:248:1893:25c8:1946"})
    backend = SSRFGuardedNetworkBackend(
        allow_private=False,
        resolver=resolver,
        inner_backend=inner,
    )

    stream = await backend.connect_tcp("api.example.test", 80)
    assert stream is not None
    assert dns_calls == 1
    assert inner.connect_calls == [
        ("2606:2800:220:1:248:1893:25c8:1946", 80),
        ("93.184.216.34", 80),
    ]

    with pytest.raises(SSRFBlockedError):
        await backend.connect_unix_socket("/var/run/docker.sock")


@pytest.mark.unit
async def test_transport_preserves_host_header_and_blocks_redirects() -> None:
    dns_calls = 0

    async def resolver(_host: str, _port: int) -> list[str]:
        nonlocal dns_calls
        dns_calls += 1
        return ["93.184.216.34"]

    redirect_raw = (
        b"HTTP/1.1 302 Found\r\n"
        b"Location: http://169.254.169.254/latest/meta-data/\r\n"
        b"Content-Length: 0\r\n\r\n"
    )
    inner = _RecordingBackend(response_bytes=redirect_raw)
    transport = SSRFGuardedTransport(
        allow_private=False,
        allow_http=True,
        resolver=resolver,
        inner_backend=inner,
    )

    async with create_ssrf_safe_client(
        allow_private=False,
        allow_http=True,
        resolver=resolver,
        inner_backend=inner,
        transport=transport,
    ) as client:
        assert client.follow_redirects is False
        assert client.trust_env is False
        with pytest.raises(SSRFBlockedError, match="redirect"):
            await client.get("http://custom.example.test/v1/models")

    assert dns_calls == 1
    assert inner.connect_calls == [("93.184.216.34", 80)]
    assert inner.last_stream is not None
    assert inner.last_stream.closed is True
