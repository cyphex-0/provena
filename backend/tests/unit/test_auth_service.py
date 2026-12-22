from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any, Self
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from argon2 import PasswordHasher, Type
from sqlalchemy.exc import IntegrityError
from starlette.requests import Request

from provena.auth.dependencies import (
    SESSION_COOKIE_NAME,
    extract_client_ip,
    extract_session_token,
    verify_csrf_origin,
)
from provena.auth.service import AuthService, Principal, rebind_credential_owner
from provena.core.config import Settings
from provena.core.errors import ForbiddenError, ProvenaValidationError, UnauthorizedError
from tests.unit.test_config import _base_env


def _make_settings(**overrides: Any) -> Settings:
    env = _base_env()
    env.update(overrides)
    return Settings(**env)


def _build_request(
    *,
    method: str = "POST",
    path: str = "/api/v1/workspaces",
    headers: dict[str, str] | None = None,
    client_host: str = "127.0.0.1",
) -> Request:
    raw_headers = [
        (k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in (headers or {}).items()
    ]
    scope: dict[str, Any] = {
        "type": "http",
        "method": method,
        "path": path,
        "headers": raw_headers,
        "client": (client_host, 12345),
    }
    return Request(scope)


class _FakeResult:
    def __init__(
        self, *, scalar: Any = None, scalars: list[Any] | None = None, rowcount: int = 0
    ) -> None:
        self._scalar = scalar
        self._scalars = scalars or []
        self.rowcount = rowcount

    def scalar_one_or_none(self) -> Any:
        return self._scalar

    def scalars(self) -> _FakeResult:
        return self

    def all(self) -> list[Any]:
        return list(self._scalars)


class _FakeAsyncSession:
    def __init__(self) -> None:
        self.added: list[Any] = []
        self.deleted: list[Any] = []
        self.committed = False
        self.rolled_back = False
        self.in_tx = False
        self.events: list[str] = []
        self.exec_results: list[_FakeResult] = []
        self.exec_calls: list[Any] = []

    def in_transaction(self) -> bool:
        return self.in_tx

    def begin(self) -> _FakeAsyncSession:
        return self

    async def __aenter__(self) -> Self:
        self.in_tx = True
        self.events.append("begin")
        return self

    async def __aexit__(
        self,
        exc_type: object,
        exc: object,
        tb: object,
    ) -> None:
        self.in_tx = False
        if exc_type is not None:
            self.rolled_back = True
            self.events.append("rollback")
        else:
            self.committed = True
            self.events.append("commit")

    async def execute(self, stmt: Any) -> _FakeResult:
        self.exec_calls.append(stmt)
        if self.exec_results:
            return self.exec_results.pop(0)
        return _FakeResult(rowcount=0)

    def add(self, obj: Any) -> None:
        self.added.append(obj)
        if getattr(obj, "id", None) is None:
            obj.id = uuid4()

    async def flush(self) -> None:
        self.events.append("flush")

    async def delete(self, obj: Any) -> None:
        self.deleted.append(obj)

    async def commit(self) -> None:
        self.committed = True
        self.events.append("commit")

    async def rollback(self) -> None:
        self.rolled_back = True
        self.events.append("rollback")


@pytest.mark.unit
def test_extract_session_token_strictly_honors_auth_transport() -> None:
    cookie_settings = _make_settings(AUTH_TRANSPORT="cookie")
    bearer_settings = _make_settings(AUTH_TRANSPORT="bearer")

    req_both = _build_request(
        headers={
            "cookie": f"{SESSION_COOKIE_NAME}=cookie-tok",
            "authorization": "Bearer bearer-tok",
        }
    )
    assert extract_session_token(req_both, cookie_settings) == "cookie-tok"
    assert extract_session_token(req_both, bearer_settings) == "bearer-tok"

    req_only_bearer = _build_request(headers={"authorization": "Bearer bearer-tok"})
    assert extract_session_token(req_only_bearer, cookie_settings) is None

    req_only_cookie = _build_request(headers={"cookie": f"{SESSION_COOKIE_NAME}=cookie-tok"})
    assert extract_session_token(req_only_cookie, bearer_settings) is None

    req_bad_scheme = _build_request(headers={"authorization": "Basic abc"})
    assert extract_session_token(req_bad_scheme, bearer_settings) is None


@pytest.mark.unit
def test_csrf_origin_guard_enforces_exact_origin_in_cookie_mode() -> None:
    cookie_settings = _make_settings(
        AUTH_TRANSPORT="cookie", PUBLIC_FRONTEND_ORIGIN="http://localhost:3000"
    )
    bearer_settings = _make_settings(
        AUTH_TRANSPORT="bearer", PUBLIC_FRONTEND_ORIGIN="https://app.example.com"
    )

    # Matching origin passes (trailing slash tolerated)
    verify_csrf_origin(_build_request(headers={"origin": "http://localhost:3000"}), cookie_settings)
    verify_csrf_origin(
        _build_request(headers={"origin": "http://localhost:3000/"}), cookie_settings
    )

    # Safe methods skip CSRF check
    verify_csrf_origin(_build_request(method="GET", headers={}), cookie_settings)

    # Missing, null, prefix-spoofed, wrong port, wrong scheme all fail closed with 403
    for bad_headers in (
        {},
        {"origin": "null"},
        {"origin": "http://localhost:3000.evil.com"},
        {"origin": "http://localhost:3001"},
        {"origin": "https://localhost:3000"},
    ):
        with pytest.raises(ForbiddenError):
            verify_csrf_origin(_build_request(method="POST", headers=bad_headers), cookie_settings)

    # Wildcard PUBLIC_FRONTEND_ORIGIN fails closed in cookie CSRF check
    wildcard_settings = _make_settings(AUTH_TRANSPORT="cookie", PUBLIC_FRONTEND_ORIGIN="*")
    with pytest.raises(ForbiddenError):
        verify_csrf_origin(
            _build_request(headers={"origin": "http://localhost:3000"}), wildcard_settings
        )

    # Bearer mode skips cookie CSRF check
    verify_csrf_origin(_build_request(method="POST", headers={}), bearer_settings)


@pytest.mark.unit
def test_extract_client_ip_respects_trusted_proxy_count() -> None:
    req = _build_request(headers={"x-forwarded-for": "1.1.1.1, 203.0.113.9, 10.0.0.5"})
    assert extract_client_ip(req, 0) == "127.0.0.1"
    assert extract_client_ip(req, 1) == "10.0.0.5"
    assert extract_client_ip(req, 2) == "203.0.113.9"
    assert extract_client_ip(req, 5) == "127.0.0.1"


@pytest.mark.unit
async def test_default_rebind_credential_owner_is_noop() -> None:
    fake_session = _FakeAsyncSession()
    result = await rebind_credential_owner(fake_session, uuid4(), uuid4())  # type: ignore[arg-type]
    assert result == 0


@pytest.mark.unit
async def test_register_invokes_rebind_hook_inside_same_tx_and_rolls_back_on_error() -> None:
    hasher = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1, type=Type.ID)
    sem = asyncio.Semaphore(1)
    anon_session_id = uuid4()
    principal = Principal(
        session_id=anon_session_id,
        user_id=None,
        email=None,
        is_anonymous=True,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )

    recorded: list[tuple[Any, UUID, UUID, bool]] = []

    async def spy_hook(session: Any, from_sid: UUID, to_uid: UUID) -> int:
        recorded.append((session, from_sid, to_uid, session.in_transaction()))
        return 2

    svc = AuthService(
        session_ttl_hours=24,
        ip_hash_key="f" * 32,
        password_hasher=hasher,
        argon2_semaphore=sem,
        rebind_hook=spy_hook,
    )
    fake_db = _FakeAsyncSession()
    # 1) existing email lookup -> None
    # 2) update workspaces -> rowcount 1
    # 3) update conversations -> rowcount 0
    # 4) anon routing_configs -> []
    # 5) anon fallback_priorities -> []
    # 6) revoke old anon session -> rowcount 1
    fake_db.exec_results = [
        _FakeResult(scalar=None),
        _FakeResult(rowcount=1),
        _FakeResult(rowcount=0),
        _FakeResult(scalars=[]),
        _FakeResult(scalars=[]),
        _FakeResult(rowcount=1),
    ]

    result = await svc.register(
        fake_db,  # type: ignore[arg-type]
        current_principal=principal,
        email="Alice@Example.com",
        password="strong-password-123",  # noqa: S106
        client_ip="127.0.0.1",
    )
    assert result.email == "alice@example.com"
    assert result.migrated_workspaces == 1
    assert result.migrated_credentials == 2
    assert len(recorded) == 1
    hook_session, hook_from, hook_to, was_in_tx = recorded[0]
    assert hook_session is fake_db
    assert hook_from == anon_session_id
    assert hook_to == result.principal.user_id
    assert was_in_tx is True
    assert fake_db.committed is True

    # Failure inside hook rolls back transaction cleanly
    async def failing_hook(_session: Any, _from_sid: UUID, _to_uid: UUID) -> int:
        msg = "aad re-wrap failed"
        raise RuntimeError(msg)

    svc_fail = AuthService(
        session_ttl_hours=24,
        ip_hash_key="f" * 32,
        password_hasher=hasher,
        argon2_semaphore=sem,
        rebind_hook=failing_hook,
    )
    fake_db_fail = _FakeAsyncSession()
    fake_db_fail.exec_results = [
        _FakeResult(scalar=None),
        _FakeResult(rowcount=1),
        _FakeResult(rowcount=0),
        _FakeResult(scalars=[]),
        _FakeResult(scalars=[]),
    ]
    with pytest.raises(RuntimeError, match="aad re-wrap failed"):
        await svc_fail.register(
            fake_db_fail,  # type: ignore[arg-type]
            current_principal=principal,
            email="bob@example.com",
            password="strong-password-123",  # noqa: S106
            client_ip=None,
        )
    assert fake_db_fail.rolled_back is True
    assert fake_db_fail.committed is False


@pytest.mark.unit
async def test_register_maps_concurrent_duplicate_email_integrity_error_to_422() -> None:
    hasher = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1, type=Type.ID)
    sem = asyncio.Semaphore(1)
    principal = Principal(
        session_id=uuid4(),
        user_id=None,
        email=None,
        is_anonymous=True,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )

    class _RaceSession(_FakeAsyncSession):
        async def flush(self) -> None:
            orig = MagicMock()
            orig.sqlstate = "23505"
            orig.pgcode = "23505"
            stmt = "INSERT INTO users ..."
            raise IntegrityError(stmt, {}, orig)

    svc = AuthService(
        session_ttl_hours=24,
        ip_hash_key="f" * 32,
        password_hasher=hasher,
        argon2_semaphore=sem,
    )
    race_db = _RaceSession()
    race_db.exec_results = [_FakeResult(scalar=None)]

    with pytest.raises(ProvenaValidationError, match="already exists"):
        await svc.register(
            race_db,  # type: ignore[arg-type]
            current_principal=principal,
            email="race@example.com",
            password="strong-password-123",  # noqa: S106
            client_ip=None,
        )
    assert race_db.rolled_back is True


@pytest.mark.unit
async def test_login_unknown_email_uses_uniform_401_and_dummy_verify() -> None:
    hasher = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1, type=Type.ID)
    sem = asyncio.Semaphore(1)
    svc = AuthService(
        session_ttl_hours=24,
        ip_hash_key="f" * 32,
        password_hasher=hasher,
        argon2_semaphore=sem,
    )
    fake_db = _FakeAsyncSession()
    fake_db.exec_results = [_FakeResult(scalar=None)]

    with pytest.raises(UnauthorizedError, match="Invalid email or password"):
        await svc.login(
            fake_db,  # type: ignore[arg-type]
            email="nobody@example.com",
            password="some-password",  # noqa: S106
            current_principal=None,
            merge_anonymous_workspaces=False,
            client_ip=None,
        )
