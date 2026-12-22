from __future__ import annotations

import asyncio
import hashlib
import math
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from provena.core.errors import (
    DemoQuotaExhaustedError,
    DemoRateLimitedError,
    DemoReadOnlyError,
)
from provena.core.text_validation import validate_prompt_text
from provena.db.models.ops import DemoResponseCache, QuotaUsageDaily

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from provena.auth.turnstile import TurnstileVerifier
    from provena.core.config import Settings
    from provena.db.models.workspace import Workspace
    from provena.demo.rate_limit import RateLimitCheckResult, SlidingWindowRateLimiter

DEMO_GLOBAL_BUCKET_TYPE = "demo_global"
DEMO_GLOBAL_BUCKET_KEY = "global"
DEMO_DEFAULT_MAX_CHUNKS = 6
USER_DEFAULT_MAX_CHUNKS = 12
USER_DEFAULT_MIN_PROMPT_CHARS = 8000
USER_DEFAULT_MIN_HOPS = 3
USER_DEFAULT_MIN_OUTPUT_TOKENS = 4096
CONCURRENCY_RETRY_AFTER_SECONDS = 2


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _require_int_at_least(value: int, minimum: int, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        msg = f"{name} must be an integer >= {minimum}."
        raise ValueError(msg)
    return value


def assert_not_demo_mutation(workspace: Workspace) -> None:
    """Layer 1: reject any mutation targeting the global canonical Demo Workspace."""
    if workspace.is_demo:
        raise DemoReadOnlyError


def compute_demo_cache_key(demo_corpus_hash: str, starter_prompt_id: str) -> str:
    """Compute deterministic cache key for (demo_corpus_hash, starter_prompt_id)."""
    raw = f"{demo_corpus_hash}:{starter_prompt_id}".encode()
    return hashlib.sha256(raw).hexdigest()


@dataclass(frozen=True)
class CachedStarterResponse:
    """Layer 2: zero-token cached starter-prompt payload from demo_response_cache."""

    cache_key: str
    starter_prompt_id: str
    demo_corpus_hash: str
    payload_json: dict[str, Any]
    expires_at: datetime
    hit_count: int


@dataclass(frozen=True)
class StarterPromptSummary:
    """Public starter prompt metadata served by GET /api/v1/demo."""

    id: str
    badge_type: str
    title: str
    prompt: str
    is_cached: bool


@dataclass(frozen=True)
class DailyQuotaStatus:
    """Layer 4: daily global Demo query & token circuit-breaker state."""

    usage_date: date
    query_count: int
    token_count: int
    max_queries: int
    max_tokens: int
    resets_at: datetime
    retry_after_seconds: int

    @property
    def remaining_queries(self) -> int:
        return max(0, self.max_queries - self.query_count)

    @property
    def remaining_tokens(self) -> int:
        return max(0, self.max_tokens - self.token_count)


@dataclass(frozen=True)
class ExecutionCeilings:
    """Layer 6: per-workspace execution limits (tighter for non-BYOK Demo traffic)."""

    max_prompt_chars: int
    max_hops: int
    max_chunks: int
    max_output_tokens: int
    is_demo: bool


@dataclass(frozen=True)
class DemoQueryAdmission:
    """Result yielded by DemoGuard.authorize_demo_query once all applicable layers pass."""

    is_cached: bool
    cached_response: CachedStarterResponse | None
    ceilings: ExecutionCeilings
    rate_limit: RateLimitCheckResult | None = None
    daily_quota: DailyQuotaStatus | None = None


def seconds_until_next_utc_midnight(now: datetime | None = None) -> tuple[int, datetime]:
    """Return (retry_after_seconds, next_utc_midnight) strictly positive."""
    current = (now if now is not None else _utc_now()).astimezone(UTC)
    next_day = current.date() + timedelta(days=1)
    next_midnight = datetime(next_day.year, next_day.month, next_day.day, tzinfo=UTC)
    seconds = max(1, math.ceil((next_midnight - current).total_seconds()))
    return seconds, next_midnight


def get_execution_ceilings(
    settings: Settings,
    *,
    is_demo: bool,
    has_byok: bool = False,
) -> ExecutionCeilings:
    """Layer 6: compute strictly tighter execution ceilings for non-BYOK Demo queries."""
    if is_demo and not has_byok:
        return ExecutionCeilings(
            max_prompt_chars=settings.DEMO_MAX_PROMPT_CHARS,
            max_hops=settings.DEMO_MAX_HOPS,
            max_chunks=DEMO_DEFAULT_MAX_CHUNKS,
            max_output_tokens=settings.DEMO_MAX_OUTPUT_TOKENS,
            is_demo=True,
        )
    return ExecutionCeilings(
        max_prompt_chars=max(USER_DEFAULT_MIN_PROMPT_CHARS, settings.DEMO_MAX_PROMPT_CHARS + 1),
        max_hops=max(USER_DEFAULT_MIN_HOPS, settings.DEMO_MAX_HOPS + 1),
        max_chunks=USER_DEFAULT_MAX_CHUNKS,
        max_output_tokens=max(USER_DEFAULT_MIN_OUTPUT_TOKENS, settings.DEMO_MAX_OUTPUT_TOKENS + 1),
        is_demo=False,
    )


async def lookup_starter_cache(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    demo_corpus_hash: str,
    starter_prompt_id: str,
    now: datetime | None = None,
) -> CachedStarterResponse | None:
    """Layer 2: atomically fetch an unexpired starter-prompt cache row and bump hit_count."""
    current = (now if now is not None else _utc_now()).astimezone(UTC)
    cache_key = compute_demo_cache_key(demo_corpus_hash, starter_prompt_id)
    async with session_factory() as db, db.begin():
        row = (
            await db.execute(
                update(DemoResponseCache)
                .where(
                    DemoResponseCache.cache_key == cache_key,
                    DemoResponseCache.expires_at > current,
                )
                .values(hit_count=DemoResponseCache.hit_count + 1)
                .returning(
                    DemoResponseCache.cache_key,
                    DemoResponseCache.starter_prompt_id,
                    DemoResponseCache.demo_corpus_hash,
                    DemoResponseCache.payload_json,
                    DemoResponseCache.expires_at,
                    DemoResponseCache.hit_count,
                )
            )
        ).one_or_none()
    if row is None:
        return None
    return CachedStarterResponse(
        cache_key=row[0],
        starter_prompt_id=row[1],
        demo_corpus_hash=row[2],
        payload_json=dict(row[3]),
        expires_at=row[4],
        hit_count=int(row[5]),
    )


async def list_starter_prompt_summaries(
    db: AsyncSession,
    *,
    demo_corpus_hash: str,
    now: datetime | None = None,
) -> list[StarterPromptSummary]:
    """Read starter prompts strictly from demo_response_cache (no seed/ filesystem coupling)."""
    current = (now if now is not None else _utc_now()).astimezone(UTC)
    rows = (
        await db.scalars(
            select(DemoResponseCache).where(DemoResponseCache.demo_corpus_hash == demo_corpus_hash)
        )
    ).all()
    sortable: list[tuple[int, str, StarterPromptSummary]] = []
    for row in rows:
        meta = row.payload_json.get("starter_meta", {})
        if not isinstance(meta, dict):
            meta = {}
        badge_type = str(meta.get("badge_type", "Starter"))
        title = str(meta.get("title", row.starter_prompt_id))
        prompt = str(meta.get("prompt", ""))
        sort_order_raw = meta.get("sort_order", 0)
        sort_order = int(sort_order_raw) if isinstance(sort_order_raw, int) else 0
        sortable.append(
            (
                sort_order,
                row.starter_prompt_id,
                StarterPromptSummary(
                    id=row.starter_prompt_id,
                    badge_type=badge_type,
                    title=title,
                    prompt=prompt,
                    is_cached=(row.expires_at > current),
                ),
            )
        )
    sortable.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in sortable]


async def check_and_consume_daily_quota(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    max_queries: int,
    max_tokens: int,
    reserve_tokens: int = 0,
    now: datetime | None = None,
) -> DailyQuotaStatus:
    """Layer 4: atomically enforce daily global query & token circuit-breaker caps."""
    valid_max_queries = _require_int_at_least(max_queries, 1, "max_queries")
    valid_max_tokens = _require_int_at_least(max_tokens, 1, "max_tokens")
    valid_reserve = _require_int_at_least(reserve_tokens, 0, "reserve_tokens")

    current = (now if now is not None else _utc_now()).astimezone(UTC)
    usage_date = current.date()
    retry_after, resets_at = seconds_until_next_utc_midnight(current)

    if valid_reserve > valid_max_tokens:
        raise DemoQuotaExhaustedError(
            retry_after_seconds=retry_after,
            details={"exceeded": "tokens", "resets_at": resets_at.isoformat()},
        )

    async with session_factory() as db, db.begin():
        insert_stmt = pg_insert(QuotaUsageDaily).values(
            usage_date=usage_date,
            bucket_type=DEMO_GLOBAL_BUCKET_TYPE,
            bucket_key=DEMO_GLOBAL_BUCKET_KEY,
            query_count=1,
            token_count=valid_reserve,
            updated_at=current,
        )
        upsert = insert_stmt.on_conflict_do_update(
            index_elements=[
                QuotaUsageDaily.usage_date,
                QuotaUsageDaily.bucket_type,
                QuotaUsageDaily.bucket_key,
            ],
            set_={
                "query_count": QuotaUsageDaily.query_count + 1,
                "token_count": QuotaUsageDaily.token_count + valid_reserve,
                "updated_at": current,
            },
            where=(
                (QuotaUsageDaily.query_count < valid_max_queries)
                & (QuotaUsageDaily.token_count + valid_reserve <= valid_max_tokens)
            ),
        ).returning(QuotaUsageDaily.query_count, QuotaUsageDaily.token_count)

        updated = (await db.execute(upsert)).one_or_none()
        if updated is None:
            existing = (
                await db.execute(
                    select(QuotaUsageDaily.query_count, QuotaUsageDaily.token_count).where(
                        QuotaUsageDaily.usage_date == usage_date,
                        QuotaUsageDaily.bucket_type == DEMO_GLOBAL_BUCKET_TYPE,
                        QuotaUsageDaily.bucket_key == DEMO_GLOBAL_BUCKET_KEY,
                    )
                )
            ).one_or_none()
            current_queries = int(existing[0]) if existing is not None else 0
            exceeded = "queries" if current_queries >= valid_max_queries else "tokens"
            raise DemoQuotaExhaustedError(
                retry_after_seconds=retry_after,
                details={
                    "exceeded": exceeded,
                    "resets_at": resets_at.isoformat(),
                },
            )

    return DailyQuotaStatus(
        usage_date=usage_date,
        query_count=int(updated[0]),
        token_count=int(updated[1]),
        max_queries=valid_max_queries,
        max_tokens=valid_max_tokens,
        resets_at=resets_at,
        retry_after_seconds=retry_after,
    )


async def record_daily_token_usage(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    tokens: int,
    now: datetime | None = None,
) -> None:
    """Add post-call token usage to quota_usage_daily; cleanly no-op on tokens <= 0."""
    if isinstance(tokens, bool) or not isinstance(tokens, int):
        msg = "tokens must be an integer."
        raise ValueError(msg)  # noqa: TRY004
    if tokens <= 0:
        return

    current = (now if now is not None else _utc_now()).astimezone(UTC)
    usage_date = current.date()
    async with session_factory() as db, db.begin():
        insert_stmt = pg_insert(QuotaUsageDaily).values(
            usage_date=usage_date,
            bucket_type=DEMO_GLOBAL_BUCKET_TYPE,
            bucket_key=DEMO_GLOBAL_BUCKET_KEY,
            query_count=0,
            token_count=tokens,
            updated_at=current,
        )
        upsert = insert_stmt.on_conflict_do_update(
            index_elements=[
                QuotaUsageDaily.usage_date,
                QuotaUsageDaily.bucket_type,
                QuotaUsageDaily.bucket_key,
            ],
            set_={
                "token_count": QuotaUsageDaily.token_count + tokens,
                "updated_at": current,
            },
        )
        await db.execute(upsert)


async def get_daily_quota_snapshot(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    max_queries: int,
    max_tokens: int,
    now: datetime | None = None,
) -> DailyQuotaStatus:
    """Read-only snapshot of today's global Demo query/token usage."""
    valid_max_queries = _require_int_at_least(max_queries, 1, "max_queries")
    valid_max_tokens = _require_int_at_least(max_tokens, 1, "max_tokens")
    current = (now if now is not None else _utc_now()).astimezone(UTC)
    usage_date = current.date()
    retry_after, resets_at = seconds_until_next_utc_midnight(current)

    async with session_factory() as db:
        row = (
            await db.execute(
                select(QuotaUsageDaily.query_count, QuotaUsageDaily.token_count).where(
                    QuotaUsageDaily.usage_date == usage_date,
                    QuotaUsageDaily.bucket_type == DEMO_GLOBAL_BUCKET_TYPE,
                    QuotaUsageDaily.bucket_key == DEMO_GLOBAL_BUCKET_KEY,
                )
            )
        ).one_or_none()

    return DailyQuotaStatus(
        usage_date=usage_date,
        query_count=int(row[0]) if row is not None else 0,
        token_count=int(row[1]) if row is not None else 0,
        max_queries=valid_max_queries,
        max_tokens=valid_max_tokens,
        resets_at=resets_at,
        retry_after_seconds=retry_after,
    )


class DemoConcurrencyLimiter:
    """Layer 5: per-session and global in-flight Demo concurrency cap with finally cleanup."""

    def __init__(self, *, max_per_session: int, max_global: int) -> None:
        self._max_per_session = _require_int_at_least(max_per_session, 1, "max_per_session")
        self._max_global = _require_int_at_least(max_global, 1, "max_global")
        self._lock = asyncio.Lock()
        self._global_in_flight = 0
        self._per_session: dict[UUID, int] = {}

    @property
    def global_in_flight(self) -> int:
        return self._global_in_flight

    @property
    def tracked_session_count(self) -> int:
        return len(self._per_session)

    @asynccontextmanager
    async def acquire(self, session_id: UUID) -> AsyncIterator[None]:
        async with self._lock:
            session_count = self._per_session.get(session_id, 0)
            if session_count >= self._max_per_session:
                msg = "Too many concurrent Demo requests for this session. Please wait."
                raise DemoRateLimitedError(
                    msg,
                    retry_after_seconds=CONCURRENCY_RETRY_AFTER_SECONDS,
                    details={"bucket": "concurrency", "scope": "session"},
                )
            if self._global_in_flight >= self._max_global:
                msg = "Demo is currently busy handling other requests. Please retry shortly."
                raise DemoRateLimitedError(
                    msg,
                    retry_after_seconds=CONCURRENCY_RETRY_AFTER_SECONDS,
                    details={"bucket": "concurrency", "scope": "global"},
                )
            self._per_session[session_id] = session_count + 1
            self._global_in_flight += 1

        try:
            yield
        finally:
            async with self._lock:
                self._global_in_flight = max(0, self._global_in_flight - 1)
                remaining = self._per_session.get(session_id, 1) - 1
                if remaining <= 0:
                    self._per_session.pop(session_id, None)
                else:
                    self._per_session[session_id] = remaining


StarterCacheLookupFn = Callable[..., Awaitable[CachedStarterResponse | None]]
DailyQuotaConsumerFn = Callable[..., Awaitable[DailyQuotaStatus]]


class DemoGuard:
    """Orchestrator for Provena's mandatory 7-layer Demo Quota Abuse Prevention shield."""

    def __init__(  # noqa: PLR0913 — explicit DI collaborators for testability
        self,
        *,
        settings: Settings,
        session_factory: async_sessionmaker[AsyncSession],
        rate_limiter: SlidingWindowRateLimiter,
        turnstile: TurnstileVerifier,
        concurrency: DemoConcurrencyLimiter,
        starter_cache_lookup: StarterCacheLookupFn = lookup_starter_cache,
        daily_quota_consumer: DailyQuotaConsumerFn = check_and_consume_daily_quota,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._rate_limiter = rate_limiter
        self._turnstile = turnstile
        self._concurrency = concurrency
        self._starter_cache_lookup = starter_cache_lookup
        self._daily_quota_consumer = daily_quota_consumer

    @property
    def rate_limiter(self) -> SlidingWindowRateLimiter:
        return self._rate_limiter

    @property
    def concurrency(self) -> DemoConcurrencyLimiter:
        return self._concurrency

    @property
    def turnstile(self) -> TurnstileVerifier:
        return self._turnstile

    def assert_mutation_allowed(self, workspace: Workspace) -> None:
        """Layer 1 helper: raises 403 DEMO_READ_ONLY when targeting the Demo workspace."""
        assert_not_demo_mutation(workspace)

    @asynccontextmanager
    async def authorize_demo_query(  # noqa: PLR0913 — explicit per-query guard parameters
        self,
        *,
        workspace: Workspace,
        session_id: UUID,
        ip_hash: str,
        prompt: str,
        starter_prompt_id: str | None = None,
        turnstile_token: str | None = None,
        client_ip: str | None = None,
        has_byok: bool = False,
        reserve_tokens: int = 0,
    ) -> AsyncIterator[DemoQueryAdmission]:
        """Enforce Layers 2 -> 6 -> 7 -> 5 -> 3 -> 4 with unconditional concurrency release."""
        # Layer 2: cached starter-prompt playback (0 tokens, 0 Turnstile, 0 quota, 0 concurrency)
        if starter_prompt_id and workspace.demo_corpus_hash:
            cached = await self._starter_cache_lookup(
                self._session_factory,
                demo_corpus_hash=workspace.demo_corpus_hash,
                starter_prompt_id=starter_prompt_id,
            )
            if cached is not None:
                yield DemoQueryAdmission(
                    is_cached=True,
                    cached_response=cached,
                    ceilings=get_execution_ceilings(
                        self._settings, is_demo=True, has_byok=has_byok
                    ),
                )
                return

        # Layer 6: tighter Demo execution ceilings + Unicode prompt validation before quota spend
        ceilings = get_execution_ceilings(self._settings, is_demo=True, has_byok=has_byok)
        validate_prompt_text(prompt, max_chars=ceilings.max_prompt_chars)

        # Layer 7: optional Cloudflare Turnstile strictly on uncached non-BYOK Demo queries
        await self._turnstile.verify(
            token=turnstile_token,
            remote_ip=client_ip,
            is_cached_starter=False,
            has_byok=has_byok,
        )

        # Layer 5 BEFORE Layer 3: prevent parallel double-clicks from burning hourly rate limits
        async with self._concurrency.acquire(session_id):
            # Layer 3: dual-bucket session + HMAC-IP sliding-window rate limit
            rl_result = await self._rate_limiter.check_and_consume(str(session_id), ip_hash)
            if not rl_result.allowed:
                raise DemoRateLimitedError(
                    retry_after_seconds=rl_result.retry_after_seconds,
                    details={"bucket": rl_result.bucket},
                )

            # Layer 4: atomic global daily query & token breaker (anonymous non-BYOK traffic)
            daily_status: DailyQuotaStatus | None = None
            if not has_byok:
                daily_status = await self._daily_quota_consumer(
                    self._session_factory,
                    max_queries=self._settings.DEMO_GLOBAL_DAILY_QUERIES,
                    max_tokens=self._settings.DEMO_GLOBAL_DAILY_TOKENS,
                    reserve_tokens=reserve_tokens,
                )

            yield DemoQueryAdmission(
                is_cached=False,
                cached_response=None,
                ceilings=ceilings,
                rate_limit=rl_result,
                daily_quota=daily_status,
            )
