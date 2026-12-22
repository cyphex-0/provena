from __future__ import annotations

import base64
import io
import json
import secrets
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import UUID

import httpx
import pytest
from sqlalchemy import delete, select

from provena.auth.service import Principal
from provena.core.config import Settings
from provena.core.logging import clear_registered_secrets, configure_logging
from provena.core.security import ByokKeyring, CredentialDecryptionError
from provena.db.models.identity import User, UserSession
from provena.db.models.provider import (
    FallbackPriority,
    ProviderCooldown,
    ProviderCredential,
    ProviderUsageEvent,
    RoutingConfig,
)
from provena.db.models.workspace import EmbeddingProfile, Workspace
from provena.db.session import create_session_factory
from provena.main import create_app
from provena.providers.catalog import load_catalog_service
from provena.providers.credentials import (
    owner_from_principal,
    probe_provider_connection,
    rekey_credentials_to_active_kek,
)
from tests.integration.conftest import resolve_test_database_url

if TYPE_CHECKING:
    from pathlib import Path

    from sqlalchemy.ext.asyncio import AsyncEngine

FRONTEND_ORIGIN = "http://localhost:3000"


def _b64_key() -> str:
    return base64.b64encode(secrets.token_bytes(32)).decode("ascii")


def _make_settings(
    tmp_path: Path,
    *,
    db_url: str,
    auth_transport: str = "bearer",
    kek_keys: dict[str, str] | None = None,
    active_kek_version: str = "v1",
) -> Settings:
    keys = kek_keys if kek_keys is not None else {"v1": _b64_key()}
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
        BYOK_KEK_KEYS=json.dumps(keys),
        BYOK_ACTIVE_KEK_VERSION=active_kek_version,
        BYOK_FINGERPRINT_KEY="f" * 32,
        ARGON2_MEMORY_COST_KIB=8192,
        ARGON2_TIME_COST=1,
        ARGON2_PARALLELISM=1,
    )


def _headers(auth_transport: str, token: str | None = None) -> dict[str, str]:
    headers: dict[str, str] = {"Origin": FRONTEND_ORIGIN}
    if auth_transport == "bearer" and token is not None:
        headers["Authorization"] = f"Bearer {token}"
    return headers


async def _bootstrap(client: httpx.AsyncClient, auth_transport: str) -> tuple[UUID, str | None]:
    resp = await client.post("/api/v1/auth/session", headers=_headers(auth_transport))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    return UUID(body["session_id"]), body["session_token"]


async def _cleanup(engine: AsyncEngine) -> None:
    factory = create_session_factory(engine)
    async with factory() as session, session.begin():
        await session.execute(delete(ProviderUsageEvent))
        await session.execute(delete(ProviderCooldown))
        await session.execute(delete(FallbackPriority))
        await session.execute(delete(RoutingConfig))
        await session.execute(delete(ProviderCredential))
        await session.execute(delete(Workspace))
        await session.execute(delete(EmbeddingProfile))
        await session.execute(delete(UserSession))
        await session.execute(delete(User))


@pytest.mark.integration
@pytest.mark.parametrize("auth_transport", ["cookie", "bearer"])
async def test_byok_crud_post_signup_rebind_and_zero_leak(  # noqa: PLR0915
    db_engine: AsyncEngine,
    tmp_path: Path,
    auth_transport: str,
) -> None:
    await _cleanup(db_engine)
    clear_registered_secrets()
    log_buf = io.StringIO()
    configure_logging(stream=log_buf)

    db_url = resolve_test_database_url()
    settings = _make_settings(tmp_path, db_url=db_url, auth_transport=auth_transport)
    keyring = ByokKeyring.from_settings(settings)
    app = create_app(settings=settings, engine=db_engine, byok_keyring=keyring)
    factory = create_session_factory(db_engine)

    # Seed Demo workspace (must stay untouched even when user saves personal BYOK keys)
    async with factory() as s, s.begin():
        s.add(Workspace(name="Demo Canonical", is_demo=True))

    secret_or = "sk-or-v1-fake-anon-key-000111222"  # noqa: S105
    secret_groq = "gsk_fake_second_key_333444555"  # noqa: S105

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
            # 1. Public catalog contains zero secrets
            cat_resp = await client_a.get("/api/v1/providers/catalog")
            assert cat_resp.status_code == 200
            assert "auth_env_var" not in cat_resp.text
            assert cat_resp.json()["supported_indexed_embedding_dims"] == [768, 1024, 1536]

            # 2. Bootstrap anonymous sessions A & B
            sid_a, tok_a = await _bootstrap(client_a, auth_transport)
            _sid_b, tok_b = await _bootstrap(client_b, auth_transport)

            # 3. Cookie CSRF enforcement on mutations
            if auth_transport == "cookie":
                bad_origin = await client_a.put(
                    "/api/v1/providers/openrouter/credential",
                    headers={"Origin": "https://evil.example"},
                    json={"api_key": secret_or, "is_active": True, "data_collection_deny": False},
                )
                assert bad_origin.status_code == 403
                assert bad_origin.json()["code"] == "FORBIDDEN"

            # 4. Omitting api_key on initial create returns 422 VALIDATION_ERROR
            missing_key = await client_a.put(
                "/api/v1/providers/openrouter/credential",
                headers=_headers(auth_transport, tok_a),
                json={"is_active": True, "data_collection_deny": False},
            )
            assert missing_key.status_code == 422
            assert missing_key.json()["code"] == "VALIDATION_ERROR"

            # 5. Save personal BYOK key for anonymous session A (masked response, zero plaintext)
            put_a = await client_a.put(
                "/api/v1/providers/openrouter/credential",
                headers=_headers(auth_transport, tok_a),
                json={"api_key": secret_or, "is_active": True, "data_collection_deny": True},
            )
            assert put_a.status_code == 200, put_a.text
            card_a = put_a.json()
            assert card_a["has_key"] is True
            assert card_a["key_last4"] == "1222"
            assert card_a["data_collection_deny"] is True
            assert secret_or not in put_a.text
            assert "encrypted_secret" not in put_a.text

            # Reject data_collection_deny=true where unsupported
            deny_bad = await client_a.put(
                "/api/v1/providers/groq/credential",
                headers=_headers(auth_transport, tok_a),
                json={"api_key": secret_groq, "is_active": True, "data_collection_deny": True},
            )
            assert deny_bad.status_code == 422

            # Reject custom_base_url on non-custom provider
            override_bad = await client_a.put(
                "/api/v1/providers/openrouter/credential",
                headers=_headers(auth_transport, tok_a),
                json={
                    "custom_base_url": "https://attacker.example/v1",
                    "is_active": True,
                    "data_collection_deny": False,
                },
            )
            assert override_bad.status_code == 422

            # Update metadata without re-entering api_key preserves encrypted secret
            upd_a = await client_a.put(
                "/api/v1/providers/openrouter/credential",
                headers=_headers(auth_transport, tok_a),
                json={"is_active": False, "data_collection_deny": False},
            )
            assert upd_a.status_code == 200
            assert upd_a.json()["is_active"] is False
            assert upd_a.json()["has_key"] is True

            # Session B cannot see session A's key
            settings_b = await client_b.get(
                "/api/v1/providers/settings", headers=_headers(auth_transport, tok_b)
            )
            assert settings_b.status_code == 200
            or_card_b = next(
                c for c in settings_b.json()["credentials"] if c["provider_id"] == "openrouter"
            )
            assert or_card_b["has_key"] is False

            # Capture raw DB row pre-signup for AAD check
            async with factory() as s:
                row_pre = (
                    await s.execute(
                        select(ProviderCredential).where(
                            ProviderCredential.owner_session_id == sid_a
                        )
                    )
                ).scalar_one()
                assert secret_or.encode("utf-8") not in row_pre.encrypted_secret

            # 6. Post-signup BYOK decryption test (register upgrades anon -> user & rebinds AAD)
            reg_resp = await client_a.post(
                "/api/v1/auth/register",
                headers=_headers(auth_transport, tok_a),
                json={
                    "email": f"byok-{auth_transport}@example.com",
                    "password": "strong-password-1",
                },
            )
            assert reg_resp.status_code == 201, reg_resp.text
            reg_body = reg_resp.json()
            user_a_id = UUID(reg_body["user_id"])
            assert reg_body["migrated_credentials"] == 1
            tok_a = reg_body["session_token"]

            async with factory() as s:
                row_post = (
                    await s.execute(
                        select(ProviderCredential).where(
                            ProviderCredential.owner_user_id == user_a_id,
                            ProviderCredential.provider_id == "openrouter",
                        )
                    )
                ).scalar_one()
                assert row_post.owner_session_id is None
                assert row_post.owner_user_id == user_a_id

                # Decrypt under new user:{id} AAD SUCCEEDS
                assert (
                    keyring.decrypt_api_key(
                        encrypted_dek=row_post.encrypted_dek,
                        dek_nonce=row_post.dek_nonce,
                        encrypted_secret=row_post.encrypted_secret,
                        secret_nonce=row_post.secret_nonce,
                        owner_type="user",
                        owner_id=user_a_id,
                        provider_id="openrouter",
                        kek_version=row_post.kek_version,
                    )
                    == secret_or
                )

                # Decrypt under old session:{sid} AAD FAILS AES-GCM verification
                with pytest.raises(CredentialDecryptionError):
                    keyring.decrypt_api_key(
                        encrypted_dek=row_post.encrypted_dek,
                        dek_nonce=row_post.dek_nonce,
                        encrypted_secret=row_post.encrypted_secret,
                        secret_nonce=row_post.secret_nonce,
                        owner_type="session",
                        owner_id=sid_a,
                        provider_id="openrouter",
                        kek_version=row_post.kek_version,
                    )

            # 7. Anonymous B saves colliding openrouter + non-colliding groq, then merges on login
            await client_b.put(
                "/api/v1/providers/openrouter/credential",
                headers=_headers(auth_transport, tok_b),
                json={
                    "api_key": "sk-or-v1-colliding-anon-key-888",
                    "is_active": True,
                    "data_collection_deny": False,
                },
            )
            await client_b.put(
                "/api/v1/providers/groq/credential",
                headers=_headers(auth_transport, tok_b),
                json={"api_key": secret_groq, "is_active": True, "data_collection_deny": False},
            )
            login_resp = await client_b.post(
                "/api/v1/auth/login",
                headers=_headers(auth_transport, tok_b),
                json={
                    "email": f"byok-{auth_transport}@example.com",
                    "password": "strong-password-1",
                    "merge_anonymous_workspaces": True,
                },
            )
            assert login_resp.status_code == 200, login_resp.text
            tok_b = login_resp.json()["session_token"]

            async with factory() as s:
                user_rows = (
                    (
                        await s.execute(
                            select(ProviderCredential).where(
                                ProviderCredential.owner_user_id == user_a_id
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                by_pid = {r.provider_id: r for r in user_rows}
                assert set(by_pid.keys()) == {"openrouter", "groq"}
                # Existing user openrouter key preserved
                assert (
                    keyring.decrypt_api_key(
                        encrypted_dek=by_pid["openrouter"].encrypted_dek,
                        dek_nonce=by_pid["openrouter"].dek_nonce,
                        encrypted_secret=by_pid["openrouter"].encrypted_secret,
                        secret_nonce=by_pid["openrouter"].secret_nonce,
                        owner_type="user",
                        owner_id=user_a_id,
                        provider_id="openrouter",
                        kek_version=by_pid["openrouter"].kek_version,
                    )
                    == secret_or
                )
                # Non-colliding groq key rebound to user_a_id AAD
                assert (
                    keyring.decrypt_api_key(
                        encrypted_dek=by_pid["groq"].encrypted_dek,
                        dek_nonce=by_pid["groq"].dek_nonce,
                        encrypted_secret=by_pid["groq"].encrypted_secret,
                        secret_nonce=by_pid["groq"].secret_nonce,
                        owner_type="user",
                        owner_id=user_a_id,
                        provider_id="groq",
                        kek_version=by_pid["groq"].kek_version,
                    )
                    == secret_groq
                )

            # 8. Delete credential removes caller row cleanly
            del_resp = await client_b.delete(
                "/api/v1/providers/groq/credential",
                headers=_headers(auth_transport, tok_b),
            )
            assert del_resp.status_code == 200
            assert del_resp.json() == {"deleted": True, "provider_id": "groq"}
            assert (
                await client_b.delete(
                    "/api/v1/providers/groq/credential",
                    headers=_headers(auth_transport, tok_b),
                )
            ).status_code == 404

            assert secret_or not in log_buf.getvalue()
            assert secret_groq not in log_buf.getvalue()
    finally:
        await _cleanup(db_engine)


@pytest.mark.integration
async def test_ssrf_save_time_test_exfil_guard_and_provider_auth_not_401(
    db_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    await _cleanup(db_engine)
    db_url = resolve_test_database_url()
    settings = _make_settings(tmp_path, db_url=db_url, auth_transport="bearer")
    keyring = ByokKeyring.from_settings(settings)
    app = create_app(settings=settings, engine=db_engine, byok_keyring=keyring)
    saved_secret = "sk-custom-saved-key-777888999"  # noqa: S105

    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver"
            ) as client,
        ):
            _, tok = await _bootstrap(client, "bearer")

            # Save-time SSRF blocking for HTTP & HTTPS IP literals + mapped IPv6 + localhost
            for bad_url in (
                "http://169.254.169.254/v1",
                "https://169.254.169.254/v1",
                "http://127.0.0.1/v1",
                "https://127.0.0.1/v1",
                "http://[::ffff:127.0.0.1]/v1",
                "https://[::ffff:127.0.0.1]/v1",
                "https://localhost/v1",
            ):
                blocked = await client.put(
                    "/api/v1/providers/custom_openai/credential",
                    headers=_headers("bearer", tok),
                    json={
                        "api_key": saved_secret,
                        "custom_base_url": bad_url,
                        "is_active": True,
                        "data_collection_deny": False,
                    },
                )
                assert blocked.status_code == 403, f"expected 403 for {bad_url}, got {blocked.text}"
                assert blocked.json()["code"] == "SSRF_BLOCKED"

            # Save valid custom endpoint
            saved = await client.put(
                "/api/v1/providers/custom_openai/credential",
                headers=_headers("bearer", tok),
                json={
                    "api_key": saved_secret,
                    "custom_base_url": "https://api.custom-safe.example/v1",
                    "is_active": True,
                    "data_collection_deny": False,
                },
            )
            assert saved.status_code == 200, saved.text

            # Draft URL override without draft api_key must refuse to send saved key
            exfil = await client.post(
                "/api/v1/providers/custom_openai/test",
                headers=_headers("bearer", tok),
                json={"custom_base_url": "https://attacker.example/v1"},
            )
            assert exfil.status_code == 200
            assert exfil.json()["ok"] is False
            assert exfil.json()["error_code"] == "VALIDATION_ERROR"

            # Test probe against SSRF URL returns 200 ok:false SSRF_BLOCKED (never 401)
            probe_ssrf = await client.post(
                "/api/v1/providers/custom_openai/test",
                headers=_headers("bearer", tok),
                json={
                    "custom_base_url": "http://169.254.169.254/v1",
                    "api_key": "draft-key-123456",
                },
            )
            assert probe_ssrf.status_code == 200
            assert probe_ssrf.json()["ok"] is False
            assert probe_ssrf.json()["error_code"] == "SSRF_BLOCKED"

            # Changing custom_base_url resets last_test_* metadata
            factory = create_session_factory(db_engine)
            async with factory() as s, s.begin():
                row = (await s.execute(select(ProviderCredential))).scalar_one()
                row.last_test_status = "ok"
                row.last_test_latency_ms = 42
                row.last_tested_at = datetime.now(UTC)

            updated = await client.put(
                "/api/v1/providers/custom_openai/credential",
                headers=_headers("bearer", tok),
                json={
                    "custom_base_url": "https://api.custom-other.example/v1",
                    "is_active": True,
                    "data_collection_deny": False,
                },
            )
            assert updated.status_code == 200
            assert updated.json()["last_test_status"] is None
            assert updated.json()["last_test_latency_ms"] is None
            assert updated.json()["last_tested_at"] is None

            # Direct probe helper with upstream 401 returns PROVIDER_AUTH_FAILED & updates DB
            async with factory() as s:
                sess = (await s.execute(select(UserSession))).scalar_one()
                principal = Principal(
                    session_id=sess.id,
                    user_id=None,
                    email=None,
                    is_anonymous=True,
                    expires_at=sess.expires_at,
                )
                probe_res = await probe_provider_connection(
                    s,
                    owner=owner_from_principal(principal),
                    provider_id="custom_openai",
                    api_key=None,
                    custom_base_url=None,
                    catalog=load_catalog_service(settings),
                    keyring=keyring,
                    settings=settings,
                    http_transport=httpx.MockTransport(lambda _r: httpx.Response(401, text="no")),
                )
            assert probe_res.ok is False
            assert probe_res.error_code == "PROVIDER_AUTH_FAILED"

            settings_resp = await client.get(
                "/api/v1/providers/settings", headers=_headers("bearer", tok)
            )
            assert settings_resp.status_code == 200
            custom_card = next(
                c
                for c in settings_resp.json()["credentials"]
                if c["provider_id"] == "custom_openai"
            )
            assert custom_card["last_test_status"] == "PROVIDER_AUTH_FAILED"
            assert custom_card["last_test_latency_ms"] is not None
    finally:
        await _cleanup(db_engine)


@pytest.mark.integration
async def test_kek_rekey_handles_both_user_and_session_rows(
    db_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    await _cleanup(db_engine)
    clear_registered_secrets()
    log_buf = io.StringIO()
    configure_logging(stream=log_buf)

    k1 = _b64_key()
    k2 = _b64_key()
    db_url = resolve_test_database_url()
    settings_v1 = _make_settings(
        tmp_path, db_url=db_url, kek_keys={"v1": k1}, active_kek_version="v1"
    )
    app_v1 = create_app(settings=settings_v1, engine=db_engine)
    factory = create_session_factory(db_engine)
    user_secret = "sk-user-rotate-key-111222"  # noqa: S105
    sess_secret = "sk-sess-rotate-key-333444"  # noqa: S105

    try:
        async with (
            app_v1.router.lifespan_context(app_v1),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app_v1), base_url="http://testserver"
            ) as client_u,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app_v1), base_url="http://testserver"
            ) as client_s,
        ):
            _, tok_u = await _bootstrap(client_u, "bearer")
            await client_u.put(
                "/api/v1/providers/openai/credential",
                headers=_headers("bearer", tok_u),
                json={"api_key": user_secret, "is_active": True, "data_collection_deny": False},
            )
            reg = await client_u.post(
                "/api/v1/auth/register",
                headers=_headers("bearer", tok_u),
                json={"email": "rekey@example.com", "password": "strong-password-1"},
            )
            user_id = UUID(reg.json()["user_id"])

            sid_s, tok_s = await _bootstrap(client_s, "bearer")
            await client_s.put(
                "/api/v1/providers/groq/credential",
                headers=_headers("bearer", tok_s),
                json={"api_key": sess_secret, "is_active": True, "data_collection_deny": False},
            )

        # Rotate v1 -> v2 across BOTH user and session rows
        ring_v1_v2 = ByokKeyring.from_settings(
            _make_settings(
                tmp_path, db_url=db_url, kek_keys={"v1": k1, "v2": k2}, active_kek_version="v2"
            )
        )
        async with factory() as s, s.begin():
            rotated_count = await rekey_credentials_to_active_kek(s, keyring=ring_v1_v2)
        assert rotated_count == 2

        # Verify decryption works with v2-only keyring
        ring_v2_only = ByokKeyring.from_settings(
            _make_settings(tmp_path, db_url=db_url, kek_keys={"v2": k2}, active_kek_version="v2")
        )
        async with factory() as s:
            rows = (await s.execute(select(ProviderCredential))).scalars().all()
            for r in rows:
                assert r.kek_version == "v2"
                if r.owner_user_id is not None:
                    assert (
                        ring_v2_only.decrypt_api_key(
                            encrypted_dek=r.encrypted_dek,
                            dek_nonce=r.dek_nonce,
                            encrypted_secret=r.encrypted_secret,
                            secret_nonce=r.secret_nonce,
                            owner_type="user",
                            owner_id=user_id,
                            provider_id=r.provider_id,
                            kek_version=r.kek_version,
                        )
                        == user_secret
                    )
                else:
                    assert r.owner_session_id == sid_s
                    assert (
                        ring_v2_only.decrypt_api_key(
                            encrypted_dek=r.encrypted_dek,
                            dek_nonce=r.dek_nonce,
                            encrypted_secret=r.encrypted_secret,
                            secret_nonce=r.secret_nonce,
                            owner_type="session",
                            owner_id=sid_s,
                            provider_id=r.provider_id,
                            kek_version=r.kek_version,
                        )
                        == sess_secret
                    )

        assert user_secret not in log_buf.getvalue()
        assert sess_secret not in log_buf.getvalue()
    finally:
        await _cleanup(db_engine)


@pytest.mark.integration
async def test_routing_reindex_flag_fallback_isolation_and_usage_isolation(  # noqa: PLR0915
    db_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    await _cleanup(db_engine)
    db_url = resolve_test_database_url()
    settings = _make_settings(tmp_path, db_url=db_url, auth_transport="bearer")
    app = create_app(settings=settings, engine=db_engine)
    factory = create_session_factory(db_engine)
    catalog = load_catalog_service(settings)
    emb_profiles = catalog.provider_catalog.embedding_profiles
    default_emb = next(p for p in emb_profiles if p.is_active_default)
    alt_emb = next(p for p in emb_profiles if not p.is_active_default)

    # Seed DB embedding profile rows matching catalog default & alt
    async with factory() as s, s.begin():
        ep_default = EmbeddingProfile(
            provider_id=default_emb.provider_id,
            model_id=default_emb.model_id,
            dimensions=default_emb.indexed_dims,
            normalization_mode=default_emb.normalization_mode,
            space_key=default_emb.space_key,
            is_active_default=True,
        )
        ep_alt = EmbeddingProfile(
            provider_id=alt_emb.provider_id,
            model_id=alt_emb.model_id,
            dimensions=alt_emb.indexed_dims,
            normalization_mode=alt_emb.normalization_mode,
            space_key=alt_emb.space_key,
            is_active_default=False,
        )
        s.add_all([ep_default, ep_alt])
        await s.flush()
        ep_default_id = ep_default.id
        ep_alt_id = ep_alt.id
        demo_ws = Workspace(
            name="Demo Immutable",
            is_demo=True,
            embedding_profile_id=ep_default_id,
            reindex_required=False,
        )
        s.add(demo_ws)
        await s.flush()
        demo_ws_id = demo_ws.id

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
            sid_a, tok_a = await _bootstrap(client_a, "bearer")
            sid_b, tok_b = await _bootstrap(client_b, "bearer")

            # Seed workspaces: A (default_emb), A_alt (alt_emb), and B (default_emb)
            async with factory() as s, s.begin():
                ws_a = Workspace(
                    name="A Default",
                    owner_session_id=sid_a,
                    is_demo=False,
                    embedding_profile_id=ep_default_id,
                    reindex_required=False,
                )
                ws_a_alt = Workspace(
                    name="A Alt",
                    owner_session_id=sid_a,
                    is_demo=False,
                    embedding_profile_id=ep_alt_id,
                    reindex_required=False,
                )
                ws_b = Workspace(
                    name="B Default",
                    owner_session_id=sid_b,
                    is_demo=False,
                    embedding_profile_id=ep_default_id,
                    reindex_required=False,
                )
                s.add_all([ws_a, ws_a_alt, ws_b])
                await s.flush()
                ws_a_id = ws_a.id
                ws_a_alt_id = ws_a_alt.id
                ws_b_id = ws_b.id

            # 1. Switch embedding on A -> flags ws_a only (NOT Demo, NOT ws_a_alt, NOT ws_b)
            vision_m = next(m for m in catalog.provider_catalog.models if m.supports_vision)
            chat_m = next(m for m in catalog.provider_catalog.models if m.model_kind == "chat")
            r_switch = await client_a.put(
                "/api/v1/providers/routing",
                headers=_headers("bearer", tok_a),
                json={
                    "assignments": [
                        {
                            "role": "vision_parser",
                            "provider_id": vision_m.provider_id,
                            "model_id": vision_m.model_id,
                        },
                        {
                            "role": "fast_router",
                            "provider_id": chat_m.provider_id,
                            "model_id": chat_m.model_id,
                        },
                        {
                            "role": "final_synthesizer",
                            "provider_id": chat_m.provider_id,
                            "model_id": chat_m.model_id,
                        },
                        {
                            "role": "embedding",
                            "provider_id": alt_emb.provider_id,
                            "model_id": alt_emb.model_id,
                        },
                        {
                            "role": "eval_judge",
                            "provider_id": chat_m.provider_id,
                            "model_id": chat_m.model_id,
                        },
                    ]
                },
            )
            assert r_switch.status_code == 200, r_switch.text
            sw_body = r_switch.json()
            assert sw_body["reindex_required"] is True
            assert sw_body["affected_workspace_ids"] == [str(ws_a_id)]

            async with factory() as s:
                assert (await s.get(Workspace, demo_ws_id)).reindex_required is False  # type: ignore[union-attr]
                assert (await s.get(Workspace, ws_a_id)).reindex_required is True  # type: ignore[union-attr]
                assert (await s.get(Workspace, ws_a_alt_id)).reindex_required is False  # type: ignore[union-attr]
                assert (await s.get(Workspace, ws_b_id)).reindex_required is False  # type: ignore[union-attr]

            # 2. Reset embedding override back to catalog default -> flags ws_a_alt!
            r_reset = await client_a.put(
                "/api/v1/providers/routing",
                headers=_headers("bearer", tok_a),
                json={
                    "assignments": [{"role": "embedding", "provider_id": None, "model_id": None}]
                },
            )
            assert r_reset.status_code == 200, r_reset.text
            assert r_reset.json()["reindex_required"] is True
            assert r_reset.json()["affected_workspace_ids"] == [str(ws_a_alt_id)]

            # 3. Fallback order reorder & strict owner isolation
            llm_defaults = catalog.provider_catalog.default_fallbacks["llm"]
            first_ref, second_ref = llm_defaults[0], llm_defaults[1]
            fp_save = await client_a.put(
                "/api/v1/providers/fallback-order",
                headers=_headers("bearer", tok_a),
                json={
                    "role_group": "llm",
                    "items": [
                        {
                            "provider_id": second_ref.provider_id,
                            "model_id": second_ref.model_id,
                            "priority_order": 1,
                            "is_enabled": True,
                        },
                        {
                            "provider_id": first_ref.provider_id,
                            "model_id": first_ref.model_id,
                            "priority_order": 2,
                            "is_enabled": False,
                        },
                    ],
                },
            )
            assert fp_save.status_code == 200, fp_save.text
            # Reorder swap (must NOT trigger unique violation on priority_order)
            fp_swap = await client_a.put(
                "/api/v1/providers/fallback-order",
                headers=_headers("bearer", tok_a),
                json={
                    "role_group": "llm",
                    "items": [
                        {
                            "provider_id": first_ref.provider_id,
                            "model_id": first_ref.model_id,
                            "priority_order": 1,
                            "is_enabled": True,
                        },
                        {
                            "provider_id": second_ref.provider_id,
                            "model_id": second_ref.model_id,
                            "priority_order": 2,
                            "is_enabled": True,
                        },
                    ],
                },
            )
            assert fp_swap.status_code == 200

            # B's settings do NOT show A's custom fallback override
            b_settings = await client_b.get(
                "/api/v1/providers/settings", headers=_headers("bearer", tok_b)
            )
            b_llm = next(
                g for g in b_settings.json()["fallback_priorities"] if g["role_group"] == "llm"
            )
            assert b_llm["is_override"] is False

            # 4. Usage events strict owner isolation & time window filtering
            now = datetime.now(UTC)
            async with factory() as s, s.begin():
                s.add_all(
                    [
                        ProviderUsageEvent(
                            owner_session_id=sid_a,
                            provider_id="openrouter",
                            model_id="m1",
                            role="final_synthesizer",
                            is_system_free_tier=True,
                            status="ok",
                            is_failover=False,
                            input_tokens=100,
                            output_tokens=50,
                            estimated_cost_usd=Decimal("0.001000"),
                            latency_ms=120,
                            created_at=now - timedelta(hours=2),
                        ),
                        ProviderUsageEvent(
                            owner_session_id=sid_a,
                            provider_id="groq",
                            model_id="m2",
                            role="fast_router",
                            is_system_free_tier=True,
                            status="rate_limited",
                            is_failover=True,
                            input_tokens=40,
                            output_tokens=0,
                            estimated_cost_usd=Decimal("0.000000"),
                            latency_ms=80,
                            created_at=now - timedelta(days=10),
                        ),
                        ProviderUsageEvent(
                            owner_session_id=sid_b,
                            provider_id="openrouter",
                            model_id="m1",
                            role="final_synthesizer",
                            is_system_free_tier=True,
                            status="ok",
                            is_failover=False,
                            input_tokens=9999,
                            output_tokens=9999,
                            estimated_cost_usd=Decimal("5.000000"),
                            latency_ms=50,
                            created_at=now - timedelta(hours=1),
                        ),
                    ]
                )
                # Cooldowns: A should see system + own scope only (not B's)
                s.add_all(
                    [
                        ProviderCooldown(
                            provider_id="openrouter",
                            model_id="m1",
                            scope_key="system",
                            failure_count=2,
                            cooldown_until=now + timedelta(minutes=5),
                            last_error_code="ALL_PROVIDERS_RATE_LIMITED",
                        ),
                        ProviderCooldown(
                            provider_id="groq",
                            model_id="m2",
                            scope_key=f"session:{sid_b}",
                            failure_count=3,
                            cooldown_until=now + timedelta(minutes=5),
                            last_error_code="ALL_PROVIDERS_RATE_LIMITED",
                        ),
                    ]
                )

            usage_a_24h = await client_a.get(
                "/api/v1/providers/usage?window=24h", headers=_headers("bearer", tok_a)
            )
            assert usage_a_24h.status_code == 200
            assert usage_a_24h.json()["totals"] == {
                "requests": 1,
                "input_tokens": 100,
                "output_tokens": 50,
                "failover_count": 0,
                "estimated_cost_usd": 0.001,
            }

            usage_a_all = await client_a.get(
                "/api/v1/providers/usage?window=all", headers=_headers("bearer", tok_a)
            )
            assert usage_a_all.status_code == 200
            assert usage_a_all.json()["totals"]["requests"] == 2
            assert usage_a_all.json()["totals"]["failover_count"] == 1

            # Bad date range returns 422
            bad_range = await client_a.get(
                "/api/v1/providers/usage?from=2026-12-20T00:00:00Z&to=2026-12-10T00:00:00Z",
                headers=_headers("bearer", tok_a),
            )
            assert bad_range.status_code == 422

            # Cooldown scope isolation check
            a_settings = await client_a.get(
                "/api/v1/providers/settings", headers=_headers("bearer", tok_a)
            )
            scope_keys = {c["scope_key"] for c in a_settings.json()["cooldowns"]}
            assert scope_keys == {"system"}
    finally:
        await _cleanup(db_engine)
