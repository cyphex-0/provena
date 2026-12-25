from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from provena.core.errors import ForbiddenError, ProvenaValidationError, UnauthorizedError
from provena.core.security import (
    MAX_PASSWORD_CHARS,
    MIN_PASSWORD_CHARS,
    generate_session_token,
    hash_client_ip,
    hash_password,
    hash_session_token,
    verify_password,
)
from provena.db.models.chat import Conversation
from provena.db.models.identity import User, UserSession
from provena.db.models.provider import FallbackPriority, RoutingConfig
from provena.db.models.workspace import Workspace

if TYPE_CHECKING:
    import asyncio

    from argon2 import PasswordHasher

    from provena.storage.base import ObjectStorage

RebindCredentialOwnerHook = Callable[[AsyncSession, UUID, UUID], Awaitable[int]]

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_MAX_EMAIL_LEN = 254


@dataclass(frozen=True)
class Principal:
    """Authenticated anonymous or registered caller identity."""

    session_id: UUID
    user_id: UUID | None
    email: str | None
    is_anonymous: bool
    expires_at: datetime


@dataclass(frozen=True)
class SessionResult:
    principal: Principal
    raw_token: str
    is_new: bool


@dataclass(frozen=True)
class RegisterResult:
    principal: Principal
    raw_token: str
    email: str
    migrated_workspaces: int
    migrated_credentials: int


@dataclass(frozen=True)
class LoginResult:
    principal: Principal
    raw_token: str
    email: str
    merged_workspaces: int


async def rebind_credential_owner(
    session: AsyncSession,
    from_session_id: UUID,
    to_user_id: UUID,
) -> int:
    """Transactional hook re-wrapping anonymous BYOK credentials to the new user AAD.

    Delegates to ``provena.providers.credentials.rebind_credential_owner`` so direct
    ``AuthService`` callers without an injected ``rebind_hook`` never silently leave
    orphaned session-AAD ciphertext behind.
    """
    from provena.providers.credentials import (  # noqa: PLC0415 — avoids import cycle
        rebind_credential_owner as _rebind_credentials,
    )

    return await _rebind_credentials(session, from_session_id, to_user_id)


def _normalize_email(email: str) -> str:
    cleaned = email.strip().lower()
    if (
        not cleaned
        or len(cleaned) > _MAX_EMAIL_LEN
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned)  # noqa: PLR2004
        or not _EMAIL_RE.match(cleaned)
    ):
        msg = "Please provide a valid email address."
        raise ProvenaValidationError(msg)
    return cleaned


def _validate_new_password(password: str) -> None:
    if len(password) < MIN_PASSWORD_CHARS:
        msg = f"Password must be at least {MIN_PASSWORD_CHARS} characters long."
        raise ProvenaValidationError(msg)
    if len(password) > MAX_PASSWORD_CHARS:
        msg = f"Password must be at most {MAX_PASSWORD_CHARS} characters long."
        raise ProvenaValidationError(msg)


def _is_duplicate_email_error(exc: IntegrityError) -> bool:
    orig: Any = getattr(exc, "orig", None)
    sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    if str(sqlstate) != "23505":
        return False
    combined = f"{orig} {exc}".lower()
    return "email" in combined or "uq_users_email" in combined or "users" in combined


def _rowcount_as_int(result: Any) -> int:
    raw = getattr(result, "rowcount", 0)
    return int(raw) if isinstance(raw, int) and raw > 0 else 0


async def _migrate_routing_and_fallbacks(
    session: AsyncSession,
    from_session_id: UUID,
    to_user_id: UUID,
) -> None:
    anon_routing = list(
        (
            await session.execute(
                select(RoutingConfig).where(RoutingConfig.owner_session_id == from_session_id)
            )
        )
        .scalars()
        .all()
    )
    if anon_routing:
        existing_roles = set(
            (
                await session.execute(
                    select(RoutingConfig.role).where(RoutingConfig.owner_user_id == to_user_id)
                )
            )
            .scalars()
            .all()
        )
        for rc_row in anon_routing:
            if rc_row.role in existing_roles:
                await session.delete(rc_row)
            else:
                rc_row.owner_user_id = to_user_id
                rc_row.owner_session_id = None
                existing_roles.add(rc_row.role)

    anon_fallbacks = list(
        (
            await session.execute(
                select(FallbackPriority).where(FallbackPriority.owner_session_id == from_session_id)
            )
        )
        .scalars()
        .all()
    )
    if anon_fallbacks:
        existing_pairs = {
            (row.role_group, row.priority_order)
            for row in (
                await session.execute(
                    select(FallbackPriority).where(FallbackPriority.owner_user_id == to_user_id)
                )
            )
            .scalars()
            .all()
        }
        for fp_row in anon_fallbacks:
            pair = (fp_row.role_group, fp_row.priority_order)
            if pair in existing_pairs:
                await session.delete(fp_row)
            else:
                fp_row.owner_user_id = to_user_id
                fp_row.owner_session_id = None
                existing_pairs.add(pair)


async def _revoke_anonymous_session_in_place(
    session: AsyncSession,
    from_session_id: UUID,
    now: datetime,
) -> None:
    # Rotate token hash to a dead random value and expire in place (do NOT DELETE), so any
    # un-migrated ON DELETE CASCADE rows tied to owner_session_id are never silently wiped.
    dead_token_hash = hash_session_token(generate_session_token())
    await session.execute(
        update(UserSession)
        .where(UserSession.id == from_session_id)
        .values(
            session_token_hash=dead_token_hash,
            expires_at=now - timedelta(seconds=1),
        )
    )


async def _end_read_tx(session: AsyncSession) -> None:
    if session.in_transaction():
        await session.rollback()


class AuthService:
    """Identity, session lifecycle, Argon2id account auth, and atomic migration service."""

    def __init__(
        self,
        *,
        session_ttl_hours: int,
        ip_hash_key: str,
        password_hasher: PasswordHasher,
        argon2_semaphore: asyncio.Semaphore,
        rebind_hook: RebindCredentialOwnerHook | None = None,
    ) -> None:
        self._session_ttl = timedelta(hours=session_ttl_hours)
        self._ip_hash_key = ip_hash_key
        self._password_hasher = password_hasher
        self._argon2_semaphore = argon2_semaphore
        self._rebind_hook = rebind_hook
        self._dummy_password_hash: str | None = None

    def _resolve_rebind_hook(self) -> RebindCredentialOwnerHook:
        return self._rebind_hook if self._rebind_hook is not None else rebind_credential_owner

    async def _ensure_dummy_hash(self) -> str:
        if self._dummy_password_hash is None:
            self._dummy_password_hash = await hash_password(
                generate_session_token(),
                hasher=self._password_hasher,
                argon2_semaphore=self._argon2_semaphore,
            )
        return self._dummy_password_hash

    async def _migrate_owner_resources(
        self,
        session: AsyncSession,
        from_session_id: UUID,
        to_user_id: UUID,
        now: datetime,
    ) -> tuple[int, int]:
        ws_result = await session.execute(
            update(Workspace)
            .where(Workspace.is_demo.is_(False), Workspace.owner_session_id == from_session_id)
            .values(owner_user_id=to_user_id, owner_session_id=None, updated_at=now)
        )
        migrated_workspaces = _rowcount_as_int(ws_result)

        await session.execute(
            update(Conversation)
            .where(Conversation.owner_session_id == from_session_id)
            .values(owner_user_id=to_user_id, owner_session_id=None, updated_at=now)
        )

        await _migrate_routing_and_fallbacks(session, from_session_id, to_user_id)

        hook = self._resolve_rebind_hook()
        migrated_credentials = await hook(session, from_session_id, to_user_id)
        await _revoke_anonymous_session_in_place(session, from_session_id, now)
        return migrated_workspaces, int(migrated_credentials)

    async def get_principal_by_token(
        self,
        session: AsyncSession,
        *,
        raw_token: str,
    ) -> Principal | None:
        """Read-only lookup validating an active, unexpired session token."""
        if not raw_token or not raw_token.strip():
            return None
        token_hash = hash_session_token(raw_token)
        now = datetime.now(UTC)
        stmt = (
            select(UserSession, User.email)
            .outerjoin(User, User.id == UserSession.user_id)
            .where(
                UserSession.session_token_hash == token_hash,
                UserSession.expires_at > now,
            )
        )
        row = (await session.execute(stmt)).first()
        if row is None:
            return None
        sess: UserSession = row[0]
        email: str | None = row[1]
        return Principal(
            session_id=sess.id,
            user_id=sess.user_id,
            email=email,
            is_anonymous=sess.is_anonymous,
            expires_at=sess.expires_at,
        )

    async def bootstrap_or_validate_session(
        self,
        session: AsyncSession,
        *,
        existing_token: str | None,
        client_ip: str | None,
    ) -> SessionResult:
        """Validate and extend an existing session, or issue a new anonymous CSPRNG session."""
        now = datetime.now(UTC)
        new_expiry = now + self._session_ttl

        if existing_token and existing_token.strip():
            token_hash = hash_session_token(existing_token)
            stmt = (
                select(UserSession, User.email)
                .outerjoin(User, User.id == UserSession.user_id)
                .where(
                    UserSession.session_token_hash == token_hash,
                    UserSession.expires_at > now,
                )
            )
            row = (await session.execute(stmt)).first()
            if row is not None:
                sess: UserSession = row[0]
                email: str | None = row[1]
                sess.last_seen_at = now
                sess.expires_at = new_expiry
                await session.commit()
                return SessionResult(
                    principal=Principal(
                        session_id=sess.id,
                        user_id=sess.user_id,
                        email=email,
                        is_anonymous=sess.is_anonymous,
                        expires_at=new_expiry,
                    ),
                    raw_token=existing_token.strip(),
                    is_new=False,
                )
            await _end_read_tx(session)

        raw_token = generate_session_token()
        token_hash = hash_session_token(raw_token)
        ip_digest = hash_client_ip(client_ip, key=self._ip_hash_key)
        sess_obj = UserSession(
            id=uuid4(),
            user_id=None,
            session_token_hash=token_hash,
            is_anonymous=True,
            expires_at=new_expiry,
            last_seen_at=now,
            ip_hash=ip_digest,
        )
        async with session.begin():
            session.add(sess_obj)

        return SessionResult(
            principal=Principal(
                session_id=sess_obj.id,
                user_id=None,
                email=None,
                is_anonymous=True,
                expires_at=new_expiry,
            ),
            raw_token=raw_token,
            is_new=True,
        )

    async def register(
        self,
        session: AsyncSession,
        *,
        current_principal: Principal,
        email: str,
        password: str,
        client_ip: str | None,
    ) -> RegisterResult:
        """Upgrade an anonymous session to a permanent Argon2id account atomically."""
        if not current_principal.is_anonymous or current_principal.user_id is not None:
            msg = "Sign out before registering a new account."
            raise ForbiddenError(msg)

        normalized_email = _normalize_email(email)
        _validate_new_password(password)

        existing = (
            await session.execute(select(User.id).where(User.email == normalized_email))
        ).scalar_one_or_none()
        await _end_read_tx(session)
        if existing is not None:
            msg = "An account with this email already exists."
            raise ProvenaValidationError(msg)

        # Hash strictly outside DB write transaction so no connection is held idle during Argon2id.
        password_hash = await hash_password(
            password,
            hasher=self._password_hasher,
            argon2_semaphore=self._argon2_semaphore,
        )

        now = datetime.now(UTC)
        new_expiry = now + self._session_ttl
        new_raw_token = generate_session_token()
        new_token_hash = hash_session_token(new_raw_token)
        ip_digest = hash_client_ip(client_ip, key=self._ip_hash_key)
        user = User(id=uuid4(), email=normalized_email, password_hash=password_hash)
        new_sess = UserSession(
            id=uuid4(),
            user_id=user.id,
            session_token_hash=new_token_hash,
            is_anonymous=False,
            expires_at=new_expiry,
            last_seen_at=now,
            ip_hash=ip_digest,
        )

        try:
            async with session.begin():
                session.add(user)
                await session.flush()
                migrated_workspaces, migrated_credentials = await self._migrate_owner_resources(
                    session,
                    current_principal.session_id,
                    user.id,
                    now,
                )
                session.add(new_sess)
        except IntegrityError as exc:
            if _is_duplicate_email_error(exc):
                msg = "An account with this email already exists."
                raise ProvenaValidationError(msg) from exc
            raise

        return RegisterResult(
            principal=Principal(
                session_id=new_sess.id,
                user_id=user.id,
                email=normalized_email,
                is_anonymous=False,
                expires_at=new_expiry,
            ),
            raw_token=new_raw_token,
            email=normalized_email,
            migrated_workspaces=migrated_workspaces,
            migrated_credentials=migrated_credentials,
        )

    async def login(  # noqa: PLR0913 — explicit login contract
        self,
        session: AsyncSession,
        *,
        email: str,
        password: str,
        current_principal: Principal | None,
        merge_anonymous_workspaces: bool,
        client_ip: str | None,
    ) -> LoginResult:
        """Authenticate via Argon2id and optionally merge an active anonymous session."""
        cleaned_email = email.strip().lower()
        user_id: UUID | None = None
        user_email: str | None = None
        stored_password_hash: str | None = None
        if cleaned_email and len(cleaned_email) <= _MAX_EMAIL_LEN:
            user = (
                await session.execute(select(User).where(User.email == cleaned_email))
            ).scalar_one_or_none()
            if user is not None:
                # Extract scalars BEFORE rollback() because rollback always expires ORM attrs.
                user_id = user.id
                user_email = user.email
                stored_password_hash = user.password_hash
            await _end_read_tx(session)

        if user_id is None or user_email is None or stored_password_hash is None:
            dummy_hash = await self._ensure_dummy_hash()
            await verify_password(
                password,
                dummy_hash,
                hasher=self._password_hasher,
                argon2_semaphore=self._argon2_semaphore,
            )
            msg = "Invalid email or password."
            raise UnauthorizedError(msg)

        valid = await verify_password(
            password,
            stored_password_hash,
            hasher=self._password_hasher,
            argon2_semaphore=self._argon2_semaphore,
        )
        if not valid:
            msg = "Invalid email or password."
            raise UnauthorizedError(msg)

        now = datetime.now(UTC)
        new_expiry = now + self._session_ttl
        new_raw_token = generate_session_token()
        new_token_hash = hash_session_token(new_raw_token)
        ip_digest = hash_client_ip(client_ip, key=self._ip_hash_key)
        new_sess = UserSession(
            id=uuid4(),
            user_id=user_id,
            session_token_hash=new_token_hash,
            is_anonymous=False,
            expires_at=new_expiry,
            last_seen_at=now,
            ip_hash=ip_digest,
        )

        merged_workspaces = 0
        async with session.begin():
            if (
                merge_anonymous_workspaces
                and current_principal is not None
                and current_principal.is_anonymous
                and current_principal.user_id is None
            ):
                merged_workspaces, _ = await self._migrate_owner_resources(
                    session,
                    current_principal.session_id,
                    user_id,
                    now,
                )
            session.add(new_sess)

        return LoginResult(
            principal=Principal(
                session_id=new_sess.id,
                user_id=user_id,
                email=user_email,
                is_anonymous=False,
                expires_at=new_expiry,
            ),
            raw_token=new_raw_token,
            email=user_email,
            merged_workspaces=merged_workspaces,
        )

    async def logout(
        self,
        session: AsyncSession,
        *,
        principal: Principal,
        storage: ObjectStorage | None = None,
    ) -> None:
        """Revoke the session row and purge anonymous workspace storage prefixes first."""
        if principal.is_anonymous and storage is not None:
            workspace_ids = list(
                (
                    await session.execute(
                        select(Workspace.id).where(
                            Workspace.is_demo.is_(False),
                            Workspace.owner_session_id == principal.session_id,
                        )
                    )
                )
                .scalars()
                .all()
            )
            await _end_read_tx(session)
            # Clean storage BEFORE committing session delete so transient failures stay retryable.
            for ws_id in workspace_ids:
                await storage.delete_prefix(f"workspaces/{ws_id}/")

        async with session.begin():
            if principal.is_anonymous:
                # Delete conversations first to break PostgreSQL's diamond-FK cascade collision
                # on anonymous user_sessions -> workspaces -> message_citations.
                await session.execute(
                    delete(Conversation).where(
                        Conversation.owner_session_id == principal.session_id
                    )
                )
            await session.execute(delete(UserSession).where(UserSession.id == principal.session_id))
