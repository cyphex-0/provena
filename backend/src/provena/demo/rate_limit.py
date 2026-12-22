from __future__ import annotations

import asyncio
import importlib
import math
from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal, Protocol
from uuid import uuid4

from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from provena.auth.dependencies import extract_client_ip
from provena.core.security import hash_client_ip
from provena.db.models.ops import DemoRateLimitBucket

if TYPE_CHECKING:
    from collections.abc import Callable

    from fastapi import Request
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from provena.core.config import Settings

RateLimitBucketName = Literal["session", "ip"]

DEFAULT_WINDOW_SECONDS = 3600
DEFAULT_SUB_BUCKET_SECONDS = 60
_UNKNOWN_IP_SENTINEL = "unknown"

_REDIS_SLIDING_WINDOW_LUA = """
local sess_key = KEYS[1]
local ip_key = KEYS[2]
local now_ms = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local limit_sess = tonumber(ARGV[3])
local limit_ip = tonumber(ARGV[4])
local member = ARGV[5]
local ttl_s = tonumber(ARGV[6])
local cutoff = now_ms - window_ms

redis.call('ZREMRANGEBYSCORE', sess_key, '-inf', cutoff)
redis.call('ZREMRANGEBYSCORE', ip_key, '-inf', cutoff)

local sess_count = redis.call('ZCARD', sess_key)
local ip_count = redis.call('ZCARD', ip_key)

if sess_count >= limit_sess or ip_count >= limit_ip then
    local denied_bucket = 'session'
    local oldest_key = sess_key
    if sess_count < limit_sess then
        denied_bucket = 'ip'
        oldest_key = ip_key
    end
    local oldest = redis.call('ZRANGE', oldest_key, 0, 0, 'WITHSCORES')
    local retry_s = math.ceil(window_ms / 1000)
    if #oldest == 2 then
        local remain_ms = (tonumber(oldest[2]) + window_ms) - now_ms
        retry_s = math.max(1, math.ceil(remain_ms / 1000))
    end
    local rem_s = math.max(0, limit_sess - sess_count)
    local rem_i = math.max(0, limit_ip - ip_count)
    return {0, rem_s, rem_i, retry_s, denied_bucket}
end

redis.call('ZADD', sess_key, now_ms, member)
redis.call('EXPIRE', sess_key, ttl_s)
redis.call('ZADD', ip_key, now_ms, member)
redis.call('EXPIRE', ip_key, ttl_s)

return {1, math.max(0, limit_sess - sess_count - 1), math.max(0, limit_ip - ip_count - 1), 0, ''}
"""


def _require_positive_int(value: int, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        msg = f"{name} must be a positive integer."
        raise ValueError(msg)
    return value


def _default_utc_now() -> datetime:
    return datetime.now(UTC)


def _floor_bucket_start(now: datetime, bucket_seconds: int) -> datetime:
    epoch = int(now.timestamp())
    floored = epoch - (epoch % bucket_seconds)
    return datetime.fromtimestamp(floored, tz=UTC)


@dataclass(frozen=True)
class SlidingWindowConfig:
    """Validated sliding-window configuration for dual-bucket Demo rate limiting."""

    limit_session: int
    limit_ip: int
    window_seconds: int = DEFAULT_WINDOW_SECONDS
    bucket_seconds: int = DEFAULT_SUB_BUCKET_SECONDS

    def __post_init__(self) -> None:
        _require_positive_int(self.limit_session, "limit_session")
        _require_positive_int(self.limit_ip, "limit_ip")
        _require_positive_int(self.window_seconds, "window_seconds")
        _require_positive_int(self.bucket_seconds, "bucket_seconds")
        if self.window_seconds % self.bucket_seconds != 0:
            msg = "window_seconds must be an exact multiple of bucket_seconds."
            raise ValueError(msg)


@dataclass(frozen=True)
class RateLimitCheckResult:
    """Outcome of an atomic dual-bucket (session + IP) sliding-window check."""

    allowed: bool
    remaining_session: int
    remaining_ip: int
    resets_at: datetime
    retry_after_seconds: int | None = None
    bucket: RateLimitBucketName | None = None


class RedisClientProtocol(Protocol):
    """Minimal async Redis protocol so optional redis dependency is imported lazily."""

    async def eval(self, script: str, numkeys: int, *keys_and_args: Any) -> Any: ...

    async def zremrangebyscore(
        self,
        name: str,
        min_score: str | float,
        max_score: str | float,
    ) -> int: ...

    async def zcard(self, name: str) -> int: ...

    async def zrange(
        self,
        name: str,
        start: int,
        end: int,
        *,
        withscores: bool = False,
    ) -> list[Any]: ...

    async def aclose(self) -> None: ...


def hash_rate_limit_ip(raw_ip: str | None, *, ip_hash_key: str) -> str:
    """Return a non-PII HMAC-SHA256 bucket key for client IP (sentinel if missing)."""
    normalized = raw_ip.strip() if raw_ip and raw_ip.strip() else _UNKNOWN_IP_SENTINEL
    hashed = hash_client_ip(normalized, key=ip_hash_key)
    if hashed is None:
        msg = "Failed to derive IP rate-limit hash key."
        raise ValueError(msg)
    return hashed


def extract_rate_limit_ip_key(
    request: Request,
    *,
    trusted_proxy_count: int,
    ip_hash_key: str,
) -> str:
    """Extract real client IP via TRUSTED_PROXY_COUNT and return HMAC-hashed bucket key."""
    client_ip = extract_client_ip(request, trusted_proxy_count)
    return hash_rate_limit_ip(client_ip, ip_hash_key=ip_hash_key)


class SlidingWindowRateLimiter(ABC):
    """Abstract dual-bucket sliding-window rate limiter with zero background polling."""

    def __init__(
        self,
        config: SlidingWindowConfig,
        *,
        clock: Callable[[], datetime] = _default_utc_now,
    ) -> None:
        self._config = config
        self._clock = clock

    @property
    def config(self) -> SlidingWindowConfig:
        return self._config

    @abstractmethod
    async def check_and_consume(self, session_key: str, ip_key: str) -> RateLimitCheckResult:
        """Atomically check and consume both session and IP buckets (both-or-neither)."""

    @abstractmethod
    async def snapshot(
        self,
        session_key: str | None,
        ip_key: str | None,
    ) -> tuple[int | None, int | None, datetime]:
        """Return read-only (remaining_session, remaining_ip, resets_at) snapshot."""

    async def close(self) -> None:  # noqa: B027 — optional resource cleanup hook
        """Release underlying resources if owned."""


class PostgresSlidingWindowRateLimiter(SlidingWindowRateLimiter):
    """Atomic Postgres sub-bucket sliding-window limiter (PgBouncer-safe, zero polling)."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        config: SlidingWindowConfig,
        *,
        clock: Callable[[], datetime] = _default_utc_now,
    ) -> None:
        super().__init__(config, clock=clock)
        self._session_factory = session_factory

    async def _lock_keys(self, db: AsyncSession, pairs: list[tuple[str, str]]) -> None:
        # Sort lock keys deterministically to prevent deadlocks across concurrent requests.
        for bucket_type, bucket_key in sorted(pairs):
            lock_token = f"demo_rl:{bucket_type}:{bucket_key}"
            await db.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_token, 0))"),
                {"lock_token": lock_token},
            )

    async def _prune_and_summarize(
        self,
        db: AsyncSession,
        *,
        bucket_type: str,
        bucket_key: str,
        now: datetime,
    ) -> tuple[int, datetime | None]:
        await db.execute(
            delete(DemoRateLimitBucket).where(
                DemoRateLimitBucket.bucket_type == bucket_type,
                DemoRateLimitBucket.bucket_key == bucket_key,
                DemoRateLimitBucket.expires_at <= now,
            )
        )
        row = (
            await db.execute(
                select(
                    func.coalesce(func.sum(DemoRateLimitBucket.hit_count), 0),
                    func.min(DemoRateLimitBucket.expires_at),
                ).where(
                    DemoRateLimitBucket.bucket_type == bucket_type,
                    DemoRateLimitBucket.bucket_key == bucket_key,
                    DemoRateLimitBucket.expires_at > now,
                )
            )
        ).one()
        return int(row[0] or 0), row[1]

    async def _increment_bucket(  # noqa: PLR0913 — explicit atomic upsert arguments
        self,
        db: AsyncSession,
        *,
        bucket_type: str,
        bucket_key: str,
        bucket_start: datetime,
        expires_at: datetime,
        now: datetime,
    ) -> None:
        stmt = pg_insert(DemoRateLimitBucket).values(
            bucket_type=bucket_type,
            bucket_key=bucket_key,
            window_start=bucket_start,
            hit_count=1,
            expires_at=expires_at,
            updated_at=now,
        )
        upsert = stmt.on_conflict_do_update(
            index_elements=[
                DemoRateLimitBucket.bucket_type,
                DemoRateLimitBucket.bucket_key,
                DemoRateLimitBucket.window_start,
            ],
            set_={
                "hit_count": DemoRateLimitBucket.hit_count + 1,
                "expires_at": stmt.excluded.expires_at,
                "updated_at": now,
            },
        )
        await db.execute(upsert)

    async def check_and_consume(self, session_key: str, ip_key: str) -> RateLimitCheckResult:
        now = self._clock().astimezone(UTC)
        bucket_start = _floor_bucket_start(now, self._config.bucket_seconds)
        # Keep active boundary sub-buckets alive for window_seconds + bucket_seconds.
        expires_at = bucket_start + timedelta(
            seconds=self._config.window_seconds + self._config.bucket_seconds
        )
        resets_at = now + timedelta(seconds=self._config.window_seconds)

        async with self._session_factory() as db, db.begin():
            await self._lock_keys(
                db,
                [("demo_session", session_key), ("demo_ip", ip_key)],
            )
            sess_count, sess_oldest_exp = await self._prune_and_summarize(
                db, bucket_type="demo_session", bucket_key=session_key, now=now
            )
            ip_count, ip_oldest_exp = await self._prune_and_summarize(
                db, bucket_type="demo_ip", bucket_key=ip_key, now=now
            )

            if sess_count >= self._config.limit_session or ip_count >= self._config.limit_ip:
                if sess_count >= self._config.limit_session:
                    denied_bucket: RateLimitBucketName = "session"
                    oldest_exp = sess_oldest_exp
                else:
                    denied_bucket = "ip"
                    oldest_exp = ip_oldest_exp
                target_reset = oldest_exp if oldest_exp is not None else resets_at
                retry_after = max(1, math.ceil((target_reset - now).total_seconds()))
                return RateLimitCheckResult(
                    allowed=False,
                    remaining_session=max(0, self._config.limit_session - sess_count),
                    remaining_ip=max(0, self._config.limit_ip - ip_count),
                    resets_at=target_reset,
                    retry_after_seconds=retry_after,
                    bucket=denied_bucket,
                )

            await self._increment_bucket(
                db,
                bucket_type="demo_session",
                bucket_key=session_key,
                bucket_start=bucket_start,
                expires_at=expires_at,
                now=now,
            )
            await self._increment_bucket(
                db,
                bucket_type="demo_ip",
                bucket_key=ip_key,
                bucket_start=bucket_start,
                expires_at=expires_at,
                now=now,
            )

        return RateLimitCheckResult(
            allowed=True,
            remaining_session=max(0, self._config.limit_session - sess_count - 1),
            remaining_ip=max(0, self._config.limit_ip - ip_count - 1),
            resets_at=expires_at,
            retry_after_seconds=None,
            bucket=None,
        )

    async def _read_remaining(
        self,
        db: AsyncSession,
        *,
        bucket_type: str,
        bucket_key: str,
        limit: int,
        now: datetime,
    ) -> int:
        count = int(
            await db.scalar(
                select(func.coalesce(func.sum(DemoRateLimitBucket.hit_count), 0)).where(
                    DemoRateLimitBucket.bucket_type == bucket_type,
                    DemoRateLimitBucket.bucket_key == bucket_key,
                    DemoRateLimitBucket.expires_at > now,
                )
            )
            or 0
        )
        return max(0, limit - count)

    async def snapshot(
        self,
        session_key: str | None,
        ip_key: str | None,
    ) -> tuple[int | None, int | None, datetime]:
        now = self._clock().astimezone(UTC)
        resets_at = now + timedelta(seconds=self._config.window_seconds)
        if session_key is None and ip_key is None:
            return None, None, resets_at
        async with self._session_factory() as db:
            rem_sess = (
                await self._read_remaining(
                    db,
                    bucket_type="demo_session",
                    bucket_key=session_key,
                    limit=self._config.limit_session,
                    now=now,
                )
                if session_key is not None
                else None
            )
            rem_ip = (
                await self._read_remaining(
                    db,
                    bucket_type="demo_ip",
                    bucket_key=ip_key,
                    limit=self._config.limit_ip,
                    now=now,
                )
                if ip_key is not None
                else None
            )
        return rem_sess, rem_ip, resets_at


class RedisSlidingWindowRateLimiter(SlidingWindowRateLimiter):
    """Optional atomic Lua-script Redis sliding-window limiter (zero polling)."""

    def __init__(
        self,
        client: RedisClientProtocol,
        config: SlidingWindowConfig,
        *,
        clock: Callable[[], datetime] = _default_utc_now,
        key_prefix: str = "provena:demo_rl",
    ) -> None:
        super().__init__(config, clock=clock)
        self._client = client
        self._key_prefix = key_prefix

    @classmethod
    def from_url(
        cls,
        redis_url: str,
        config: SlidingWindowConfig,
        *,
        clock: Callable[[], datetime] = _default_utc_now,
    ) -> RedisSlidingWindowRateLimiter:
        try:
            redis_asyncio = importlib.import_module("redis.asyncio")
        except ImportError as exc:
            msg = (
                "REDIS_URL is configured, but the optional 'redis' package is not installed. "
                "Install 'redis' or unset REDIS_URL to use Postgres rate limiting."
            )
            raise RuntimeError(msg) from exc
        client: RedisClientProtocol = redis_asyncio.from_url(redis_url, decode_responses=True)
        return cls(client, config, clock=clock)

    def _session_redis_key(self, session_key: str) -> str:
        return f"{self._key_prefix}:session:{session_key}"

    def _ip_redis_key(self, ip_key: str) -> str:
        return f"{self._key_prefix}:ip:{ip_key}"

    async def check_and_consume(self, session_key: str, ip_key: str) -> RateLimitCheckResult:
        now = self._clock().astimezone(UTC)
        now_ms = int(now.timestamp() * 1000)
        window_ms = self._config.window_seconds * 1000
        ttl_s = self._config.window_seconds + self._config.bucket_seconds
        member = f"{now_ms}:{uuid4().hex}"

        raw_result = await self._client.eval(
            _REDIS_SLIDING_WINDOW_LUA,
            2,
            self._session_redis_key(session_key),
            self._ip_redis_key(ip_key),
            now_ms,
            window_ms,
            self._config.limit_session,
            self._config.limit_ip,
            member,
            ttl_s,
        )
        allowed = bool(int(raw_result[0]) == 1)
        rem_sess = int(raw_result[1])
        rem_ip = int(raw_result[2])
        retry_after = int(raw_result[3]) if not allowed else None
        raw_bucket = raw_result[4]
        bucket_str = (
            raw_bucket.decode("utf-8") if isinstance(raw_bucket, bytes) else str(raw_bucket)
        )
        denied_bucket: RateLimitBucketName | None = (
            ("session" if bucket_str == "session" else "ip") if not allowed else None
        )
        resets_at = now + timedelta(
            seconds=retry_after if retry_after is not None else self._config.window_seconds
        )
        return RateLimitCheckResult(
            allowed=allowed,
            remaining_session=rem_sess,
            remaining_ip=rem_ip,
            resets_at=resets_at,
            retry_after_seconds=retry_after,
            bucket=denied_bucket,
        )

    async def snapshot(
        self,
        session_key: str | None,
        ip_key: str | None,
    ) -> tuple[int | None, int | None, datetime]:
        now = self._clock().astimezone(UTC)
        cutoff_ms = int(now.timestamp() * 1000) - (self._config.window_seconds * 1000)
        resets_at = now + timedelta(seconds=self._config.window_seconds)

        rem_sess: int | None = None
        if session_key is not None:
            skey = self._session_redis_key(session_key)
            await self._client.zremrangebyscore(skey, "-inf", cutoff_ms)
            used_s = int(await self._client.zcard(skey))
            rem_sess = max(0, self._config.limit_session - used_s)

        rem_ip: int | None = None
        if ip_key is not None:
            ikey = self._ip_redis_key(ip_key)
            await self._client.zremrangebyscore(ikey, "-inf", cutoff_ms)
            used_i = int(await self._client.zcard(ikey))
            rem_ip = max(0, self._config.limit_ip - used_i)

        return rem_sess, rem_ip, resets_at

    async def close(self) -> None:
        await self._client.aclose()


class InMemorySlidingWindowRateLimiter(SlidingWindowRateLimiter):
    """Thread/task-safe in-memory sliding-window test double."""

    def __init__(
        self,
        config: SlidingWindowConfig,
        *,
        clock: Callable[[], datetime] = _default_utc_now,
    ) -> None:
        super().__init__(config, clock=clock)
        self._lock = asyncio.Lock()
        self._sessions: dict[str, deque[datetime]] = {}
        self._ips: dict[str, deque[datetime]] = {}

    def _prune(self, bucket: deque[datetime], cutoff: datetime) -> None:
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    async def check_and_consume(self, session_key: str, ip_key: str) -> RateLimitCheckResult:
        now = self._clock().astimezone(UTC)
        cutoff = now - timedelta(seconds=self._config.window_seconds)

        async with self._lock:
            sess_q = self._sessions.setdefault(session_key, deque())
            ip_q = self._ips.setdefault(ip_key, deque())
            self._prune(sess_q, cutoff)
            self._prune(ip_q, cutoff)

            if len(sess_q) >= self._config.limit_session or len(ip_q) >= self._config.limit_ip:
                if len(sess_q) >= self._config.limit_session:
                    denied_bucket: RateLimitBucketName = "session"
                    oldest = sess_q[0]
                else:
                    denied_bucket = "ip"
                    oldest = ip_q[0]
                reset_at = oldest + timedelta(seconds=self._config.window_seconds)
                retry_after = max(1, math.ceil((reset_at - now).total_seconds()))
                return RateLimitCheckResult(
                    allowed=False,
                    remaining_session=max(0, self._config.limit_session - len(sess_q)),
                    remaining_ip=max(0, self._config.limit_ip - len(ip_q)),
                    resets_at=reset_at,
                    retry_after_seconds=retry_after,
                    bucket=denied_bucket,
                )

            sess_q.append(now)
            ip_q.append(now)
            return RateLimitCheckResult(
                allowed=True,
                remaining_session=max(0, self._config.limit_session - len(sess_q)),
                remaining_ip=max(0, self._config.limit_ip - len(ip_q)),
                resets_at=now + timedelta(seconds=self._config.window_seconds),
                retry_after_seconds=None,
                bucket=None,
            )

    async def snapshot(
        self,
        session_key: str | None,
        ip_key: str | None,
    ) -> tuple[int | None, int | None, datetime]:
        now = self._clock().astimezone(UTC)
        cutoff = now - timedelta(seconds=self._config.window_seconds)
        resets_at = now + timedelta(seconds=self._config.window_seconds)
        async with self._lock:
            rem_sess: int | None = None
            if session_key is not None:
                sess_q = self._sessions.get(session_key)
                if sess_q is not None:
                    self._prune(sess_q, cutoff)
                    used = len(sess_q)
                    if not used:
                        self._sessions.pop(session_key, None)
                else:
                    used = 0
                rem_sess = max(0, self._config.limit_session - used)

            rem_ip: int | None = None
            if ip_key is not None:
                ip_q = self._ips.get(ip_key)
                if ip_q is not None:
                    self._prune(ip_q, cutoff)
                    used_i = len(ip_q)
                    if not used_i:
                        self._ips.pop(ip_key, None)
                else:
                    used_i = 0
                rem_ip = max(0, self._config.limit_ip - used_i)

        return rem_sess, rem_ip, resets_at


def create_demo_rate_limiter(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
) -> SlidingWindowRateLimiter:
    """Create the configured Demo sliding-window rate limiter (Postgres default)."""
    config = SlidingWindowConfig(
        limit_session=settings.DEMO_RATE_LIMIT_SESSION_PER_HOUR,
        limit_ip=settings.DEMO_RATE_LIMIT_IP_PER_HOUR,
        window_seconds=DEFAULT_WINDOW_SECONDS,
        bucket_seconds=DEFAULT_SUB_BUCKET_SECONDS,
    )
    if settings.REDIS_URL is not None:
        return RedisSlidingWindowRateLimiter.from_url(
            settings.REDIS_URL.get_secret_value(),
            config,
        )
    return PostgresSlidingWindowRateLimiter(session_factory, config)
