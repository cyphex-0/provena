from __future__ import annotations

import ipaddress
from typing import TYPE_CHECKING
from urllib.parse import urlparse

from provena.core.errors import DemoReadOnlyError, ForbiddenError, NotFoundError
from provena.db.models.workspace import Workspace

if TYPE_CHECKING:
    from uuid import UUID

    from fastapi import Request, Response
    from sqlalchemy.ext.asyncio import AsyncSession

    from provena.auth.service import Principal
    from provena.core.config import Settings

SESSION_COOKIE_NAME = "provena_session"
_STATE_CHANGING_METHODS: frozenset[str] = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _parse_origin_tuple(raw_origin: str) -> tuple[str, str, int] | None:
    cleaned = raw_origin.strip()
    if not cleaned or cleaned == "*" or cleaned.lower() == "null":
        return None
    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"} or not parsed.hostname:
        return None
    try:
        raw_port = parsed.port
    except ValueError:
        return None
    port = raw_port if raw_port is not None else (443 if scheme == "https" else 80)
    return (scheme, parsed.hostname.lower(), port)


def set_session_cookie(response: Response, token: str, settings: Settings) -> None:
    """Attach an HttpOnly SameSite=Lax session cookie honoring COOKIE_SECURE and COOKIE_DOMAIN."""
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=settings.SESSION_TTL_HOURS * 3600,
        path="/",
        domain=settings.COOKIE_DOMAIN or None,
        secure=settings.COOKIE_SECURE,
        httponly=True,
        samesite="lax",
    )


def clear_session_cookie(response: Response, settings: Settings) -> None:
    """Expire the session cookie cleanly using matching scope attributes."""
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        domain=settings.COOKIE_DOMAIN or None,
        secure=settings.COOKIE_SECURE,
        httponly=True,
        samesite="lax",
    )


def extract_session_token(request: Request, settings: Settings) -> str | None:
    """Extract the session credential strictly matching AUTH_TRANSPORT (no dual fallback)."""
    if settings.AUTH_TRANSPORT == "cookie":
        raw_cookie = request.cookies.get(SESSION_COOKIE_NAME)
        if raw_cookie and raw_cookie.strip():
            return raw_cookie.strip()
        return None

    auth_header = request.headers.get("authorization")
    if not auth_header:
        return None
    parts = auth_header.strip().split()
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1]:  # noqa: PLR2004
        return None
    return parts[1]


def verify_csrf_origin(request: Request, settings: Settings) -> None:
    """Enforce exact Origin header match against PUBLIC_FRONTEND_ORIGIN in cookie mode."""
    if settings.AUTH_TRANSPORT != "cookie":
        return
    if request.method.upper() not in _STATE_CHANGING_METHODS:
        return

    expected = _parse_origin_tuple(settings.PUBLIC_FRONTEND_ORIGIN)
    actual_header = request.headers.get("origin")
    actual = _parse_origin_tuple(actual_header) if actual_header is not None else None
    if expected is None or actual is None or actual != expected:
        msg = "Invalid or missing request origin."
        raise ForbiddenError(msg)


def _canonicalize_ip(raw_ip: str | None) -> str | None:
    if raw_ip is None:
        return None
    cleaned = raw_ip.strip()
    if not cleaned:
        return None
    try:
        parsed = ipaddress.ip_address(cleaned)
    except ValueError:
        return None
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        return str(parsed.ipv4_mapped)
    return str(parsed)


def extract_client_ip(request: Request, trusted_proxy_count: int) -> str | None:
    """Extract canonical client IP counting TRUSTED_PROXY_COUNT hops from the right of XFF."""
    raw_fallback = request.client.host if request.client is not None else None
    fallback = _canonicalize_ip(raw_fallback) or raw_fallback
    if trusted_proxy_count <= 0:
        return fallback
    header_lines = (
        request.headers.getlist("x-forwarded-for")
        if hasattr(request.headers, "getlist")
        else [request.headers.get("x-forwarded-for", "")]
    )
    hops: list[str] = []
    for line in header_lines:
        hops.extend(part.strip() for part in line.split(",") if part.strip())
    if len(hops) < trusted_proxy_count:
        return fallback
    selected = _canonicalize_ip(hops[-trusted_proxy_count])
    return selected if selected is not None else fallback


def principal_owns_workspace(principal: Principal, workspace: Workspace) -> bool:
    """Return True iff the caller owns the non-demo workspace."""
    if workspace.is_demo:
        return False
    if principal.user_id is not None:
        return workspace.owner_user_id == principal.user_id
    return workspace.owner_session_id == principal.session_id


async def get_workspace_for_read(
    workspace_id: UUID,
    principal: Principal,
    session: AsyncSession,
) -> Workspace:
    """Load a workspace readable by caller (canonical Demo or owned); else 404."""
    workspace = await session.get(Workspace, workspace_id)
    if workspace is None:
        msg = "Workspace not found."
        raise NotFoundError(msg)
    if workspace.is_demo or principal_owns_workspace(principal, workspace):
        return workspace
    msg = "Workspace not found."
    raise NotFoundError(msg)


async def get_workspace_for_mutation(
    workspace_id: UUID,
    principal: Principal,
    session: AsyncSession,
) -> Workspace:
    """Load a workspace mutable by caller (403 DEMO_READ_ONLY on Demo; 404 otherwise)."""
    workspace = await session.get(Workspace, workspace_id)
    if workspace is None:
        msg = "Workspace not found."
        raise NotFoundError(msg)
    if workspace.is_demo:
        raise DemoReadOnlyError
    if not principal_owns_workspace(principal, workspace):
        msg = "Workspace not found."
        raise NotFoundError(msg)
    return workspace
