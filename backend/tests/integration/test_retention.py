from __future__ import annotations

import asyncio
import base64
import json
import secrets
from datetime import UTC, datetime, timedelta
from io import BytesIO
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, func, select

from provena.auth.retention import cleanup_expired_anonymous_sessions
from provena.core.config import Settings
from provena.core.security import generate_session_token, hash_session_token
from provena.db.models.chat import Conversation, Message, MessageCitation
from provena.db.models.document import Document, DocumentAsset, DocumentChunk, DocumentPage
from provena.db.models.identity import User, UserSession
from provena.db.models.ops import DemoRateLimitBucket, DemoResponseCache
from provena.db.models.workspace import Workspace
from provena.db.session import create_session_factory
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
        ASSET_URL_SIGNING_KEY="s" * 32,
        UPLOAD_STRATEGY="direct_backend",
        AUTH_TRANSPORT="bearer",
        COOKIE_SECURE=False,
        BYOK_KEK_KEYS=json.dumps({"v1": kek_b64}),
        BYOK_ACTIVE_KEK_VERSION="v1",
        BYOK_FINGERPRINT_KEY="f" * 32,
        ANON_SESSION_RETENTION_DAYS=14,
    )


class _FailingPrefixStorage(LocalObjectStorage):
    def __init__(self, root_path: Path, fail_prefix: str) -> None:
        super().__init__(root_path)
        self._fail_prefix = fail_prefix
        self.calls: list[str] = []

    async def delete_prefix(self, prefix: str) -> int:
        self.calls.append(prefix)
        if prefix == self._fail_prefix:
            msg = "Simulated transient storage outage"
            raise RuntimeError(msg)
        return await super().delete_prefix(prefix)


async def _cleanup_all(engine: AsyncEngine) -> None:
    factory = create_session_factory(engine)
    async with factory() as session, session.begin():
        await session.execute(delete(DemoRateLimitBucket))
        await session.execute(delete(DemoResponseCache))
        await session.execute(delete(Conversation))
        await session.execute(delete(Document))
        await session.execute(delete(Workspace))
        await session.execute(delete(UserSession))
        await session.execute(delete(User))


async def _seed_workspace_with_cited_doc(
    factory: object,
    storage: LocalObjectStorage,
    *,
    owner_session_id: UUID | None = None,
    owner_user_id: UUID | None = None,
    is_demo: bool = False,
) -> tuple[UUID, UUID, str]:
    ws_id = uuid4()
    doc_id = uuid4()
    chunk_id = uuid4()
    asset_id = uuid4()
    conv_id = uuid4()
    msg_id = uuid4()
    orig_key = f"workspaces/{ws_id}/documents/{doc_id}/sample.pdf"
    asset_key = f"workspaces/{ws_id}/documents/{doc_id}/assets/{asset_id}.png"

    if not is_demo:
        await storage.put_stream(orig_key, BytesIO(b"%PDF-1.4\n"), content_type="application/pdf")
        await storage.put_stream(asset_key, BytesIO(b"\x89PNG\r\n\x1a\n"), content_type="image/png")

    async with factory() as session, session.begin():  # type: ignore[operator]
        session.add(
            Workspace(
                id=ws_id,
                owner_user_id=None if is_demo else owner_user_id,
                owner_session_id=None if is_demo else owner_session_id,
                name="Demo" if is_demo else "Personal",
                is_demo=is_demo,
            )
        )
        await session.flush()
        session.add(
            Document(
                id=doc_id,
                workspace_id=ws_id,
                filename="sample.pdf",
                sanitized_filename="sample.pdf",
                content_sha256=secrets.token_hex(32),
                mime_type="application/pdf",
                doc_type="digital",
                size_bytes=16,
                page_count=1,
                status="ready",
                original_storage_key=orig_key,
            )
        )
        await session.flush()
        session.add(
            DocumentPage(
                id=uuid4(),
                workspace_id=ws_id,
                document_id=doc_id,
                page_number=1,
                extraction_mode="digital",
                triage_reason="clean_digital",
                status="ready",
                markdown_content="Hello",
            )
        )
        session.add(
            DocumentAsset(
                id=asset_id,
                workspace_id=ws_id,
                document_id=doc_id,
                page_number=1,
                asset_type="chart_crop",
                storage_key=asset_key,
                mime_type="image/png",
                byte_size=8,
            )
        )
        session.add(
            DocumentChunk(
                id=chunk_id,
                workspace_id=ws_id,
                document_id=doc_id,
                chunk_index=0,
                primary_page=1,
                page_numbers=[1],
                content="Hello",
                normalized_text="hello",
                token_count=1,
            )
        )
        await session.flush()
        if owner_session_id is not None or owner_user_id is not None:
            session.add(
                Conversation(
                    id=conv_id,
                    workspace_id=ws_id,
                    owner_user_id=owner_user_id,
                    owner_session_id=owner_session_id,
                    title="Cited chat",
                    title_source="auto",
                )
            )
            await session.flush()
            session.add(
                Message(
                    id=msg_id,
                    conversation_id=conv_id,
                    role="assistant",
                    content_markdown="See [[c1]]",
                    status="complete",
                )
            )
            await session.flush()
            session.add(
                MessageCitation(
                    id=uuid4(),
                    message_id=msg_id,
                    citation_key="c1",
                    document_id=doc_id,
                    document_filename="sample.pdf",
                    chunk_id=chunk_id,
                    primary_page=1,
                    page_numbers=[1],
                    excerpt="Hello",
                    verified=True,
                )
            )
    return ws_id, doc_id, f"workspaces/{ws_id}/"


async def test_retention_cleanup_dry_run_storage_first_and_safety_boundaries(  # noqa: PLR0915
    db_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    await _cleanup_all(db_engine)
    db_url = resolve_test_database_url()
    _ = _make_settings(tmp_path, db_url)
    factory = create_session_factory(db_engine)
    storage = LocalObjectStorage(tmp_path)
    now = datetime.now(UTC)
    old_ts = now - timedelta(days=20)
    fresh_ts = now - timedelta(days=2)

    expired_anon_id = uuid4()
    failing_anon_id = uuid4()
    active_anon_id = uuid4()
    reg_user_id = uuid4()
    reg_sess_id = uuid4()

    async with factory() as session, session.begin():
        session.add(
            UserSession(
                id=expired_anon_id,
                user_id=None,
                session_token_hash=hash_session_token(generate_session_token()),
                is_anonymous=True,
                expires_at=old_ts,
                last_seen_at=old_ts,
            )
        )
        session.add(
            UserSession(
                id=failing_anon_id,
                user_id=None,
                session_token_hash=hash_session_token(generate_session_token()),
                is_anonymous=True,
                expires_at=old_ts,
                last_seen_at=old_ts,
            )
        )
        session.add(
            UserSession(
                id=active_anon_id,
                user_id=None,
                session_token_hash=hash_session_token(generate_session_token()),
                is_anonymous=True,
                expires_at=now + timedelta(days=5),
                last_seen_at=fresh_ts,
            )
        )
        session.add(
            User(
                id=reg_user_id,
                email="retained@example.com",
                password_hash="argon2-placeholder",  # noqa: S106
            )
        )
        await session.flush()
        session.add(
            UserSession(
                id=reg_sess_id,
                user_id=reg_user_id,
                session_token_hash=hash_session_token(generate_session_token()),
                is_anonymous=False,
                expires_at=old_ts,
                last_seen_at=old_ts,
            )
        )
        session.add(
            DemoRateLimitBucket(
                bucket_type="demo_session",
                bucket_key="expired-key",
                window_start=old_ts,
                hit_count=5,
                expires_at=old_ts,
            )
        )
        session.add(
            DemoResponseCache(
                cache_key="expired-cache-key",
                starter_prompt_id="old",
                demo_corpus_hash="hash-old",
                payload_json={},
                expires_at=old_ts,
            )
        )

    demo_ws_id, _, _ = await _seed_workspace_with_cited_doc(factory, storage, is_demo=True)
    exp_ws_id, _, exp_prefix = await _seed_workspace_with_cited_doc(
        factory, storage, owner_session_id=expired_anon_id
    )
    fail_ws_id, _, fail_prefix = await _seed_workspace_with_cited_doc(
        factory, storage, owner_session_id=failing_anon_id
    )
    act_ws_id, _, _ = await _seed_workspace_with_cited_doc(
        factory, storage, owner_session_id=active_anon_id
    )
    reg_ws_id, _, _ = await _seed_workspace_with_cited_doc(
        factory, storage, owner_user_id=reg_user_id
    )

    # Also attach a cited conversation by expired anon inside the canonical Demo workspace.
    async with factory() as session, session.begin():
        demo_conv_id = uuid4()
        session.add(
            Conversation(
                id=demo_conv_id,
                workspace_id=demo_ws_id,
                owner_user_id=None,
                owner_session_id=expired_anon_id,
                title="Demo chat from expired visitor",
                title_source="auto",
            )
        )

    try:
        # 1. Dry run leaves DB and storage completely intact.
        dry_res = await cleanup_expired_anonymous_sessions(
            factory,
            storage,
            retention_days=14,
            now=now,
            dry_run=True,
            prune_expired_demo_buckets=True,
        )
        assert dry_res.candidate_sessions == 2
        assert dry_res.deleted_sessions == 0
        assert (tmp_path / "workspaces" / str(exp_ws_id)).exists()

        # 2. Storage outage keeps failing session's DB rows untouched while cleaning healthy one.
        flaky_storage = _FailingPrefixStorage(tmp_path, fail_prefix=fail_prefix)
        run_res = await cleanup_expired_anonymous_sessions(
            factory,
            flaky_storage,
            retention_days=14,
            now=now,
            dry_run=False,
            prune_expired_demo_buckets=True,
        )
        assert run_res.deleted_sessions == 1
        assert run_res.deleted_workspaces == 1
        assert run_res.failed_sessions == 1
        assert run_res.pruned_rate_limit_buckets == 1
        assert run_res.pruned_response_cache_rows == 1
        assert exp_prefix in flaky_storage.calls

        # Healthy expired anon session & workspace & files are completely gone.
        assert not (tmp_path / "workspaces" / str(exp_ws_id)).exists()
        files_under_exp = await asyncio.to_thread(
            lambda: (
                list((tmp_path / "workspaces" / str(exp_ws_id)).rglob("*"))
                if (tmp_path / "workspaces" / str(exp_ws_id)).exists()
                else []
            )
        )
        assert files_under_exp == []

        async with factory() as session:
            assert await session.get(UserSession, expired_anon_id) is None
            assert await session.get(Workspace, exp_ws_id) is None
            # Failing session remains retryable in DB!
            assert await session.get(UserSession, failing_anon_id) is not None
            assert await session.get(Workspace, fail_ws_id) is not None
            # Active anon, registered user, and Demo remain untouched.
            assert await session.get(UserSession, active_anon_id) is not None
            assert await session.get(Workspace, act_ws_id) is not None
            assert await session.get(UserSession, reg_sess_id) is not None
            assert await session.get(Workspace, reg_ws_id) is not None
            assert await session.get(Workspace, demo_ws_id) is not None
            demo_conv_left = await session.scalar(
                select(func.count(Conversation.id)).where(
                    Conversation.workspace_id == demo_ws_id,
                    Conversation.owner_session_id == expired_anon_id,
                )
            )
            assert int(demo_conv_left or 0) == 0
    finally:
        await _cleanup_all(db_engine)
