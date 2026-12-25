from __future__ import annotations

from typing import TYPE_CHECKING, Literal

import httpx
import structlog

from provena.core.errors import TurnstileFailedError, TurnstileRequiredError

if TYPE_CHECKING:
    from provena.core.config import Settings

TurnstileMode = Literal["off", "optional"]

DEFAULT_TURNSTILE_VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
DEFAULT_TURNSTILE_TIMEOUT_SECONDS = 5.0
MAX_TURNSTILE_TOKEN_CHARS = 2048

logger = structlog.get_logger("provena.auth.turnstile")


class TurnstileVerifier:
    """Fail-closed Cloudflare Turnstile verifier active strictly on uncached Demo queries."""

    def __init__(  # noqa: PLR0913 — explicit config and DI transport hooks
        self,
        *,
        mode: TurnstileMode,
        secret_key: str | None,
        verify_url: str = DEFAULT_TURNSTILE_VERIFY_URL,
        timeout_seconds: float = DEFAULT_TURNSTILE_TIMEOUT_SECONDS,
        expected_hostname: str | None = None,
        expected_action: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._mode: TurnstileMode = mode
        self._secret_key = secret_key.strip() if secret_key and secret_key.strip() else None
        self._verify_url = verify_url
        self._timeout_seconds = timeout_seconds
        self._expected_hostname = (
            expected_hostname.strip().lower()
            if expected_hostname and expected_hostname.strip()
            else None
        )
        self._expected_action = (
            expected_action.strip() if expected_action and expected_action.strip() else None
        )
        self._transport = transport

    @classmethod
    def from_settings(cls, settings: Settings) -> TurnstileVerifier:
        secret = (
            settings.TURNSTILE_SECRET_KEY.get_secret_value()
            if settings.TURNSTILE_SECRET_KEY is not None
            else None
        )
        return cls(
            mode=settings.TURNSTILE_MODE,
            secret_key=secret,
        )

    @property
    def mode(self) -> TurnstileMode:
        return self._mode

    async def _post_siteverify(self, form_data: dict[str, str]) -> httpx.Response:
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout_seconds,
                follow_redirects=False,
                trust_env=False,
                transport=self._transport,
            ) as client:
                return await client.post(self._verify_url, data=form_data)
        except (httpx.HTTPError, ValueError):
            logger.warning("turnstile_siteverify_network_error")
            raise TurnstileFailedError from None

    def _validate_siteverify_payload(self, response: httpx.Response) -> None:
        if response.status_code != 200:  # noqa: PLR2004
            logger.warning("turnstile_siteverify_non_200", status_code=response.status_code)
            raise TurnstileFailedError

        try:
            payload = response.json()
        except ValueError:
            logger.warning("turnstile_siteverify_invalid_json")
            raise TurnstileFailedError from None

        if not isinstance(payload, dict) or payload.get("success") is not True:
            raise TurnstileFailedError

        if self._expected_hostname is not None:
            actual_host = payload.get("hostname")
            if not isinstance(actual_host, str) or actual_host.lower() != self._expected_hostname:
                raise TurnstileFailedError

        if self._expected_action is not None and payload.get("action") != self._expected_action:
            raise TurnstileFailedError

    async def verify(
        self,
        *,
        token: str | None,
        remote_ip: str | None = None,
        is_cached_starter: bool = False,
        has_byok: bool = False,
    ) -> bool:
        """Verify Turnstile strictly when mode='optional' on uncached non-BYOK Demo queries."""
        if self._mode == "off" or is_cached_starter or has_byok:
            return True

        cleaned_token = token.strip() if token is not None else ""
        if not cleaned_token:
            raise TurnstileRequiredError

        if self._secret_key is None:
            logger.warning("turnstile_misconfigured_missing_secret")
            raise TurnstileFailedError

        if len(cleaned_token) > MAX_TURNSTILE_TOKEN_CHARS:
            raise TurnstileFailedError

        form_data: dict[str, str] = {
            "secret": self._secret_key,
            "response": cleaned_token,
        }
        if remote_ip and remote_ip.strip():
            form_data["remoteip"] = remote_ip.strip()

        response = await self._post_siteverify(form_data)
        self._validate_siteverify_payload(response)
        return True
