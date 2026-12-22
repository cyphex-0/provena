from __future__ import annotations

import json
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from provena.db.dsn import get_db_ssl_mode_from_env
from provena.db.models import (
    Document,
    DocumentChunk,
    DocumentRelation,
    EmbeddingProfile,
    FallbackPriority,
    ProviderCredential,
    RoutingConfig,
    User,
    UserSession,
    Workspace,
)
from provena.db.session import (
    build_chunk_embedding_knn_sql,
    create_db_engine,
    create_session_factory,
    query_chunk_embeddings,
    run_with_iterative_scan,
    serialize_halfvec_literal,
)
from tests.integration.conftest import resolve_test_database_url

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

pytestmark = pytest.mark.integration

EXPECTED_27_TABLES = frozenset(
    {
        "users",
        "user_sessions",
        "workspaces",
        "embedding_profiles",
        "documents",
        "document_relations",
        "document_pages",
        "document_assets",
        "document_chunks",
        "chunk_embeddings",
        "conversations",
        "messages",
        "message_citations",
        "trace_steps",
        "provider_credentials",
        "routing_configs",
        "fallback_priorities",
        "provider_cooldowns",
        "provider_usage_events",
        "eval_datasets",
        "eval_cases",
        "eval_runs",
        "eval_results",
        "background_jobs",
        "quota_usage_daily",
        "demo_response_cache",
        "demo_rate_limit_buckets",
    }
)


def _unit_vec(dim: int, hot_index: int) -> list[float]:
    vec = [0.0] * dim
    vec[hot_index % dim] = 1.0
    return vec


def _collect_index_names(plan_node: dict[str, Any]) -> set[str]:
    found: set[str] = set()
    idx = plan_node.get("Index Name")
    if isinstance(idx, str):
        found.add(idx)
    for child in plan_node.get("Plans", []):
        if isinstance(child, dict):
            found |= _collect_index_names(child)
    return found


async def _seed_user_and_workspace(
    session: AsyncSession,
    *,
    profile_id: Any | None = None,
) -> tuple[User, Workspace]:
    user = User(
        email=f"test-{uuid4().hex}@example.com",
        password_hash="argon2id-stub",  # noqa: S106
    )
    session.add(user)
    await session.flush()

    workspace = Workspace(
        owner_user_id=user.id,
        name=f"ws-{uuid4().hex[:8]}",
        is_demo=False,
        embedding_profile_id=profile_id,
    )
    session.add(workspace)
    await session.flush()
    return user, workspace


async def _seed_profile(session: AsyncSession, dim: int) -> EmbeddingProfile:
    profile = EmbeddingProfile(
        provider_id="test_provider",
        model_id=f"test-embed-{dim}",
        dimensions=dim,
        normalization_mode="native",
        space_key=f"test_space_{dim}_{uuid4().hex}",
        is_active_default=False,
    )
    session.add(profile)
    await session.flush()
    return profile


async def _seed_document_and_chunk(  # noqa: PLR0913 — test helper with defaults
    session: AsyncSession,
    *,
    workspace_id: Any,
    filename: str = "BRPD_Circular_14_2025.pdf",
    normalized_text: str = "BRPD-14 rate ERR_409_IDEMPOTENCY বাংলা circular",
    tags: list[str] | None = None,
    document_year: int | None = 2025,
    status: str = "ready",
    content_sha256: str | None = None,
) -> tuple[Document, DocumentChunk]:
    doc = Document(
        workspace_id=workspace_id,
        filename=filename,
        sanitized_filename=filename,
        content_sha256=content_sha256 or uuid4().hex * 2,
        mime_type="application/pdf",
        doc_type="digital",
        size_bytes=1024,
        page_count=1,
        status=status,
        tags=tags or [],
        document_year=document_year,
        date_source="auto",
        original_storage_key=f"workspaces/{workspace_id}/{uuid4().hex}.pdf",
    )
    session.add(doc)
    await session.flush()

    chunk = DocumentChunk(
        workspace_id=workspace_id,
        document_id=doc.id,
        chunk_index=0,
        primary_page=1,
        page_numbers=[1],
        content=normalized_text,
        normalized_text=normalized_text,
        token_count=12,
        low_ocr_confidence=False,
        document_year=document_year,
        tags=tags or [],
    )
    session.add(chunk)
    await session.flush()
    return doc, chunk


async def test_all_27_tables_and_extensions_exist(db_session: AsyncSession) -> None:
    rows = await db_session.execute(
        text(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'public'
              AND table_type = 'BASE TABLE'
              AND table_name <> 'alembic_version'
            """
        )
    )
    tables = frozenset(row[0] for row in rows)
    assert tables == EXPECTED_27_TABLES

    ext_rows = await db_session.execute(
        text(
            """
            SELECT extname, extversion
            FROM pg_extension
            WHERE extname IN ('vector', 'pg_trgm', 'citext')
            """
        )
    )
    exts = {row[0]: row[1] for row in ext_rows}
    assert set(exts.keys()) == {"vector", "pg_trgm", "citext"}


async def test_chunk_embeddings_schema_has_no_created_at_and_untyped_halfvec(
    db_session: AsyncSession,
) -> None:
    rows = await db_session.execute(
        text(
            """
            SELECT column_name, data_type, udt_name,
                   format_type(a.atttypid, a.atttypmod) AS formatted_type
            FROM information_schema.columns c
            JOIN pg_class cls ON cls.relname = c.table_name
            JOIN pg_namespace nsp ON nsp.oid = cls.relnamespace AND nsp.nspname = c.table_schema
            JOIN pg_attribute a ON a.attrelid = cls.oid AND a.attname = c.column_name
            WHERE c.table_schema = 'public' AND c.table_name = 'chunk_embeddings'
            ORDER BY c.ordinal_position
            """
        )
    )
    cols = [(r[0], r[3]) for r in rows]
    assert [c[0] for c in cols] == [
        "chunk_id",
        "embedding_profile_id",
        "workspace_id",
        "embedding_dim",
        "embedding",
    ]
    assert "created_at" not in [c[0] for c in cols]
    assert cols[-1][1] == "halfvec"


async def test_chunk_embeddings_check_and_composite_fk_constraints(
    db_session: AsyncSession,
) -> None:
    async with db_session.begin():
        profile_768 = await _seed_profile(db_session, 768)
        profile_1024 = await _seed_profile(db_session, 1024)
        _, workspace = await _seed_user_and_workspace(db_session, profile_id=None)
        _, chunk = await _seed_document_and_chunk(session=db_session, workspace_id=workspace.id)

        # CHECK (vector_dims(embedding) = embedding_dim) rejects mismatched dims.
        with pytest.raises(IntegrityError):
            async with db_session.begin_nested():
                await db_session.execute(
                    text(
                        """
                        INSERT INTO chunk_embeddings
                            (chunk_id, embedding_profile_id, workspace_id, embedding_dim, embedding)
                        VALUES
                            (:chunk_id, :profile_id, :workspace_id, 768, CAST(:vec AS halfvec))
                        """
                    ),
                    {
                        "chunk_id": chunk.id,
                        "profile_id": profile_768.id,
                        "workspace_id": workspace.id,
                        "vec": serialize_halfvec_literal(_unit_vec(1024, 0), 1024),
                    },
                )

        # Composite FK rejects valid 768-dim vector paired with a 1024-dim profile.
        with pytest.raises(IntegrityError):
            async with db_session.begin_nested():
                await db_session.execute(
                    text(
                        """
                        INSERT INTO chunk_embeddings
                            (chunk_id, embedding_profile_id, workspace_id, embedding_dim, embedding)
                        VALUES
                            (:chunk_id, :profile_id, :workspace_id, 768, CAST(:vec AS halfvec))
                        """
                    ),
                    {
                        "chunk_id": chunk.id,
                        "profile_id": profile_1024.id,
                        "workspace_id": workspace.id,
                        "vec": serialize_halfvec_literal(_unit_vec(768, 0), 768),
                    },
                )

        await db_session.rollback()


async def _flush_in_savepoint(session: AsyncSession, model: object) -> None:
    async with session.begin_nested():
        session.add(model)
        await session.flush()


async def test_chunk_embeddings_768_dim_packs_five_tuples_per_8kb_page(
    db_session: AsyncSession,
) -> None:
    async with db_session.begin():
        # Insert 10 rows so at least one full fresh 8 KB heap page fills completely even if
        # prior rolled-back tests left dead tuples on page 0.
        profile_768 = await _seed_profile(db_session, 768)
        _, workspace = await _seed_user_and_workspace(db_session, profile_id=profile_768.id)
        vec_text = serialize_halfvec_literal(_unit_vec(768, 0), 768)
        chunk_ids = []
        for idx in range(10):
            _, chunk = await _seed_document_and_chunk(
                session=db_session,
                workspace_id=workspace.id,
                filename=f"pack_{idx}.pdf",
            )
            chunk_ids.append(chunk.id)
            await db_session.execute(
                text(
                    """
                    INSERT INTO chunk_embeddings
                        (chunk_id, embedding_profile_id, workspace_id, embedding_dim, embedding)
                    VALUES
                        (:chunk_id, :profile_id, :workspace_id, 768, CAST(:vec AS halfvec))
                    """
                ),
                {
                    "chunk_id": chunk.id,
                    "profile_id": profile_768.id,
                    "workspace_id": workspace.id,
                    "vec": vec_text,
                },
            )

        rows = await db_session.execute(
            text(
                """
                SELECT ctid::text, pg_column_size(ce.*)
                FROM chunk_embeddings ce
                WHERE ce.chunk_id = ANY(:chunk_ids)
                ORDER BY ctid
                """
            ),
            {"chunk_ids": chunk_ids},
        )
        entries = list(rows)
        assert len(entries) == 10
        page_counts = Counter(ctid.split(",")[0].lstrip("(") for ctid, _ in entries)
        # Tuple is 1620 B (1624 MAXALIGN + 4 lineptr = 1628 B/row; 5 * 1628 = 8140 <= 8168).
        assert max(page_counts.values()) == 5
        assert all(row_bytes <= 1624 for _, row_bytes in entries)

        await db_session.rollback()


async def test_workspace_nullable_profile_and_single_demo_partial_unique_index(
    db_session: AsyncSession,
) -> None:
    async with db_session.begin():
        # Nullable embedding_profile_id allows creating a workspace before profiles are bound.
        _, ws = await _seed_user_and_workspace(db_session, profile_id=None)
        assert ws.embedding_profile_id is None

        # First demo workspace succeeds.
        demo1 = Workspace(
            owner_user_id=None,
            owner_session_id=None,
            name="Canonical Demo",
            is_demo=True,
            embedding_profile_id=None,
        )
        db_session.add(demo1)
        await db_session.flush()

        # Second demo workspace violates partial unique index.
        demo2 = Workspace(
            owner_user_id=None,
            owner_session_id=None,
            name="Duplicate Demo",
            is_demo=True,
            embedding_profile_id=None,
        )
        with pytest.raises(IntegrityError):
            await _flush_in_savepoint(db_session, demo2)

        await db_session.rollback()


async def test_documents_partial_unique_hash_allows_reupload_after_failed_or_cancelled(
    db_session: AsyncSession,
) -> None:
    async with db_session.begin():
        _, ws = await _seed_user_and_workspace(db_session, profile_id=None)
        sha = "a" * 64

        await _seed_document_and_chunk(
            db_session,
            workspace_id=ws.id,
            filename="retry_me_1.pdf",
            status="failed",
            content_sha256=sha,
        )
        await _seed_document_and_chunk(
            db_session,
            workspace_id=ws.id,
            filename="retry_me_2.pdf",
            status="cancelled",
            content_sha256=sha,
        )
        # Active upload with identical hash succeeds after failed/cancelled ones.
        await _seed_document_and_chunk(
            db_session,
            workspace_id=ws.id,
            filename="active_1.pdf",
            status="ready",
            content_sha256=sha,
        )

        # Second active upload with identical hash must fail.
        with pytest.raises(IntegrityError):
            async with db_session.begin_nested():
                await _seed_document_and_chunk(
                    db_session,
                    workspace_id=ws.id,
                    filename="active_2.pdf",
                    status="queued",
                    content_sha256=sha,
                )

        await db_session.rollback()


async def test_nullable_owner_partial_unique_indexes_and_document_relations_check(
    db_session: AsyncSession,
) -> None:
    async with db_session.begin():
        sess = UserSession(
            user_id=None,
            session_token_hash=uuid4().hex * 2,
            is_anonymous=True,
            expires_at=datetime.now(UTC) + timedelta(days=1),
        )
        db_session.add(sess)
        await db_session.flush()

        # Duplicate anonymous session provider_credentials blocked even with owner_user_id=NULL.
        cred_kwargs = {
            "owner_user_id": None,
            "owner_session_id": sess.id,
            "provider_id": "openai",
            "encrypted_dek": b"dek",
            "dek_nonce": b"nonce",
            "encrypted_secret": b"sec",
            "secret_nonce": b"snonce",
            "kek_version": "v1",
            "hmac_fingerprint": "fp",
            "key_last4": "1234",
            "key_prefix_hint": "sk-",
        }
        db_session.add(ProviderCredential(**cred_kwargs))
        await db_session.flush()
        with pytest.raises(IntegrityError):
            await _flush_in_savepoint(db_session, ProviderCredential(**cred_kwargs))

        # Duplicate anonymous session routing_configs blocked.
        db_session.add(
            RoutingConfig(
                owner_user_id=None,
                owner_session_id=sess.id,
                role="fast_router",
                provider_id="groq",
                model_id="m1",
            )
        )
        await db_session.flush()
        dup_routing = RoutingConfig(
            owner_user_id=None,
            owner_session_id=sess.id,
            role="fast_router",
            provider_id="groq",
            model_id="m2",
        )
        with pytest.raises(IntegrityError):
            await _flush_in_savepoint(db_session, dup_routing)

        # Duplicate anonymous session fallback_priorities blocked.
        db_session.add(
            FallbackPriority(
                owner_user_id=None,
                owner_session_id=sess.id,
                role_group="llm",
                provider_id="openrouter",
                model_id="m1",
                priority_order=1,
            )
        )
        await db_session.flush()
        dup_fallback = FallbackPriority(
            owner_user_id=None,
            owner_session_id=sess.id,
            role_group="llm",
            provider_id="groq",
            model_id="m2",
            priority_order=1,
        )
        with pytest.raises(IntegrityError):
            await _flush_in_savepoint(db_session, dup_fallback)

        # document_relations self-reference rejected.
        _, ws = await _seed_user_and_workspace(db_session, profile_id=None)
        doc, _ = await _seed_document_and_chunk(db_session, workspace_id=ws.id)
        self_rel = DocumentRelation(
            workspace_id=ws.id,
            source_document_id=doc.id,
            target_document_id=doc.id,
            relation_type="supersedes",
            created_by="user",
        )
        with pytest.raises(IntegrityError):
            await _flush_in_savepoint(db_session, self_rel)

        await db_session.rollback()


async def test_fts_simple_generated_column_and_trgm_gin_indexes(
    db_session: AsyncSession,
) -> None:
    async with db_session.begin():
        idx_rows = await db_session.execute(
            text(
                """
                SELECT tablename, indexname, indexdef
                FROM pg_indexes
                WHERE schemaname = 'public'
                  AND tablename IN ('document_chunks', 'documents', 'chunk_embeddings')
                """
            )
        )
        indexes = {row[1]: row[2] for row in idx_rows}

        assert "USING gin (search_vector)" in indexes["ix_document_chunks_search_vector"]
        assert "gin_trgm_ops" in indexes["ix_document_chunks_normalized_text_trgm"]
        assert "gin_trgm_ops" in indexes["ix_documents_filename_trgm"]
        assert "USING gin (tags)" in indexes["ix_document_chunks_tags"]
        assert "USING gin (tags)" in indexes["ix_documents_tags"]
        for dim in (768, 1024, 1536):
            hnsw_def = indexes[f"ix_chunk_embeddings_hnsw_{dim}"]
            assert "USING hnsw" in hnsw_def
            assert f"halfvec({dim})" in hnsw_def
            assert "halfvec_cosine_ops" in hnsw_def
            assert f"(embedding_dim = {dim})" in hnsw_def

        _, ws = await _seed_user_and_workspace(db_session, profile_id=None)
        _, chunk = await _seed_document_and_chunk(
            db_session,
            workspace_id=ws.id,
            normalized_text="BRPD-14 circular ERR_409_IDEMPOTENCY",
        )
        matched = await db_session.scalar(
            select(DocumentChunk.id).where(
                DocumentChunk.id == chunk.id,
                text("search_vector @@ plainto_tsquery('simple', 'BRPD-14')"),
            )
        )
        assert matched == chunk.id
        await db_session.rollback()


async def test_run_with_iterative_scan_is_transaction_local_top_level() -> None:
    # Run both top-level transactions on the exact same single direct PostgreSQL backend
    # (so vector.so is already loaded in tx2) to prove SET LOCAL reverts on commit.
    direct_engine = create_db_engine(
        resolve_test_database_url(),
        pool_mode="direct",
        ssl_mode=get_db_ssl_mode_from_env(),
        pool_size=1,
        max_overflow=0,
    )
    try:
        session_factory = create_session_factory(direct_engine)
        async with session_factory() as session:
            async with run_with_iterative_scan(session, max_scan_tuples=12345):
                backend_pid_1 = await session.scalar(text("SELECT pg_backend_pid()"))
                scan_mode = await session.scalar(text("SHOW hnsw.iterative_scan"))
                max_tuples = await session.scalar(text("SHOW hnsw.max_scan_tuples"))
                assert scan_mode == "relaxed_order"
                assert max_tuples == "12345"

            # Fresh top-level transaction on the SAME backend must revert to server defaults.
            async with session.begin():
                backend_pid_2 = await session.scalar(text("SELECT pg_backend_pid()"))
                assert backend_pid_2 == backend_pid_1
                after_mode = await session.scalar(
                    text("SELECT current_setting('hnsw.iterative_scan', true)")
                )
                after_tuples = await session.scalar(
                    text("SELECT current_setting('hnsw.max_scan_tuples', true)")
                )
                assert after_mode != "relaxed_order"
                assert after_tuples != "12345"
    finally:
        await direct_engine.dispose()


@pytest.mark.parametrize("dim", [768, 1024, 1536])
async def test_explain_selects_partial_expression_hnsw_index(
    db_session: AsyncSession,
    dim: int,
) -> None:
    # Scope enable_seqscan = off and enable_sort = off STRICTLY inside this test TX
    # (production never disables seqscan or sort; on tiny/empty tables btree+Sort is cheaper
    # than HNSW startup cost, so disabling sort forces planner selection of the matching HNSW
    # partial expression index to prove predicate/expression alignment).
    async with db_session.begin():
        await db_session.execute(text("SET LOCAL enable_seqscan = off"))
        await db_session.execute(text("SET LOCAL enable_sort = off"))
        await db_session.execute(text("SET LOCAL hnsw.iterative_scan = 'relaxed_order'"))
        await db_session.execute(text("SET LOCAL hnsw.max_scan_tuples = 20000"))

        knn_sql = build_chunk_embedding_knn_sql(embedding_dim=dim)
        explain_stmt = text(f"EXPLAIN (FORMAT JSON) {knn_sql.text}")
        raw_plan = await db_session.scalar(
            explain_stmt,
            {
                "query_embedding": serialize_halfvec_literal(_unit_vec(dim, 0), dim),
                "workspace_id": uuid4(),
                "embedding_profile_id": uuid4(),
                "limit": 10,
            },
        )
        plan_doc = json.loads(raw_plan) if isinstance(raw_plan, str) else raw_plan
        index_names = _collect_index_names(plan_doc[0]["Plan"])
        assert f"ix_chunk_embeddings_hnsw_{dim}" in index_names
        await db_session.rollback()


async def test_query_chunk_embeddings_ranking_and_filtered_join_path(
    db_session: AsyncSession,
) -> None:
    async with db_session.begin():
        profile = await _seed_profile(db_session, 768)
        _, ws = await _seed_user_and_workspace(db_session, profile_id=profile.id)

        doc_a, chunk_a = await _seed_document_and_chunk(
            db_session,
            workspace_id=ws.id,
            filename="policy_2025.pdf",
            tags=["sme", "2025"],
            document_year=2025,
        )
        doc_b, chunk_b = await _seed_document_and_chunk(
            db_session,
            workspace_id=ws.id,
            filename="archive_2023.pdf",
            tags=["legacy", "2023"],
            document_year=2023,
        )
        doc_c, chunk_c = await _seed_document_and_chunk(
            db_session,
            workspace_id=ws.id,
            filename="circular_2025.pdf",
            tags=["sme", "2025"],
            document_year=2025,
        )

        # Target query is e_0; chunk_b is exact match e_0 (filtered out),
        # chunk_a is close (e_0 + 0.1*e_1), chunk_c is orthogonal (e_1).
        vectors = [
            (chunk_a.id, [1.0, 0.1] + [0.0] * 766),
            (chunk_b.id, _unit_vec(768, 0)),
            (chunk_c.id, _unit_vec(768, 1)),
        ]
        for cid, vec in vectors:
            await db_session.execute(
                text(
                    """
                    INSERT INTO chunk_embeddings
                        (chunk_id, embedding_profile_id, workspace_id, embedding_dim, embedding)
                    VALUES
                        (:chunk_id, :profile_id, :workspace_id, 768, CAST(:vec AS halfvec))
                    """
                ),
                {
                    "chunk_id": cid,
                    "profile_id": profile.id,
                    "workspace_id": ws.id,
                    "vec": serialize_halfvec_literal(vec, 768),
                },
            )

        # Unfiltered call ranks exact match chunk_b first.
        unfiltered = await query_chunk_embeddings(
            db_session,
            query_embedding=_unit_vec(768, 0),
            embedding_dim=768,
            workspace_id=ws.id,
            embedding_profile_id=profile.id,
            limit=5,
        )
        assert [m.chunk_id for m in unfiltered] == [chunk_b.id, chunk_a.id, chunk_c.id]

        # Filtered JOIN document_chunks call restricts to doc_a & doc_c + tags=['sme'] + year=2025.
        filtered = await query_chunk_embeddings(
            db_session,
            query_embedding=_unit_vec(768, 0),
            embedding_dim=768,
            workspace_id=ws.id,
            embedding_profile_id=profile.id,
            limit=5,
            document_ids=[doc_a.id, doc_c.id],
            tags=["sme"],
            document_year=2025,
        )
        assert [m.chunk_id for m in filtered] == [chunk_a.id, chunk_c.id]
        assert doc_b.id not in {doc_a.id, doc_c.id}
        assert filtered[0].distance < filtered[1].distance

        await db_session.rollback()


async def test_pgbouncer_pool_mode_connects_and_queries_live(db_engine: AsyncEngine) -> None:
    # Fixture uses DB_POOL_MODE=pgbouncer (NullPool, statement_cache_size=0, UUID stmt names).
    direct_engine = create_db_engine(
        resolve_test_database_url(),
        pool_mode="direct",
        ssl_mode=get_db_ssl_mode_from_env(),
    )
    try:
        session_factory = create_session_factory(direct_engine)
        async with session_factory() as s1:
            assert await s1.scalar(text("SELECT 1")) == 1
    finally:
        await direct_engine.dispose()

    pgb_factory = create_session_factory(db_engine)
    async with pgb_factory() as s2:
        assert await s2.scalar(text("SELECT 2")) == 2
