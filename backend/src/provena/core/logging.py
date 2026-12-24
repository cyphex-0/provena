from __future__ import annotations

import base64
import binascii
import logging
import re
import sys
import threading
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

import structlog

if TYPE_CHECKING:
    from collections.abc import Iterator, MutableMapping

    from provena.core.config import Settings

REDACTED = "[REDACTED]"
_MIN_REGISTERED_SECRET_LEN = 6
_MAX_REDACTION_DEPTH = 32

_lock = threading.Lock()
_secret_refcounts: dict[str, int] = {}

_SENSITIVE_KEY_NAMES: frozenset[str] = frozenset(
    {
        "authorization",
        "proxyauthorization",
        "apikey",
        "xapikey",
        "xgoogapikey",
        "xinternalwakeuptoken",
        "cookie",
        "setcookie",
        "secret",
        "password",
        "passwd",
        "token",
        "accesstoken",
        "refreshtoken",
        "sessiontoken",
        "clientsecret",
        "privatekey",
        "encryptedsecret",
        "encrypteddek",
        "byokkey",
        "kek",
        "dek",
        "signature",
        "sig",
        "turnstiletoken",
        "turnstilesecret",
        "credential",
        "credentials",
        "dsn",
        "databaseurl",
        "redisurl",
    }
)

_AUTH_SCHEME_RE = re.compile(
    r"(?i)\b(bearer|basic)\s+[^\s\"',;)}\]]+",
)
_INLINE_HEADER_RE = re.compile(
    r"(?i)\b(authorization|proxy-authorization|x-api-key|x-goog-api-key|"
    r"x-internal-wakeup-token|api-key|cookie|set-cookie)\s*[:=]\s*[^\r\n,;\"']+",
)
_QUERY_SECRET_RE = re.compile(
    r"(?i)([?&](?:sig|signature|key|api_key|token|access_token|"
    r"x-amz-signature|x-amz-credential|x-amz-security-token)=)[^&#\s\"']+",
)
_DSN_PASSWORD_RE = re.compile(
    r"([a-zA-Z][a-zA-Z0-9+.\-]*://[^:/\s@]*:)[^@/\s]+(@)",
)
_PROVIDER_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:"
    r"AIza[0-9A-Za-z\-_]{20,}"
    r"|sk-or-v1-[0-9A-Za-z\-_]{16,}"
    r"|sk-ant-[0-9A-Za-z\-_]{16,}"
    r"|sk-[0-9A-Za-z\-_]{16,}"
    r"|gsk_[0-9A-Za-z\-_]{16,}"
    r"|jina_[0-9A-Za-z\-_]{16,}"
    r"|cfut_[0-9A-Za-z\-_]{16,}"
    r")(?![A-Za-z0-9\-_])"
)


def _normalize_key_name(key: str) -> str:
    return re.sub(r"[^a-z0-9]", "", key.lower())


def register_secret(value: str) -> None:
    """Register a dynamic secret string for exact recursive redaction."""
    if not value:
        return
    cleaned = value.strip()
    if len(cleaned) < _MIN_REGISTERED_SECRET_LEN:
        return
    with _lock:
        _secret_refcounts[cleaned] = _secret_refcounts.get(cleaned, 0) + 1


def unregister_secret(value: str) -> None:
    """Decrement refcount and remove a previously registered secret."""
    if not value:
        return
    cleaned = value.strip()
    with _lock:
        count = _secret_refcounts.get(cleaned)
        if count is None:
            return
        if count <= 1:
            _secret_refcounts.pop(cleaned, None)
        else:
            _secret_refcounts[cleaned] = count - 1


@contextmanager
def registered_secret(value: str) -> Iterator[None]:
    """Temporarily register a decrypted secret for the duration of an outbound call."""
    register_secret(value)
    try:
        yield
    finally:
        unregister_secret(value)


def clear_registered_secrets() -> None:
    """Clear all dynamically registered secrets (primarily for test isolation)."""
    with _lock:
        _secret_refcounts.clear()


def _register_url_password(raw_url: str) -> None:
    parsed = urlparse(raw_url)
    if parsed.password:
        register_secret(parsed.password)


def register_env_secrets(settings: Settings) -> None:
    """Register configured secrets without decoding raw binary AES KEK bytes as UTF-8."""
    for secret_str in settings.BYOK_KEK_KEYS.values():
        kek_b64 = secret_str.get_secret_value().strip()
        register_secret(kek_b64)
        try:
            decoded_bytes = base64.b64decode(kek_b64, validate=True)
        except (binascii.Error, ValueError):
            continue
        # Register hex encoding only — never call .decode("utf-8") on binary KEK bytes.
        register_secret(decoded_bytes.hex())

    optional_secrets = (
        settings.BYOK_FINGERPRINT_KEY,
        settings.ASSET_URL_SIGNING_KEY,
        settings.INTERNAL_WAKEUP_TOKEN,
        settings.S3_ACCESS_KEY_ID,
        settings.S3_SECRET_ACCESS_KEY,
        settings.TURNSTILE_SECRET_KEY,
        settings.SYSTEM_GEMINI_API_KEY,
        settings.SYSTEM_OPENROUTER_API_KEY,
        settings.SYSTEM_GROQ_API_KEY,
        settings.SYSTEM_CF_API_TOKEN,
        settings.SYSTEM_JINA_API_KEY,
        settings.SYSTEM_COHERE_API_KEY,
    )
    for item in optional_secrets:
        if item is not None:
            register_secret(item.get_secret_value())

    for dsn_secret in (settings.DATABASE_URL, settings.DATABASE_URL_DIRECT, settings.REDIS_URL):
        if dsn_secret is not None:
            _register_url_password(dsn_secret.get_secret_value())


def _snapshot_registered_secrets() -> list[str]:
    with _lock:
        if not _secret_refcounts:
            return []
        return sorted(_secret_refcounts.keys(), key=len, reverse=True)


def redact_text(text: str) -> str:
    """Scrub registered secrets, auth headers, tokens, query signatures, and DSN passwords."""
    if not text:
        return text
    result = text
    for secret in _snapshot_registered_secrets():
        if secret in result:
            result = result.replace(secret, REDACTED)
    result = _AUTH_SCHEME_RE.sub(lambda m: f"{m.group(1)} {REDACTED}", result)
    result = _INLINE_HEADER_RE.sub(lambda m: f"{m.group(1)}: {REDACTED}", result)
    result = _QUERY_SECRET_RE.sub(lambda m: f"{m.group(1)}{REDACTED}", result)
    result = _DSN_PASSWORD_RE.sub(lambda m: f"{m.group(1)}{REDACTED}{m.group(2)}", result)
    return _PROVIDER_TOKEN_RE.sub(REDACTED, result)


def _redact_mapping(
    value: dict[Any, Any],
    *,
    depth: int,
    seen: set[int],
) -> dict[Any, Any]:
    out: dict[Any, Any] = {}
    for raw_k, raw_v in value.items():
        safe_k = redact_text(raw_k) if isinstance(raw_k, str) else raw_k
        key_hint = raw_k if isinstance(raw_k, str) else str(raw_k)
        out[safe_k] = _redact_recursive(
            raw_v,
            key_hint=key_hint,
            depth=depth + 1,
            seen=seen,
        )
    return out


def _redact_container(value: Any, *, depth: int, seen: set[int]) -> Any:
    obj_id = id(value)
    if obj_id in seen:
        return "<cycle>"
    seen.add(obj_id)
    try:
        if isinstance(value, dict):
            return _redact_mapping(value, depth=depth, seen=seen)
        if isinstance(value, list):
            return [
                _redact_recursive(item, key_hint=None, depth=depth + 1, seen=seen) for item in value
            ]
        if isinstance(value, tuple):
            return tuple(
                _redact_recursive(item, key_hint=None, depth=depth + 1, seen=seen) for item in value
            )
        items = [
            _redact_recursive(item, key_hint=None, depth=depth + 1, seen=seen) for item in value
        ]
        return frozenset(items) if isinstance(value, frozenset) else set(items)
    finally:
        seen.discard(obj_id)


def _redact_recursive(
    value: Any,
    *,
    key_hint: str | None,
    depth: int,
    seen: set[int],
) -> Any:
    if (
        key_hint is not None and _normalize_key_name(key_hint) in _SENSITIVE_KEY_NAMES
    ) or depth >= _MAX_REDACTION_DEPTH:
        return REDACTED
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, (dict, list, tuple, set, frozenset)):
        return _redact_container(value, depth=depth, seen=seen)
    if isinstance(value, str):
        text = value
    elif isinstance(value, bytes):
        text = value.decode("utf-8", errors="replace")
    elif isinstance(value, BaseException):
        text = f"{type(value).__name__}: {value}"
    else:
        text = str(value)
    return redact_text(text)


def redact_value(value: Any, *, key_hint: str | None = None) -> Any:
    """Recursively redact secrets across nested dicts, sequences, sets, strings, and exceptions."""
    return _redact_recursive(value, key_hint=key_hint, depth=0, seen=set())


def redact_secrets_processor(
    _logger: Any,
    _method_name: str,
    event_dict: MutableMapping[str, Any],
) -> MutableMapping[str, Any]:
    """structlog processor scrubbing secrets from events, metadata, and formatted tracebacks."""
    return {
        k: redact_value(v, key_hint=k if isinstance(k, str) else None)
        for k, v in event_dict.items()
    }


def bind_log_context(**kwargs: Any) -> None:
    """Bind correlation identifiers (request_id, workspace_id, job_id, provider_id)."""
    structlog.contextvars.bind_contextvars(**kwargs)


def unbind_log_context(*keys: str) -> None:
    """Remove correlation identifiers from the current async/thread context."""
    structlog.contextvars.unbind_contextvars(*keys)


def clear_log_context() -> None:
    """Clear all bound structlog context variables."""
    structlog.contextvars.clear_contextvars()


def configure_logging(log_level: str = "INFO", *, stream: Any | None = None) -> None:
    """Configure structured JSON logging with traceback rendering prior to secret redaction."""
    numeric_level = getattr(logging, log_level.upper(), logging.INFO)
    target_stream = sys.stdout if stream is None else stream

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.StackInfoRenderer(),
            # Format tracebacks BEFORE redaction so exception text & frames are scrubbed.
            structlog.processors.format_exc_info,
            redact_secrets_processor,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(numeric_level),
        logger_factory=structlog.PrintLoggerFactory(file=target_stream),
        cache_logger_on_first_use=False,
    )
