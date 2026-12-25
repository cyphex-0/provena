from __future__ import annotations

import asyncio
import base64
import json
import secrets
from io import BytesIO
from typing import TYPE_CHECKING, Any
from uuid import UUID

import httpx
import pytest
from sqlalchemy import delete, select

from provena.auth.dependencies import SESSION_COOKIE_NAME
from provena.auth.service import AuthService
from provena.core.config import Settings
from provena.core.security import build_password_hasher
from provena.db.models.chat import Conversation, Message, MessageCitation
from provena.db.models.document import Document, DocumentChunk
from provena.db.models.identity import User, UserSession
from provena.db.models.provider import FallbackPriority, RoutingConfig
from provena.db.models.workspace import Workspace
from provena.db.session import create_session_factory
from provena.main import create_app
from provena.storage.local import LocalObjectStorage
from tests.integration.conftest import resolve_test_database_url

if TYPE_CHECKING:
    from pathlib import Path

    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

FRONTEND_ORIGIN = "http://localhost:3000"


def _make_settings(
    tmp_path: Path,
    *,
    auth_transport: str,
    db_url: str,
) -> Settings:
    kek_b64 = base64.b64encode(secrets.token_bytes(32)).decode("ascii")
    return Settings(
        APP_ENV="test",
        PUBLIC_FRONTEND_ORIGIN=FRONTEND_ORIGIN,
        PUBLIC_BACKEND_ORIGIN="http://localhost:8000",
        DATABASE_URL=db_url,
        DATABASE_URL_DIRECT=db_url,
        DB_POOL_MODE="pgbouncer",
        DB_SSL_MODE="disable",
        STORAGE_BACKEND="local",
        LOCAL_STORAGE_PATH=str(tmp_path),
        ASSET_URL_SIGNING_KEY="a" * 32,
        UPLOAD_STRATEGY="direct_backend",
        AUTH_TRANSPORT=auth_transport,  # type: ignore[arg-type]
        COOKIE_SECURE=False,
        BYOK_KEK_KEYS=json.dumps({"v1": kek_b64}),
        BYOK_ACTIVE_KEK_VERSION="v1",
        BYOK_FINGERPRINT_KEY="f" * 32,
        ARGON2_MEMORY_COST_KIB=8192,
        ARGON2_TIME_COST=1,
        ARGON2_PARALLELISM=1,
    )


def _auth_headers(
    auth_transport: str, token: str | None = None, *, include_origin: bool = True
) -> dict[str, str]:
    headers: dict[str, str] = {}
    if include_origin:
        headers["Origin"] = FRONTEND_ORIGIN
    if auth_transport == "bearer" and token is not None:
        headers["Authorization"] = f"Bearer {token}"
    return headers


async def _bootstrap_session(
    client: httpx.AsyncClient, auth_transport: str
) -> tuple[dict[str, Any], str | None]:
    resp = await client.post("/api/v1/auth/session", headers=_auth_headers(auth_transport))
    assert resp.status_code == 200, resp.text
    data = resp.json()
    if auth_transport == "bearer":
        assert data["session_token"] is not None
        return data, data["session_token"]
    assert data["session_token"] is None
    assert SESSION_COOKIE_NAME in client.cookies
    return data, None


async def _cleanup_all(engine: AsyncEngine) -> None:
    factory = create_session_factory(engine)
    async with factory() as session, session.begin():
        await session.execute(delete(FallbackPriority))
        await session.execute(delete(RoutingConfig))
        await session.execute(delete(Conversation))
        await session.execute(delete(Document))
        await session.execute(delete(Workspace))
        await session.execute(delete(UserSession))
        await session.execute(delete(User))


@pytest.mark.integration
@pytest.mark.parametrize("auth_transport", ["cookie", "bearer"])
async def test_ready_endpoint_reports_pgvector_storage_and_hnsw_indexes(
    db_engine: AsyncEngine,
    tmp_path: Path,
    auth_transport: str,
) -> None:
    db_url = resolve_test_database_url()
    settings = _make_settings(tmp_path, auth_transport=auth_transport, db_url=db_url)
    app = create_app(settings=settings, engine=db_engine)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client,
    ):
        resp = await client.get("/api/v1/ready")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "ready"
    assert body["db_ok"] is True
    assert body["storage_ok"] is True
    assert body["pgvector_extversion"] is not None
    assert body["indexed_embedding_dims"] == [768, 1024, 1536]
    assert body["missing_hnsw_indexes"] == []
    # Healthcheck probe object must be deleted
    remaining_files = await asyncio.to_thread(
        lambda: [p for p in tmp_path.rglob("*") if p.is_file()]
    )
    assert remaining_files == []


@pytest.mark.integration
@pytest.mark.parametrize("auth_transport", ["cookie", "bearer"])
async def test_dual_transport_auth_migration_isolation_and_hard_delete(  # noqa: PLR0915
    db_engine: AsyncEngine,
    tmp_path: Path,
    auth_transport: str,
) -> None:
    await _cleanup_all(db_engine)
    db_url = resolve_test_database_url()
    settings = _make_settings(tmp_path, auth_transport=auth_transport, db_url=db_url)
    storage = LocalObjectStorage(tmp_path)
    hook_calls: list[tuple[UUID, UUID]] = []

    async def spy_rebind(session: AsyncSession, from_session_id: UUID, to_user_id: UUID) -> int:
        assert session.in_transaction()
        hook_calls.append((from_session_id, to_user_id))
        return 1

    auth_svc = AuthService(
        session_ttl_hours=settings.SESSION_TTL_HOURS,
        ip_hash_key=settings.BYOK_FINGERPRINT_KEY.get_secret_value(),
        password_hasher=build_password_hasher(settings),
        argon2_semaphore=asyncio.Semaphore(1),
        rebind_hook=spy_rebind,
    )

    # Seed Demo workspace + 2 docs (1 ready, 1 processing)
    factory = create_session_factory(db_engine)
    async with factory() as seed_session, seed_session.begin():
        demo_ws = Workspace(name="Demo Workspace", is_demo=True)
        seed_session.add(demo_ws)
        await seed_session.flush()
        demo_ws_id = demo_ws.id
        seed_session.add(
            Document(
                workspace_id=demo_ws_id,
                filename="ready.pdf",
                sanitized_filename="ready.pdf",
                content_sha256="sha-ready-demo",
                mime_type="application/pdf",
                doc_type="digital",
                size_bytes=100,
                status="ready",
                original_storage_key=f"workspaces/{demo_ws_id}/ready.pdf",
            )
        )
        seed_session.add(
            Document(
                workspace_id=demo_ws_id,
                filename="queued.pdf",
                sanitized_filename="queued.pdf",
                content_sha256="sha-queued-demo",
                mime_type="application/pdf",
                doc_type="digital",
                size_bytes=100,
                status="queued",
                original_storage_key=f"workspaces/{demo_ws_id}/queued.pdf",
            )
        )

    app = create_app(settings=settings, engine=db_engine, storage=storage, auth_service=auth_svc)
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver"
            ) as client_a,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver"
            ) as client_b,
        ):
            # Cookie CSRF guard check
            if auth_transport == "cookie":
                csrf_fail = await client_a.post(
                    "/api/v1/auth/session", headers={"Origin": "https://evil.example"}
                )
                assert csrf_fail.status_code == 403
                assert csrf_fail.json()["code"] == "FORBIDDEN"

            # Bootstrap anonymous sessions A and B
            sess_a, tok_a = await _bootstrap_session(client_a, auth_transport)
            sess_b, tok_b = await _bootstrap_session(client_b, auth_transport)
            assert sess_a["is_anonymous"] is True
            assert sess_a["session_id"] != sess_b["session_id"]

            # GET /auth/me
            me_a = await client_a.get(
                "/api/v1/auth/me", headers=_auth_headers(auth_transport, tok_a)
            )
            assert me_a.status_code == 200
            me_body = me_a.json()
            assert me_body["auth_transport"] == auth_transport
            assert me_body["is_anonymous"] is True
            assert isinstance(me_body["privacy_notices"], list)

            # Cross-transport token rejection
            if auth_transport == "cookie":
                raw_cookie = client_a.cookies[SESSION_COOKIE_NAME]
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://testserver"
                ) as wrong_mode:
                    wrong = await wrong_mode.get(
                        "/api/v1/auth/me",
                        headers={"Authorization": f"Bearer {raw_cookie}"},
                    )
                    assert wrong.status_code == 401
            else:
                assert tok_a is not None
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://testserver",
                    cookies={SESSION_COOKIE_NAME: tok_a},
                ) as wrong_mode:
                    wrong = await wrong_mode.get("/api/v1/auth/me")
                    assert wrong.status_code == 401

            # Anonymous A creates workspace A1 + seeds convo, routing_config, fallback_priority
            create_a1 = await client_a.post(
                "/api/v1/workspaces",
                headers=_auth_headers(auth_transport, tok_a),
                json={"name": "Alice Draft", "description": "Initial"},
            )
            assert create_a1.status_code == 201, create_a1.text
            ws_a1_id = UUID(create_a1.json()["id"])

            async with factory() as s, s.begin():
                s.add(
                    Conversation(
                        workspace_id=ws_a1_id,
                        owner_session_id=UUID(sess_a["session_id"]),
                        title="Anon Thread",
                    )
                )
                s.add(
                    RoutingConfig(
                        owner_session_id=UUID(sess_a["session_id"]),
                        role="fast_router",
                        provider_id="groq",
                        model_id="m-fast",
                    )
                )
                s.add(
                    FallbackPriority(
                        owner_session_id=UUID(sess_a["session_id"]),
                        role_group="llm",
                        provider_id="openrouter",
                        model_id="m-llm",
                        priority_order=1,
                        is_enabled=True,
                    )
                )

            # Demo workspace listed read-only with live doc counts; B cannot see A1
            list_b = await client_b.get(
                "/api/v1/workspaces", headers=_auth_headers(auth_transport, tok_b)
            )
            assert list_b.status_code == 200
            b_items = list_b.json()["items"]
            assert [item["id"] for item in b_items] == [str(demo_ws_id)]
            assert b_items[0]["is_demo"] is True
            assert b_items[0]["document_count"] == 2
            assert b_items[0]["ready_document_count"] == 1

            # Demo mutations blocked with 403 DEMO_READ_ONLY
            patch_demo = await client_b.patch(
                f"/api/v1/workspaces/{demo_ws_id}",
                headers=_auth_headers(auth_transport, tok_b),
                json={"name": "Hijack"},
            )
            assert patch_demo.status_code == 403
            assert patch_demo.json()["code"] == "DEMO_READ_ONLY"

            del_demo = await client_b.delete(
                f"/api/v1/workspaces/{demo_ws_id}",
                headers=_auth_headers(auth_transport, tok_b),
            )
            assert del_demo.status_code == 403
            assert del_demo.json()["code"] == "DEMO_READ_ONLY"

            # Cross-session access returns 404
            assert (
                await client_b.patch(
                    f"/api/v1/workspaces/{ws_a1_id}",
                    headers=_auth_headers(auth_transport, tok_b),
                    json={"name": "Steal"},
                )
            ).status_code == 404
            assert (
                await client_b.delete(
                    f"/api/v1/workspaces/{ws_a1_id}",
                    headers=_auth_headers(auth_transport, tok_b),
                )
            ).status_code == 404

            # Register A -> migrate workspace, conversation, routing, fallback; invoke hook
            old_tok_a = tok_a
            old_cookie_a = client_a.cookies.get(SESSION_COOKIE_NAME)
            reg = await client_a.post(
                "/api/v1/auth/register",
                headers=_auth_headers(auth_transport, tok_a),
                json={
                    "email": f"alice-{auth_transport}@example.com",
                    "password": "strong-password-1",
                },
            )
            assert reg.status_code == 201, reg.text
            reg_body = reg.json()
            user_a_id = UUID(reg_body["user_id"])
            assert reg_body["is_anonymous"] is False
            assert reg_body["migrated_workspaces"] == 1
            assert reg_body["migrated_credentials"] == 1
            assert hook_calls == [(UUID(sess_a["session_id"]), user_a_id)]
            tok_a = reg_body["session_token"]

            # Old anonymous token is revoked (401)
            if auth_transport == "bearer":
                assert old_tok_a is not None
                revoked = await client_a.get(
                    "/api/v1/auth/me", headers={"Authorization": f"Bearer {old_tok_a}"}
                )
                assert revoked.status_code == 401
            else:
                assert old_cookie_a is not None
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://testserver",
                    cookies={SESSION_COOKIE_NAME: old_cookie_a},
                ) as stale_client:
                    assert (await stale_client.get("/api/v1/auth/me")).status_code == 401

            # Verify conversation, routing_config, fallback_priority migrated to user_a_id
            async with factory() as verify_s:
                convo = (await verify_s.execute(select(Conversation))).scalar_one()
                assert convo.owner_user_id == user_a_id
                assert convo.owner_session_id is None
                rc = (await verify_s.execute(select(RoutingConfig))).scalar_one()
                assert rc.owner_user_id == user_a_id
                assert rc.owner_session_id is None
                fp = (await verify_s.execute(select(FallbackPriority))).scalar_one()
                assert fp.owner_user_id == user_a_id
                assert fp.owner_session_id is None

            # Duplicate email registration returns 422 VALIDATION_ERROR
            dup_reg = await client_b.post(
                "/api/v1/auth/register",
                headers=_auth_headers(auth_transport, tok_b),
                json={
                    "email": f"ALICE-{auth_transport}@example.com",
                    "password": "strong-password-2",
                },
            )
            assert dup_reg.status_code == 422
            assert dup_reg.json()["code"] == "VALIDATION_ERROR"

            # B creates workspace + colliding routing/fallback, then logs in with merge=True
            create_b1 = await client_b.post(
                "/api/v1/workspaces",
                headers=_auth_headers(auth_transport, tok_b),
                json={"name": "Alice Second Device"},
            )
            assert create_b1.status_code == 201
            ws_b1_id = UUID(create_b1.json()["id"])

            async with factory() as s, s.begin():
                s.add(
                    RoutingConfig(
                        owner_session_id=UUID(sess_b["session_id"]),
                        role="fast_router",  # collides with user A
                        provider_id="openrouter",
                        model_id="m-collide",
                    )
                )
                s.add(
                    RoutingConfig(
                        owner_session_id=UUID(sess_b["session_id"]),
                        role="vision_parser",  # unique, must migrate
                        provider_id="gemini",
                        model_id="m-vision",
                    )
                )
                s.add(
                    FallbackPriority(
                        owner_session_id=UUID(sess_b["session_id"]),
                        role_group="llm",
                        provider_id="groq",
                        model_id="m-collide",
                        priority_order=1,  # collides with user A
                        is_enabled=True,
                    )
                )
                s.add(
                    FallbackPriority(
                        owner_session_id=UUID(sess_b["session_id"]),
                        role_group="llm",
                        provider_id="groq",
                        model_id="m-next",
                        priority_order=2,  # unique, must migrate
                        is_enabled=True,
                    )
                )

            login_resp = await client_b.post(
                "/api/v1/auth/login",
                headers=_auth_headers(auth_transport, tok_b),
                json={
                    "email": f"alice-{auth_transport}@example.com",
                    "password": "strong-password-1",
                    "merge_anonymous_workspaces": True,
                },
            )
            assert login_resp.status_code == 200, login_resp.text
            login_body = login_resp.json()
            assert login_body["merged_workspaces"] == 1
            tok_b = login_body["session_token"]
            assert len(hook_calls) == 2

            async with factory() as verify_s:
                rcs = (await verify_s.execute(select(RoutingConfig))).scalars().all()
                assert {(r.owner_user_id, r.role, r.provider_id) for r in rcs} == {
                    (user_a_id, "fast_router", "groq"),
                    (user_a_id, "vision_parser", "gemini"),
                }
                fps = (await verify_s.execute(select(FallbackPriority))).scalars().all()
                assert {(f.owner_user_id, f.role_group, f.priority_order) for f in fps} == {
                    (user_a_id, "llm", 1),
                    (user_a_id, "llm", 2),
                }

            # Wrong password returns uniform 401
            bad_login = await client_b.post(
                "/api/v1/auth/login",
                headers=_auth_headers(auth_transport, tok_b),
                json={"email": f"alice-{auth_transport}@example.com", "password": "wrong"},
            )
            assert bad_login.status_code == 401
            assert bad_login.json()["code"] == "UNAUTHORIZED"

            # PATCH workspace A1 (update name, clear description)
            patch_a1 = await client_a.patch(
                f"/api/v1/workspaces/{ws_a1_id}",
                headers=_auth_headers(auth_transport, tok_a),
                json={"name": "Alice Renamed", "description": None},
            )
            assert patch_a1.status_code == 200
            assert patch_a1.json()["name"] == "Alice Renamed"
            assert patch_a1.json()["description"] is None

            # Seed stored files + DB doc under A1 and B1, then hard-delete A1
            await storage.put_stream(
                f"workspaces/{ws_a1_id}/doc.pdf",
                BytesIO(b"alice-file"),
                content_type="application/pdf",
            )
            await storage.put_stream(
                f"workspaces/{ws_b1_id}/keep.pdf",
                BytesIO(b"keep-file"),
                content_type="application/pdf",
            )
            async with factory() as s, s.begin():
                s.add(
                    Document(
                        workspace_id=ws_a1_id,
                        filename="doc.pdf",
                        sanitized_filename="doc.pdf",
                        content_sha256="sha-a1",
                        mime_type="application/pdf",
                        doc_type="digital",
                        size_bytes=10,
                        status="ready",
                        original_storage_key=f"workspaces/{ws_a1_id}/doc.pdf",
                    )
                )

            del_a1 = await client_a.delete(
                f"/api/v1/workspaces/{ws_a1_id}",
                headers=_auth_headers(auth_transport, tok_a),
            )
            assert del_a1.status_code == 200
            assert del_a1.json() == {"deleted": True, "workspace_id": str(ws_a1_id)}
            assert await storage.head(f"workspaces/{ws_a1_id}/doc.pdf") is None
            assert await storage.get_bytes(f"workspaces/{ws_b1_id}/keep.pdf") == b"keep-file"
            async with factory() as verify_s:
                assert await verify_s.get(Workspace, ws_a1_id) is None
                remaining_docs = (
                    (
                        await verify_s.execute(
                            select(Document).where(Document.workspace_id == ws_a1_id)
                        )
                    )
                    .scalars()
                    .all()
                )
                assert remaining_docs == []

            # Logout revokes DB token
            logout_a = await client_a.post(
                "/api/v1/auth/logout", headers=_auth_headers(auth_transport, tok_a)
            )
            assert logout_a.status_code == 200
            assert (
                await client_a.get("/api/v1/auth/me", headers=_auth_headers(auth_transport, tok_a))
            ).status_code == 401
    finally:
        await _cleanup_all(db_engine)


@pytest.mark.integration
async def test_register_rolls_back_db_when_rebind_hook_raises(
    db_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    await _cleanup_all(db_engine)
    db_url = resolve_test_database_url()
    settings = _make_settings(tmp_path, auth_transport="bearer", db_url=db_url)

    async def boom_hook(_session: AsyncSession, _from_sid: UUID, _to_uid: UUID) -> int:
        msg = "simulated AAD rebind failure"
        raise RuntimeError(msg)

    auth_svc = AuthService(
        session_ttl_hours=settings.SESSION_TTL_HOURS,
        ip_hash_key=settings.BYOK_FINGERPRINT_KEY.get_secret_value(),
        password_hasher=build_password_hasher(settings),
        argon2_semaphore=asyncio.Semaphore(1),
        rebind_hook=boom_hook,
    )
    app = create_app(settings=settings, engine=db_engine, auth_service=auth_svc)
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
                base_url="http://testserver",
            ) as client,
        ):
            sess, tok = await _bootstrap_session(client, "bearer")
            ws_resp = await client.post(
                "/api/v1/workspaces",
                headers=_auth_headers("bearer", tok),
                json={"name": "Rollback WS"},
            )
            assert ws_resp.status_code == 201
            ws_id = UUID(ws_resp.json()["id"])

            reg = await client.post(
                "/api/v1/auth/register",
                headers=_auth_headers("bearer", tok),
                json={"email": "rollback@example.com", "password": "strong-password-1"},
            )
            assert reg.status_code == 500

            # DB must be completely rolled back
            factory = create_session_factory(db_engine)
            async with factory() as verify_s:
                users = (
                    (
                        await verify_s.execute(
                            select(User).where(User.email == "rollback@example.com")
                        )
                    )
                    .scalars()
                    .all()
                )
                assert users == []
                ws = await verify_s.get(Workspace, ws_id)
                assert ws is not None
                assert ws.owner_session_id == UUID(sess["session_id"])
                assert ws.owner_user_id is None
    finally:
        await _cleanup_all(db_engine)


@pytest.mark.integration
async def test_delete_workspace_keeps_db_row_when_storage_delete_fails(
    db_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    await _cleanup_all(db_engine)
    db_url = resolve_test_database_url()
    settings = _make_settings(tmp_path, auth_transport="bearer", db_url=db_url)

    class _FailingStorage(LocalObjectStorage):
        async def delete_prefix(self, prefix: str) -> int:
            msg = f"transient storage error for {prefix}"
            raise RuntimeError(msg)

    app = create_app(settings=settings, engine=db_engine, storage=_FailingStorage(tmp_path))
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
                base_url="http://testserver",
            ) as client,
        ):
            _, tok = await _bootstrap_session(client, "bearer")
            ws_resp = await client.post(
                "/api/v1/workspaces",
                headers=_auth_headers("bearer", tok),
                json={"name": "Keep On Storage Fail"},
            )
            ws_id = UUID(ws_resp.json()["id"])

            del_resp = await client.delete(
                f"/api/v1/workspaces/{ws_id}",
                headers=_auth_headers("bearer", tok),
            )
            assert del_resp.status_code == 500

            factory = create_session_factory(db_engine)
            async with factory() as verify_s:
                assert await verify_s.get(Workspace, ws_id) is not None
    finally:
        await _cleanup_all(db_engine)


@pytest.mark.integration
async def test_anonymous_logout_cleans_workspace_storage_files(
    db_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    await _cleanup_all(db_engine)
    db_url = resolve_test_database_url()
    settings = _make_settings(tmp_path, auth_transport="bearer", db_url=db_url)
    storage = LocalObjectStorage(tmp_path)
    app = create_app(settings=settings, engine=db_engine, storage=storage)
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver"
            ) as client,
        ):
            _, tok = await _bootstrap_session(client, "bearer")
            ws_resp = await client.post(
                "/api/v1/workspaces",
                headers=_auth_headers("bearer", tok),
                json={"name": "Temp Anon WS"},
            )
            ws_id = UUID(ws_resp.json()["id"])
            await storage.put_stream(
                f"workspaces/{ws_id}/temp.pdf", BytesIO(b"temp"), content_type="application/pdf"
            )
            assert await storage.head(f"workspaces/{ws_id}/temp.pdf") is not None

            logout_resp = await client.post(
                "/api/v1/auth/logout", headers=_auth_headers("bearer", tok)
            )
            assert logout_resp.status_code == 200
            assert await storage.head(f"workspaces/{ws_id}/temp.pdf") is None
            assert (
                await client.get("/api/v1/auth/me", headers=_auth_headers("bearer", tok))
            ).status_code == 401
    finally:
        await _cleanup_all(db_engine)


async def _seed_cited_workspace_fixture(
    factory: Any,
    *,
    workspace_id: UUID,
    session_id: UUID,
) -> tuple[UUID, UUID]:
    async with factory() as s, s.begin():
        doc = Document(
            workspace_id=workspace_id,
            filename="policy.pdf",
            sanitized_filename="policy.pdf",
            content_sha256=secrets.token_hex(32),
            mime_type="application/pdf",
            doc_type="digital",
            size_bytes=128,
            page_count=1,
            status="ready",
            original_storage_key=f"workspaces/{workspace_id}/policy.pdf",
        )
        s.add(doc)
        await s.flush()
        chunk = DocumentChunk(
            workspace_id=workspace_id,
            document_id=doc.id,
            chunk_index=0,
            primary_page=1,
            page_numbers=[1],
            section_heading="Sec 1",
            content="BRPD-14 updated ceiling is BDT 75 lakh.",
            normalized_text="brpd-14 updated ceiling is bdt 75 lakh",
            token_count=10,
            low_ocr_confidence=False,
        )
        s.add(chunk)
        await s.flush()
        conv = Conversation(
            workspace_id=workspace_id,
            owner_session_id=session_id,
            title="Cited Thread",
        )
        s.add(conv)
        await s.flush()
        msg = Message(
            conversation_id=conv.id,
            role="assistant",
            content_markdown="Ceiling is BDT 75 lakh [[c1]].",
            status="complete",
        )
        s.add(msg)
        await s.flush()
        s.add(
            MessageCitation(
                message_id=msg.id,
                citation_key="c1",
                document_id=doc.id,
                document_filename="policy.pdf",
                chunk_id=chunk.id,
                primary_page=1,
                page_numbers=[1],
                excerpt="BRPD-14 updated ceiling is BDT 75 lakh.",
                low_ocr_confidence=False,
                verified=True,
            )
        )
        return doc.id, conv.id


@pytest.mark.integration
@pytest.mark.parametrize("via", ["workspace_delete", "anonymous_logout"])
async def test_delete_cited_workspace_and_anon_logout_avoid_diamond_fk_collision(
    db_engine: AsyncEngine,
    tmp_path: Path,
    via: str,
) -> None:
    await _cleanup_all(db_engine)
    db_url = resolve_test_database_url()
    settings = _make_settings(tmp_path, auth_transport="bearer", db_url=db_url)
    storage = LocalObjectStorage(tmp_path)
    app = create_app(settings=settings, engine=db_engine, storage=storage)
    factory = create_session_factory(db_engine)
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver"
            ) as client,
        ):
            sess, tok = await _bootstrap_session(client, "bearer")
            ws_resp = await client.post(
                "/api/v1/workspaces",
                headers=_auth_headers("bearer", tok),
                json={"name": f"Cited WS ({via})"},
            )
            ws_id = UUID(ws_resp.json()["id"])
            await _seed_cited_workspace_fixture(
                factory,
                workspace_id=ws_id,
                session_id=UUID(sess["session_id"]),
            )
            if via == "workspace_delete":
                resp = await client.delete(
                    f"/api/v1/workspaces/{ws_id}", headers=_auth_headers("bearer", tok)
                )
            else:
                resp = await client.post(
                    "/api/v1/auth/logout", headers=_auth_headers("bearer", tok)
                )
            assert resp.status_code == 200, resp.text
            async with factory() as verify_s:
                assert await verify_s.get(Workspace, ws_id) is None
                assert (await verify_s.execute(select(MessageCitation))).scalars().all() == []
    finally:
        await _cleanup_all(db_engine)
