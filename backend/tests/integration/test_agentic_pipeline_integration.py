from __future__ import annotations

import base64
import json
import os
import re
import secrets
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import pytest
from sqlalchemy import select, text

from provena.core.config import Settings
from provena.core.errors import ReindexRequiredError
from provena.core.normalization import normalize_for_search
from provena.db.models import (
    Document,
    DocumentChunk,
    DocumentRelation,
    EmbeddingProfile,
    User,
    Workspace,
)
from provena.db.session import create_session_factory, serialize_halfvec_literal
from provena.providers.adapters.base import (
    ChatRequest,
    ChatResponse,
    EmbeddingRequest,
    EmbeddingResponse,
    RerankResponse,
    TokenUsage,
)
from provena.providers.catalog import load_catalog_service
from provena.retrieval.contracts import ListTraceCollector, PipelineContext
from provena.retrieval.hybrid import RetrievalFilters
from provena.retrieval.pipelines import ProvenaAgenticPipeline

if TYPE_CHECKING:
    from pathlib import Path

    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration


def _make_settings(tmp_path: Path) -> Settings:
    kek = base64.b64encode(secrets.token_bytes(32)).decode("ascii")
    env = {
        "APP_ENV": "test",
        "PUBLIC_FRONTEND_ORIGIN": "http://localhost:3000",
        "PUBLIC_BACKEND_ORIGIN": "http://localhost:8000",
        "DATABASE_URL": os.environ["DATABASE_URL_DIRECT"],
        "DATABASE_URL_DIRECT": os.environ["DATABASE_URL_DIRECT"],
        "DB_POOL_MODE": "direct",
        "DB_SSL_MODE": "disable",
        "BYOK_KEK_KEYS": json.dumps({"v1": kek}),
        "BYOK_ACTIVE_KEK_VERSION": "v1",
        "BYOK_FINGERPRINT_KEY": secrets.token_hex(32),
        "ASSET_URL_SIGNING_KEY": secrets.token_hex(32),
        "STORAGE_BACKEND": "local",
        "UPLOAD_STRATEGY": "direct_backend",
        "AUTH_TRANSPORT": "cookie",
        "COOKIE_SECURE": "false",
        "LOCAL_STORAGE_PATH": str(tmp_path / "storage"),
    }
    return Settings(**env)  # type: ignore[arg-type]


def _basis_vec(dim: int, slot: int) -> list[float]:
    vec = [0.0] * dim
    vec[slot % dim] = 1.0
    return vec


class _IntegrationFakeRouter:
    def __init__(self, responses: list[ChatResponse], query_vec: list[float]) -> None:
        self._responses = list(responses)
        self._query_vec = query_vec

    async def embed(self, request: EmbeddingRequest, **kwargs: Any) -> EmbeddingResponse:  # noqa: ARG002
        return EmbeddingResponse(
            vectors=[list(self._query_vec) for _ in request.texts],
            dimensions=len(self._query_vec),
            provider_id="mock",
            model_id="mock-embed",
            space_key=request.profile.space_key,
            usage=TokenUsage(input_tokens=5, output_tokens=0),
        )

    async def rerank(self, *args: Any, **kwargs: Any) -> RerankResponse:  # noqa: ARG002
        return RerankResponse(results=[], provider_id=None, model_id=None, unavailable=True)

    async def chat(self, request: ChatRequest, **kwargs: Any) -> ChatResponse:  # noqa: ARG002
        if not self._responses:
            msg = "No scripted chat response left."
            raise AssertionError(msg)
        resp = self._responses.pop(0)
        # Dynamically bind conflict pair keys to the real 2023 Policy & 2025 Circular ids.
        if (
            isinstance(resp.parsed_json, dict)
            and "conflicts" in resp.parsed_json
            and request.messages
        ):
            user_txt = request.messages[-1].content
            m_2023 = re.search(r'id="(c\d+)"\s+file="SME_Loan_Policy_2023\.pdf"', user_txt)
            m_2025 = re.search(r'id="(c\d+)"\s+file="BRPD_Circular_14_2025\.pdf"', user_txt)
            if m_2023 and m_2025:
                payload = dict(resp.parsed_json)
                payload["conflicts"] = [
                    {
                        **payload["conflicts"][0],
                        "doc_a_key": m_2023.group(1),
                        "doc_b_key": m_2025.group(1),
                    }
                ]
                return ChatResponse(
                    text=json.dumps(payload),
                    parsed_json=payload,
                    provider_id=resp.provider_id,
                    model_id=resp.model_id,
                    usage=resp.usage,
                    latency_ms=resp.latency_ms,
                    estimated_cost_usd=resp.estimated_cost_usd,
                )
        return resp


def _resp(payload: dict[str, Any]) -> ChatResponse:
    return ChatResponse(
        text=json.dumps(payload),
        parsed_json=payload,
        provider_id="mock",
        model_id="mock-chat",
        usage=TokenUsage(input_tokens=40, output_tokens=20),
        latency_ms=8,
        estimated_cost_usd=Decimal("0.000000"),
    )


async def _seed_p15_workspace(  # noqa: PLR0913
    session_factory: Any,
    *,
    profile_cfg: Any,
    dim: int,
    user_id: Any,
    ws_id: Any,
    reindex_ws_id: Any,
    doc_ids: tuple[Any, Any, Any],
    chunk_ids: tuple[Any, Any, Any],
) -> None:
    doc_2023_id, doc_annex_id, doc_2025_id = doc_ids
    chunk_2023_id, chunk_annex_id, chunk_2025_id = chunk_ids
    async with session_factory() as db, db.begin():
        existing_prof = (
            await db.execute(
                select(EmbeddingProfile).where(EmbeddingProfile.space_key == profile_cfg.space_key)
            )
        ).scalar_one_or_none()
        if existing_prof is None:
            profile = EmbeddingProfile(
                id=uuid4(),
                provider_id=profile_cfg.provider_id,
                model_id=profile_cfg.model_id,
                dimensions=dim,
                normalization_mode=profile_cfg.normalization_mode,
                space_key=profile_cfg.space_key,
                is_active_default=False,
            )
            db.add(profile)
            await db.flush()
            profile_id = profile.id
        else:
            profile_id = existing_prof.id

        db.add(
            User(
                id=user_id,
                email=f"p15_{uuid4().hex[:8]}@example.test",
                password_hash="test-hash-placeholder",  # noqa: S106
            )
        )
        await db.flush()
        db.add_all(
            [
                Workspace(
                    id=ws_id,
                    owner_user_id=user_id,
                    name="P15 Test WS",
                    is_demo=False,
                    embedding_profile_id=profile_id,
                    reindex_required=False,
                ),
                Workspace(
                    id=reindex_ws_id,
                    owner_user_id=user_id,
                    name="P15 Reindex WS",
                    is_demo=False,
                    embedding_profile_id=profile_id,
                    reindex_required=True,
                ),
            ]
        )
        await db.flush()

        db.add_all(
            [
                Document(
                    id=doc_2023_id,
                    workspace_id=ws_id,
                    filename="SME_Loan_Policy_2023.pdf",
                    sanitized_filename="SME_Loan_Policy_2023.pdf",
                    content_sha256=uuid4().hex * 2,
                    mime_type="application/pdf",
                    doc_type="digital",
                    size_bytes=100,
                    page_count=1,
                    status="ready",
                    tags=["2023"],
                    document_date=date(2023, 3, 15),
                    document_year=2023,
                    original_storage_key=f"workspaces/{ws_id}/d1.pdf",
                ),
                Document(
                    id=doc_annex_id,
                    workspace_id=ws_id,
                    filename="Annexure_B_Rates_2024.pdf",
                    sanitized_filename="Annexure_B_Rates_2024.pdf",
                    content_sha256=uuid4().hex * 2,
                    mime_type="application/pdf",
                    doc_type="scanned",
                    size_bytes=100,
                    page_count=1,
                    status="ready",
                    tags=["annexure-b", "2024"],
                    document_date=date(2024, 1, 10),
                    document_year=2024,
                    original_storage_key=f"workspaces/{ws_id}/d2.pdf",
                ),
                Document(
                    id=doc_2025_id,
                    workspace_id=ws_id,
                    filename="BRPD_Circular_14_2025.pdf",
                    sanitized_filename="BRPD_Circular_14_2025.pdf",
                    content_sha256=uuid4().hex * 2,
                    mime_type="application/pdf",
                    doc_type="digital",
                    size_bytes=100,
                    page_count=1,
                    status="ready",
                    tags=["brpd-14", "2025"],
                    document_date=date(2025, 2, 1),
                    document_year=2025,
                    original_storage_key=f"workspaces/{ws_id}/d3.pdf",
                ),
            ]
        )
        await db.flush()
        db.add(
            DocumentRelation(
                workspace_id=ws_id,
                source_document_id=doc_2025_id,
                target_document_id=doc_2023_id,
                relation_type="supersedes",
                created_by="user",
            )
        )
        text_1 = "POL-SME-2023 ceiling is BDT 50 lakh. See Annexure-B for rates and BRPD-14."
        text_2 = "Annexure-B Small Enterprise standard rate is 11.50% p.a."
        text_3 = "BRPD-14 supersedes POL-SME-2023: revised ceiling is BDT 75 lakh."
        db.add_all(
            [
                DocumentChunk(
                    id=chunk_2023_id,
                    workspace_id=ws_id,
                    document_id=doc_2023_id,
                    chunk_index=0,
                    primary_page=1,
                    page_numbers=[1],
                    content=text_1,
                    normalized_text=normalize_for_search(text_1),
                    token_count=20,
                    low_ocr_confidence=False,
                    document_year=2023,
                    tags=["2023"],
                ),
                DocumentChunk(
                    id=chunk_annex_id,
                    workspace_id=ws_id,
                    document_id=doc_annex_id,
                    chunk_index=0,
                    primary_page=1,
                    page_numbers=[1, 2],
                    content=text_2,
                    normalized_text=normalize_for_search(text_2),
                    token_count=16,
                    low_ocr_confidence=True,
                    document_year=2024,
                    tags=["annexure-b", "2024"],
                ),
                DocumentChunk(
                    id=chunk_2025_id,
                    workspace_id=ws_id,
                    document_id=doc_2025_id,
                    chunk_index=0,
                    primary_page=1,
                    page_numbers=[1],
                    content=text_3,
                    normalized_text=normalize_for_search(text_3),
                    token_count=18,
                    low_ocr_confidence=False,
                    document_year=2025,
                    tags=["brpd-14", "2025"],
                ),
            ]
        )
        await db.flush()
        insert_sql = text(
            "INSERT INTO chunk_embeddings "
            "(chunk_id, embedding_profile_id, workspace_id, embedding_dim, embedding) "
            "VALUES (:cid, :pid, :wsid, :dim, CAST(:vec AS halfvec))"
        )
        for cid, slot in ((chunk_2023_id, 0), (chunk_annex_id, 5), (chunk_2025_id, 6)):
            await db.execute(
                insert_sql,
                {
                    "cid": cid,
                    "pid": profile_id,
                    "wsid": ws_id,
                    "dim": dim,
                    "vec": serialize_halfvec_literal(_basis_vec(dim, slot), dim),
                },
            )


async def test_agentic_pipeline_live_postgres_multihop_supersedes_and_scope(
    db_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    settings = _make_settings(tmp_path)
    catalog = load_catalog_service(settings)
    profile_cfg = catalog.provider_catalog.embedding_profiles[0]
    dim = profile_cfg.indexed_dims
    session_factory = create_session_factory(db_engine)

    user_id, ws_id, reindex_ws_id = uuid4(), uuid4(), uuid4()
    doc_2023_id, doc_annex_id, doc_2025_id = uuid4(), uuid4(), uuid4()
    chunk_2023_id, chunk_annex_id, chunk_2025_id = uuid4(), uuid4(), uuid4()

    await _seed_p15_workspace(
        session_factory,
        profile_cfg=profile_cfg,
        dim=dim,
        user_id=user_id,
        ws_id=ws_id,
        reindex_ws_id=reindex_ws_id,
        doc_ids=(doc_2023_id, doc_annex_id, doc_2025_id),
        chunk_ids=(chunk_2023_id, chunk_annex_id, chunk_2025_id),
    )

    try:
        # 1. Full 3-doc workspace: Hop-1 pulls 2023 policy, Hop-2 discovers Annexure-B & BRPD-14
        router = _IntegrationFakeRouter(
            [
                _resp(
                    {
                        "query_class": "multi_doc_cross_check",
                        "resolved_query": "POL-SME-2023 ceiling and updates",
                        "rationale": "",
                    }
                ),
                _resp({"sub_queries": ["POL-SME-2023 ceiling"]}),
                _resp(
                    {
                        "verdict": "supported",
                        "supported_sub_questions": ["POL-SME-2023 ceiling"],
                        "unsupported_sub_questions": [],
                        "rationale": "Found.",
                    }
                ),
                _resp(
                    {
                        "conflicts": [
                            {
                                "has_difference": True,
                                "topic": "Ceiling",
                                "doc_a_key": "c1",
                                "doc_b_key": "c2",
                                "doc_a_claim": "BDT 50 lakh",
                                "doc_b_claim": "BDT 75 lakh",
                            }
                        ]
                    }
                ),
                _resp(
                    {
                        "content_markdown": (
                            "Updated ceiling is BDT 75 lakh [[c2]] superseding BDT 50 lakh [[c1]]."
                        ),
                        "abstained": False,
                        "inferred": False,
                        "citations": [],
                    }
                ),
            ],
            query_vec=_basis_vec(dim, 0),
        )
        pipeline = ProvenaAgenticPipeline(
            session_factory=session_factory,
            settings=settings,
            catalog=catalog,
            model_router=router,  # type: ignore[arg-type]
        )
        res = await pipeline.run(
            "What is the POL-SME-2023 ceiling and updates?",
            PipelineContext(workspace_id=ws_id, top_k=1, max_hops=2),
            ListTraceCollector(),
        )
        assert res.conflict_status == "update_detected"
        assert {c.document_id for c in res.citations}.issubset(
            {doc_2023_id, doc_annex_id, doc_2025_id}
        )
        assert {c.chunk_id for c in res.citations}.issubset(
            {chunk_2023_id, chunk_annex_id, chunk_2025_id}
        )
        assert res.cross_checked_doc_count >= 2

        # 2. Explicit document scope blocks Hop-2 from pulling out-of-scope docs
        scoped_router = _IntegrationFakeRouter(
            [
                _resp(
                    {
                        "query_class": "single_fact",
                        "resolved_query": "POL-SME-2023 ceiling",
                        "rationale": "",
                    }
                ),
                _resp(
                    {
                        "verdict": "supported",
                        "supported_sub_questions": ["POL-SME-2023 ceiling"],
                        "unsupported_sub_questions": [],
                        "rationale": "Found.",
                    }
                ),
                _resp(
                    {
                        "content_markdown": "Ceiling is BDT 50 lakh [[c1]].",
                        "abstained": False,
                        "inferred": False,
                        "citations": [],
                    }
                ),
            ],
            query_vec=_basis_vec(dim, 0),
        )
        scoped_pipeline = ProvenaAgenticPipeline(
            session_factory=session_factory,
            settings=settings,
            catalog=catalog,
            model_router=scoped_router,  # type: ignore[arg-type]
        )
        scoped_res = await scoped_pipeline.run(
            "POL-SME-2023 ceiling",
            PipelineContext(
                workspace_id=ws_id,
                top_k=3,
                filters=RetrievalFilters(document_ids=(doc_2023_id,)),
            ),
            ListTraceCollector(),
        )
        assert {c.document_id for c in scoped_res.retrieved_chunks} == {doc_2023_id}

        # 3. REINDEX_REQUIRED propagates cleanly
        reindex_router = _IntegrationFakeRouter(
            [
                _resp(
                    {
                        "query_class": "single_fact",
                        "resolved_query": "test query",
                        "rationale": "",
                    }
                ),
            ],
            query_vec=_basis_vec(dim, 0),
        )
        reindex_pipeline = ProvenaAgenticPipeline(
            session_factory=session_factory,
            settings=settings,
            catalog=catalog,
            model_router=reindex_router,  # type: ignore[arg-type]
        )
        with pytest.raises(ReindexRequiredError):
            await reindex_pipeline.run(
                "test query",
                PipelineContext(workspace_id=reindex_ws_id),
                ListTraceCollector(),
            )
    finally:
        async with session_factory() as db, db.begin():
            ws_obj = await db.get(Workspace, ws_id)
            if ws_obj is not None:
                await db.delete(ws_obj)
            rws_obj = await db.get(Workspace, reindex_ws_id)
            if rws_obj is not None:
                await db.delete(rws_obj)
            u_obj = await db.get(User, user_id)
            if u_obj is not None:
                await db.delete(u_obj)
