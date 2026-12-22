from __future__ import annotations

import asyncio
import base64
import json
import secrets
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import uuid4

import httpx
import pytest
from seed.seed_demo import run_seed
from sqlalchemy import func, select, text, update

from provena.core.config import Settings
from provena.core.errors import DemoQuotaExhaustedError
from provena.db.models.document import (
    ChunkEmbedding,
    Document,
    DocumentAsset,
    DocumentChunk,
    DocumentPage,
    DocumentRelation,
)
from provena.db.models.eval import EvalCase, EvalDataset, EvalResult, EvalRun
from provena.db.models.ops import DemoRateLimitBucket, DemoResponseCache, QuotaUsageDaily
from provena.db.models.workspace import EmbeddingProfile, Workspace
from provena.db.session import create_session_factory
from provena.demo.guard import (
    check_and_consume_daily_quota,
    record_daily_token_usage,
)
from provena.demo.rate_limit import PostgresSlidingWindowRateLimiter, SlidingWindowConfig
from provena.main import create_app
from provena.storage.local import LocalObjectStorage
from tests.integration.conftest import resolve_test_database_url

if TYPE_CHECKING:
    from pathlib import Path

    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration


def _make_settings(tmp_path: Path, db_url: str) -> Settings:
    kek_b64 = base64.b64encode(secrets.token_bytes(32)).decode("ascii")
    return Settings(
        APP_ENV="test",
        PUBLIC_FRONTEND_ORIGIN="http://localhost:3000",
        PUBLIC_BACKEND_ORIGIN="http://localhost:8000",
        DATABASE_URL=db_url,
        DATABASE_URL_DIRECT=db_url,
        DB_POOL_MODE="pgbouncer",
        DB_SSL_MODE="disable",
        STORAGE_BACKEND="local",
        LOCAL_STORAGE_PATH=str(tmp_path),
        ASSET_URL_SIGNING_KEY="a" * 32,
        UPLOAD_STRATEGY="direct_backend",
        AUTH_TRANSPORT="bearer",
        COOKIE_SECURE=False,
        BYOK_KEK_KEYS=json.dumps({"v1": kek_b64}),
        BYOK_ACTIVE_KEK_VERSION="v1",
        BYOK_FINGERPRINT_KEY="f" * 32,
        ARGON2_MEMORY_COST_KIB=8192,
        ARGON2_TIME_COST=1,
        ARGON2_PARALLELISM=1,
        TURNSTILE_MODE="off",
    )


async def _row_counts(engine: AsyncEngine) -> dict[str, int]:
    factory = create_session_factory(engine)
    models = {
        "embedding_profiles": EmbeddingProfile,
        "workspaces": Workspace,
        "documents": Document,
        "document_relations": DocumentRelation,
        "document_pages": DocumentPage,
        "document_assets": DocumentAsset,
        "document_chunks": DocumentChunk,
        "chunk_embeddings": ChunkEmbedding,
        "demo_response_cache": DemoResponseCache,
        "eval_datasets": EvalDataset,
        "eval_cases": EvalCase,
        "eval_runs": EvalRun,
        "eval_results": EvalResult,
    }
    counts: dict[str, int] = {}
    async with factory() as session:
        for name, model in models.items():
            counts[name] = int(await session.scalar(select(func.count()).select_from(model)) or 0)
    return counts


async def _cleanup_demo_tables(engine: AsyncEngine) -> None:
    factory = create_session_factory(engine)
    async with factory() as session, session.begin():
        await session.execute(text("DELETE FROM demo_rate_limit_buckets"))
        await session.execute(text("DELETE FROM quota_usage_daily"))
        await session.execute(text("DELETE FROM demo_response_cache"))
        await session.execute(text("DELETE FROM workspaces WHERE is_demo = true"))
        await session.execute(text("DELETE FROM embedding_profiles"))


async def test_seed_demo_is_strictly_idempotent_and_zero_ai(
    db_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    await _cleanup_demo_tables(db_engine)
    db_url = resolve_test_database_url()
    settings = _make_settings(tmp_path, db_url)
    storage = LocalObjectStorage(tmp_path)

    first = await run_seed(settings=settings, engine=db_engine, storage=storage)
    assert first["live_ai_calls"] == 0
    assert 3 <= first["document_count"] <= 5
    counts_after_first = await _row_counts(db_engine)
    assert counts_after_first["documents"] == first["document_count"]
    assert counts_after_first["demo_response_cache"] == 3
    assert counts_after_first["eval_cases"] >= 35
    assert counts_after_first["eval_runs"] == 2

    # Mutate hit_count on one cached row and verify re-seeding preserves hit_count
    factory = create_session_factory(db_engine)
    async with factory() as session, session.begin():
        await session.execute(
            update(DemoResponseCache)
            .where(DemoResponseCache.starter_prompt_id == "exact_lookup_table")
            .values(hit_count=7)
        )

    second = await run_seed(settings=settings, engine=db_engine, storage=storage)
    assert second["live_ai_calls"] == 0
    assert second["demo_corpus_hash"] == first["demo_corpus_hash"]
    counts_after_second = await _row_counts(db_engine)
    assert counts_after_second == counts_after_first

    async with factory() as session:
        hit_count = await session.scalar(
            select(DemoResponseCache.hit_count).where(
                DemoResponseCache.starter_prompt_id == "exact_lookup_table"
            )
        )
        assert hit_count == 7

        docs = (await session.scalars(select(Document))).all()
        for doc in docs:
            meta = await storage.head(doc.original_storage_key)
            assert meta is not None
            assert meta.size_bytes == doc.size_bytes

        assets = (await session.scalars(select(DocumentAsset))).all()
        assert len(assets) >= 1
        for asset in assets:
            meta = await storage.head(asset.storage_key)
            assert meta is not None
            assert meta.size_bytes == asset.byte_size

    await _cleanup_demo_tables(db_engine)


async def test_postgres_rate_limiter_atomic_concurrency_and_boundary_ttl(
    db_engine: AsyncEngine,
) -> None:
    await _cleanup_demo_tables(db_engine)
    factory = create_session_factory(db_engine)
    cfg = SlidingWindowConfig(limit_session=3, limit_ip=10, window_seconds=3600, bucket_seconds=60)
    fixed_now = datetime(2026, 12, 22, 12, 34, 20, tzinfo=UTC)
    limiter = PostgresSlidingWindowRateLimiter(factory, cfg, clock=lambda: fixed_now)

    sid = f"sess-{uuid4().hex}"
    ip_key = f"ip-{uuid4().hex}"
    results = await asyncio.gather(*(limiter.check_and_consume(sid, ip_key) for _ in range(8)))
    allowed = [r for r in results if r.allowed]
    denied = [r for r in results if not r.allowed]
    assert len(allowed) == 3
    assert len(denied) == 5
    assert all(r.bucket == "session" and (r.retry_after_seconds or 0) > 0 for r in denied)

    async with factory() as session:
        bucket = await session.scalar(
            select(DemoRateLimitBucket).where(
                DemoRateLimitBucket.bucket_type == "demo_session",
                DemoRateLimitBucket.bucket_key == sid,
            )
        )
        assert bucket is not None
        expected_expiry = bucket.window_start + timedelta(
            seconds=cfg.window_seconds + cfg.bucket_seconds
        )
        assert bucket.expires_at == expected_expiry

    # Verify IP denial does NOT consume session bucket (both-or-neither)
    ip_cfg = SlidingWindowConfig(
        limit_session=5, limit_ip=1, window_seconds=3600, bucket_seconds=60
    )
    ip_limiter = PostgresSlidingWindowRateLimiter(factory, ip_cfg, clock=lambda: fixed_now)
    ip_shared = f"shared-{uuid4().hex}"
    s1, s2 = f"s1-{uuid4().hex}", f"s2-{uuid4().hex}"
    assert (await ip_limiter.check_and_consume(s1, ip_shared)).allowed is True
    assert (await ip_limiter.check_and_consume(s2, ip_shared)).allowed is False
    rem_s2, rem_ip, _ = await ip_limiter.snapshot(s2, ip_shared)
    assert rem_s2 == 5
    assert rem_ip == 0

    await _cleanup_demo_tables(db_engine)


async def test_postgres_daily_breaker_atomic_query_and_token_caps(
    db_engine: AsyncEngine,
) -> None:
    await _cleanup_demo_tables(db_engine)
    factory = create_session_factory(db_engine)
    now = datetime(2026, 12, 22, 18, 0, 0, tzinfo=UTC)

    async def _try_one() -> tuple[bool, int | None, int | None]:
        try:
            await check_and_consume_daily_quota(
                factory, max_queries=3, max_tokens=5000, reserve_tokens=100, now=now
            )
        except DemoQuotaExhaustedError as exc:
            return False, exc.status_code, exc.retry_after_seconds
        return True, None, None

    outcomes = await asyncio.gather(*(_try_one() for _ in range(8)))
    allowed = [o for o in outcomes if o[0]]
    denied = [o for o in outcomes if not o[0]]
    assert len(allowed) == 3
    assert len(denied) == 5
    assert all(status == 429 and retry == 6 * 3600 for _, status, retry in denied)

    # Token cap trips accurately
    await record_daily_token_usage(factory, tokens=4700, now=now)
    with pytest.raises(DemoQuotaExhaustedError) as tok_exc:
        await check_and_consume_daily_quota(
            factory, max_queries=100, max_tokens=5000, reserve_tokens=100, now=now
        )
    assert tok_exc.value.details is not None
    assert tok_exc.value.details["exceeded"] == "tokens"

    # Non-positive delta is a no-op
    await record_daily_token_usage(factory, tokens=-999, now=now)
    async with factory() as session:
        row = await session.scalar(
            select(QuotaUsageDaily).where(QuotaUsageDaily.usage_date == now.date())
        )
        assert row is not None
        assert row.token_count == 5000

    await _cleanup_demo_tables(db_engine)


async def test_get_demo_endpoint_returns_dynamic_counts_and_handles_expired_cache(
    db_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    await _cleanup_demo_tables(db_engine)
    db_url = resolve_test_database_url()
    settings = _make_settings(tmp_path, db_url)
    storage = LocalObjectStorage(tmp_path)
    app = create_app(settings=settings, engine=db_engine, storage=storage)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client,
    ):
        # Unseeded returns clean 404 NOT_FOUND
        missing = await client.get("/api/v1/demo")
        assert missing.status_code == 404
        assert missing.json()["code"] == "NOT_FOUND"

        seed_summary = await run_seed(settings=settings, engine=db_engine, storage=storage)
        resp = await client.get("/api/v1/demo")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["document_count"] == seed_summary["document_count"]
        assert len(data["documents"]) == seed_summary["document_count"]
        assert data["demo_corpus_hash"] == seed_summary["demo_corpus_hash"]
        assert data["turnstile_mode"] == "off"
        assert len(data["starter_prompts"]) == 3
        for sp in data["starter_prompts"]:
            assert {"id", "badge_type", "title", "prompt", "is_cached"} <= set(sp.keys())
            assert sp["is_cached"] is True
        snap = data["rate_limit_snapshot"]
        assert snap["remaining_session"] is None
        assert snap["remaining_global_daily"] == settings.DEMO_GLOBAL_DAILY_QUERIES
        assert snap["resets_at"] is not None

        # Authenticated call populates remaining_session without consuming quota
        sess_resp = await client.post("/api/v1/auth/session")
        assert sess_resp.status_code == 200
        tok = sess_resp.json()["session_token"]
        auth_resp = await client.get(
            "/api/v1/demo",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert auth_resp.status_code == 200
        assert (
            auth_resp.json()["rate_limit_snapshot"]["remaining_session"]
            == settings.DEMO_RATE_LIMIT_SESSION_PER_HOUR
        )

        # Expire one cache row -> starter prompt STILL renders with is_cached=False
        factory = create_session_factory(db_engine)
        async with factory() as session, session.begin():
            await session.execute(
                update(DemoResponseCache)
                .where(DemoResponseCache.starter_prompt_id == "unanswerable_trap")
                .values(expires_at=datetime.now(UTC) - timedelta(minutes=5))
            )

        resp2 = await client.get("/api/v1/demo")
        assert resp2.status_code == 200
        starters_by_id = {s["id"]: s for s in resp2.json()["starter_prompts"]}
        assert starters_by_id["unanswerable_trap"]["is_cached"] is False
        assert starters_by_id["exact_lookup_table"]["is_cached"] is True

    await _cleanup_demo_tables(db_engine)
