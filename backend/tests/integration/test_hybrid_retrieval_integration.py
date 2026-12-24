from __future__ import annotations

import base64
import json
import math
import os
import secrets
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, select, text

from provena.auth.service import Principal
from provena.core.config import (
    DEFAULT_INDEXED_EMBEDDING_DIMS,
    EmbeddingProfileConfig,
    Settings,
    load_settings,
)
from provena.core.errors import AllProvidersRateLimitedError, ReindexRequiredError
from provena.core.normalization import normalize_for_search
from provena.db.models import (
    Document,
    DocumentChunk,
    EmbeddingProfile,
    RoutingConfig,
    User,
    Workspace,
)
from provena.db.session import (
    build_chunk_embedding_knn_sql,
    create_session_factory,
    serialize_halfvec_literal,
)
from provena.providers.adapters.base import (
    ChatRequest,
    ChatResponse,
    EmbeddingRequest,
    EmbeddingResponse,
    RerankRequest,
    RerankResponse,
    TokenUsage,
)
from provena.providers.catalog import load_catalog_service
from provena.retrieval.fusion import FusionConfig, hybrid_search
from provena.retrieval.hybrid import (
    HybridSearchConfig,
    RetrievalFilters,
    vector_only_search,
)
from provena.retrieval.pipelines import (
    BasicVectorBaselinePipeline,
    ListTraceCollector,
    PipelineContext,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

pytestmark = pytest.mark.integration


def _make_settings(monkeypatch: pytest.MonkeyPatch | None = None) -> Any:
    env = {
        "APP_ENV": "test",
        "PUBLIC_FRONTEND_ORIGIN": "http://localhost:3000",
        "PUBLIC_BACKEND_ORIGIN": "http://localhost:8000",
        "DATABASE_URL": os.environ.get(
            "DATABASE_URL",
            "postgresql+asyncpg://provena:CHANGE_ME_LOCAL_ONLY_MIN_16_CHARS@127.0.0.1:55432/provena",
        ),
        "DATABASE_URL_DIRECT": os.environ.get(
            "DATABASE_URL_DIRECT",
            "postgresql+asyncpg://provena:CHANGE_ME_LOCAL_ONLY_MIN_16_CHARS@127.0.0.1:55432/provena",
        ),
        "DB_POOL_MODE": "direct",
        "DB_SSL_MODE": "disable",
        "STORAGE_BACKEND": "local",
        "LOCAL_STORAGE_PATH": "./data-test-storage",
        "ASSET_URL_SIGNING_KEY": "a" * 32,
        "UPLOAD_STRATEGY": "direct_backend",
        "AUTH_TRANSPORT": "cookie",
        "COOKIE_SECURE": "false",
        "BYOK_KEK_KEYS": json.dumps({"v1": base64.b64encode(secrets.token_bytes(32)).decode()}),
        "BYOK_ACTIVE_KEK_VERSION": "v1",
        "BYOK_FINGERPRINT_KEY": "f" * 32,
        "JOB_RUNNER_MODE": "inprocess_db",
        "WEB_CONCURRENCY": "1",
        "MAX_CONCURRENT_INGEST_JOBS": "1",
        "HNSW_MAX_SCAN_TUPLES": "12345",
    }
    if monkeypatch is not None:
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        return load_settings()
    return Settings(**env)  # type: ignore[arg-type]


def _unit_vec(dim: int, hot_index: int) -> list[float]:
    vec = [0.0] * dim
    vec[hot_index % dim] = 1.0
    return vec


def _tilted_vec(dim: int, base_weight: float, noise_index: int, noise_weight: float) -> list[float]:
    vec = [0.0] * dim
    vec[0] = base_weight
    vec[noise_index % dim] = noise_weight
    norm = math.sqrt(sum(v * v for v in vec))
    return [v / norm for v in vec]


def _collect_index_names(plan_node: dict[str, Any]) -> set[str]:
    found: set[str] = set()
    idx = plan_node.get("Index Name")
    if isinstance(idx, str):
        found.add(idx)
    for child in plan_node.get("Plans", []):
        if isinstance(child, dict):
            found |= _collect_index_names(child)
    return found


class _MockModelRouter:
    def __init__(
        self,
        *,
        embed_vec: list[float] | None = None,
        rerank_exc: BaseException | None = None,
        rerank_response: RerankResponse | None = None,
        chat_text: str = "Answer grounded in [[c1]].",
    ) -> None:
        self._embed_vec = embed_vec
        self._rerank_exc = rerank_exc
        self._rerank_response = rerank_response
        self._chat_text = chat_text
        self.embed_calls: list[EmbeddingRequest] = []
        self.rerank_calls: list[RerankRequest] = []
        self.chat_calls: list[ChatRequest] = []

    async def embed(
        self,
        request: EmbeddingRequest,
        *,
        principal: object = None,  # noqa: ARG002
        workspace_id: UUID | None = None,  # noqa: ARG002
        on_failover: object = None,  # noqa: ARG002
    ) -> EmbeddingResponse:
        self.embed_calls.append(request)
        vec = (
            self._embed_vec
            if self._embed_vec is not None
            else _unit_vec(request.profile.indexed_dims, 0)
        )
        return EmbeddingResponse(
            vectors=[list(vec) for _ in request.texts],
            dimensions=request.profile.indexed_dims,
            provider_id=request.profile.provider_id,
            model_id=request.profile.model_id,
            space_key=request.profile.space_key,
            usage=TokenUsage(input_tokens=10, output_tokens=0),
            latency_ms=5,
            estimated_cost_usd=Decimal("0.000000"),
        )

    async def rerank(
        self,
        request: RerankRequest,
        *,
        principal: object = None,  # noqa: ARG002
        workspace_id: UUID | None = None,  # noqa: ARG002
        override: object = None,  # noqa: ARG002
        on_failover: object = None,  # noqa: ARG002
    ) -> RerankResponse:
        self.rerank_calls.append(request)
        if self._rerank_exc is not None:
            raise self._rerank_exc
        if self._rerank_response is not None:
            return self._rerank_response
        return RerankResponse(results=[], provider_id=None, model_id=None, unavailable=True)

    async def chat(  # noqa: PLR0913
        self,
        request: ChatRequest,
        *,
        role: str = "final_synthesizer",  # noqa: ARG002
        principal: object = None,  # noqa: ARG002
        workspace_id: UUID | None = None,  # noqa: ARG002
        override: object = None,  # noqa: ARG002
        on_failover: object = None,  # noqa: ARG002
    ) -> ChatResponse:
        self.chat_calls.append(request)
        return ChatResponse(
            text=self._chat_text,
            provider_id="mock_llm",
            model_id="mock-model",
            usage=TokenUsage(input_tokens=50, output_tokens=12),
            latency_ms=25,
            estimated_cost_usd=Decimal("0.000000"),
        )


async def _ensure_catalog_profile(
    session: AsyncSession,
    catalog: Any,
    *,
    space_key: str | None = None,
) -> tuple[EmbeddingProfile, EmbeddingProfileConfig]:
    cfg = (
        catalog.get_embedding_profile_by_space_key(space_key)
        if space_key is not None
        else catalog.default_embedding_profile()
    )
    assert cfg is not None
    existing = (
        await session.execute(
            select(EmbeddingProfile).where(EmbeddingProfile.space_key == cfg.space_key)
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing, cfg
    prof = EmbeddingProfile(
        provider_id=cfg.provider_id,
        model_id=cfg.model_id,
        dimensions=cfg.indexed_dims,
        normalization_mode=cfg.normalization_mode,
        space_key=cfg.space_key,
        is_active_default=cfg.is_active_default,
    )
    session.add(prof)
    await session.flush()
    return prof, cfg


async def _create_user_ws(
    session: AsyncSession,
    *,
    profile_id: UUID | None,
    reindex_required: bool = False,
) -> tuple[User, Workspace]:
    user = User(email=f"p14-{uuid4().hex}@example.com", password_hash="stub")  # noqa: S106
    session.add(user)
    await session.flush()
    ws = Workspace(
        owner_user_id=user.id,
        name=f"ws-{uuid4().hex[:8]}",
        is_demo=False,
        embedding_profile_id=profile_id,
        reindex_required=reindex_required,
    )
    session.add(ws)
    await session.flush()
    return user, ws


async def _insert_doc(  # noqa: PLR0913
    session: AsyncSession,
    *,
    workspace_id: UUID,
    filename: str,
    status: str = "ready",
    tags: list[str] | None = None,
    document_year: int | None = 2025,
    doc_type: str = "digital",
) -> Document:
    doc = Document(
        workspace_id=workspace_id,
        filename=filename,
        sanitized_filename=filename,
        content_sha256=uuid4().hex * 2,
        mime_type="application/pdf",
        doc_type=doc_type,
        size_bytes=2048,
        page_count=1,
        status=status,
        tags=tags or [],
        document_year=document_year,
        date_source="auto",
        original_storage_key=f"workspaces/{workspace_id}/{uuid4().hex}.pdf",
    )
    session.add(doc)
    await session.flush()
    return doc


async def _insert_chunk_with_vec(  # noqa: PLR0913
    session: AsyncSession,
    *,
    workspace_id: UUID,
    document_id: UUID,
    profile_id: UUID,
    dim: int,
    content: str,
    vec: list[float],
    chunk_index: int = 0,
    primary_page: int = 1,
    page_numbers: list[int] | None = None,
    tags: list[str] | None = None,
    document_year: int | None = 2025,
    section_heading: str | None = "Section",
    low_ocr_confidence: bool = False,
) -> DocumentChunk:
    norm = normalize_for_search(content)
    chunk = DocumentChunk(
        workspace_id=workspace_id,
        document_id=document_id,
        chunk_index=chunk_index,
        primary_page=primary_page,
        page_numbers=page_numbers or [primary_page],
        section_heading=section_heading,
        content=content,
        normalized_text=norm,
        token_count=max(1, len(content.split())),
        low_ocr_confidence=low_ocr_confidence,
        document_year=document_year,
        tags=tags or [],
    )
    session.add(chunk)
    await session.flush()
    await session.execute(
        text(
            """
            INSERT INTO chunk_embeddings
                (chunk_id, embedding_profile_id, workspace_id, embedding_dim, embedding)
            VALUES
                (:chunk_id, :profile_id, :workspace_id, :dim, CAST(:vec AS halfvec))
            """
        ),
        {
            "chunk_id": chunk.id,
            "profile_id": profile_id,
            "workspace_id": workspace_id,
            "dim": dim,
            "vec": serialize_halfvec_literal(vec, dim),
        },
    )
    return chunk


async def test_zero_cross_workspace_leakage_with_identical_content_and_vectors(
    db_engine: AsyncEngine,
) -> None:
    settings = _make_settings()
    catalog = load_catalog_service(settings)
    factory = create_session_factory(db_engine)
    ws_ids: list[UUID] = []
    user_ids: list[UUID] = []
    try:
        async with factory() as s, s.begin():
            prof, cfg = await _ensure_catalog_profile(s, catalog)
            u1, ws1 = await _create_user_ws(s, profile_id=prof.id)
            u2, ws2 = await _create_user_ws(s, profile_id=prof.id)
            ws_ids.extend([ws1.id, ws2.id])
            user_ids.extend([u1.id, u2.id])

            d1 = await _insert_doc(s, workspace_id=ws1.id, filename="shared.pdf", tags=["secret"])
            d2 = await _insert_doc(s, workspace_id=ws2.id, filename="shared.pdf", tags=["secret"])
            c1 = await _insert_chunk_with_vec(
                s,
                workspace_id=ws1.id,
                document_id=d1.id,
                profile_id=prof.id,
                dim=cfg.indexed_dims,
                content="BRPD-14 ERR_409_IDEMPOTENCY identical policy",
                vec=_unit_vec(cfg.indexed_dims, 0),
                tags=["secret"],
            )
            c2 = await _insert_chunk_with_vec(
                s,
                workspace_id=ws2.id,
                document_id=d2.id,
                profile_id=prof.id,
                dim=cfg.indexed_dims,
                content="BRPD-14 ERR_409_IDEMPOTENCY identical policy",
                vec=_unit_vec(cfg.indexed_dims, 0),
                tags=["secret"],
            )

        router = _MockModelRouter(embed_vec=_unit_vec(cfg.indexed_dims, 0))
        res1 = await hybrid_search(
            factory,
            "BRPD-14 ERR_409_IDEMPOTENCY",
            workspace_id=ws1.id,
            top_k=10,
            settings=settings,
            catalog=catalog,
            model_router=router,  # type: ignore[arg-type]
            filters=RetrievalFilters(tags=("secret",), document_year=2025),
        )
        assert [c.chunk_id for c in res1.chunks] == [c1.id]
        assert c2.id not in {c.chunk_id for c in res1.chunks}
    finally:
        async with factory() as s, s.begin():
            if ws_ids:
                await s.execute(
                    text("DELETE FROM workspaces WHERE id = ANY(:ids)"), {"ids": ws_ids}
                )
            if user_ids:
                await s.execute(text("DELETE FROM users WHERE id = ANY(:ids)"), {"ids": user_ids})


async def test_exact_codes_and_bengali_clause_rank_first_over_closer_vectors(
    db_engine: AsyncEngine,
) -> None:
    settings = _make_settings()
    catalog = load_catalog_service(settings)
    factory = create_session_factory(db_engine)
    ws_id: UUID | None = None
    user_id: UUID | None = None
    try:
        async with factory() as s, s.begin():
            prof, cfg = await _ensure_catalog_profile(s, catalog)
            user, ws = await _create_user_ws(s, profile_id=prof.id)
            ws_id, user_id = ws.id, user.id
            dim = cfg.indexed_dims

            doc_noise = await _insert_doc(s, workspace_id=ws.id, filename="noise.pdf")
            doc_brpd = await _insert_doc(s, workspace_id=ws.id, filename="brpd_14.pdf")
            doc_brpd_140 = await _insert_doc(s, workspace_id=ws.id, filename="brpd_140.pdf")
            doc_err = await _insert_doc(s, workspace_id=ws.id, filename="postmortem.pdf")
            doc_err_bad = await _insert_doc(s, workspace_id=ws.id, filename="wrong_code.pdf")
            doc_bn = await _insert_doc(s, workspace_id=ws.id, filename="bangla_notice.pdf")

            # Noise chunks have perfect vector similarity e_0; target chunks are orthogonal.
            await _insert_chunk_with_vec(
                s,
                workspace_id=ws.id,
                document_id=doc_noise.id,
                profile_id=prof.id,
                dim=dim,
                content="General unrelated overview about banking operations.",
                vec=_unit_vec(dim, 0),
            )
            c_brpd_140 = await _insert_chunk_with_vec(
                s,
                workspace_id=ws.id,
                document_id=doc_brpd_140.id,
                profile_id=prof.id,
                dim=dim,
                content="Reference to BRPD-140 unrelated annex.",
                vec=_tilted_vec(dim, 0.9, 1, 0.4),
            )
            c_brpd = await _insert_chunk_with_vec(
                s,
                workspace_id=ws.id,
                document_id=doc_brpd.id,
                profile_id=prof.id,
                dim=dim,
                content="Updated policy circular BRPD-14 sets Small Enterprise cap to BDT 75 lakh.",
                vec=_unit_vec(dim, 2),
            )
            await _insert_chunk_with_vec(
                s,
                workspace_id=ws.id,
                document_id=doc_err_bad.id,
                profile_id=prof.id,
                dim=dim,
                content="Saw ERRX409XIDEMPOTENCY during migration.",
                vec=_tilted_vec(dim, 0.95, 3, 0.3),
            )
            c_err = await _insert_chunk_with_vec(
                s,
                workspace_id=ws.id,
                document_id=doc_err.id,
                profile_id=prof.id,
                dim=dim,
                content="Root cause: ERR_409_IDEMPOTENCY triggered on duplicate checkout key.",
                vec=_unit_vec(dim, 4),
            )
            c_bn = await _insert_chunk_with_vec(
                s,
                workspace_id=ws.id,
                document_id=doc_bn.id,
                profile_id=prof.id,
                dim=dim,
                content="বাংলাদেশ ব্যাংক ধারা ১২ অনুযায়ী নারী উদ্যোক্তা ঋণ সীমা।",
                vec=_unit_vec(dim, 5),
            )
            doc_sec = await _insert_doc(s, workspace_id=ws.id, filename="contract.pdf")
            c_sec = await _insert_chunk_with_vec(
                s,
                workspace_id=ws.id,
                document_id=doc_sec.id,
                profile_id=prof.id,
                dim=dim,
                content="Liability cap is governed strictly by Section 12B of the MSA.",
                vec=_unit_vec(dim, 6),
            )

        router = _MockModelRouter(embed_vec=_unit_vec(dim, 0))
        res_brpd = await hybrid_search(
            factory,
            "What does BRPD-14 say about the cap?",
            workspace_id=ws.id,
            top_k=5,
            settings=settings,
            catalog=catalog,
            model_router=router,  # type: ignore[arg-type]
        )
        assert res_brpd.chunks[0].chunk_id == c_brpd.id
        assert c_brpd_140.id != res_brpd.chunks[0].chunk_id

        res_err = await hybrid_search(
            factory,
            "ERR_409_IDEMPOTENCY",
            workspace_id=ws.id,
            top_k=5,
            settings=settings,
            catalog=catalog,
            model_router=router,  # type: ignore[arg-type]
        )
        assert res_err.chunks[0].chunk_id == c_err.id

        res_sec = await hybrid_search(
            factory,
            "Section 12B",
            workspace_id=ws.id,
            top_k=5,
            settings=settings,
            catalog=catalog,
            model_router=router,  # type: ignore[arg-type]
        )
        assert res_sec.chunks[0].chunk_id == c_sec.id

        # ASCII query digit '12' matches stored Bengali 'ধারা ১২ 12' via normalize_for_search!
        res_bn = await hybrid_search(
            factory,
            "ধারা 12",
            workspace_id=ws.id,
            top_k=5,
            settings=settings,
            catalog=catalog,
            model_router=router,  # type: ignore[arg-type]
        )
        assert res_bn.chunks[0].chunk_id == c_bn.id

        # Punctuation-only query guard: zero SQL error, returns semantic-only cleanly.
        res_punct = await hybrid_search(
            factory,
            "??? !!! ---",
            workspace_id=ws.id,
            top_k=2,
            settings=settings,
            catalog=catalog,
            model_router=router,  # type: ignore[arg-type]
        )
        assert len(res_punct.chunks) >= 1
    finally:
        async with factory() as s, s.begin():
            if ws_id is not None:
                await s.execute(text("DELETE FROM workspaces WHERE id = :id"), {"id": ws_id})
            if user_id is not None:
                await s.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})


async def test_200_chunk_manual_plus_2_chunk_amendment_diversity_in_hybrid_search(
    db_engine: AsyncEngine,
) -> None:
    settings = _make_settings()
    catalog = load_catalog_service(settings)
    factory = create_session_factory(db_engine)
    ws_id: UUID | None = None
    user_id: UUID | None = None
    try:
        async with factory() as s, s.begin():
            prof, cfg = await _ensure_catalog_profile(s, catalog)
            user, ws = await _create_user_ws(s, profile_id=prof.id)
            ws_id, user_id = ws.id, user.id
            dim = cfg.indexed_dims

            big_doc = await _insert_doc(s, workspace_id=ws.id, filename="SME_Manual_200p.pdf")
            amend_doc = await _insert_doc(s, workspace_id=ws.id, filename="Amendment_2p.pdf")

            for idx in range(200):
                await _insert_chunk_with_vec(
                    s,
                    workspace_id=ws.id,
                    document_id=big_doc.id,
                    profile_id=prof.id,
                    dim=dim,
                    chunk_index=idx,
                    primary_page=idx + 1,
                    content=f"Manual section {idx}: standard legacy collateral rule.",
                    vec=_tilted_vec(dim, 1.0, (idx % (dim - 1)) + 1, 0.01 + idx * 0.0005),
                )

            amend_1 = await _insert_chunk_with_vec(
                s,
                workspace_id=ws.id,
                document_id=amend_doc.id,
                profile_id=prof.id,
                dim=dim,
                chunk_index=0,
                primary_page=1,
                content="Amendment circular: collateral waiver raised to BDT 25 lakh.",
                vec=_unit_vec(dim, 10),
            )
            amend_2 = await _insert_chunk_with_vec(
                s,
                workspace_id=ws.id,
                document_id=amend_doc.id,
                profile_id=prof.id,
                dim=dim,
                chunk_index=1,
                primary_page=2,
                content="Amendment effective immediately superseding legacy manual collateral.",
                vec=_unit_vec(dim, 11),
            )

        router = _MockModelRouter(embed_vec=_unit_vec(dim, 0))
        res = await hybrid_search(
            factory,
            "amendment collateral waiver",
            workspace_id=ws.id,
            top_k=6,
            settings=settings,
            catalog=catalog,
            model_router=router,  # type: ignore[arg-type]
            hybrid_config=HybridSearchConfig(semantic_top_k=210, fts_top_k=50, exact_top_k=20),
            fusion_config=FusionConfig(max_per_document=2, rerank_enabled=False),
        )
        assert len(res.chunks) == 6
        assert res.diversity_relaxed is True
        returned_ids = {c.chunk_id for c in res.chunks}
        assert amend_1.id in returned_ids
        assert amend_2.id in returned_ids
    finally:
        async with factory() as s, s.begin():
            if ws_id is not None:
                await s.execute(text("DELETE FROM workspaces WHERE id = :id"), {"id": ws_id})
            if user_id is not None:
                await s.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})


async def test_reindex_required_and_demo_profile_resolution_rules(
    db_engine: AsyncEngine,
) -> None:
    settings = _make_settings()
    catalog = load_catalog_service(settings)
    factory = create_session_factory(db_engine)
    ws_ids: list[UUID] = []
    user_ids: list[UUID] = []
    created_demo = False
    try:
        alt_profiles = [
            p
            for p in catalog.provider_catalog.embedding_profiles
            if p.enabled and p.space_key != catalog.default_embedding_profile().space_key
        ]
        assert alt_profiles, "Expected at least two enabled embedding profiles in catalog."
        async with factory() as s, s.begin():
            prof_default, cfg_default = await _ensure_catalog_profile(s, catalog)
            prof_alt, _ = await _ensure_catalog_profile(
                s, catalog, space_key=alt_profiles[0].space_key
            )
            user, ws_flagged = await _create_user_ws(
                s, profile_id=prof_default.id, reindex_required=True
            )
            _, ws_personal = await _create_user_ws(
                s, profile_id=prof_default.id, reindex_required=False
            )
            ws_ids.extend([ws_flagged.id, ws_personal.id])
            user_ids.append(user.id)

            # Set personal RoutingConfig(embedding) to alt profile.
            s.add(
                RoutingConfig(
                    owner_user_id=user.id,
                    owner_session_id=None,
                    role="embedding",
                    provider_id=prof_alt.provider_id,
                    model_id=prof_alt.model_id,
                )
            )

            existing_demo = (
                await s.execute(select(Workspace).where(Workspace.is_demo.is_(True)))
            ).scalar_one_or_none()
            if existing_demo is None:
                demo_ws = Workspace(
                    owner_user_id=None,
                    owner_session_id=None,
                    name="Test Demo",
                    is_demo=True,
                    embedding_profile_id=prof_default.id,
                    reindex_required=False,
                )
                s.add(demo_ws)
                await s.flush()
                demo_ws_id = demo_ws.id
                created_demo = True
            else:
                demo_ws_id = existing_demo.id

        principal = Principal(
            session_id=uuid4(),
            user_id=user.id,
            email=user.email,
            is_anonymous=False,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        router = _MockModelRouter(embed_vec=_unit_vec(cfg_default.indexed_dims, 0))

        # (a) workspace.reindex_required=True fails fast.
        with pytest.raises(ReindexRequiredError):
            await hybrid_search(
                factory,
                "policy",
                workspace_id=ws_flagged.id,
                top_k=5,
                settings=settings,
                catalog=catalog,
                model_router=router,  # type: ignore[arg-type]
            )

        # (b) Explicit mismatched embedding_profile_id fails fast on ANY workspace incl. Demo.
        with pytest.raises(ReindexRequiredError):
            await hybrid_search(
                factory,
                "policy",
                workspace_id=demo_ws_id,
                top_k=5,
                settings=settings,
                catalog=catalog,
                model_router=router,  # type: ignore[arg-type]
                embedding_profile_id=prof_alt.id,
            )

        # (c) Non-Demo workspace caller with mismatched RoutingConfig(embedding) fails fast.
        with pytest.raises(ReindexRequiredError):
            await hybrid_search(
                factory,
                "policy",
                workspace_id=ws_personal.id,
                top_k=5,
                settings=settings,
                catalog=catalog,
                model_router=router,  # type: ignore[arg-type]
                principal=principal,
            )

        # (d) Demo workspace WITHOUT explicit profile override ignores caller's personal routing!
        demo_res = await hybrid_search(
            factory,
            "policy",
            workspace_id=demo_ws_id,
            top_k=5,
            settings=settings,
            catalog=catalog,
            model_router=router,  # type: ignore[arg-type]
            principal=principal,
        )
        assert demo_res.rerank_used is False
    finally:
        async with factory() as s, s.begin():
            if created_demo:
                await s.execute(text("DELETE FROM workspaces WHERE is_demo = true"))
            if ws_ids:
                await s.execute(
                    text("DELETE FROM workspaces WHERE id = ANY(:ids)"), {"ids": ws_ids}
                )
            if user_ids:
                await s.execute(text("DELETE FROM users WHERE id = ANY(:ids)"), {"ids": user_ids})


async def test_iterative_scan_set_local_executes_inside_tx_and_rerank_degrades(
    db_engine: AsyncEngine,
) -> None:
    settings = _make_settings()
    catalog = load_catalog_service(settings)
    factory = create_session_factory(db_engine)
    recorded_sql: list[str] = []

    def _capture_sql(*args: Any) -> None:
        recorded_sql.append(str(args[2]))

    event.listen(db_engine.sync_engine, "before_cursor_execute", _capture_sql)
    ws_id: UUID | None = None
    user_id: UUID | None = None
    try:
        async with factory() as s, s.begin():
            prof, cfg = await _ensure_catalog_profile(s, catalog)
            user, ws = await _create_user_ws(s, profile_id=prof.id)
            ws_id, user_id = ws.id, user.id
            dim = cfg.indexed_dims
            d1 = await _insert_doc(s, workspace_id=ws.id, filename="a.pdf")
            d2 = await _insert_doc(s, workspace_id=ws.id, filename="b.pdf")
            c1 = await _insert_chunk_with_vec(
                s,
                workspace_id=ws.id,
                document_id=d1.id,
                profile_id=prof.id,
                dim=dim,
                content="BRPD-14 rate circular",
                vec=_unit_vec(dim, 1),
            )
            c2 = await _insert_chunk_with_vec(
                s,
                workspace_id=ws.id,
                document_id=d2.id,
                profile_id=prof.id,
                dim=dim,
                content="General overview",
                vec=_unit_vec(dim, 0),
            )

        recorded_sql.clear()
        router_ok = _MockModelRouter(embed_vec=_unit_vec(dim, 0))
        baseline = await hybrid_search(
            factory,
            "BRPD-14",
            workspace_id=ws.id,
            top_k=2,
            settings=settings,
            catalog=catalog,
            model_router=router_ok,  # type: ignore[arg-type]
            fusion_config=FusionConfig(rerank_enabled=False),
        )
        assert any("SET LOCAL hnsw.iterative_scan = 'relaxed_order'" in q for q in recorded_sql)
        assert any("SET LOCAL hnsw.max_scan_tuples = 12345" in q for q in recorded_sql)

        router_429 = _MockModelRouter(
            embed_vec=_unit_vec(dim, 0),
            rerank_exc=AllProvidersRateLimitedError(retry_after_seconds=60),
        )
        degraded = await hybrid_search(
            factory,
            "BRPD-14",
            workspace_id=ws.id,
            top_k=2,
            settings=settings,
            catalog=catalog,
            model_router=router_429,  # type: ignore[arg-type]
            fusion_config=FusionConfig(rerank_enabled=True),
        )
        assert degraded.rerank_degraded is True
        assert [c.chunk_id for c in degraded.chunks] == [c.chunk_id for c in baseline.chunks]
        assert degraded.chunks[0].chunk_id == c1.id
        assert degraded.chunks[1].chunk_id == c2.id
    finally:
        event.remove(db_engine.sync_engine, "before_cursor_execute", _capture_sql)
        async with factory() as s, s.begin():
            if ws_id is not None:
                await s.execute(text("DELETE FROM workspaces WHERE id = :id"), {"id": ws_id})
            if user_id is not None:
                await s.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})


@pytest.mark.parametrize("dim", list(DEFAULT_INDEXED_EMBEDDING_DIMS))
async def test_explain_uses_partial_hnsw_index_with_searchable_doc_filter(
    db_session: AsyncSession,
    dim: int,
) -> None:
    async with db_session.begin():
        await db_session.execute(text("SET LOCAL enable_seqscan = off"))
        await db_session.execute(text("SET LOCAL enable_sort = off"))
        await db_session.execute(text("SET LOCAL hnsw.iterative_scan = 'relaxed_order'"))
        await db_session.execute(text("SET LOCAL hnsw.max_scan_tuples = 20000"))

        knn_sql = build_chunk_embedding_knn_sql(
            embedding_dim=dim,
            only_searchable_documents=True,
            document_ids=[uuid4()],
            tags=["2025"],
            document_year=2025,
        )
        raw_plan = await db_session.scalar(
            text(f"EXPLAIN (FORMAT JSON) {knn_sql.text}"),
            {
                "query_embedding": serialize_halfvec_literal(_unit_vec(dim, 0), dim),
                "workspace_id": uuid4(),
                "embedding_profile_id": uuid4(),
                "document_ids": [uuid4()],
                "tags": ["2025"],
                "document_year": 2025,
                "limit": 6,
            },
        )
        plan_doc = json.loads(raw_plan) if isinstance(raw_plan, str) else raw_plan
        index_names = _collect_index_names(plan_doc[0]["Plan"])
        assert f"ix_chunk_embeddings_hnsw_{dim}" in index_names
        await db_session.rollback()


async def test_failed_and_cancelled_docs_never_steal_semantic_top_k_slots_and_baseline_isolation(
    db_engine: AsyncEngine,
) -> None:
    settings = _make_settings()
    catalog = load_catalog_service(settings)
    factory = create_session_factory(db_engine)
    recorded_sql: list[str] = []

    def _capture_sql(*args: Any) -> None:
        recorded_sql.append(str(args[2]))

    event.listen(db_engine.sync_engine, "before_cursor_execute", _capture_sql)
    ws_id: UUID | None = None
    user_id: UUID | None = None
    try:
        async with factory() as s, s.begin():
            prof, cfg = await _ensure_catalog_profile(s, catalog)
            user, ws = await _create_user_ws(s, profile_id=prof.id)
            ws_id, user_id = ws.id, user.id
            dim = cfg.indexed_dims

            d_failed = await _insert_doc(s, workspace_id=ws.id, filename="bad.pdf", status="failed")
            d_cancelled = await _insert_doc(
                s, workspace_id=ws.id, filename="stop.pdf", status="cancelled"
            )
            d_ready_a = await _insert_doc(s, workspace_id=ws.id, filename="a.pdf", status="ready")
            d_ready_b = await _insert_doc(s, workspace_id=ws.id, filename="b.pdf", status="ready")

            # failed/cancelled hold PERFECT vectors e_0; ready docs hold slightly tilted vectors.
            await _insert_chunk_with_vec(
                s,
                workspace_id=ws.id,
                document_id=d_failed.id,
                profile_id=prof.id,
                dim=dim,
                content="Stale failed doc chunk",
                vec=_unit_vec(dim, 0),
            )
            await _insert_chunk_with_vec(
                s,
                workspace_id=ws.id,
                document_id=d_cancelled.id,
                profile_id=prof.id,
                dim=dim,
                content="Stale cancelled doc chunk",
                vec=_unit_vec(dim, 0),
            )
            # Top 3 valid chunks belong to d_ready_a (verifies baseline applies no diversity cap).
            valid_a = [
                await _insert_chunk_with_vec(
                    s,
                    workspace_id=ws.id,
                    document_id=d_ready_a.id,
                    profile_id=prof.id,
                    dim=dim,
                    chunk_index=i,
                    content=f"Valid chunk {i}",
                    vec=_tilted_vec(dim, 1.0, i + 1, 0.05 + i * 0.02),
                )
                for i in range(3)
            ]
            # d_ready_b has exact code BRPD-14 with orthogonal vector — baseline must miss it.
            await _insert_chunk_with_vec(
                s,
                workspace_id=ws.id,
                document_id=d_ready_b.id,
                profile_id=prof.id,
                dim=dim,
                content="BRPD-14 exact code circular",
                vec=_unit_vec(dim, 99),
            )

        recorded_sql.clear()
        router = _MockModelRouter(embed_vec=_unit_vec(dim, 0))
        chunks, _, _ = await vector_only_search(
            factory,
            "BRPD-14",
            workspace_id=ws.id,
            top_k=3,
            settings=settings,
            catalog=catalog,
            model_router=router,  # type: ignore[arg-type]
        )
        # All 3 slots filled by valid_a (no failed/cancelled theft, no diversity cap).
        assert [c.chunk_id for c in chunks] == [c.id for c in valid_a]
        assert not any("websearch_to_tsquery" in q or "word_similarity" in q for q in recorded_sql)

        recorded_sql.clear()
        baseline = BasicVectorBaselinePipeline(
            session_factory=factory,
            settings=settings,
            catalog=catalog,
            model_router=router,  # type: ignore[arg-type]
        )
        result = await baseline.run(
            "BRPD-14",
            PipelineContext(workspace_id=ws.id, top_k=3),
            ListTraceCollector(),
        )
        assert result.pipeline_mode == "basic_baseline"
        assert [c.chunk_id for c in result.retrieved_chunks] == [c.id for c in valid_a]
        assert len(router.chat_calls) == 1
        assert router.rerank_calls == []
        assert not any("websearch_to_tsquery" in q or "word_similarity" in q for q in recorded_sql)
    finally:
        event.remove(db_engine.sync_engine, "before_cursor_execute", _capture_sql)
        async with factory() as s, s.begin():
            if ws_id is not None:
                await s.execute(text("DELETE FROM workspaces WHERE id = :id"), {"id": ws_id})
            if user_id is not None:
                await s.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})
