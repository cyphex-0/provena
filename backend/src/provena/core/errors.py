from __future__ import annotations

import uuid
from enum import StrEnum
from typing import TYPE_CHECKING, Any

import structlog
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from provena.core.logging import redact_text, redact_value

if TYPE_CHECKING:
    from fastapi import FastAPI, Request

_GENERIC_INTERNAL_MESSAGE = (
    "An unexpected internal error occurred. Please retry or reference the request ID."
)


class ErrorCode(StrEnum):
    """Exact 24 machine error codes locked in implementation.md §4.3 & master-api-contract.md."""

    VALIDATION_ERROR = "VALIDATION_ERROR"
    UNAUTHORIZED = "UNAUTHORIZED"
    FORBIDDEN = "FORBIDDEN"
    DEMO_READ_ONLY = "DEMO_READ_ONLY"
    NOT_FOUND = "NOT_FOUND"
    FILE_TOO_LARGE = "FILE_TOO_LARGE"
    TOO_MANY_FILES = "TOO_MANY_FILES"
    UNSUPPORTED_FILE_TYPE = "UNSUPPORTED_FILE_TYPE"
    ENCRYPTED_OR_CORRUPTED_FILE = "ENCRYPTED_OR_CORRUPTED_FILE"
    DUPLICATE_SKIPPED = "DUPLICATE_SKIPPED"
    VERSION_CONFLICT = "VERSION_CONFLICT"
    WORKSPACE_EMPTY = "WORKSPACE_EMPTY"
    REINDEX_REQUIRED = "REINDEX_REQUIRED"
    ALL_PROVIDERS_RATE_LIMITED = "ALL_PROVIDERS_RATE_LIMITED"
    DEMO_QUOTA_EXHAUSTED = "DEMO_QUOTA_EXHAUSTED"
    DEMO_RATE_LIMITED = "DEMO_RATE_LIMITED"
    TURNSTILE_REQUIRED = "TURNSTILE_REQUIRED"
    TURNSTILE_FAILED = "TURNSTILE_FAILED"
    SSRF_BLOCKED = "SSRF_BLOCKED"
    PROVIDER_AUTH_FAILED = "PROVIDER_AUTH_FAILED"
    PROVIDER_TIMEOUT = "PROVIDER_TIMEOUT"
    VISION_LIMIT_REACHED = "VISION_LIMIT_REACHED"
    EXPORT_PDF_FALLBACK_REQUIRED = "EXPORT_PDF_FALLBACK_REQUIRED"
    INTERNAL_ERROR = "INTERNAL_ERROR"


ERROR_HTTP_STATUS: dict[ErrorCode, int] = {
    ErrorCode.VALIDATION_ERROR: 422,
    ErrorCode.UNAUTHORIZED: 401,
    ErrorCode.FORBIDDEN: 403,
    ErrorCode.DEMO_READ_ONLY: 403,
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.FILE_TOO_LARGE: 413,
    ErrorCode.TOO_MANY_FILES: 400,
    ErrorCode.UNSUPPORTED_FILE_TYPE: 415,
    ErrorCode.ENCRYPTED_OR_CORRUPTED_FILE: 422,
    ErrorCode.DUPLICATE_SKIPPED: 409,
    ErrorCode.VERSION_CONFLICT: 409,
    ErrorCode.WORKSPACE_EMPTY: 409,
    ErrorCode.REINDEX_REQUIRED: 409,
    ErrorCode.ALL_PROVIDERS_RATE_LIMITED: 429,
    ErrorCode.DEMO_QUOTA_EXHAUSTED: 429,
    ErrorCode.DEMO_RATE_LIMITED: 429,
    ErrorCode.TURNSTILE_REQUIRED: 403,
    ErrorCode.TURNSTILE_FAILED: 403,
    ErrorCode.SSRF_BLOCKED: 403,
    # Critical session-safety rule: NEVER 401, so clients never wipe Provena bearer tokens.
    ErrorCode.PROVIDER_AUTH_FAILED: 502,
    ErrorCode.PROVIDER_TIMEOUT: 504,
    ErrorCode.VISION_LIMIT_REACHED: 429,
    ErrorCode.EXPORT_PDF_FALLBACK_REQUIRED: 503,
    ErrorCode.INTERNAL_ERROR: 500,
}

_DEFAULT_MESSAGES: dict[ErrorCode, str] = {
    ErrorCode.VALIDATION_ERROR: "Request validation failed.",
    ErrorCode.UNAUTHORIZED: "Authentication required or session expired.",
    ErrorCode.FORBIDDEN: "You do not have permission to perform this action.",
    ErrorCode.DEMO_READ_ONLY: "The canonical Demo Workspace is read-only.",
    ErrorCode.NOT_FOUND: "Requested resource was not found.",
    ErrorCode.FILE_TOO_LARGE: "Uploaded file exceeds the maximum allowed size.",
    ErrorCode.TOO_MANY_FILES: "Upload batch exceeds the maximum allowed file count.",
    ErrorCode.UNSUPPORTED_FILE_TYPE: "This file type is not supported.",
    ErrorCode.ENCRYPTED_OR_CORRUPTED_FILE: "Cannot read encrypted/corrupted file.",
    ErrorCode.DUPLICATE_SKIPPED: "Already indexed — skipped to save quota.",
    ErrorCode.VERSION_CONFLICT: "A document with the same filename and different content exists.",
    ErrorCode.WORKSPACE_EMPTY: "Upload at least one document to start querying.",
    ErrorCode.REINDEX_REQUIRED: "Workspace re-indexing is required for the selected embedding.",
    ErrorCode.ALL_PROVIDERS_RATE_LIMITED: "All active providers are rate-limited.",
    ErrorCode.DEMO_QUOTA_EXHAUSTED: (
        "Daily demo quota has been reached. Try again after reset or add your own API key."
    ),
    ErrorCode.DEMO_RATE_LIMITED: "Demo rate limit exceeded. Please retry shortly.",
    ErrorCode.TURNSTILE_REQUIRED: "Bot verification is required for uncached custom Demo queries.",
    ErrorCode.TURNSTILE_FAILED: "Bot verification failed. Please retry.",
    ErrorCode.SSRF_BLOCKED: "Outbound endpoint blocked by SSRF security policy.",
    ErrorCode.PROVIDER_AUTH_FAILED: "Upstream AI provider rejected the configured API key.",
    ErrorCode.PROVIDER_TIMEOUT: "Upstream AI provider timed out.",
    ErrorCode.VISION_LIMIT_REACHED: "Vision page limit reached for this job.",
    ErrorCode.EXPORT_PDF_FALLBACK_REQUIRED: (
        "PDF export is temporarily unavailable. Download Markdown instead."
    ),
    ErrorCode.INTERNAL_ERROR: _GENERIC_INTERNAL_MESSAGE,
}


class ErrorEnvelope(BaseModel):
    code: ErrorCode
    message: str
    details: dict[str, Any] | list[Any] | None = None
    request_id: str
    retry_after_seconds: int | None = None


class ProvenaError(Exception):
    """Base domain exception mapped 1:1 to ErrorEnvelope and canonical HTTP status."""

    default_code: ErrorCode = ErrorCode.INTERNAL_ERROR

    def __init__(
        self,
        message: str | None = None,
        *,
        code: ErrorCode | None = None,
        status_code: int | None = None,
        details: dict[str, Any] | list[Any] | None = None,
        retry_after_seconds: int | None = None,
    ) -> None:
        resolved_code = code or self.default_code
        resolved_status = ERROR_HTTP_STATUS[resolved_code] if status_code is None else status_code
        if resolved_code == ErrorCode.PROVIDER_AUTH_FAILED and resolved_status == 401:  # noqa: PLR2004
            msg = "PROVIDER_AUTH_FAILED must never be mapped to HTTP 401."
            raise ValueError(msg)
        if retry_after_seconds is not None and retry_after_seconds < 0:
            msg = "retry_after_seconds must be non-negative."
            raise ValueError(msg)
        resolved_message = message if message is not None else _DEFAULT_MESSAGES[resolved_code]
        super().__init__(resolved_message)
        self.code = resolved_code
        self.status_code = resolved_status
        self.message = resolved_message
        self.details = details
        self.retry_after_seconds = retry_after_seconds


class ProvenaValidationError(ProvenaError):
    default_code = ErrorCode.VALIDATION_ERROR


class UnauthorizedError(ProvenaError):
    default_code = ErrorCode.UNAUTHORIZED


class ForbiddenError(ProvenaError):
    default_code = ErrorCode.FORBIDDEN


class DemoReadOnlyError(ProvenaError):
    default_code = ErrorCode.DEMO_READ_ONLY


class NotFoundError(ProvenaError):
    default_code = ErrorCode.NOT_FOUND


class FileTooLargeError(ProvenaError):
    default_code = ErrorCode.FILE_TOO_LARGE


class TooManyFilesError(ProvenaError):
    default_code = ErrorCode.TOO_MANY_FILES


class UnsupportedFileTypeError(ProvenaError):
    default_code = ErrorCode.UNSUPPORTED_FILE_TYPE


class EncryptedOrCorruptedFileError(ProvenaError):
    default_code = ErrorCode.ENCRYPTED_OR_CORRUPTED_FILE


class DuplicateSkippedError(ProvenaError):
    default_code = ErrorCode.DUPLICATE_SKIPPED


class VersionConflictError(ProvenaError):
    default_code = ErrorCode.VERSION_CONFLICT


class WorkspaceEmptyError(ProvenaError):
    default_code = ErrorCode.WORKSPACE_EMPTY


class ReindexRequiredError(ProvenaError):
    default_code = ErrorCode.REINDEX_REQUIRED


class AllProvidersRateLimitedError(ProvenaError):
    default_code = ErrorCode.ALL_PROVIDERS_RATE_LIMITED


class DemoQuotaExhaustedError(ProvenaError):
    default_code = ErrorCode.DEMO_QUOTA_EXHAUSTED


class DemoRateLimitedError(ProvenaError):
    default_code = ErrorCode.DEMO_RATE_LIMITED


class TurnstileRequiredError(ProvenaError):
    default_code = ErrorCode.TURNSTILE_REQUIRED


class TurnstileFailedError(ProvenaError):
    default_code = ErrorCode.TURNSTILE_FAILED


class SSRFBlockedError(ProvenaError):
    default_code = ErrorCode.SSRF_BLOCKED


class ProviderAuthFailedError(ProvenaError):
    default_code = ErrorCode.PROVIDER_AUTH_FAILED


class ProviderTimeoutError(ProvenaError):
    default_code = ErrorCode.PROVIDER_TIMEOUT


class VisionLimitReachedError(ProvenaError):
    default_code = ErrorCode.VISION_LIMIT_REACHED


class ExportPdfFallbackRequiredError(ProvenaError):
    default_code = ErrorCode.EXPORT_PDF_FALLBACK_REQUIRED


class InternalServerError(ProvenaError):
    default_code = ErrorCode.INTERNAL_ERROR


_HTTP_STATUS_TO_CODE: dict[int, ErrorCode] = {
    400: ErrorCode.VALIDATION_ERROR,
    401: ErrorCode.UNAUTHORIZED,
    403: ErrorCode.FORBIDDEN,
    404: ErrorCode.NOT_FOUND,
    409: ErrorCode.VERSION_CONFLICT,
    413: ErrorCode.FILE_TOO_LARGE,
    415: ErrorCode.UNSUPPORTED_FILE_TYPE,
    422: ErrorCode.VALIDATION_ERROR,
    429: ErrorCode.ALL_PROVIDERS_RATE_LIMITED,
    504: ErrorCode.PROVIDER_TIMEOUT,
}


def _resolve_request_id(request_id: str | None) -> str:
    if request_id and request_id.strip():
        return request_id.strip()
    return str(uuid.uuid4())


def serialize_error(
    exc: BaseException,
    request_id: str | None = None,
) -> tuple[int, dict[str, str], ErrorEnvelope]:
    """Serialize any exception into (status_code, headers, secret-scrubbed ErrorEnvelope)."""
    corr_id = _resolve_request_id(request_id)
    headers: dict[str, str] = {"X-Request-ID": corr_id}

    if isinstance(exc, ProvenaError):
        safe_details = redact_value(exc.details) if exc.details is not None else None
        if exc.retry_after_seconds is not None:
            headers["Retry-After"] = str(exc.retry_after_seconds)
        envelope = ErrorEnvelope(
            code=exc.code,
            message=redact_text(exc.message),
            details=safe_details,
            request_id=corr_id,
            retry_after_seconds=exc.retry_after_seconds,
        )
        return exc.status_code, headers, envelope

    if isinstance(exc, RequestValidationError):
        sanitized_errors = [
            {
                "loc": list(err.get("loc", ())),
                "msg": redact_text(str(err.get("msg", "Invalid value."))),
                "type": str(err.get("type", "value_error")),
            }
            for err in exc.errors()
        ]
        envelope = ErrorEnvelope(
            code=ErrorCode.VALIDATION_ERROR,
            message=_DEFAULT_MESSAGES[ErrorCode.VALIDATION_ERROR],
            details=sanitized_errors,
            request_id=corr_id,
        )
        return ERROR_HTTP_STATUS[ErrorCode.VALIDATION_ERROR], headers, envelope

    if isinstance(exc, StarletteHTTPException):
        code = _HTTP_STATUS_TO_CODE.get(exc.status_code, ErrorCode.INTERNAL_ERROR)
        safe_msg = (
            _GENERIC_INTERNAL_MESSAGE
            if exc.status_code >= 500  # noqa: PLR2004
            else redact_text(str(exc.detail or _DEFAULT_MESSAGES[code]))
        )
        envelope = ErrorEnvelope(
            code=code,
            message=safe_msg,
            request_id=corr_id,
        )
        return exc.status_code, headers, envelope

    logger = structlog.get_logger("provena.errors")
    logger.error("unhandled_exception", request_id=corr_id, exc_info=exc)
    envelope = ErrorEnvelope(
        code=ErrorCode.INTERNAL_ERROR,
        message=_GENERIC_INTERNAL_MESSAGE,
        request_id=corr_id,
    )
    return ERROR_HTTP_STATUS[ErrorCode.INTERNAL_ERROR], headers, envelope


def error_response_from_exception(
    exc: BaseException,
    request_id: str | None = None,
) -> JSONResponse:
    status_code, headers, envelope = serialize_error(exc, request_id=request_id)
    return JSONResponse(
        status_code=status_code,
        headers=headers,
        content=envelope.model_dump(mode="json"),
    )


def _extract_request_id(request: Request) -> str | None:
    state_id = getattr(request.state, "request_id", None)
    if isinstance(state_id, str) and state_id.strip():
        return state_id.strip()
    header_id = request.headers.get("X-Request-ID")
    if header_id and header_id.strip():
        return header_id.strip()
    return None


def register_exception_handlers(app: FastAPI) -> None:
    """Attach safe ErrorEnvelope exception handlers to a FastAPI application."""

    @app.exception_handler(ProvenaError)
    async def _handle_provena_error(request: Request, exc: ProvenaError) -> JSONResponse:
        return error_response_from_exception(exc, request_id=_extract_request_id(request))

    @app.exception_handler(RequestValidationError)
    async def _handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return error_response_from_exception(exc, request_id=_extract_request_id(request))

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return error_response_from_exception(exc, request_id=_extract_request_id(request))

    @app.exception_handler(Exception)
    async def _handle_unexpected_exception(request: Request, exc: Exception) -> JSONResponse:
        return error_response_from_exception(exc, request_id=_extract_request_id(request))
