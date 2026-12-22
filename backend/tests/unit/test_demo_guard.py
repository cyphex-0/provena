from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from provena.auth.turnstile import TurnstileVerifier
from provena.core.config import Settings
from provena.core.errors import (
    DemoQuotaExhaustedError,
    DemoRateLimitedError,
    DemoReadOnlyError,
    ProvenaValidationError,
    TurnstileFailedError,
    TurnstileRequiredError,
)
from provena.db.models.workspace import Workspace
from provena.demo.guard import (
    CachedStarterResponse,
    DailyQuotaStatus,
    DemoConcurrencyLimiter,
    DemoGuard,
    assert_not_demo_mutation,
    check_and_consume_daily_quota,
    compute_demo_cache_key,
    get_execution_ceilings,
    record_daily_token_usage,
    seconds_until_next_utc_midnight,
)
from provena.demo.rate_limit import (
    InMemorySlidingWindowRateLimiter,
    SlidingWindowConfig,
)
from tests.unit.test_config import _base_env

pytestmark = pytest.mark.unit


def _make_settings(**overrides: Any) -> Settings:
    env = _base_env()
    env.update(overrides)
    return Settings(**env)


def _make_workspace(*, is_demo: bool, demo_corpus_hash: str | None = None) -> Workspace:
    return Workspace(
        id=uuid4(),
        owner_user_id=None if is_demo else uuid4(),
        owner_session_id=None,
        name="Demo" if is_demo else "Personal",
        is_demo=is_demo,
        demo_corpus_hash=demo_corpus_hash,
    )


def test_layer1_assert_not_demo_mutation() -> None:
    assert_not_demo_mutation(_make_workspace(is_demo=False))
    with pytest.raises(DemoReadOnlyError) as exc_info:
        assert_not_demo_mutation(_make_workspace(is_demo=True))
    assert exc_info.value.status_code == 403
    assert exc_info.value.code == "DEMO_READ_ONLY"


def test_seconds_until_next_utc_midnight_bounds() -> None:
    late = datetime(2026, 12, 22, 23, 59, 59, 500_000, tzinfo=UTC)
    retry_s, reset_at = seconds_until_next_utc_midnight(late)
    assert retry_s == 1
    assert reset_at == datetime(2026, 12, 23, 0, 0, 0, tzinfo=UTC)

    exact_midnight = datetime(2026, 12, 22, 0, 0, 0, tzinfo=UTC)
    retry_s2, reset_at2 = seconds_until_next_utc_midnight(exact_midnight)
    assert retry_s2 == 86_400
    assert reset_at2 == datetime(2026, 12, 23, 0, 0, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("max_queries", "max_tokens", "reserve_tokens"),
    [(0, 1000, 0), (-1, 1000, 0), (10, 0, 0), (10, 1000, -5)],
)
async def test_layer4_defensive_guards_reject_invalid_args_before_db(
    max_queries: int,
    max_tokens: int,
    reserve_tokens: int,
) -> None:
    factory_called = False

    def factory() -> Any:
        nonlocal factory_called
        factory_called = True
        msg = "DB should not be called"
        raise AssertionError(msg)

    with pytest.raises(ValueError, match="must be an integer"):
        await check_and_consume_daily_quota(
            factory,  # type: ignore[arg-type]
            max_queries=max_queries,
            max_tokens=max_tokens,
            reserve_tokens=reserve_tokens,
        )
    assert factory_called is False


@pytest.mark.parametrize("tokens", [0, -1, -500])
async def test_layer4_record_daily_token_usage_noops_on_non_positive(tokens: int) -> None:
    factory_called = False

    def factory() -> Any:
        nonlocal factory_called
        factory_called = True
        msg = "DB should not be called"
        raise AssertionError(msg)

    await record_daily_token_usage(factory, tokens=tokens)  # type: ignore[arg-type]
    assert factory_called is False


async def test_layer5_concurrency_cap_and_unconditional_release_on_error_and_cancel() -> None:
    limiter = DemoConcurrencyLimiter(max_per_session=1, max_global=2)
    s1 = uuid4()
    s2 = uuid4()
    s3 = uuid4()

    async def _fail_inside_slot() -> None:
        async with limiter.acquire(s1):
            with pytest.raises(DemoRateLimitedError) as sess_exc:
                async with limiter.acquire(s1):
                    pass
            assert sess_exc.value.status_code == 429
            assert sess_exc.value.retry_after_seconds is not None
            msg = "boom"
            raise RuntimeError(msg)

    # Normal acquire + release on exception
    with pytest.raises(RuntimeError, match="boom"):
        await _fail_inside_slot()

    assert limiter.global_in_flight == 0
    assert limiter.tracked_session_count == 0

    async def _cancel_inside_slot() -> None:
        async with limiter.acquire(s2):
            raise asyncio.CancelledError

    # Global cap and CancelledError cleanup
    async with limiter.acquire(s1):
        async with limiter.acquire(s2):
            with pytest.raises(DemoRateLimitedError) as glob_exc:
                async with limiter.acquire(s3):
                    pass
            assert glob_exc.value.status_code == 429
            assert glob_exc.value.details is not None
            assert glob_exc.value.details["bucket"] == "concurrency"

        cancelled = False
        try:
            await _cancel_inside_slot()
        except asyncio.CancelledError:
            cancelled = True
        assert cancelled is True

    assert limiter.global_in_flight == 0
    assert limiter.tracked_session_count == 0


def test_layer6_execution_ceilings_tighter_for_demo_than_user_or_byok() -> None:
    settings = _make_settings(
        DEMO_MAX_PROMPT_CHARS=1000,
        DEMO_MAX_HOPS=2,
        DEMO_MAX_OUTPUT_TOKENS=1024,
    )
    demo = get_execution_ceilings(settings, is_demo=True, has_byok=False)
    user = get_execution_ceilings(settings, is_demo=False, has_byok=False)
    byok = get_execution_ceilings(settings, is_demo=True, has_byok=True)

    assert demo.is_demo is True
    assert user.is_demo is False
    assert byok.is_demo is False
    assert demo.max_prompt_chars < user.max_prompt_chars
    assert demo.max_hops < user.max_hops
    assert demo.max_chunks < user.max_chunks
    assert demo.max_output_tokens < user.max_output_tokens
    assert demo.max_output_tokens < byok.max_output_tokens


async def test_layer2_cached_starter_bypasses_turnstile_rate_limit_concurrency_and_daily() -> None:
    settings = _make_settings(TURNSTILE_MODE="optional", TURNSTILE_SECRET_KEY="s" * 20)
    cached = CachedStarterResponse(
        cache_key=compute_demo_cache_key("hash-abc", "exact_lookup_table"),
        starter_prompt_id="exact_lookup_table",
        demo_corpus_hash="hash-abc",
        payload_json={"message": {"content_markdown": "Cached [[c1]]"}},
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        hit_count=1,
    )
    rate_limiter = InMemorySlidingWindowRateLimiter(
        SlidingWindowConfig(limit_session=1, limit_ip=1, window_seconds=3600, bucket_seconds=60)
    )
    turnstile = TurnstileVerifier(mode="optional", secret_key="s" * 20)
    turnstile.verify = AsyncMock(side_effect=AssertionError("Turnstile must not run on cache hit"))  # type: ignore[method-assign]
    concurrency = DemoConcurrencyLimiter(max_per_session=1, max_global=1)
    daily_mock = AsyncMock(side_effect=AssertionError("Daily breaker must not run on cache hit"))
    guard = DemoGuard(
        settings=settings,
        session_factory=object(),  # type: ignore[arg-type]
        rate_limiter=rate_limiter,
        turnstile=turnstile,
        concurrency=concurrency,
        starter_cache_lookup=AsyncMock(return_value=cached),
        daily_quota_consumer=daily_mock,
    )

    async with guard.authorize_demo_query(
        workspace=_make_workspace(is_demo=True, demo_corpus_hash="hash-abc"),
        session_id=uuid4(),
        ip_hash="ip-hash-1",
        prompt="What is the maximum SME loan?",
        starter_prompt_id="exact_lookup_table",
        turnstile_token=None,
        has_byok=False,
    ) as admission:
        assert admission.is_cached is True
        assert admission.cached_response == cached

    rem_s, rem_i, _ = await rate_limiter.snapshot("ignored", "ip-hash-1")
    assert rem_s == 1
    assert rem_i == 1
    assert daily_mock.call_count == 0


async def test_authorize_runs_l5_before_l3_and_releases_slot_on_l4_exhaustion() -> None:
    settings = _make_settings(
        TURNSTILE_MODE="optional",
        TURNSTILE_SECRET_KEY="s" * 20,
        DEMO_MAX_PROMPT_CHARS=100,
    )
    rate_limiter = InMemorySlidingWindowRateLimiter(
        SlidingWindowConfig(limit_session=5, limit_ip=5, window_seconds=3600, bucket_seconds=60)
    )
    rate_spy = AsyncMock(wraps=rate_limiter.check_and_consume)
    rate_limiter.check_and_consume = rate_spy  # type: ignore[method-assign]
    turnstile = TurnstileVerifier(mode="optional", secret_key="s" * 20)
    turnstile.verify = AsyncMock(return_value=True)  # type: ignore[method-assign]
    concurrency = DemoConcurrencyLimiter(max_per_session=1, max_global=2)
    daily_mock = AsyncMock(
        return_value=DailyQuotaStatus(
            usage_date=datetime.now(UTC).date(),
            query_count=1,
            token_count=0,
            max_queries=100,
            max_tokens=10000,
            resets_at=datetime.now(UTC) + timedelta(hours=1),
            retry_after_seconds=3600,
        )
    )
    guard = DemoGuard(
        settings=settings,
        session_factory=object(),  # type: ignore[arg-type]
        rate_limiter=rate_limiter,
        turnstile=turnstile,
        concurrency=concurrency,
        starter_cache_lookup=AsyncMock(return_value=None),
        daily_quota_consumer=daily_mock,
    )
    sid = uuid4()

    # L6 oversized prompt fails before Turnstile / L5 / L3 / L4
    with pytest.raises(ProvenaValidationError):
        async with guard.authorize_demo_query(
            workspace=_make_workspace(is_demo=True),
            session_id=sid,
            ip_hash="ip-1",
            prompt="a" * 101,
            starter_prompt_id=None,
            turnstile_token="tok",  # noqa: S106
            has_byok=False,
        ):
            pass
    assert turnstile.verify.call_count == 0
    assert rate_spy.call_count == 0

    # L7 Turnstile required fails before L5 / L3 / L4
    turnstile.verify = AsyncMock(side_effect=TurnstileRequiredError)  # type: ignore[method-assign]
    with pytest.raises(TurnstileRequiredError):
        async with guard.authorize_demo_query(
            workspace=_make_workspace(is_demo=True),
            session_id=sid,
            ip_hash="ip-1",
            prompt="Valid question?",
            starter_prompt_id=None,
            turnstile_token=None,
            has_byok=False,
        ):
            pass
    assert rate_spy.call_count == 0

    turnstile.verify = AsyncMock(side_effect=TurnstileFailedError)  # type: ignore[method-assign]
    with pytest.raises(TurnstileFailedError):
        async with guard.authorize_demo_query(
            workspace=_make_workspace(is_demo=True),
            session_id=sid,
            ip_hash="ip-1",
            prompt="Valid question?",
            starter_prompt_id=None,
            turnstile_token="bad",  # noqa: S106
            has_byok=False,
        ):
            pass
    assert rate_spy.call_count == 0

    # L5 runs BEFORE L3: holding the session slot rejects second call with ZERO L3 DB hit
    turnstile.verify = AsyncMock(return_value=True)  # type: ignore[method-assign]
    async with concurrency.acquire(sid):
        with pytest.raises(DemoRateLimitedError):
            async with guard.authorize_demo_query(
                workspace=_make_workspace(is_demo=True),
                session_id=sid,
                ip_hash="ip-1",
                prompt="Valid question?",
                starter_prompt_id=None,
                turnstile_token="ok",  # noqa: S106
                has_byok=False,
            ):
                pass
        assert rate_spy.call_count == 0
        assert daily_mock.call_count == 0

    # L4 exhaustion releases L5 concurrency slot unconditionally
    daily_mock.side_effect = DemoQuotaExhaustedError(retry_after_seconds=1200)
    with pytest.raises(DemoQuotaExhaustedError):
        async with guard.authorize_demo_query(
            workspace=_make_workspace(is_demo=True),
            session_id=sid,
            ip_hash="ip-1",
            prompt="Valid question?",
            starter_prompt_id=None,
            turnstile_token="ok",  # noqa: S106
            has_byok=False,
        ):
            pass
    assert concurrency.global_in_flight == 0
    assert concurrency.tracked_session_count == 0
    assert rate_spy.call_count == 1
