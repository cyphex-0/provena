from __future__ import annotations

import asyncio
import base64
import io
import json
import secrets
from contextlib import aclosing
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import httpx
import pytest
import respx
from sqlalchemy import delete, select

from provena.auth.service import Principal
from provena.core.config import Settings
from provena.core.errors import AllProvidersRateLimitedError
from provena.core.logging import clear_registered_secrets, configure_logging
from provena.core.security import ByokKeyring
from provena.db.models.identity import User, UserSession
from provena.db.models.provider import (
    FallbackPriority,
    ProviderCooldown,
    ProviderCredential,
    ProviderUsageEvent,
    RoutingConfig,
)
from provena.db.session import create_session_factory
from provena.providers.adapters.base import (
    ChatMessage,
    ChatRequest,
    EmbeddingRequest,
    FailoverEvent,
    RerankRequest,
)
from provena.providers.catalog import load_catalog_service
from provena.providers.router import ModelRouter

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from sqlalchemy.ext.asyncio import AsyncEngine


def _make_settings(  # noqa: PLR0913 — explicit test settings overrides
    *,
    db_url: str,
    gemini_key: str | None = "fake-sys-gemini-key-1234",
    openrouter_key: str | None = "fake-sys-openrouter-key-1234",
    groq_key: str | None = "fake-sys-groq-key-1234",
    cf_account_id: str | None = "acct-sys-1",
    cf_token: str | None = "fake-sys-cf-token-1234",  # noqa: S107 — fake test token
    openrouter_deny: bool = False,
) -> Settings:
    return Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        DATABASE_URL_DIRECT=db_url,
        DB_POOL_MODE="pgbouncer",
        DB_SSL_MODE="disable",
        STORAGE_BACKEND="local",
        LOCAL_STORAGE_PATH="data/storage",
        ASSET_URL_SIGNING_KEY="a" * 32,
        BYOK_KEK_KEYS=json.dumps({"v1": base64.b64encode(secrets.token_bytes(32)).decode("ascii")}),
        BYOK_ACTIVE_KEK_VERSION="v1",
        BYOK_FINGERPRINT_KEY="f" * 32,
        SYSTEM_GEMINI_API_KEY=gemini_key,
        SYSTEM_OPENROUTER_API_KEY=openrouter_key,
        SYSTEM_GROQ_API_KEY=groq_key,
        SYSTEM_CF_ACCOUNT_ID=cf_account_id,
        SYSTEM_CF_API_TOKEN=cf_token,
        OPENROUTER_DATA_COLLECTION_DENY=openrouter_deny,
    )


async def _cleanup(engine: AsyncEngine) -> None:
    factory = create_session_factory(engine)
    async with factory() as session, session.begin():
        await session.execute(delete(ProviderUsageEvent))
        await session.execute(delete(ProviderCooldown))
        await session.execute(delete(FallbackPriority))
        await session.execute(delete(RoutingConfig))
        await session.execute(delete(ProviderCredential))
        await session.execute(delete(UserSession))
        await session.execute(delete(User))


def _gemini_ok_response(text: str = "gemini ok") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 6},
        },
    )


def _openai_ok_response(text: str = "backup ok") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 15, "completion_tokens": 8},
        },
    )


@pytest.mark.integration
async def test_primary_429_triggers_cooldown_failover_event_usage_and_backup_success(
    db_engine: AsyncEngine,
) -> None:
    await _cleanup(db_engine)
    factory = create_session_factory(db_engine)
    now = datetime(2026, 12, 22, 10, 0, 0, tzinfo=UTC)
    settings = _make_settings(db_url=str(db_engine.url))
    catalog = load_catalog_service(settings)
    keyring = ByokKeyring.from_settings(settings)

    primary_ref = catalog.provider_catalog.default_routing["final_synthesizer"]
    assert primary_ref is not None
    gemini_base = catalog.require_provider("gemini").base_url
    or_base = catalog.require_provider("openrouter").base_url
    backup_ref = next(
        ref
        for ref in catalog.provider_catalog.default_fallbacks["llm"]
        if ref.provider_id == "openrouter"
    )

    mock_router = respx.MockRouter(assert_all_called=True)
    mock_router.post(f"{gemini_base}/models/{primary_ref.model_id}:generateContent").mock(
        return_value=httpx.Response(429, headers={"Retry-After": "45"}, text="rate limited")
    )
    mock_router.post(f"{or_base}/chat/completions").mock(
        return_value=_openai_ok_response("from openrouter backup")
    )

    failover_events: list[FailoverEvent] = []
    router = ModelRouter(
        session_factory=factory,
        settings=settings,
        catalog=catalog,
        keyring=keyring,
        http_transport=httpx.MockTransport(mock_router.async_handler),
        clock=lambda: now,
        base_cooldown_seconds=15.0,
        max_cooldown_seconds=300.0,
    )
    resp = await router.chat(
        ChatRequest(messages=(ChatMessage(role="user", content="hello"),)),
        role="final_synthesizer",
        on_failover=failover_events.append,
    )
    assert resp.text == "from openrouter backup"
    assert resp.provider_id == backup_ref.provider_id
    assert resp.model_id == backup_ref.model_id
    assert resp.estimated_cost_usd == Decimal("0.000000")

    assert len(failover_events) == 1
    assert failover_events[0].from_provider == "gemini"
    assert failover_events[0].to_provider == "openrouter"
    assert failover_events[0].reason_code == "rate_limited"

    async with factory() as session:
        cd = (
            await session.execute(
                select(ProviderCooldown).where(
                    ProviderCooldown.provider_id == "gemini",
                    ProviderCooldown.model_id == primary_ref.model_id,
                    ProviderCooldown.scope_key == "system",
                )
            )
        ).scalar_one()
        assert cd.failure_count == 1
        assert cd.cooldown_until == now + timedelta(seconds=45)
        assert cd.last_error_code == "rate_limited"

        events = list(
            (
                await session.execute(
                    select(ProviderUsageEvent).order_by(ProviderUsageEvent.created_at.asc())
                )
            )
            .scalars()
            .all()
        )
        assert len(events) == 2
        assert events[0].provider_id == "gemini"
        assert events[0].status == "rate_limited"
        assert events[0].is_failover is True
        assert events[1].provider_id == "openrouter"
        assert events[1].status == "ok"
        assert events[1].is_failover is True
        assert events[1].estimated_cost_usd == Decimal("0.000000")

    await _cleanup(db_engine)


@pytest.mark.integration
async def test_half_open_probe_recovers_and_happy_path_skips_cooldown_writes(
    db_engine: AsyncEngine,
) -> None:
    await _cleanup(db_engine)
    factory = create_session_factory(db_engine)
    current_time = datetime(2026, 12, 22, 10, 0, 0, tzinfo=UTC)
    settings = _make_settings(db_url=str(db_engine.url))
    catalog = load_catalog_service(settings)
    keyring = ByokKeyring.from_settings(settings)

    primary_ref = catalog.provider_catalog.default_routing["final_synthesizer"]
    assert primary_ref is not None
    gemini_base = catalog.require_provider("gemini").base_url

    # Seed an active cooldown expiring in 30s
    async with factory() as session, session.begin():
        session.add(
            ProviderCooldown(
                provider_id="gemini",
                model_id=primary_ref.model_id,
                scope_key="system",
                failure_count=2,
                cooldown_until=current_time + timedelta(seconds=30),
                last_error_code="rate_limited",
            )
        )

    # Advance past cooldown_until -> half-open probe succeeds and resets cooldown row
    current_time = current_time + timedelta(seconds=31)
    mock_router = respx.MockRouter(assert_all_called=True)
    mock_router.post(f"{gemini_base}/models/{primary_ref.model_id}:generateContent").mock(
        return_value=_gemini_ok_response("recovered")
    )

    router = ModelRouter(
        session_factory=factory,
        settings=settings,
        catalog=catalog,
        keyring=keyring,
        http_transport=httpx.MockTransport(mock_router.async_handler),
        clock=lambda: current_time,
    )
    resp = await router.chat(
        ChatRequest(messages=(ChatMessage(role="user", content="probe"),)),
        role="final_synthesizer",
    )
    assert resp.text == "recovered"

    async with factory() as session:
        cd = (
            await session.execute(
                select(ProviderCooldown).where(
                    ProviderCooldown.provider_id == "gemini",
                    ProviderCooldown.model_id == primary_ref.model_id,
                    ProviderCooldown.scope_key == "system",
                )
            )
        ).scalar_one()
        assert cd.failure_count == 0
        assert cd.cooldown_until is None
        assert cd.last_error_code is None

    # Clean happy path on a provider with NO cooldown row must not insert a cooldown row
    await _cleanup(db_engine)
    mock_router2 = respx.MockRouter(assert_all_called=True)
    mock_router2.post(f"{gemini_base}/models/{primary_ref.model_id}:generateContent").mock(
        return_value=_gemini_ok_response("happy")
    )
    router2 = ModelRouter(
        session_factory=factory,
        settings=settings,
        catalog=catalog,
        keyring=keyring,
        http_transport=httpx.MockTransport(mock_router2.async_handler),
        clock=lambda: current_time,
    )
    await router2.chat(
        ChatRequest(messages=(ChatMessage(role="user", content="happy"),)),
        role="final_synthesizer",
    )
    async with factory() as session:
        all_cds = list((await session.execute(select(ProviderCooldown))).scalars().all())
        assert all_cds == []

    await _cleanup(db_engine)


@pytest.mark.integration
async def test_token_budget_gate_skips_8k_tpm_model_for_10k_prompt(db_engine: AsyncEngine) -> None:
    await _cleanup(db_engine)
    factory = create_session_factory(db_engine)
    settings = _make_settings(db_url=str(db_engine.url), gemini_key=None)
    catalog = load_catalog_service(settings)
    keyring = ByokKeyring.from_settings(settings)

    groq_model = next(
        m
        for m in catalog.provider_catalog.models
        if m.provider_id == "groq" and m.tpm_limit == 8000
    )
    or_high = next(
        m
        for m in catalog.provider_catalog.models
        if m.provider_id == "openrouter"
        and m.model_kind == "chat"
        and m.max_request_tokens >= 100_000
    )
    groq_base = catalog.require_provider("groq").base_url
    or_base = catalog.require_provider("openrouter").base_url

    # Put a user session prioritizing Groq 8K-TPM first, then OpenRouter 1M
    sid = uuid4()
    async with factory() as session, session.begin():
        session.add(
            UserSession(
                id=sid,
                session_token_hash=f"tok-{sid}",
                is_anonymous=True,
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
        )
        session.add(
            RoutingConfig(
                owner_session_id=sid,
                role="final_synthesizer",
                provider_id="groq",
                model_id=groq_model.model_id,
            )
        )
        session.add(
            FallbackPriority(
                owner_session_id=sid,
                role_group="llm",
                provider_id="openrouter",
                model_id=or_high.model_id,
                priority_order=0,
                is_enabled=True,
            )
        )

    mock_router = respx.MockRouter(assert_all_called=False)
    groq_route = mock_router.post(f"{groq_base}/chat/completions").mock(
        return_value=httpx.Response(500, text="should not be called")
    )
    or_route = mock_router.post(f"{or_base}/chat/completions").mock(
        return_value=_openai_ok_response("high context answer")
    )

    failovers: list[FailoverEvent] = []
    principal = Principal(
        session_id=sid,
        user_id=None,
        is_anonymous=True,
        email=None,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    router = ModelRouter(
        session_factory=factory,
        settings=settings,
        catalog=catalog,
        keyring=keyring,
        http_transport=httpx.MockTransport(mock_router.async_handler),
    )

    # ~10K tokens prompt
    big_prompt = "compliance policy clause section data " * 2000
    resp = await router.chat(
        ChatRequest(
            messages=(ChatMessage(role="user", content=big_prompt),),
            max_output_tokens=512,
        ),
        role="final_synthesizer",
        principal=principal,
        on_failover=failovers.append,
    )
    assert resp.text == "high context answer"
    assert resp.provider_id == "openrouter"
    assert groq_route.called is False
    assert or_route.called is True
    assert len(failovers) == 1
    assert failovers[0].from_provider == "groq"
    assert failovers[0].to_provider == "openrouter"
    assert failovers[0].reason_code == "token_budget_exceeded"

    async with factory() as session:
        skip_row = (
            await session.execute(
                select(ProviderUsageEvent).where(ProviderUsageEvent.provider_id == "groq")
            )
        ).scalar_one()
        assert skip_row.status == "failover_skipped"
        assert skip_row.error_code == "token_budget_exceeded"

    await _cleanup(db_engine)


@pytest.mark.integration
async def test_exhausting_all_candidates_raises_with_dynamic_retry_after_and_no_bogus_toast(
    db_engine: AsyncEngine,
) -> None:
    await _cleanup(db_engine)
    factory = create_session_factory(db_engine)
    now = datetime(2026, 12, 22, 10, 0, 0, tzinfo=UTC)
    settings = _make_settings(
        db_url=str(db_engine.url),
        gemini_key="sys-g",
        openrouter_key="sys-or",
        groq_key=None,
    )
    catalog = load_catalog_service(settings)
    keyring = ByokKeyring.from_settings(settings)

    # Limit caller fallback order to 2 candidates for clean deterministic exhaustion
    sid = uuid4()
    async with factory() as session, session.begin():
        session.add(
            UserSession(
                id=sid,
                session_token_hash=f"tok-{sid}",
                is_anonymous=True,
                expires_at=now + timedelta(hours=1),
            )
        )
        session.add(
            FallbackPriority(
                owner_session_id=sid,
                role_group="llm",
                provider_id="gemini",
                model_id=catalog.provider_catalog.default_routing["final_synthesizer"].model_id,  # type: ignore[union-attr]
                priority_order=0,
                is_enabled=True,
            )
        )
        or_ref = next(
            ref
            for ref in catalog.provider_catalog.default_fallbacks["llm"]
            if ref.provider_id == "openrouter"
        )
        session.add(
            FallbackPriority(
                owner_session_id=sid,
                role_group="llm",
                provider_id="openrouter",
                model_id=or_ref.model_id,
                priority_order=1,
                is_enabled=True,
            )
        )
        # Seed existing cooldowns: earliest expires in 27s, second in 90s
        session.add(
            ProviderCooldown(
                provider_id="gemini",
                model_id=catalog.provider_catalog.default_routing["final_synthesizer"].model_id,  # type: ignore[union-attr]
                scope_key="system",
                failure_count=1,
                cooldown_until=now + timedelta(seconds=90),
                last_error_code="rate_limited",
            )
        )
        session.add(
            ProviderCooldown(
                provider_id="openrouter",
                model_id=or_ref.model_id,
                scope_key="system",
                failure_count=1,
                cooldown_until=now + timedelta(seconds=27),
                last_error_code="rate_limited",
            )
        )

    failovers: list[FailoverEvent] = []
    router = ModelRouter(
        session_factory=factory,
        settings=settings,
        catalog=catalog,
        keyring=keyring,
        clock=lambda: now,
    )
    principal = Principal(
        session_id=sid,
        user_id=None,
        is_anonymous=True,
        email=None,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    with pytest.raises(AllProvidersRateLimitedError) as exc:
        await router.chat(
            ChatRequest(messages=(ChatMessage(role="user", content="hello"),)),
            role="final_synthesizer",
            principal=principal,
            on_failover=failovers.append,
        )
    assert exc.value.code.value == "ALL_PROVIDERS_RATE_LIMITED"
    assert exc.value.retry_after_seconds == 27
    # Refinement #1: NO bogus failover toast emitted when chain exhausts!
    assert failovers == []

    await _cleanup(db_engine)


@pytest.mark.integration
async def test_byok_key_isolation_openrouter_deny_and_zero_secret_leak(
    db_engine: AsyncEngine,
) -> None:
    await _cleanup(db_engine)
    clear_registered_secrets()
    log_buf = io.StringIO()
    configure_logging(stream=log_buf)

    factory = create_session_factory(db_engine)
    now = datetime(2026, 12, 22, 10, 0, 0, tzinfo=UTC)
    settings = _make_settings(
        db_url=str(db_engine.url),
        gemini_key=None,
        openrouter_key=None,
        groq_key=None,
    )
    catalog = load_catalog_service(settings)
    keyring = ByokKeyring.from_settings(settings)
    or_base = catalog.require_provider("openrouter").base_url
    or_ref = next(
        ref
        for ref in catalog.provider_catalog.default_fallbacks["llm"]
        if ref.provider_id == "openrouter"
    )

    uid = uuid4()
    secret_key = "sk-or-v1-byok-super-secret-value-9988"  # noqa: S105 — fake test key
    env = keyring.encrypt_api_key(
        secret_key, owner_type="user", owner_id=uid, provider_id="openrouter"
    )
    async with factory() as session, session.begin():
        session.add(User(id=uid, email="byok@example.com", password_hash="unused"))  # noqa: S106
        session.add(
            ProviderCredential(
                owner_user_id=uid,
                provider_id="openrouter",
                encrypted_dek=env.encrypted_dek,
                dek_nonce=env.dek_nonce,
                encrypted_secret=env.encrypted_secret,
                secret_nonce=env.secret_nonce,
                kek_version=env.kek_version,
                hmac_fingerprint=env.hmac_fingerprint,
                key_last4=env.key_last4,
                key_prefix_hint=env.key_prefix_hint,
                is_active=True,
                data_collection_deny=True,
            )
        )
        session.add(
            RoutingConfig(
                owner_user_id=uid,
                role="final_synthesizer",
                provider_id="openrouter",
                model_id=or_ref.model_id,
            )
        )

    seen_auth: list[str] = []
    seen_payloads: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_auth.append(request.headers["authorization"])
        seen_payloads.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(429, text=f"bad limit echoing {secret_key}")

    mock_router = respx.MockRouter(assert_all_called=True)
    mock_router.post(f"{or_base}/chat/completions").mock(side_effect=handler)

    router = ModelRouter(
        session_factory=factory,
        settings=settings,
        catalog=catalog,
        keyring=keyring,
        http_transport=httpx.MockTransport(mock_router.async_handler),
        clock=lambda: now,
    )
    principal = Principal(
        session_id=uuid4(),
        user_id=uid,
        is_anonymous=False,
        email="byok@example.com",
        expires_at=now + timedelta(hours=1),
    )
    with pytest.raises(AllProvidersRateLimitedError):
        await router.chat(
            ChatRequest(messages=(ChatMessage(role="user", content="hi"),)),
            role="final_synthesizer",
            principal=principal,
        )

    expected_or_count = len(
        {
            ref.model_id
            for ref in catalog.provider_catalog.default_fallbacks["llm"]
            if ref.provider_id == "openrouter"
        }
    )
    assert seen_auth == [f"Bearer {secret_key}"] * expected_or_count
    assert all(p["provider"] == {"data_collection": "deny"} for p in seen_payloads)
    assert secret_key not in log_buf.getvalue()

    async with factory() as session:
        cds = list(
            (
                await session.execute(
                    select(ProviderCooldown).where(ProviderCooldown.provider_id == "openrouter")
                )
            )
            .scalars()
            .all()
        )
        assert len(cds) == expected_or_count
        assert all(cd.scope_key == f"user:{uid}" for cd in cds)
        usages = list((await session.execute(select(ProviderUsageEvent))).scalars().all())
        assert len(usages) == expected_or_count
        assert all(u.is_system_free_tier is False and u.owner_user_id == uid for u in usages)

    await _cleanup(db_engine)


@pytest.mark.integration
async def test_embed_never_crosses_embedding_space_and_rerank_degrades_gracefully(
    db_engine: AsyncEngine,
) -> None:
    await _cleanup(db_engine)
    factory = create_session_factory(db_engine)
    settings = _make_settings(db_url=str(db_engine.url))
    catalog = load_catalog_service(settings)
    keyring = ByokKeyring.from_settings(settings)

    cf_profile = next(
        ep
        for ep in catalog.provider_catalog.embedding_profiles
        if ep.provider_id == "cloudflare_workers_ai"
    )
    gemini_profile = next(
        ep for ep in catalog.provider_catalog.embedding_profiles if ep.provider_id == "gemini"
    )
    cf_base = catalog.require_provider("cloudflare_workers_ai").base_url
    gemini_base = catalog.require_provider("gemini").base_url

    mock_router = respx.MockRouter(assert_all_called=False)
    cf_route = mock_router.post(f"{cf_base}/accounts/acct-sys-1/ai/run/{cf_profile.model_id}").mock(
        return_value=httpx.Response(429, headers={"Retry-After": "42"}, text="limit")
    )
    gemini_embed_route = mock_router.post(
        f"{gemini_base}/models/{gemini_profile.model_id}:embedContent"
    ).mock(
        return_value=httpx.Response(
            200, json={"embedding": {"values": [0.1] * gemini_profile.indexed_dims}}
        )
    )

    router = ModelRouter(
        session_factory=factory,
        settings=settings,
        catalog=catalog,
        keyring=keyring,
        http_transport=httpx.MockTransport(mock_router.async_handler),
    )
    with pytest.raises(AllProvidersRateLimitedError) as exc:
        await router.embed(EmbeddingRequest(texts=("hello",), profile=cf_profile))
    assert cf_route.called is True
    assert gemini_embed_route.called is False
    assert exc.value.retry_after_seconds == 42

    # Unconfigured reranker returns graceful unavailable=True (never raises)
    rr = await router.rerank(RerankRequest(query="q", documents=("d1", "d2")))
    assert rr.unavailable is True
    assert rr.results == []

    await _cleanup(db_engine)


@pytest.mark.integration
async def test_stream_chat_failover_before_first_chunk_and_cancel_closes_stream(
    db_engine: AsyncEngine,
) -> None:
    await _cleanup(db_engine)
    factory = create_session_factory(db_engine)
    settings = _make_settings(db_url=str(db_engine.url))
    catalog = load_catalog_service(settings)
    keyring = ByokKeyring.from_settings(settings)

    primary_ref = catalog.provider_catalog.default_routing["final_synthesizer"]
    assert primary_ref is not None
    gemini_base = catalog.require_provider("gemini").base_url
    or_base = catalog.require_provider("openrouter").base_url

    stream_closed = False
    first_emitted = asyncio.Event()

    class _CancelableStream(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b'data: {"choices":[{"delta":{"content":"part1"}}]}\n\n'
            first_emitted.set()
            await asyncio.sleep(30)

        async def aclose(self) -> None:
            nonlocal stream_closed
            stream_closed = True

    mock_router = respx.MockRouter(assert_all_called=True)
    mock_router.post(f"{gemini_base}/models/{primary_ref.model_id}:streamGenerateContent").mock(
        return_value=httpx.Response(429, text="rate limited")
    )
    mock_router.post(f"{or_base}/chat/completions").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=_CancelableStream(),
        )
    )

    failovers: list[FailoverEvent] = []
    router = ModelRouter(
        session_factory=factory,
        settings=settings,
        catalog=catalog,
        keyring=keyring,
        http_transport=httpx.MockTransport(mock_router.async_handler),
    )

    collected: list[str] = []

    async def consume_then_break() -> None:
        async with aclosing(
            router.stream_chat(
                ChatRequest(messages=(ChatMessage(role="user", content="stream me"),)),
                role="final_synthesizer",
                on_failover=failovers.append,
            )
        ) as stream:
            async for chunk in stream:
                if chunk.delta_text:
                    collected.append(chunk.delta_text)
                    break

    await consume_then_break()
    assert collected == ["part1"]
    assert stream_closed is True
    assert len(failovers) == 1
    assert failovers[0].from_provider == "gemini"
    assert failovers[0].to_provider == "openrouter"

    # Cancellation does NOT add a cooldown for openrouter
    async with factory() as session:
        or_cd = (
            await session.execute(
                select(ProviderCooldown).where(ProviderCooldown.provider_id == "openrouter")
            )
        ).scalar_one_or_none()
        assert or_cd is None

    await _cleanup(db_engine)


@pytest.mark.integration
async def test_fast_router_uses_catalog_fast_chain_and_honors_user_llm_override(
    db_engine: AsyncEngine,
) -> None:
    await _cleanup(db_engine)
    factory = create_session_factory(db_engine)
    settings = _make_settings(
        db_url=str(db_engine.url),
        gemini_key="sys-g",
        openrouter_key="sys-or",
        groq_key="sys-groq",
    )
    catalog = load_catalog_service(settings)
    keyring = ByokKeyring.from_settings(settings)

    fast_default = catalog.provider_catalog.default_fallbacks["fast"]
    # First non-gemini fast fallback (should be groq compact model in default catalog)
    fast_groq_ref = next(ref for ref in fast_default if ref.provider_id == "groq")
    gemini_base = catalog.require_provider("gemini").base_url
    groq_base = catalog.require_provider("groq").base_url
    or_base = catalog.require_provider("openrouter").base_url
    or_ref = next(
        ref
        for ref in catalog.provider_catalog.default_fallbacks["llm"]
        if ref.provider_id == "openrouter"
    )

    # Track whether any DB session was still inside an open transaction during HTTP
    tx_states_during_http: list[bool] = []
    active_sessions: list[Any] = []
    raw_factory = factory

    class _TrackingFactory:
        def __call__(self) -> Any:
            ctx = raw_factory()
            active_sessions.append(ctx)
            return ctx

    mock_router = respx.MockRouter(assert_all_called=True)
    for ref in fast_default:
        if ref.provider_id == "gemini":
            mock_router.post(f"{gemini_base}/models/{ref.model_id}:generateContent").mock(
                side_effect=lambda _r: (
                    tx_states_during_http.extend(
                        s.in_transaction() for s in active_sessions if hasattr(s, "in_transaction")
                    )
                    or httpx.Response(429, text="rate limit")
                )
            )
    mock_router.post(f"{groq_base}/chat/completions").mock(
        return_value=_openai_ok_response("fast groq hit")
    )

    router = ModelRouter(
        session_factory=_TrackingFactory(),  # type: ignore[arg-type]
        settings=settings,
        catalog=catalog,
        keyring=keyring,
        http_transport=httpx.MockTransport(mock_router.async_handler),
    )
    resp = await router.chat(
        ChatRequest(messages=(ChatMessage(role="user", content="classify"),), max_output_tokens=64),
        role="fast_router",
    )
    assert resp.text == "fast groq hit"
    assert resp.provider_id == fast_groq_ref.provider_id
    assert resp.model_id == fast_groq_ref.model_id
    assert all(state is False for state in tx_states_during_http)

    # User custom 'llm' fallback order overrides fast_router fallback chain
    sid = uuid4()
    async with factory() as session, session.begin():
        session.add(
            UserSession(
                id=sid,
                session_token_hash=f"tok-fast-{sid}",
                is_anonymous=True,
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
        )
        session.add(
            FallbackPriority(
                owner_session_id=sid,
                role_group="llm",
                provider_id="openrouter",
                model_id=or_ref.model_id,
                priority_order=0,
                is_enabled=True,
            )
        )

    mock_router2 = respx.MockRouter(assert_all_called=True)
    mock_router2.post(f"{or_base}/chat/completions").mock(
        return_value=_openai_ok_response("custom llm override for fast")
    )
    router2 = ModelRouter(
        session_factory=factory,
        settings=settings,
        catalog=catalog,
        keyring=keyring,
        http_transport=httpx.MockTransport(mock_router2.async_handler),
    )
    principal = Principal(
        session_id=sid,
        user_id=None,
        is_anonymous=True,
        email=None,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    resp2 = await router2.chat(
        ChatRequest(messages=(ChatMessage(role="user", content="classify"),), max_output_tokens=64),
        role="fast_router",
        principal=principal,
    )
    assert resp2.text == "custom llm override for fast"
    assert resp2.provider_id == "openrouter"

    await _cleanup(db_engine)
