from __future__ import annotations

import importlib
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from starlette.requests import Request

from provena.auth.dependencies import extract_client_ip
from provena.core.config import Settings
from provena.demo.rate_limit import (
    InMemorySlidingWindowRateLimiter,
    PostgresSlidingWindowRateLimiter,
    RedisSlidingWindowRateLimiter,
    SlidingWindowConfig,
    create_demo_rate_limiter,
    extract_rate_limit_ip_key,
    hash_rate_limit_ip,
)
from tests.unit.test_config import _base_env

pytestmark = pytest.mark.unit


def _make_request(
    *,
    headers: list[tuple[str, str]] | None = None,
    client_host: str | None = "127.0.0.1",
) -> Request:
    raw_headers = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in (headers or [])]
    scope: dict[str, Any] = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/demo",
        "headers": raw_headers,
    }
    if client_host is not None:
        scope["client"] = (client_host, 12345)
    return Request(scope)


def test_extract_client_ip_defeats_spoofed_xff_and_multiple_headers() -> None:
    # Single header with spoofed left-hand IP
    req = _make_request(
        headers=[("x-forwarded-for", "1.2.3.4, 5.6.7.8, 203.0.113.10")],
        client_host="10.0.0.1",
    )
    assert extract_client_ip(req, 0) == "10.0.0.1"
    assert extract_client_ip(req, 1) == "203.0.113.10"
    assert extract_client_ip(req, 2) == "5.6.7.8"
    assert extract_client_ip(req, 4) == "10.0.0.1"

    # Separate X-Forwarded-For header lines (proxy appended a second line)
    req_multi = _make_request(
        headers=[
            ("x-forwarded-for", "9.9.9.9"),
            ("x-forwarded-for", "198.51.100.7, 203.0.113.25"),
        ],
        client_host="10.0.0.1",
    )
    assert extract_client_ip(req_multi, 1) == "203.0.113.25"
    assert extract_client_ip(req_multi, 2) == "198.51.100.7"
    assert extract_client_ip(req_multi, 3) == "9.9.9.9"

    # IPv4-mapped IPv6 unwraps cleanly so attackers cannot split buckets via ::ffff: prefix
    req_mapped = _make_request(
        headers=[("x-forwarded-for", "::ffff:203.0.113.10")],
        client_host="10.0.0.1",
    )
    assert extract_client_ip(req_mapped, 1) == "203.0.113.10"

    # Malformed IP hop falls back to peer address
    req_bad = _make_request(
        headers=[("x-forwarded-for", "spoofed-value-not-an-ip")],
        client_host="10.0.0.1",
    )
    assert extract_client_ip(req_bad, 1) == "10.0.0.1"


def test_hash_rate_limit_ip_never_exposes_raw_ip_and_handles_missing() -> None:
    key = "k" * 32
    hashed_a = hash_rate_limit_ip("203.0.113.10", ip_hash_key=key)
    hashed_b = hash_rate_limit_ip("203.0.113.10", ip_hash_key=key)
    hashed_unknown = hash_rate_limit_ip(None, ip_hash_key=key)
    assert hashed_a == hashed_b
    assert "203.0.113.10" not in hashed_a
    assert hashed_unknown != hashed_a
    assert hashed_unknown

    req = _make_request(
        headers=[("x-forwarded-for", "1.1.1.1, 203.0.113.10")],
        client_host="10.0.0.1",
    )
    assert extract_rate_limit_ip_key(req, trusted_proxy_count=1, ip_hash_key=key) == hashed_a


@pytest.mark.parametrize(
    "kwargs",
    [
        {"limit_session": 0, "limit_ip": 5, "window_seconds": 3600, "bucket_seconds": 60},
        {"limit_session": 5, "limit_ip": 0, "window_seconds": 3600, "bucket_seconds": 60},
        {"limit_session": True, "limit_ip": 5, "window_seconds": 3600, "bucket_seconds": 60},
        {"limit_session": 5, "limit_ip": 5, "window_seconds": 0, "bucket_seconds": 60},
        {"limit_session": 5, "limit_ip": 5, "window_seconds": 3600, "bucket_seconds": 7},
    ],
)
def test_sliding_window_config_rejects_invalid_values(kwargs: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match=r"positive integer|exact multiple"):
        SlidingWindowConfig(**kwargs)


async def test_in_memory_limiter_dual_buckets_both_or_neither_and_expiry() -> None:
    now = datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)

    def clock() -> datetime:
        return now

    cfg = SlidingWindowConfig(limit_session=2, limit_ip=3, window_seconds=3600, bucket_seconds=60)
    limiter = InMemorySlidingWindowRateLimiter(cfg, clock=clock)

    # First two requests from session A on IP 1 succeed
    r1 = await limiter.check_and_consume("sess-a", "ip-1")
    r2 = await limiter.check_and_consume("sess-a", "ip-1")
    assert r1.allowed
    assert r1.remaining_session == 1
    assert r1.remaining_ip == 2
    assert r2.allowed
    assert r2.remaining_session == 0
    assert r2.remaining_ip == 1

    # Third request from session A hits session cap WITHOUT consuming IP 1's last slot
    r3 = await limiter.check_and_consume("sess-a", "ip-1")
    assert not r3.allowed
    assert r3.bucket == "session"
    assert r3.retry_after_seconds == 3600

    rem_s, rem_i, _ = await limiter.snapshot("sess-a", "ip-1")
    assert rem_s == 0
    assert rem_i == 1

    # Session B on IP 1 consumes IP 1's remaining slot
    r4 = await limiter.check_and_consume("sess-b", "ip-1")
    assert r4.allowed
    assert r4.remaining_session == 1
    assert r4.remaining_ip == 0

    # Session C on IP 1 is blocked by IP cap WITHOUT consuming session C's bucket
    r5 = await limiter.check_and_consume("sess-c", "ip-1")
    assert not r5.allowed
    assert r5.bucket == "ip"
    rem_c, rem_ip1, _ = await limiter.snapshot("sess-c", "ip-1")
    assert rem_c == 2
    assert rem_ip1 == 0

    # Advance past window -> recovered cleanly
    now = now + timedelta(seconds=3601)
    r6 = await limiter.check_and_consume("sess-a", "ip-1")
    assert r6.allowed
    assert r6.remaining_session == 1
    assert r6.remaining_ip == 2


class _FakeRedis:
    def __init__(self) -> None:
        self.eval_calls: list[tuple[str, int, tuple[Any, ...]]] = []
        self.next_eval_result: list[Any] = [1, 4, 9, 0, ""]
        self.closed = False

    async def eval(self, script: str, numkeys: int, *keys_and_args: Any) -> Any:
        self.eval_calls.append((script, numkeys, keys_and_args))
        return self.next_eval_result

    async def zremrangebyscore(self, _key: str, _min: str | float, _max: str | float) -> int:
        return 0

    async def zcard(self, _key: str) -> int:
        return 2

    async def zrange(
        self,
        _key: str,
        _start: int,
        _end: int,
        *,
        withscores: bool = False,
    ) -> list[Any]:
        _ = withscores
        return []

    async def aclose(self) -> None:
        self.closed = True


async def test_redis_limiter_uses_single_atomic_lua_eval_and_closes() -> None:
    fake = _FakeRedis()
    cfg = SlidingWindowConfig(limit_session=5, limit_ip=10, window_seconds=3600, bucket_seconds=60)
    limiter = RedisSlidingWindowRateLimiter(fake, cfg)

    allowed = await limiter.check_and_consume("sess-1", "ip-hash-1")
    assert allowed.allowed is True
    assert allowed.remaining_session == 4
    assert allowed.remaining_ip == 9
    assert len(fake.eval_calls) == 1
    _script, numkeys, _args = fake.eval_calls[0]
    assert numkeys == 2

    fake.next_eval_result = [0, 5, 0, 123, "ip"]
    denied = await limiter.check_and_consume("sess-2", "ip-hash-1")
    assert denied.allowed is False
    assert denied.bucket == "ip"
    assert denied.retry_after_seconds == 123

    rem_s, rem_i, _ = await limiter.snapshot("sess-1", "ip-hash-1")
    assert rem_s == 3
    assert rem_i == 8

    await limiter.close()
    assert fake.closed is True


def test_redis_limiter_from_url_raises_clear_error_when_package_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    orig_import = importlib.import_module

    def fake_import(name: str, package: str | None = None) -> Any:
        if name == "redis.asyncio":
            msg = "No module named 'redis'"
            raise ModuleNotFoundError(msg)
        return orig_import(name, package)

    monkeypatch.setattr(importlib, "import_module", fake_import)
    cfg = SlidingWindowConfig(limit_session=5, limit_ip=10, window_seconds=3600, bucket_seconds=60)
    with pytest.raises(RuntimeError, match="redis"):
        RedisSlidingWindowRateLimiter.from_url("redis://127.0.0.1:6379/0", cfg)


def test_create_demo_rate_limiter_defaults_to_postgres() -> None:
    env = _base_env()
    env["REDIS_URL"] = None
    settings = Settings(**env)
    limiter = create_demo_rate_limiter(settings, session_factory=object())  # type: ignore[arg-type]
    assert isinstance(limiter, PostgresSlidingWindowRateLimiter)
