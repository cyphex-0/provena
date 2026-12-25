from __future__ import annotations

import asyncio
import contextlib
import json
import re
import time
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Annotated, Any, Literal
from uuid import UUID, uuid4

import structlog
from fastapi import APIRouter, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from provena.agent.trace import DecisionTrace
from provena.api.deps import (
    CatalogServiceDep,
    ChatCancellationRegistryDep,
    CsrfCheckDep,
    DbSessionDep,
    DemoGuardDep,
    HeavyTaskSemaphoreDep,
    ModelRouterDep,
    PrincipalDep,
    SessionFactoryDep,
    SettingsDep,
)
from provena.auth.dependencies import extract_client_ip, get_workspace_for_read
from provena.core.errors import (
    ErrorCode,
    NotFoundError,
    ProvenaError,
    ProvenaValidationError,
    ReindexRequiredError,
    WorkspaceEmptyError,
)
from provena.core.logging import redact_text, redact_value
from provena.core.normalization import to_nfc
from provena.core.security import hash_client_ip
from provena.core.text_validation import validate_prompt_text
from provena.db.models.chat import (
    TRACE_STEP_STATUSES,
    TRACE_STEP_TYPES,
    Conversation,
    Message,
    MessageCitation,
    TraceStep,
)
from provena.db.models.document import Document, DocumentChunk, DocumentPage
from provena.db.models.ops import QuotaUsageDaily
from provena.db.models.provider import ProviderCredential
from provena.db.models.workspace import Workspace
from provena.demo.guard import (
    DEMO_GLOBAL_BUCKET_KEY,
    DEMO_GLOBAL_BUCKET_TYPE,
    get_execution_ceilings,
)
from provena.export.markdown_exporter import (
    ExportCitationData,
    ExportConversationData,
    ExportMessageData,
    build_message_export_data,
    build_safe_attachment_disposition,
    build_safe_export_filename,
    export_conversation_markdown,
)
from provena.export.pdf_exporter import export_conversation_pdf
from provena.providers.adapters.base import ProviderCallError
from provena.providers.credentials import owner_from_principal
from provena.retrieval.contracts import (
    ConversationTurn,
    PipelineContext,
    PipelineEvent,
    PipelineMode,
    PipelineResult,
    RetrievalQAPipeline,
    TraceStepRecord,
)
from provena.retrieval.hybrid import RetrievalFilters
from provena.retrieval.pipelines import get_pipeline_class

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from provena.auth.service import Principal
    from provena.chat.cancellation import ActiveStreamHandle, ChatCancellationRegistry
    from provena.core.config import Settings
    from provena.providers.catalog import CatalogService
    from provena.providers.router import ModelRouter

logger = structlog.get_logger("provena.api.chat")

router = APIRouter(tags=["chat"])

ScopeMode = Literal["all", "documents", "tags"]

_SSE_HEADERS: dict[str, str] = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",
}
_SSE_KEEPALIVE_COMMENT = ": keepalive\n\n"
_SEARCHABLE_DOC_STATUSES: tuple[str, ...] = ("ready", "partial", "pending_vision_limit")
_VALID_TRACE_STEP_TYPES: frozenset[str] = frozenset(TRACE_STEP_TYPES)
_VALID_TRACE_STEP_STATUSES: frozenset[str] = frozenset(TRACE_STEP_STATUSES)
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
_WHITESPACE_RE = re.compile(r"\s+")
_MAX_TITLE_LEN = 200
_AUTO_TITLE_MAX_CHARS = 60
_DEFAULT_CONVERSATION_TITLE = "New conversation"
_MAX_TAG_LEN = 64
_MAX_HISTORY_MESSAGES = 12
_MAX_PROMPT_ABSOLUTE_CHARS = 20_000
_STOP_WAIT_TIMEOUT_SECONDS = 2.0
_CACHED_TOKEN_CHUNK_CHARS = 48
_GENERIC_STREAM_ERROR_MSG = (
    "An unexpected error occurred while generating the answer. Please retry."
)


class ConversationResponse(BaseModel):
    id: UUID
    workspace_id: UUID
    title: str
    title_source: str
    scope_mode: str
    scope_document_ids: list[UUID]
    scope_tags: list[str]
    created_at: datetime
    updated_at: datetime


class ConversationListResponse(BaseModel):
    items: list[ConversationResponse]
    total: int
    page: int
    page_size: int
    has_more: bool


class ConversationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, max_length=_MAX_TITLE_LEN)
    scope_mode: ScopeMode = "all"
    scope_document_ids: list[UUID] = Field(default_factory=list)
    scope_tags: list[str] = Field(default_factory=list)


class ConversationUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, max_length=_MAX_TITLE_LEN)
    scope_mode: ScopeMode | None = None
    scope_document_ids: list[UUID] | None = None
    scope_tags: list[str] | None = None


class ConversationDeleteResponse(BaseModel):
    deleted: bool
    conversation_id: UUID


class CitationItem(BaseModel):
    citation_key: str
    document_id: UUID | None
    document_filename: str
    primary_page: int
    page_numbers: list[int]
    section_heading: str | None
    excerpt: str
    low_ocr_confidence: bool


class MessageItem(BaseModel):
    id: UUID
    role: str
    content_markdown: str
    status: str
    confidence: str | None
    cross_checked_doc_count: int
    conflict_status: str
    conflict_summary: dict[str, Any] | None
    abstained: bool
    is_cached_demo: bool
    pipeline_mode: str
    provider_id: str | None
    model_id: str | None
    latency_ms: int | None
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: float | None
    failover_events: list[dict[str, Any]]
    citations: list[CitationItem]
    trace_step_count: int
    error_code: str | None
    created_at: datetime


class MessageListResponse(BaseModel):
    items: list[MessageItem]
    total: int
    page: int
    page_size: int
    has_more: bool


class ChatQueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str
    scope_mode: ScopeMode | None = None
    scope_document_ids: list[UUID] | None = None
    scope_tags: list[str] | None = None
    starter_prompt_id: str | None = Field(default=None, max_length=128)
    turnstile_token: str | None = Field(default=None, max_length=2048)
    pipeline_mode: PipelineMode = "provena"

    @field_validator("prompt")
    @classmethod
    def _bound_prompt_length(cls, value: str) -> str:
        # Validator enforces ceiling pre-cache/pre-DB without altering frozen OpenAPI maxLength.
        if len(value) > _MAX_PROMPT_ABSOLUTE_CHARS:
            msg = f"Prompt must be at most {_MAX_PROMPT_ABSOLUTE_CHARS} characters."
            raise ValueError(msg)
        return value


class MessageStopResponse(BaseModel):
    message_id: UUID
    status: str


class TraceStepItem(BaseModel):
    step_order: int
    step_type: str
    label: str
    referenced_files: list[str]
    retrieved_count: int
    kept_count: int
    duration_ms: int
    status: str
    summary: dict[str, Any]


class MessageTraceResponse(BaseModel):
    message_id: UUID
    steps: list[TraceStepItem]


class ExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format: Literal["markdown", "pdf"]


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _format_sse_frame(event_name: str, payload: dict[str, Any]) -> str:
    return f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _elapsed_ms(start_perf: float) -> int:
    return max(0, round((time.perf_counter() - start_perf) * 1000))


def _owner_filter_for_conversation(principal: Principal) -> Any:
    if principal.user_id is not None:
        return Conversation.owner_user_id == principal.user_id
    return Conversation.owner_session_id == principal.session_id


def _clean_title(raw: str | None) -> str:
    if raw is None:
        msg = "Conversation title must not be empty."
        raise ProvenaValidationError(msg)
    cleaned = _WHITESPACE_RE.sub(" ", _CONTROL_CHAR_RE.sub("", to_nfc(raw))).strip()
    if not cleaned:
        msg = "Conversation title must not be empty."
        raise ProvenaValidationError(msg)
    if len(cleaned) > _MAX_TITLE_LEN:
        msg = f"Conversation title must be at most {_MAX_TITLE_LEN} characters."
        raise ProvenaValidationError(msg)
    return cleaned


def _build_auto_title(prompt: str, *, max_chars: int = _AUTO_TITLE_MAX_CHARS) -> str:
    collapsed = _WHITESPACE_RE.sub(" ", _CONTROL_CHAR_RE.sub("", to_nfc(prompt))).strip()
    if not collapsed:
        return _DEFAULT_CONVERSATION_TITLE
    if len(collapsed) <= max_chars:
        return collapsed
    cutoff = collapsed.rfind(" ", 0, max_chars)
    prefix = collapsed[:cutoff].rstrip() if cutoff >= max_chars // 2 else collapsed[:max_chars]
    return f"{prefix.rstrip()}…"


def _normalize_tags(raw_tags: Sequence[str]) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for tag in raw_tags:
        item = _CONTROL_CHAR_RE.sub("", to_nfc(tag)).strip()
        if not item or len(item) > _MAX_TAG_LEN:
            continue
        lower = item.lower()
        if lower not in seen:
            seen.add(lower)
            cleaned.append(item)
    return cleaned


def _dedupe_uuids(raw_ids: Sequence[UUID]) -> list[UUID]:
    return list(dict.fromkeys(raw_ids))


def _chunk_markdown_for_playback(
    markdown: str,
    *,
    chunk_chars: int = _CACHED_TOKEN_CHUNK_CHARS,
) -> list[str]:
    if not markdown:
        return []
    step = max(1, chunk_chars)
    return [markdown[idx : idx + step] for idx in range(0, len(markdown), step)]


def _sanitize_conflict_summary(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    scrubbed = redact_value(raw)
    if not isinstance(scrubbed, dict):
        return None
    summary_text = scrubbed.get("summary")
    if not isinstance(summary_text, str) or not summary_text.strip():
        return None
    return scrubbed


def _parse_optional_uuid(raw: Any) -> UUID | None:
    if isinstance(raw, UUID):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            return UUID(raw.strip())
        except ValueError:
            return None
    return None


def _to_conversation_response(conv: Conversation) -> ConversationResponse:
    return ConversationResponse(
        id=conv.id,
        workspace_id=conv.workspace_id,
        title=conv.title,
        title_source=conv.title_source,
        scope_mode=conv.scope_mode,
        scope_document_ids=list(conv.scope_document_ids),
        scope_tags=list(conv.scope_tags),
        created_at=conv.created_at,
        updated_at=conv.updated_at,
    )


def _map_stream_error(exc: BaseException) -> tuple[ErrorCode, str, int | None]:
    if isinstance(exc, ProvenaError):
        return exc.code, redact_text(exc.message), exc.retry_after_seconds
    if isinstance(exc, ProviderCallError):
        if exc.reason_code in {"rate_limited", "quota_exhausted", "cooldown_skip"}:
            return (
                ErrorCode.ALL_PROVIDERS_RATE_LIMITED,
                redact_text(exc.message),
                exc.retry_after_seconds,
            )
        if exc.reason_code == "provider_auth_failed":
            return ErrorCode.PROVIDER_AUTH_FAILED, redact_text(exc.message), None
        if exc.reason_code == "timeout":
            return ErrorCode.PROVIDER_TIMEOUT, redact_text(exc.message), None
        return ErrorCode.INTERNAL_ERROR, redact_text(exc.message), None
    logger.error("chat_stream_unexpected_error", exc_info=exc)
    return ErrorCode.INTERNAL_ERROR, _GENERIC_STREAM_ERROR_MSG, None


async def _validate_scope_document_ids(
    db: AsyncSession,
    *,
    workspace_id: UUID,
    scope_document_ids: Sequence[UUID],
) -> list[UUID]:
    unique_ids = _dedupe_uuids(scope_document_ids)
    if not unique_ids:
        return []
    found_count = int(
        (
            await db.scalar(
                select(func.count(Document.id)).where(
                    Document.workspace_id == workspace_id,
                    Document.id.in_(unique_ids),
                )
            )
        )
        or 0
    )
    if found_count != len(unique_ids):
        msg = "One or more scoped documents do not belong to this workspace."
        raise ProvenaValidationError(msg)
    return unique_ids


async def _get_owned_conversation(
    conversation_id: UUID,
    principal: Principal,
    db: AsyncSession,
) -> Conversation:
    conv = await db.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            _owner_filter_for_conversation(principal),
        )
    )
    if conv is None:
        msg = "Conversation not found."
        raise NotFoundError(msg)
    return conv


async def _get_owned_message(
    message_id: UUID,
    principal: Principal,
    db: AsyncSession,
) -> tuple[Message, Conversation]:
    row = (
        await db.execute(
            select(Message, Conversation)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(
                Message.id == message_id,
                _owner_filter_for_conversation(principal),
            )
        )
    ).one_or_none()
    if row is None:
        msg = "Message not found."
        raise NotFoundError(msg)
    return row[0], row[1]


async def _has_active_byok_chat_credential(
    session_factory: async_sessionmaker[AsyncSession],
    principal: Principal,
    catalog: CatalogService,
) -> bool:
    owner = owner_from_principal(principal)
    owner_filter = (
        ProviderCredential.owner_user_id == owner.owner_id
        if owner.owner_type == "user"
        else ProviderCredential.owner_session_id == owner.owner_id
    )
    async with session_factory() as session:
        provider_ids = list(
            (
                await session.execute(
                    select(ProviderCredential.provider_id).where(
                        owner_filter,
                        ProviderCredential.is_active.is_(True),
                    )
                )
            )
            .scalars()
            .all()
        )
    if not provider_ids:
        return False

    chat_providers = {
        m.provider_id
        for m in catalog.provider_catalog.models
        if m.enabled and m.model_kind == "chat"
    }
    for pid in provider_ids:
        if pid in chat_providers:
            return True
        provider = catalog.get_provider(pid)
        if provider is not None and provider.requires_custom_base_url:
            return True
    return False


def _instantiate_pipeline(
    *,
    pipeline_mode: PipelineMode,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    catalog: CatalogService,
    model_router: ModelRouter,
) -> RetrievalQAPipeline:
    """Resolve and build the configured RetrievalQAPipeline instance."""
    pipeline_cls: Any = get_pipeline_class(pipeline_mode)
    pipeline: RetrievalQAPipeline = pipeline_cls(
        session_factory=session_factory,
        settings=settings,
        catalog=catalog,
        model_router=model_router,
    )
    return pipeline


def _normalize_trace_rows(
    raw_steps: Sequence[TraceStepRecord | dict[str, Any]],
) -> list[dict[str, Any]]:
    by_order: dict[int, dict[str, Any]] = {}
    for fallback_idx, step in enumerate(raw_steps):
        if isinstance(step, TraceStepRecord):
            order = max(0, int(step.step_order))
            step_type = step.step_type
            status = step.status
            label = redact_text(step.label).strip() or step_type
            ref_files = [redact_text(f).strip() for f in step.referenced_files if f.strip()]
            retrieved_count = max(0, int(step.retrieved_count))
            kept_count = max(0, int(step.kept_count))
            duration_ms = max(0, int(step.duration_ms))
            raw_in = step.input_summary
            raw_out = step.output_summary if step.output_summary is not None else step.summary
        else:
            raw_order = step.get("step_order", fallback_idx)
            order = max(0, int(raw_order)) if isinstance(raw_order, int) else fallback_idx
            step_type = str(step.get("step_type", "search_hop"))
            status = str(step.get("status", "ok"))
            label = redact_text(str(step.get("label", step_type))).strip() or step_type
            files_raw = step.get("referenced_files", [])
            ref_files = (
                [redact_text(str(f)).strip() for f in files_raw if str(f).strip()]
                if isinstance(files_raw, list)
                else []
            )
            retrieved_count = max(0, int(step.get("retrieved_count", 0) or 0))
            kept_count = max(0, int(step.get("kept_count", 0) or 0))
            duration_ms = max(0, int(step.get("duration_ms", 0) or 0))
            raw_in = step.get("input_summary")
            raw_out = step.get("summary", {})

        if step_type not in _VALID_TRACE_STEP_TYPES:
            continue
        if status not in _VALID_TRACE_STEP_STATUSES:
            status = "warning"
        scrubbed_in = redact_value(raw_in) if isinstance(raw_in, dict) else None
        scrubbed_out = redact_value(raw_out) if isinstance(raw_out, dict) else {}
        if not isinstance(scrubbed_out, dict):
            scrubbed_out = {"note": redact_text(str(scrubbed_out))}
        by_order[order] = {
            "step_order": order,
            "step_type": step_type,
            "label": label,
            "referenced_files": ref_files,
            "retrieved_count": retrieved_count,
            "kept_count": kept_count,
            "duration_ms": duration_ms,
            "status": status,
            "input_summary_json": scrubbed_in if isinstance(scrubbed_in, dict) else None,
            "output_summary_json": scrubbed_out,
        }
    return [by_order[k] for k in sorted(by_order)]


def _normalize_citation_rows(
    raw_citations: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for raw in raw_citations:
        key = str(raw.get("citation_key", "")).strip()
        filename = redact_text(str(raw.get("document_filename", ""))).strip()
        excerpt = redact_text(str(raw.get("excerpt", ""))).strip()
        if not key or not filename or not excerpt:
            continue
        primary_page = max(1, int(raw.get("primary_page", 1) or 1))
        raw_pages = raw.get("page_numbers", [primary_page])
        page_numbers = (
            list(dict.fromkeys(max(1, int(p)) for p in raw_pages if isinstance(p, int)))
            if isinstance(raw_pages, list)
            else [primary_page]
        )
        if not page_numbers:
            page_numbers = [primary_page]
        section_raw = raw.get("section_heading")
        section_heading = (
            redact_text(str(section_raw)).strip() or None if section_raw is not None else None
        )
        normalized.append(
            {
                "citation_key": key,
                "document_id": _parse_optional_uuid(raw.get("document_id")),
                "document_filename": filename,
                "chunk_id": _parse_optional_uuid(raw.get("chunk_id")),
                "primary_page": primary_page,
                "page_numbers": page_numbers,
                "section_heading": section_heading,
                "excerpt": excerpt,
                "low_ocr_confidence": bool(raw.get("low_ocr_confidence", False)),
            }
        )
    return normalized


async def _persist_message_outcome(  # noqa: PLR0913
    session_factory: async_sessionmaker[AsyncSession],
    *,
    conversation_id: UUID,
    message_id: UUID,
    status: Literal["complete", "stopped", "error"],
    content_markdown: str,
    confidence: str | None = None,
    cross_checked_doc_count: int = 0,
    conflict_status: str = "none",
    conflict_summary: dict[str, Any] | None = None,
    abstained: bool = False,
    provider_id: str | None = None,
    model_id: str | None = None,
    latency_ms: int = 0,
    input_tokens: int = 0,
    output_tokens: int = 0,
    estimated_cost_usd: Decimal | None = None,
    failover_events: Sequence[dict[str, Any]] = (),
    citations: Sequence[dict[str, Any]] = (),
    trace_steps: Sequence[TraceStepRecord | dict[str, Any]] = (),
    error_code: str | None = None,
    consume_demo_tokens: bool = False,
) -> None:
    """Atomically persist final message, verified citations, trace steps, and Demo tokens."""
    now = _utc_now()
    safe_content = redact_text(content_markdown)
    safe_conflict = _sanitize_conflict_summary(conflict_summary)
    safe_failovers = [
        cleaned
        for item in failover_events
        if isinstance((cleaned := redact_value(dict(item))), dict)
    ]
    cit_rows = _normalize_citation_rows(citations)
    trace_rows = _normalize_trace_rows(trace_steps)
    total_tokens = max(0, input_tokens) + max(0, output_tokens)

    async with session_factory() as db, db.begin():
        msg = await db.get(Message, message_id)
        if msg is None:
            # Conversation was deleted concurrently while streaming.
            return

        msg.content_markdown = safe_content
        msg.status = status
        msg.confidence = confidence
        msg.cross_checked_doc_count = max(0, cross_checked_doc_count)
        msg.conflict_status = conflict_status
        msg.conflict_summary_json = safe_conflict
        msg.abstained = abstained
        msg.provider_id = provider_id
        msg.model_id = model_id
        msg.latency_ms = max(0, latency_ms)
        msg.input_tokens = max(0, input_tokens)
        msg.output_tokens = max(0, output_tokens)
        msg.estimated_cost_usd = estimated_cost_usd
        msg.failover_events_json = safe_failovers
        msg.error_code = error_code

        # Replace any prior child rows defensively before inserting final verified set.
        await db.execute(delete(MessageCitation).where(MessageCitation.message_id == message_id))
        await db.execute(delete(TraceStep).where(TraceStep.message_id == message_id))

        if cit_rows:
            doc_ids = {c["document_id"] for c in cit_rows if c["document_id"] is not None}
            chunk_ids = {c["chunk_id"] for c in cit_rows if c["chunk_id"] is not None}
            valid_doc_ids = (
                set((await db.scalars(select(Document.id).where(Document.id.in_(doc_ids)))).all())
                if doc_ids
                else set()
            )
            valid_chunk_ids = (
                set(
                    (
                        await db.scalars(
                            select(DocumentChunk.id).where(DocumentChunk.id.in_(chunk_ids))
                        )
                    ).all()
                )
                if chunk_ids
                else set()
            )
            for cit in cit_rows:
                resolved_doc_id = (
                    cit["document_id"] if cit["document_id"] in valid_doc_ids else None
                )
                resolved_chunk_id = cit["chunk_id"] if cit["chunk_id"] in valid_chunk_ids else None
                db.add(
                    MessageCitation(
                        id=uuid4(),
                        message_id=message_id,
                        citation_key=cit["citation_key"],
                        document_id=resolved_doc_id,
                        document_filename=cit["document_filename"],
                        chunk_id=resolved_chunk_id,
                        primary_page=cit["primary_page"],
                        page_numbers=cit["page_numbers"],
                        section_heading=cit["section_heading"],
                        excerpt=cit["excerpt"],
                        low_ocr_confidence=cit["low_ocr_confidence"],
                        verified=True,
                    )
                )

        for step in trace_rows:
            db.add(
                TraceStep(
                    id=uuid4(),
                    message_id=message_id,
                    step_order=step["step_order"],
                    step_type=step["step_type"],
                    label=step["label"],
                    input_summary_json=step["input_summary_json"],
                    output_summary_json=step["output_summary_json"],
                    referenced_files=step["referenced_files"],
                    retrieved_count=step["retrieved_count"],
                    kept_count=step["kept_count"],
                    duration_ms=step["duration_ms"],
                    status=step["status"],
                )
            )

        await db.execute(
            update(Conversation).where(Conversation.id == conversation_id).values(updated_at=now)
        )

        if consume_demo_tokens and total_tokens > 0:
            usage_date = now.date()
            insert_stmt = pg_insert(QuotaUsageDaily).values(
                usage_date=usage_date,
                bucket_type=DEMO_GLOBAL_BUCKET_TYPE,
                bucket_key=DEMO_GLOBAL_BUCKET_KEY,
                query_count=0,
                token_count=total_tokens,
                updated_at=now,
            )
            upsert = insert_stmt.on_conflict_do_update(
                index_elements=[
                    QuotaUsageDaily.usage_date,
                    QuotaUsageDaily.bucket_type,
                    QuotaUsageDaily.bucket_key,
                ],
                set_={
                    "token_count": QuotaUsageDaily.token_count + total_tokens,
                    "updated_at": now,
                },
            )
            await db.execute(upsert)


async def _cancel_and_await_task(task: asyncio.Task[Any] | None) -> None:
    if task is None:
        return
    if not task.done():
        task.cancel()
    with contextlib.suppress(asyncio.CancelledError, Exception):
        await task


async def _safe_shielded_persist(**kwargs: Any) -> bool:
    """Persist outcome shielded from outer cancellation without blocking teardown on DB error."""
    persist_task = asyncio.create_task(_persist_message_outcome(**kwargs))
    try:
        await asyncio.shield(persist_task)
    except asyncio.CancelledError:
        with contextlib.suppress(Exception):
            await persist_task
        return persist_task.done() and not persist_task.cancelled() and not persist_task.exception()
    except Exception:
        logger.exception(
            "chat_outcome_persist_failed",
            message_id=str(kwargs.get("message_id")),
            status=kwargs.get("status"),
        )
        return False
    return True


def _build_done_payload(
    *,
    message_id: UUID,
    result: PipelineResult,
    is_cached_demo: bool,
) -> dict[str, Any]:
    citations_payload = [cit.to_sse_payload() for cit in result.citations]
    cost_val = float(result.estimated_cost_usd) if result.estimated_cost_usd is not None else None
    return {
        "message_id": str(message_id),
        "confidence": result.confidence,
        "cross_checked_doc_count": max(0, int(result.cross_checked_doc_count)),
        "conflict_status": result.conflict_status,
        "conflict_summary": _sanitize_conflict_summary(result.conflict_summary),
        "abstained": bool(result.abstained),
        "provider_id": result.provider_id,
        "model_id": result.model_id,
        "latency_ms": max(0, int(result.latency_ms)),
        "input_tokens": max(0, int(result.input_tokens)),
        "output_tokens": max(0, int(result.output_tokens)),
        "estimated_cost_usd": cost_val,
        "citations": citations_payload,
        "is_cached_demo": is_cached_demo,
    }


def _to_decimal_cost(raw: Any) -> Decimal | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, Decimal):
        return raw
    if isinstance(raw, (int, float)):
        return Decimal(str(raw))
    return None


@router.get("/workspaces/{workspace_id}/conversations", response_model=ConversationListResponse)
async def list_conversations(
    workspace_id: UUID,
    db: DbSessionDep,
    principal: PrincipalDep,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ConversationListResponse:
    await get_workspace_for_read(workspace_id, principal, db)
    owner_clause = _owner_filter_for_conversation(principal)
    total = int(
        (
            await db.scalar(
                select(func.count(Conversation.id)).where(
                    Conversation.workspace_id == workspace_id,
                    owner_clause,
                )
            )
        )
        or 0
    )
    rows = (
        await db.scalars(
            select(Conversation)
            .where(Conversation.workspace_id == workspace_id, owner_clause)
            .order_by(Conversation.updated_at.desc(), Conversation.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    return ConversationListResponse(
        items=[_to_conversation_response(c) for c in rows],
        total=total,
        page=page,
        page_size=page_size,
        has_more=(page * page_size) < total,
    )


@router.post(
    "/workspaces/{workspace_id}/conversations",
    response_model=ConversationResponse,
    status_code=201,
)
async def create_conversation(
    workspace_id: UUID,
    payload: ConversationCreateRequest,
    db: DbSessionDep,
    principal: PrincipalDep,
    _csrf: CsrfCheckDep,
) -> ConversationResponse:
    # Explicitly allowed inside Demo: visitor threads stay strictly owner-isolated.
    await get_workspace_for_read(workspace_id, principal, db)
    if payload.title is not None:
        title = _clean_title(payload.title)
        title_source = "user"
    else:
        title = _DEFAULT_CONVERSATION_TITLE
        title_source = "auto"

    scope_doc_ids = await _validate_scope_document_ids(
        db,
        workspace_id=workspace_id,
        scope_document_ids=payload.scope_document_ids,
    )
    scope_tags = _normalize_tags(payload.scope_tags)
    if db.in_transaction():
        await db.rollback()

    now = _utc_now()
    conv = Conversation(
        id=uuid4(),
        workspace_id=workspace_id,
        owner_user_id=principal.user_id,
        owner_session_id=None if principal.user_id is not None else principal.session_id,
        title=title,
        title_source=title_source,
        scope_mode=payload.scope_mode,
        scope_document_ids=scope_doc_ids,
        scope_tags=scope_tags,
        created_at=now,
        updated_at=now,
    )
    async with db.begin():
        db.add(conv)

    return _to_conversation_response(conv)


@router.patch("/conversations/{conversation_id}", response_model=ConversationResponse)
async def update_conversation(
    conversation_id: UUID,
    payload: ConversationUpdateRequest,
    db: DbSessionDep,
    principal: PrincipalDep,
    _csrf: CsrfCheckDep,
) -> ConversationResponse:
    conv = await _get_owned_conversation(conversation_id, principal, db)
    ws_id = conv.workspace_id
    changed = False

    if "title" in payload.model_fields_set:
        conv.title = _clean_title(payload.title)
        conv.title_source = "user"
        changed = True
    if "scope_mode" in payload.model_fields_set and payload.scope_mode is not None:
        conv.scope_mode = payload.scope_mode
        changed = True
    if "scope_document_ids" in payload.model_fields_set:
        raw_ids = payload.scope_document_ids or []
        conv.scope_document_ids = await _validate_scope_document_ids(
            db, workspace_id=ws_id, scope_document_ids=raw_ids
        )
        changed = True
    if "scope_tags" in payload.model_fields_set:
        conv.scope_tags = _normalize_tags(payload.scope_tags or [])
        changed = True

    if changed:
        conv.updated_at = _utc_now()
        await db.commit()
        await db.refresh(conv)
    return _to_conversation_response(conv)


@router.delete("/conversations/{conversation_id}", response_model=ConversationDeleteResponse)
async def delete_conversation(
    conversation_id: UUID,
    db: DbSessionDep,
    principal: PrincipalDep,
    registry: ChatCancellationRegistryDep,
    _csrf: CsrfCheckDep,
) -> ConversationDeleteResponse:
    conv = await _get_owned_conversation(conversation_id, principal, db)
    target_id = conv.id
    if db.in_transaction():
        await db.rollback()

    handles = registry.request_stop_conversation(target_id)
    for handle in handles:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(handle.done_event.wait(), timeout=_STOP_WAIT_TIMEOUT_SECONDS)

    async with db.begin():
        result = await db.execute(
            delete(Conversation).where(
                Conversation.id == target_id,
                _owner_filter_for_conversation(principal),
            )
        )
        raw_rc = getattr(result, "rowcount", 0)
        if not raw_rc:
            msg = "Conversation not found."
            raise NotFoundError(msg)

    return ConversationDeleteResponse(deleted=True, conversation_id=target_id)


@router.get("/conversations/{conversation_id}/messages", response_model=MessageListResponse)
async def list_conversation_messages(
    conversation_id: UUID,
    db: DbSessionDep,
    principal: PrincipalDep,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
) -> MessageListResponse:
    await _get_owned_conversation(conversation_id, principal, db)
    total = int(
        (
            await db.scalar(
                select(func.count(Message.id)).where(Message.conversation_id == conversation_id)
            )
        )
        or 0
    )
    rows = (
        await db.scalars(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at.asc(), Message.id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()

    msg_ids = [m.id for m in rows]
    citations_by_msg: dict[UUID, list[CitationItem]] = {}
    trace_counts_by_msg: dict[UUID, int] = {}
    if msg_ids:
        cit_rows = (
            await db.scalars(
                select(MessageCitation)
                .where(
                    MessageCitation.message_id.in_(msg_ids),
                    MessageCitation.verified.is_(True),
                )
                .order_by(MessageCitation.citation_key.asc(), MessageCitation.id.asc())
            )
        ).all()
        for cit in cit_rows:
            citations_by_msg.setdefault(cit.message_id, []).append(
                CitationItem(
                    citation_key=cit.citation_key,
                    document_id=cit.document_id,
                    document_filename=cit.document_filename,
                    primary_page=cit.primary_page,
                    page_numbers=list(cit.page_numbers),
                    section_heading=cit.section_heading,
                    excerpt=cit.excerpt,
                    low_ocr_confidence=bool(cit.low_ocr_confidence),
                )
            )
        count_rows = (
            await db.execute(
                select(TraceStep.message_id, func.count(TraceStep.id))
                .where(TraceStep.message_id.in_(msg_ids))
                .group_by(TraceStep.message_id)
            )
        ).all()
        trace_counts_by_msg = {m_id: int(cnt) for m_id, cnt in count_rows}

    items = [
        MessageItem(
            id=m.id,
            role=m.role,
            content_markdown=m.content_markdown,
            status=m.status,
            confidence=m.confidence,
            cross_checked_doc_count=m.cross_checked_doc_count,
            conflict_status=m.conflict_status,
            conflict_summary=m.conflict_summary_json,
            abstained=m.abstained,
            is_cached_demo=m.is_cached_demo,
            pipeline_mode=m.pipeline_mode,
            provider_id=m.provider_id,
            model_id=m.model_id,
            latency_ms=m.latency_ms,
            input_tokens=m.input_tokens,
            output_tokens=m.output_tokens,
            estimated_cost_usd=(
                float(m.estimated_cost_usd) if m.estimated_cost_usd is not None else None
            ),
            failover_events=list(m.failover_events_json or []),
            citations=citations_by_msg.get(m.id, []),
            trace_step_count=trace_counts_by_msg.get(m.id, 0),
            error_code=m.error_code,
            created_at=m.created_at,
        )
        for m in rows
    ]
    return MessageListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        has_more=(page * page_size) < total,
    )


async def _run_cached_playback_stream(  # noqa: C901, PLR0912, PLR0913, PLR0915
    *,
    request: Request,
    session_factory: async_sessionmaker[AsyncSession],
    registry: ChatCancellationRegistry,
    transferred_stack: contextlib.AsyncExitStack,
    conversation_id: UUID,
    assistant_message_id: UUID,
    pipeline_mode: PipelineMode,
    auto_title: str | None,
    cached_payload: dict[str, Any],
    owner_user_id: UUID | None,
    owner_session_id: UUID | None,
    stream_start_perf: float,
) -> AsyncIterator[str]:
    partial_tokens: list[str] = []
    collected_traces: list[dict[str, Any]] = []
    collected_citations: list[dict[str, Any]] = []
    persisted = False
    handle: ActiveStreamHandle = registry.register(
        message_id=assistant_message_id,
        conversation_id=conversation_id,
        owner_user_id=owner_user_id,
        owner_session_id=owner_session_id,
    )
    was_cancelled = False

    try:
        meta_payload: dict[str, Any] = {
            "message_id": str(assistant_message_id),
            "conversation_id": str(conversation_id),
            "pipeline_mode": pipeline_mode,
            "is_cached_demo": True,
        }
        if auto_title is not None:
            meta_payload["auto_title"] = auto_title
        yield _format_sse_frame("meta", meta_payload)

        raw_status_events = cached_payload.get("status_events", [])
        if isinstance(raw_status_events, list):
            for status_ev in raw_status_events:
                if handle.stop_event.is_set() or await request.is_disconnected():
                    was_cancelled = True
                    return
                if isinstance(status_ev, dict):
                    yield _format_sse_frame("status", status_ev)

        raw_traces = cached_payload.get("trace_steps", [])
        if isinstance(raw_traces, list):
            for trace_ev in raw_traces:
                if handle.stop_event.is_set() or await request.is_disconnected():
                    was_cancelled = True
                    return
                if isinstance(trace_ev, dict):
                    safe_trace = redact_value(trace_ev)
                    if isinstance(safe_trace, dict):
                        collected_traces.append(safe_trace)
                        yield _format_sse_frame("trace_step", safe_trace)

        raw_citations = cached_payload.get("citations", [])
        if isinstance(raw_citations, list):
            for cit_ev in raw_citations:
                if handle.stop_event.is_set() or await request.is_disconnected():
                    was_cancelled = True
                    return
                if isinstance(cit_ev, dict):
                    collected_citations.append(cit_ev)
                    yield _format_sse_frame("citation", cit_ev)

        full_markdown = str(cached_payload.get("content_markdown", ""))
        for chunk in _chunk_markdown_for_playback(full_markdown):
            if handle.stop_event.is_set() or await request.is_disconnected():
                was_cancelled = True
                return
            partial_tokens.append(chunk)
            yield _format_sse_frame("token", {"delta": chunk})

        raw_done = cached_payload.get("done", {})
        done_src = raw_done if isinstance(raw_done, dict) else {}
        latency_ms = max(0, int(done_src.get("latency_ms", _elapsed_ms(stream_start_perf)) or 0))
        cost_decimal = _to_decimal_cost(done_src.get("estimated_cost_usd", 0.0))
        done_payload: dict[str, Any] = {
            "message_id": str(assistant_message_id),
            "confidence": str(done_src.get("confidence", "medium")),
            "cross_checked_doc_count": max(0, int(done_src.get("cross_checked_doc_count", 0) or 0)),
            "conflict_status": str(done_src.get("conflict_status", "none")),
            "conflict_summary": _sanitize_conflict_summary(done_src.get("conflict_summary")),
            "abstained": bool(done_src.get("abstained", False)),
            "provider_id": done_src.get("provider_id"),
            "model_id": done_src.get("model_id"),
            "latency_ms": latency_ms,
            "input_tokens": 0,
            "output_tokens": 0,
            "estimated_cost_usd": float(cost_decimal) if cost_decimal is not None else None,
            "citations": collected_citations,
            "is_cached_demo": True,
        }

        await _safe_shielded_persist(
            session_factory=session_factory,
            conversation_id=conversation_id,
            message_id=assistant_message_id,
            status="complete",
            content_markdown=full_markdown,
            confidence=done_payload["confidence"],
            cross_checked_doc_count=done_payload["cross_checked_doc_count"],
            conflict_status=done_payload["conflict_status"],
            conflict_summary=done_payload["conflict_summary"],
            abstained=done_payload["abstained"],
            provider_id=done_payload["provider_id"],
            model_id=done_payload["model_id"],
            latency_ms=latency_ms,
            input_tokens=0,
            output_tokens=0,
            estimated_cost_usd=cost_decimal,
            failover_events=(),
            citations=collected_citations,
            trace_steps=collected_traces,
            consume_demo_tokens=False,
        )
        persisted = True
        yield _format_sse_frame("done", done_payload)
    except asyncio.CancelledError:
        was_cancelled = True
        raise
    finally:
        if not persisted and (was_cancelled or handle.stop_event.is_set()):
            await _safe_shielded_persist(
                session_factory=session_factory,
                conversation_id=conversation_id,
                message_id=assistant_message_id,
                status="stopped",
                content_markdown="".join(partial_tokens),
                latency_ms=_elapsed_ms(stream_start_perf),
                citations=collected_citations,
                trace_steps=collected_traces,
                consume_demo_tokens=False,
            )
        registry.unregister(assistant_message_id)
        await transferred_stack.aclose()


async def _run_live_pipeline_stream(  # noqa: C901, PLR0912, PLR0913, PLR0915
    *,
    request: Request,
    session_factory: async_sessionmaker[AsyncSession],
    registry: ChatCancellationRegistry,
    transferred_stack: contextlib.AsyncExitStack,
    conversation_id: UUID,
    assistant_message_id: UUID,
    pipeline: RetrievalQAPipeline,
    pipeline_mode: PipelineMode,
    validated_prompt: str,
    context: PipelineContext,
    auto_title: str | None,
    owner_user_id: UUID | None,
    owner_session_id: UUID | None,
    consume_demo_tokens: bool,
    stream_start_perf: float,
) -> AsyncIterator[str]:
    disconnect_poll = float(getattr(request.app.state, "chat_disconnect_poll_seconds", 0.05))
    heartbeat_interval = float(getattr(request.app.state, "chat_heartbeat_interval_seconds", 15.0))
    partial_tokens: list[str] = []
    collected_traces: list[dict[str, Any]] = []
    collected_citations: list[dict[str, Any]] = []
    collected_failovers: list[dict[str, Any]] = []
    event_queue: asyncio.Queue[PipelineEvent] = asyncio.Queue()
    persisted = False
    stopped = False
    pipeline_task: asyncio.Task[PipelineResult] | None = None
    queue_task: asyncio.Task[PipelineEvent] | None = None
    stop_task: asyncio.Task[bool] | None = None
    handle: ActiveStreamHandle = registry.register(
        message_id=assistant_message_id,
        conversation_id=conversation_id,
        owner_user_id=owner_user_id,
        owner_session_id=owner_session_id,
    )

    async def _sse_emit(event: PipelineEvent) -> None:
        if event.event_type == "token":
            delta = event.payload.get("delta")
            if isinstance(delta, str) and delta:
                partial_tokens.append(delta)
        elif event.event_type == "citation":
            collected_citations.append(dict(event.payload))
        elif event.event_type == "trace_step":
            collected_traces.append(dict(event.payload))
        elif event.event_type == "failover_toast":
            collected_failovers.append(dict(event.payload))
        await event_queue.put(event)

    try:
        meta_payload: dict[str, Any] = {
            "message_id": str(assistant_message_id),
            "conversation_id": str(conversation_id),
            "pipeline_mode": pipeline_mode,
            "is_cached_demo": False,
        }
        if auto_title is not None:
            meta_payload["auto_title"] = auto_title
        yield _format_sse_frame("meta", meta_payload)
        last_sent_mono = time.monotonic()

        decision_trace = DecisionTrace(emit=_sse_emit)
        pipeline_task = asyncio.create_task(
            pipeline.run(validated_prompt, context, decision_trace, _sse_emit)
        )
        registry.attach_task(assistant_message_id, pipeline_task)
        stop_task = asyncio.create_task(handle.stop_event.wait())
        queue_task = asyncio.create_task(event_queue.get())

        while True:
            if handle.stop_event.is_set() or await request.is_disconnected():
                stopped = True
                break

            wait_set: set[asyncio.Task[Any]] = {queue_task, stop_task, pipeline_task}
            done, _ = await asyncio.wait(
                wait_set,
                timeout=disconnect_poll,
                return_when=asyncio.FIRST_COMPLETED,
            )

            if stop_task in done or handle.stop_event.is_set():
                stopped = True
                break

            if queue_task in done:
                ev = queue_task.result()
                yield _format_sse_frame(ev.event_type, ev.payload)
                last_sent_mono = time.monotonic()
                queue_task = asyncio.create_task(event_queue.get())
                continue

            if pipeline_task in done:
                break

            if await request.is_disconnected():
                stopped = True
                break

            now_mono = time.monotonic()
            if (now_mono - last_sent_mono) >= heartbeat_interval:
                last_sent_mono = now_mono
                # contracts/sse-events.schema.json chat_stream_event omits `heartbeat`;
                # emit an RFC SSE comment keepalive so proxies stay alive with zero schema drift.
                yield _SSE_KEEPALIVE_COMMENT

        if stopped:
            await _cancel_and_await_task(pipeline_task)
            await _safe_shielded_persist(
                session_factory=session_factory,
                conversation_id=conversation_id,
                message_id=assistant_message_id,
                status="stopped",
                content_markdown="".join(partial_tokens),
                latency_ms=_elapsed_ms(stream_start_perf),
                failover_events=collected_failovers,
                citations=collected_citations,
                trace_steps=collected_traces,
                consume_demo_tokens=False,
            )
            persisted = True
            return

        # Pipeline completed or failed — drain any already-queued events first.
        if queue_task is not None and not queue_task.done():
            queue_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await queue_task
            queue_task = None
        while not event_queue.empty():
            queued_ev = event_queue.get_nowait()
            yield _format_sse_frame(queued_ev.event_type, queued_ev.payload)

        try:
            result = pipeline_task.result()
        except asyncio.CancelledError:
            stopped = True
            await _safe_shielded_persist(
                session_factory=session_factory,
                conversation_id=conversation_id,
                message_id=assistant_message_id,
                status="stopped",
                content_markdown="".join(partial_tokens),
                latency_ms=_elapsed_ms(stream_start_perf),
                failover_events=collected_failovers,
                citations=collected_citations,
                trace_steps=collected_traces,
                consume_demo_tokens=False,
            )
            persisted = True
            return
        except Exception as exc:  # noqa: BLE001 — mapped safely to SSE error frame
            err_code, safe_msg, retry_after = _map_stream_error(exc)
            partial_text = "".join(partial_tokens)
            await _safe_shielded_persist(
                session_factory=session_factory,
                conversation_id=conversation_id,
                message_id=assistant_message_id,
                status="error",
                content_markdown=partial_text,
                latency_ms=_elapsed_ms(stream_start_perf),
                failover_events=collected_failovers,
                citations=collected_citations,
                trace_steps=collected_traces,
                error_code=err_code.value,
                consume_demo_tokens=False,
            )
            persisted = True
            yield _format_sse_frame(
                "error",
                {
                    "code": err_code.value,
                    "message": safe_msg,
                    "retry_after_seconds": retry_after,
                    "partial_saved": bool(partial_text),
                },
            )
            return

        done_payload = _build_done_payload(
            message_id=assistant_message_id,
            result=result,
            is_cached_demo=False,
        )
        live_citation_rows = [
            {
                **cit.to_sse_payload(),
                "chunk_id": str(cit.chunk_id),
            }
            for cit in result.citations
        ]
        failover_rows = [ev.to_sse_payload() for ev in result.failover_events]
        await _safe_shielded_persist(
            session_factory=session_factory,
            conversation_id=conversation_id,
            message_id=assistant_message_id,
            status="complete",
            content_markdown=result.content_markdown,
            confidence=result.confidence,
            cross_checked_doc_count=result.cross_checked_doc_count,
            conflict_status=result.conflict_status,
            conflict_summary=result.conflict_summary,
            abstained=result.abstained,
            provider_id=result.provider_id,
            model_id=result.model_id,
            latency_ms=result.latency_ms,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            estimated_cost_usd=result.estimated_cost_usd,
            failover_events=failover_rows,
            citations=live_citation_rows,
            trace_steps=result.trace_steps,
            consume_demo_tokens=consume_demo_tokens,
        )
        persisted = True
        yield _format_sse_frame("done", done_payload)
    except asyncio.CancelledError:
        stopped = True
        raise
    finally:
        # Strict teardown ordering: (a) abort & await upstream task,
        # (b) shielded best-effort DB save if not yet persisted,
        # (c) unregister handle & release Demo concurrency slot unconditionally.
        await _cancel_and_await_task(pipeline_task)
        await _cancel_and_await_task(queue_task)
        await _cancel_and_await_task(stop_task)
        if not persisted:
            await _safe_shielded_persist(
                session_factory=session_factory,
                conversation_id=conversation_id,
                message_id=assistant_message_id,
                status="stopped",
                content_markdown="".join(partial_tokens),
                latency_ms=_elapsed_ms(stream_start_perf),
                failover_events=collected_failovers,
                citations=collected_citations,
                trace_steps=collected_traces,
                consume_demo_tokens=False,
            )
        registry.unregister(assistant_message_id)
        await transferred_stack.aclose()


@router.post("/conversations/{conversation_id}/query")
async def query_conversation_sse(  # noqa: C901, PLR0912, PLR0913, PLR0915, PLR0917
    conversation_id: UUID,
    payload: ChatQueryRequest,
    request: Request,
    db: DbSessionDep,
    settings: SettingsDep,
    catalog: CatalogServiceDep,
    demo_guard: DemoGuardDep,
    model_router: ModelRouterDep,
    session_factory: SessionFactoryDep,
    registry: ChatCancellationRegistryDep,
    principal: PrincipalDep,
    _csrf: CsrfCheckDep,
) -> StreamingResponse:
    """Validate pre-stream guards and stream Chat Query SSE via ``StreamingResponse``."""
    conv = await _get_owned_conversation(conversation_id, principal, db)
    workspace = await db.get(Workspace, conv.workspace_id)
    if workspace is None:
        msg = "Workspace not found."
        raise NotFoundError(msg)

    effective_scope_mode = payload.scope_mode or conv.scope_mode
    effective_scope_doc_ids = (
        await _validate_scope_document_ids(
            db, workspace_id=workspace.id, scope_document_ids=payload.scope_document_ids
        )
        if payload.scope_document_ids is not None
        else list(conv.scope_document_ids)
    )
    effective_scope_tags = (
        _normalize_tags(payload.scope_tags)
        if payload.scope_tags is not None
        else list(conv.scope_tags)
    )

    # Always reject empty/whitespace/gibberish (while allowing pure Bengali/EN/mixed).
    base_ceilings = get_execution_ceilings(settings, is_demo=False)
    validated_prompt = validate_prompt_text(
        payload.prompt,
        max_chars=None if workspace.is_demo else base_ceilings.max_prompt_chars,
    )

    searchable_count = int(
        (
            await db.scalar(
                select(func.count(Document.id)).where(
                    Document.workspace_id == workspace.id,
                    Document.status.in_(_SEARCHABLE_DOC_STATUSES),
                )
            )
        )
        or 0
    )
    if searchable_count <= 0:
        raise WorkspaceEmptyError

    if workspace.reindex_required:
        raise ReindexRequiredError

    ws_id = workspace.id
    is_demo = workspace.is_demo
    ws_demo_corpus_hash = workspace.demo_corpus_hash
    conv_id = conv.id
    if db.in_transaction():
        # Close read transaction before DemoGuard / BYOK lookup / streaming.
        await db.rollback()
    # Detached lightweight snapshot prevents SQLAlchemy expired-attribute lazy-load after rollback.
    workspace_snapshot = Workspace(
        id=ws_id,
        is_demo=is_demo,
        demo_corpus_hash=ws_demo_corpus_hash,
    )

    has_byok = (
        await _has_active_byok_chat_credential(session_factory, principal, catalog)
        if is_demo
        else False
    )

    exit_stack = contextlib.AsyncExitStack()
    stream_start_perf = time.perf_counter()
    try:
        cached_payload: dict[str, Any] | None = None
        is_cached_demo = False
        if is_demo:
            client_ip = extract_client_ip(request, settings.TRUSTED_PROXY_COUNT)
            ip_hash = (
                hash_client_ip(client_ip, key=settings.BYOK_FINGERPRINT_KEY.get_secret_value())
                or "unknown"
            )
            admission = await exit_stack.enter_async_context(
                demo_guard.authorize_demo_query(
                    workspace=workspace_snapshot,
                    session_id=principal.session_id,
                    ip_hash=ip_hash,
                    prompt=validated_prompt,
                    starter_prompt_id=payload.starter_prompt_id,
                    turnstile_token=payload.turnstile_token,
                    client_ip=client_ip,
                    has_byok=has_byok,
                )
            )
            ceilings = admission.ceilings
            if admission.is_cached and admission.cached_response is not None:
                is_cached_demo = True
                cached_payload = admission.cached_response.payload_json
        else:
            ceilings = base_ceilings

        # Persist initial user + streaming assistant messages & auto-title in one short TX.
        now = _utc_now()
        user_message_id = uuid4()
        assistant_message_id = uuid4()
        auto_title: str | None = None
        history_turns: list[ConversationTurn] = []

        async with session_factory() as tx, tx.begin():
            locked_conv = await tx.get(Conversation, conv_id)
            if locked_conv is None:
                return_not_found = True
            else:
                return_not_found = False
                existing_msg_count = int(
                    (
                        await tx.scalar(
                            select(func.count(Message.id)).where(Message.conversation_id == conv_id)
                        )
                    )
                    or 0
                )
                if existing_msg_count == 0 and locked_conv.title_source == "auto":
                    auto_title = _build_auto_title(validated_prompt)
                    locked_conv.title = auto_title
                    locked_conv.title_source = "auto"
                locked_conv.updated_at = now

                if not is_cached_demo and existing_msg_count > 0:
                    recent_rows = list(
                        (
                            await tx.scalars(
                                select(Message)
                                .where(
                                    Message.conversation_id == conv_id,
                                    Message.status == "complete",
                                )
                                .order_by(Message.created_at.desc(), Message.id.desc())
                                .limit(_MAX_HISTORY_MESSAGES)
                            )
                        ).all()
                    )
                    recent_rows.reverse()
                    for row in recent_rows:
                        if row.role in {"user", "assistant"} and row.content_markdown.strip():
                            turn_role: Literal["user", "assistant"] = (
                                "user" if row.role == "user" else "assistant"
                            )
                            history_turns.append(
                                ConversationTurn(role=turn_role, content=row.content_markdown)
                            )

                tx.add(
                    Message(
                        id=user_message_id,
                        conversation_id=conv_id,
                        role="user",
                        content_markdown=validated_prompt,
                        status="complete",
                        pipeline_mode=payload.pipeline_mode,
                        is_cached_demo=is_cached_demo,
                        created_at=now,
                    )
                )
                tx.add(
                    Message(
                        id=assistant_message_id,
                        conversation_id=conv_id,
                        role="assistant",
                        content_markdown="",
                        status="streaming",
                        pipeline_mode=payload.pipeline_mode,
                        is_cached_demo=is_cached_demo,
                        created_at=now + timedelta(microseconds=1),
                    )
                )

        if return_not_found:
            msg = "Conversation not found."
            raise NotFoundError(msg)  # noqa: TRY301

        transferred_stack = exit_stack.pop_all()
    except BaseException:
        await exit_stack.aclose()
        raise

    if is_cached_demo and cached_payload is not None:
        return StreamingResponse(
            _run_cached_playback_stream(
                request=request,
                session_factory=session_factory,
                registry=registry,
                transferred_stack=transferred_stack,
                conversation_id=conv_id,
                assistant_message_id=assistant_message_id,
                pipeline_mode=payload.pipeline_mode,
                auto_title=auto_title,
                cached_payload=cached_payload,
                owner_user_id=principal.user_id,
                owner_session_id=None if principal.user_id is not None else principal.session_id,
                stream_start_perf=stream_start_perf,
            ),
            media_type="text/event-stream; charset=utf-8",
            headers=_SSE_HEADERS,
        )

    pipeline = _instantiate_pipeline(
        pipeline_mode=payload.pipeline_mode,
        session_factory=session_factory,
        settings=settings,
        catalog=catalog,
        model_router=model_router,
    )
    context = PipelineContext(
        workspace_id=ws_id,
        principal=principal,
        conversation_history=tuple(history_turns),
        filters=RetrievalFilters.from_scope(
            scope_mode=effective_scope_mode,
            scope_document_ids=effective_scope_doc_ids,
            scope_tags=effective_scope_tags,
        ),
        top_k=ceilings.max_chunks,
        max_output_tokens=ceilings.max_output_tokens,
        max_hops=ceilings.max_hops,
        max_prompt_chars=ceilings.max_prompt_chars,
        is_demo=is_demo,
        strict_byok_only=(is_demo and has_byok),
    )
    return StreamingResponse(
        _run_live_pipeline_stream(
            request=request,
            session_factory=session_factory,
            registry=registry,
            transferred_stack=transferred_stack,
            conversation_id=conv_id,
            assistant_message_id=assistant_message_id,
            pipeline=pipeline,
            pipeline_mode=payload.pipeline_mode,
            validated_prompt=validated_prompt,
            context=context,
            auto_title=auto_title,
            owner_user_id=principal.user_id,
            owner_session_id=None if principal.user_id is not None else principal.session_id,
            consume_demo_tokens=(is_demo and not has_byok),
            stream_start_perf=stream_start_perf,
        ),
        media_type="text/event-stream; charset=utf-8",
        headers=_SSE_HEADERS,
    )


@router.post("/messages/{message_id}/stop", response_model=MessageStopResponse)
async def stop_message_stream(
    message_id: UUID,
    db: DbSessionDep,
    session_factory: SessionFactoryDep,
    principal: PrincipalDep,
    registry: ChatCancellationRegistryDep,
    _csrf: CsrfCheckDep,
) -> MessageStopResponse:
    msg, _ = await _get_owned_message(message_id, principal, db)
    target_id = msg.id
    if db.in_transaction():
        await db.rollback()

    handle = registry.request_stop(target_id)
    if handle is not None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(handle.done_event.wait(), timeout=_STOP_WAIT_TIMEOUT_SECONDS)

    async with session_factory() as tx, tx.begin():
        current = await tx.get(Message, target_id)
        if current is None:
            not_found_msg = "Message not found."
            raise NotFoundError(not_found_msg)
        if current.status == "streaming":
            current.status = "stopped"
            await tx.execute(
                update(Conversation)
                .where(Conversation.id == current.conversation_id)
                .values(updated_at=_utc_now())
            )
        final_status = current.status

    return MessageStopResponse(message_id=target_id, status=final_status)


@router.get("/messages/{message_id}/trace", response_model=MessageTraceResponse)
async def get_message_trace(
    message_id: UUID,
    db: DbSessionDep,
    principal: PrincipalDep,
) -> MessageTraceResponse:
    await _get_owned_message(message_id, principal, db)
    rows = (
        await db.scalars(
            select(TraceStep)
            .where(TraceStep.message_id == message_id)
            .order_by(TraceStep.step_order.asc())
        )
    ).all()
    steps: list[TraceStepItem] = []
    for row in rows:
        raw_summary = row.output_summary_json if isinstance(row.output_summary_json, dict) else {}
        safe_summary = redact_value(raw_summary)
        steps.append(
            TraceStepItem(
                step_order=row.step_order,
                step_type=row.step_type,
                label=redact_text(row.label),
                referenced_files=[redact_text(f) for f in row.referenced_files],
                retrieved_count=row.retrieved_count,
                kept_count=row.kept_count,
                duration_ms=row.duration_ms,
                status=row.status,
                summary=safe_summary if isinstance(safe_summary, dict) else {},
            )
        )
    return MessageTraceResponse(message_id=message_id, steps=steps)


async def _load_citation_doc_metadata(
    db: AsyncSession,
    cited_doc_ids: set[UUID],
) -> tuple[dict[UUID, int | None], dict[tuple[UUID, int], str]]:
    if not cited_doc_ids:
        return {}, {}
    doc_rows = (
        await db.execute(
            select(Document.id, Document.document_year).where(Document.id.in_(cited_doc_ids))
        )
    ).all()
    doc_year_by_id = dict(doc_rows)
    page_rows = (
        await db.execute(
            select(
                DocumentPage.document_id,
                DocumentPage.page_number,
                DocumentPage.extraction_mode,
            ).where(DocumentPage.document_id.in_(cited_doc_ids))
        )
    ).all()
    page_mode_by_key = {
        (p_doc_id, p_num): p_mode for p_doc_id, p_num, p_mode in page_rows if p_mode
    }
    return doc_year_by_id, page_mode_by_key


def _to_export_citation(
    cit: MessageCitation,
    doc_year_by_id: dict[UUID, int | None],
    page_mode_by_key: dict[tuple[UUID, int], str],
) -> ExportCitationData:
    pages = tuple(cit.page_numbers) if cit.page_numbers else (cit.primary_page,)
    modes = (
        sorted(
            {
                page_mode_by_key[(cit.document_id, p_num)]
                for p_num in pages
                if (cit.document_id, p_num) in page_mode_by_key
            }
        )
        if cit.document_id is not None
        else []
    )
    return ExportCitationData(
        citation_key=cit.citation_key,
        document_id=cit.document_id,
        document_filename=cit.document_filename,
        primary_page=cit.primary_page,
        page_numbers=pages,
        section_heading=cit.section_heading,
        excerpt=cit.excerpt,
        low_ocr_confidence=cit.low_ocr_confidence,
        document_year=doc_year_by_id.get(cit.document_id) if cit.document_id is not None else None,
        extraction_modes=tuple(modes),
    )


async def _load_export_conversation_data(
    db: AsyncSession,
    *,
    conversation: Conversation,
    messages: Sequence[Message],
    question_prompt_by_msg_id: dict[UUID, str] | None = None,
) -> ExportConversationData:
    workspace = await db.get(Workspace, conversation.workspace_id)
    workspace_name = workspace.name if workspace is not None else "Workspace"
    msg_ids = [m.id for m in messages]

    citations_by_msg: dict[UUID, list[MessageCitation]] = {}
    cited_doc_ids: set[UUID] = set()
    if msg_ids:
        cit_rows = (
            await db.scalars(
                select(MessageCitation)
                .where(
                    MessageCitation.message_id.in_(msg_ids),
                    MessageCitation.verified.is_(True),
                )
                .order_by(MessageCitation.citation_key.asc())
            )
        ).all()
        for cit in cit_rows:
            citations_by_msg.setdefault(cit.message_id, []).append(cit)
            if cit.document_id is not None:
                cited_doc_ids.add(cit.document_id)

    doc_year_by_id, page_mode_by_key = await _load_citation_doc_metadata(db, cited_doc_ids)

    export_messages = [
        ExportMessageData(
            id=msg.id,
            role=msg.role,
            content_markdown=msg.content_markdown,
            status=msg.status,
            confidence=msg.confidence,
            cross_checked_doc_count=msg.cross_checked_doc_count,
            conflict_status=msg.conflict_status,
            conflict_summary=msg.conflict_summary_json,
            abstained=msg.abstained,
            is_cached_demo=msg.is_cached_demo,
            pipeline_mode=msg.pipeline_mode,
            provider_id=msg.provider_id,
            model_id=msg.model_id,
            latency_ms=msg.latency_ms,
            input_tokens=msg.input_tokens,
            output_tokens=msg.output_tokens,
            estimated_cost_usd=msg.estimated_cost_usd,
            citations=tuple(
                _to_export_citation(cit, doc_year_by_id, page_mode_by_key)
                for cit in citations_by_msg.get(msg.id, ())
            ),
            created_at=msg.created_at,
            question_prompt=(
                question_prompt_by_msg_id.get(msg.id)
                if question_prompt_by_msg_id is not None
                else None
            ),
        )
        for msg in messages
    ]

    return ExportConversationData(
        id=conversation.id,
        title=conversation.title,
        workspace_name=workspace_name,
        messages=tuple(export_messages),
        exported_at=_utc_now(),
    )


async def _build_export_response(
    *,
    export_data: ExportConversationData,
    export_format: Literal["markdown", "pdf"],
    suffix: str,
    settings: Settings,
    heavy_task_semaphore: asyncio.Semaphore,
) -> Response:
    ext = "md" if export_format == "markdown" else "pdf"
    filename = build_safe_export_filename(export_data.title, suffix=suffix, ext=ext)
    headers = {
        "Content-Disposition": build_safe_attachment_disposition(filename),
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private",
    }
    if export_format == "markdown":
        md_text = await asyncio.to_thread(export_conversation_markdown, export_data)
        return Response(
            content=md_text.encode("utf-8"),
            media_type="text/markdown; charset=utf-8",
            headers=headers,
        )

    pdf_bytes = await export_conversation_pdf(
        export_data,
        semaphore=heavy_task_semaphore,
        timeout_seconds=float(settings.EXPORT_PDF_TIMEOUT_SECONDS),
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers=headers,
    )


@router.post("/messages/{message_id}/export")
async def export_single_message(  # noqa: PLR0913, PLR0917
    message_id: UUID,
    payload: ExportRequest,
    db: DbSessionDep,
    principal: PrincipalDep,
    settings: SettingsDep,
    heavy_task_semaphore: HeavyTaskSemaphoreDep,
    _csrf: CsrfCheckDep,
) -> Response:
    """Export a single completed, stopped, or errored message as Markdown or PDF."""
    msg, conv = await _get_owned_message(message_id, principal, db)
    if msg.status == "streaming":
        err_msg = "Cannot export a message while it is still streaming."
        raise ProvenaValidationError(err_msg)

    question_prompts: dict[UUID, str] = {}
    if msg.role == "assistant":
        prev_user = await db.scalar(
            select(Message)
            .where(
                Message.conversation_id == conv.id,
                Message.role == "user",
                Message.created_at <= msg.created_at,
                Message.id != msg.id,
            )
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(1)
        )
        if prev_user is not None:
            question_prompts[msg.id] = prev_user.content_markdown

    full_data = await _load_export_conversation_data(
        db,
        conversation=conv,
        messages=(msg,),
        question_prompt_by_msg_id=question_prompts,
    )
    single_data = build_message_export_data(
        full_data.messages[0],
        workspace_name=full_data.workspace_name,
        conversation_title=full_data.title,
        exported_at=full_data.exported_at,
    )
    if db.in_transaction():
        # Release DB read transaction strictly before Markdown/HTML/WeasyPrint work.
        await db.rollback()

    return await _build_export_response(
        export_data=single_data,
        export_format=payload.format,
        suffix="answer",
        settings=settings,
        heavy_task_semaphore=heavy_task_semaphore,
    )


@router.post("/conversations/{conversation_id}/export")
async def export_conversation(  # noqa: PLR0913, PLR0917
    conversation_id: UUID,
    payload: ExportRequest,
    db: DbSessionDep,
    principal: PrincipalDep,
    settings: SettingsDep,
    heavy_task_semaphore: HeavyTaskSemaphoreDep,
    _csrf: CsrfCheckDep,
) -> Response:
    """Export an entire conversation (including empty threads) as Markdown or PDF."""
    conv = await _get_owned_conversation(conversation_id, principal, db)
    messages = (
        await db.scalars(
            select(Message)
            .where(Message.conversation_id == conv.id)
            .order_by(Message.created_at.asc(), Message.id.asc())
        )
    ).all()
    export_data = await _load_export_conversation_data(
        db,
        conversation=conv,
        messages=messages,
    )
    if db.in_transaction():
        # Release DB read transaction strictly before Markdown/HTML/WeasyPrint work.
        await db.rollback()

    return await _build_export_response(
        export_data=export_data,
        export_format=payload.format,
        suffix="conversation",
        settings=settings,
        heavy_task_semaphore=heavy_task_semaphore,
    )
