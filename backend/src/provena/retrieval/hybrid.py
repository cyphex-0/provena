from __future__ import annotations

import math
import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

import regex
from sqlalchemy import Text, bindparam, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID

from provena.core.config import MAX_HALFVEC_HNSW_DIMS, EmbeddingProfileConfig, Settings
from provena.core.errors import NotFoundError, ProvenaValidationError, ReindexRequiredError
from provena.core.normalization import (
    extract_code_tokens,
    fold_bengali_numerals,
    normalize_for_search,
    normalize_text,
)
from provena.core.text_validation import has_meaningful_content
from provena.db.models.document import Document, DocumentChunk
from provena.db.models.provider import RoutingConfig
from provena.db.models.workspace import EmbeddingProfile, Workspace
from provena.db.session import DEFAULT_HNSW_MAX_SCAN_TUPLES, query_chunk_embeddings
from provena.providers.adapters.base import EmbeddingRequest

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import date
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from provena.auth.service import Principal
    from provena.providers.catalog import CatalogService
    from provena.providers.router import FailoverCallback, ModelRouter

_MAX_LOOKUP_TOKENS = 16
_MAX_FTS_OR_TOKENS = 16
_EXACT_OVERSAMPLE_FACTOR = 3
_MIN_FTS_TOKEN_LEN = 2
_ASCII_DIGITS_TO_BENGALI = str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯")
_NON_SEARCHABLE_DOC_STATUSES: tuple[str, ...] = ("failed", "cancelled")

_CLAUSE_CODE_RE = regex.compile(
    r"(?<![\p{L}\p{N}\p{M}_])"
    r"(?:Section|Sec\.?|Clause|Article|Rule|Circular|Annexure|Annex|Schedule|"
    r"ধারা|অনুচ্ছেদ|পরিপত্র|বিধি|তফসিল)"
    r"[\s\-]+"
    r"(?:[\p{N}]+[A-Za-z0-9.\-]*|[A-Z](?![\p{L}\p{N}\p{M}_]))",
    regex.IGNORECASE,
)
_ALPHANUM_MIXED_CODE_RE = regex.compile(
    r"(?<![A-Za-z0-9_\-/])"
    r"(?=[A-Za-z0-9]*[A-Za-z])(?=[A-Za-z0-9]*[0-9])[A-Za-z0-9]{2,20}"
    r"(?![A-Za-z0-9_\-/])"
)
_FTS_TOKEN_RE = regex.compile(r"[\p{L}\p{N}\p{M}]+(?:[-_/][\p{L}\p{N}\p{M}]+)*")
_SIMPLE_STOPWORDS: frozenset[str] = frozenset(
    {
        "the",
        "and",
        "for",
        "are",
        "but",
        "not",
        "you",
        "all",
        "can",
        "has",
        "have",
        "was",
        "were",
        "will",
        "with",
        "this",
        "that",
        "from",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "how",
        "does",
        "did",
        "about",
        "into",
        "under",
        "over",
        "say",
        "says",
        "is",
        "in",
        "on",
        "at",
        "to",
        "of",
        "by",
        "as",
        "or",
        "be",
        "an",
        "it",
        "কী",
        "কি",
        "এবং",
        "বা",
        "ও",
        "এর",
        "এই",
        "ওই",
        "থেকে",
        "জন্য",
    }
)
_HAS_BENGALI_DIGIT_RE = regex.compile(r"[০-৯]")  # noqa: RUF001
_HAS_ASCII_DIGIT_RE = regex.compile(r"[0-9]")


def _require_positive_int(value: int, name: str, *, maximum: int = 1000) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not (1 <= value <= maximum):
        msg = f"{name} must be an integer satisfying 1 <= {name} <= {maximum}."
        raise ValueError(msg)
    return value


@dataclass(frozen=True)
class RetrievalFilters:
    """Strict metadata pre-filters applied before ranking in every retrieval channel."""

    document_ids: tuple[UUID, ...] | None = None
    tags: tuple[str, ...] | None = None
    document_year: int | None = None

    def __post_init__(self) -> None:
        if self.document_year is not None and (
            isinstance(self.document_year, bool) or not isinstance(self.document_year, int)
        ):
            msg = "document_year must be an integer (not bool)."
            raise ValueError(msg)

    @classmethod
    def from_scope(
        cls,
        *,
        scope_mode: str = "all",
        scope_document_ids: Sequence[UUID] | None = None,
        scope_tags: Sequence[str] | None = None,
        document_year: int | None = None,
    ) -> RetrievalFilters:
        """Build RetrievalFilters cleanly from Conversation.scope_* fields."""
        if scope_mode == "documents":
            doc_ids: tuple[UUID, ...] | None = tuple(scope_document_ids or ())
            tags: tuple[str, ...] | None = tuple(scope_tags) if scope_tags else None
            return cls(document_ids=doc_ids, tags=tags, document_year=document_year)
        if scope_mode == "tags":
            doc_ids = tuple(scope_document_ids) if scope_document_ids else None
            tags = tuple(scope_tags or ())
            return cls(document_ids=doc_ids, tags=tags, document_year=document_year)
        return cls(
            document_ids=tuple(scope_document_ids) if scope_document_ids else None,
            tags=tuple(scope_tags) if scope_tags else None,
            document_year=document_year,
        )

    def is_empty_match(self) -> bool:
        """Return True when an explicit empty allow-list guarantees zero matching chunks."""
        return (self.document_ids is not None and len(self.document_ids) == 0) or (
            self.tags is not None and len(self.tags) == 0
        )


@dataclass(frozen=True)
class HybridSearchConfig:
    """Validated per-channel retrieval limits and trigram similarity threshold."""

    semantic_top_k: int = 50
    fts_top_k: int = 50
    exact_top_k: int = 20
    max_scan_tuples: int = DEFAULT_HNSW_MAX_SCAN_TUPLES
    trgm_similarity_threshold: float = 0.25

    def __post_init__(self) -> None:
        _require_positive_int(self.semantic_top_k, "semantic_top_k")
        _require_positive_int(self.fts_top_k, "fts_top_k")
        _require_positive_int(self.exact_top_k, "exact_top_k")
        _require_positive_int(self.max_scan_tuples, "max_scan_tuples", maximum=1_000_000)
        if (
            isinstance(self.trgm_similarity_threshold, bool)
            or not math.isfinite(self.trgm_similarity_threshold)
            or not (0.0 < self.trgm_similarity_threshold <= 1.0)
        ):
            msg = "trgm_similarity_threshold must be finite and satisfy 0.0 < threshold <= 1.0."
            raise ValueError(msg)

    @classmethod
    def from_settings(cls, settings: Settings) -> HybridSearchConfig:
        pool = settings.RETRIEVAL_CANDIDATE_POOL_SIZE
        return cls(
            semantic_top_k=pool,
            fts_top_k=pool,
            exact_top_k=min(pool, 20),
            max_scan_tuples=settings.HNSW_MAX_SCAN_TUPLES,
        )


@dataclass(frozen=True)
class ResolvedEmbeddingSpace:
    """Validated workspace embedding profile binding (guarantees zero mixed vector spaces)."""

    workspace_id: UUID
    profile_id: UUID
    space_key: str
    dimensions: int
    profile_config: EmbeddingProfileConfig


@dataclass(frozen=True)
class RetrievedChunk:
    """Hydrated chunk candidate carrying narrow provenance and per-channel ranking signals."""

    chunk_id: UUID
    document_id: UUID
    document_filename: str
    document_date: date | None
    document_year: int | None
    doc_type: str
    chunk_index: int
    primary_page: int
    page_numbers: tuple[int, ...]
    table_group_id: str | None
    section_heading: str | None
    content: str
    low_ocr_confidence: bool
    tags: tuple[str, ...]
    semantic_distance: float | None = None
    semantic_rank: int | None = None
    fts_score: float | None = None
    fts_rank: int | None = None
    exact_score: float | None = None
    exact_rank: int | None = None
    exact_code_matches: tuple[str, ...] = ()
    rrf_score: float = 0.0
    rerank_score: float | None = None
    final_score: float = 0.0
    selected_via: str = "hybrid"


@dataclass(frozen=True)
class HybridSearchCandidates:
    """Merged candidate pool across semantic, FTS, and exact-code/trigram channels."""

    embedding_space: ResolvedEmbeddingSpace
    semantic_hits: tuple[RetrievedChunk, ...]
    fts_hits: tuple[RetrievedChunk, ...]
    exact_hits: tuple[RetrievedChunk, ...]
    candidates: tuple[RetrievedChunk, ...]
    query_embedding_latency_ms: int
    retrieval_latency_ms: int


def escape_like_pattern(value: str) -> str:
    """Escape SQL LIKE/ILIKE metacharacters (\\, %, _) using backslash escape char."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _is_pure_ascii_token(token: str) -> bool:
    return all(ord(ch) < 128 for ch in token)  # noqa: PLR2004


def _digits_variant_pattern(part: str) -> str:
    """Build regex matching either Bengali or ASCII numerals when a part contains digits."""
    if not (_HAS_BENGALI_DIGIT_RE.search(part) or _HAS_ASCII_DIGIT_RE.search(part)):
        return regex.escape(part)
    ascii_form = fold_bengali_numerals(part)
    bengali_form = ascii_form.translate(_ASCII_DIGITS_TO_BENGALI)
    if ascii_form == bengali_form:
        return regex.escape(part)
    # Match Bengali, ASCII, or dual-digit normalized sequence ("১২ 12" / "12 ১২").
    ea = regex.escape(ascii_form)
    eb = regex.escape(bengali_form)
    return rf"(?:{eb}\s+{ea}|{ea}\s+{eb}|{eb}|{ea})"


def _build_exact_token_regex(token: str) -> regex.Pattern[str]:
    clean = normalize_text(token)
    if _is_pure_ascii_token(clean):
        parts = clean.split()
        if len(parts) > 1:
            body = r"[\s\-]+".join(regex.escape(p) for p in parts)
        else:
            body = regex.escape(clean)
        return regex.compile(rf"(?<![A-Za-z0-9_]){body}(?![A-Za-z0-9_])", regex.IGNORECASE)

    # Unicode-safe boundary check preserving Bengali conjunct marks (\p{M}) and dual digits.
    parts = clean.split()
    body = r"[\s\-]+".join(_digits_variant_pattern(p) for p in parts)
    return regex.compile(
        rf"(?<![\p{{L}}\p{{N}}\p{{M}}_]){body}(?![\p{{L}}\p{{N}}\p{{M}}_])",
        regex.IGNORECASE,
    )


def extract_exact_lookup_tokens(query: str) -> tuple[str, ...]:
    """Extract distinct exact codes, clause references, and Bengali clause tokens intact."""
    normalized = normalize_text(query)
    if not normalized:
        return ()
    seen_folded: set[str] = set()
    tokens: list[str] = []

    def _add(raw: str) -> None:
        cleaned = raw.strip()
        if not cleaned or len(tokens) >= _MAX_LOOKUP_TOKENS:
            return
        key = fold_bengali_numerals(cleaned).casefold()
        if key not in seen_folded:
            seen_folded.add(key)
            tokens.append(cleaned)

    for code in extract_code_tokens(normalized):
        _add(code)
    for match in _CLAUSE_CODE_RE.finditer(normalized):
        _add(match.group(0))
    for match in _ALPHANUM_MIXED_CODE_RE.finditer(normalized):
        _add(match.group(0))
    return tuple(tokens)


def count_exact_code_matches(text_value: str, lookup_tokens: Sequence[str]) -> tuple[str, ...]:
    """Return lookup tokens matching text_value on strict ASCII or Unicode word boundaries."""
    if not text_value or not lookup_tokens:
        return ()
    norm = normalize_text(text_value)
    matched: list[str] = []
    for tok in lookup_tokens:
        pattern = _build_exact_token_regex(tok)
        if pattern.search(norm):
            matched.append(tok)
    return tuple(matched)


def _expand_like_variants(token: str) -> list[str]:
    variants = [token]
    if _HAS_BENGALI_DIGIT_RE.search(token):
        folded = fold_bengali_numerals(token)
        if folded not in variants:
            variants.append(folded)
    elif _HAS_ASCII_DIGIT_RE.search(token) and not _is_pure_ascii_token(token):
        bn = token.translate(_ASCII_DIGITS_TO_BENGALI)
        if bn not in variants:
            variants.append(bn)
    return variants


def _extract_fts_or_tokens(normalized_query: str, lookup_tokens: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []

    def _push(tok: str) -> None:
        cleaned = tok.strip()
        if len(cleaned) < _MIN_FTS_TOKEN_LEN or len(out) >= _MAX_FTS_OR_TOKENS:
            return
        lowered = cleaned.casefold()
        if lowered in _SIMPLE_STOPWORDS or lowered in seen:
            return
        seen.add(lowered)
        out.append(cleaned)

    for tok in lookup_tokens:
        _push(tok)
        for part in _FTS_TOKEN_RE.findall(tok):
            _push(part)
    for match in _FTS_TOKEN_RE.finditer(normalized_query):
        _push(match.group(0))
    return out


def _validate_precomputed_embedding(embedding: Sequence[float], expected_dim: int) -> list[float]:
    if len(embedding) != expected_dim:
        msg = (
            f"Precomputed query_embedding length {len(embedding)} does not match "
            f"workspace embedding_dim={expected_dim}."
        )
        raise ProvenaValidationError(msg)
    out: list[float] = []
    for idx, raw in enumerate(embedding):
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            msg = f"query_embedding element at index {idx} must be numeric."
            raise ProvenaValidationError(msg)
        val = float(raw)
        if not math.isfinite(val):
            msg = f"query_embedding element at index {idx} must be finite."
            raise ProvenaValidationError(msg)
        out.append(val)
    return out


async def _assert_caller_embedding_routing_matches(
    session: AsyncSession,
    *,
    principal: Principal,
    catalog: CatalogService,
    expected_space_key: str,
) -> None:
    owner_filter = (
        RoutingConfig.owner_user_id == principal.user_id
        if principal.user_id is not None
        else RoutingConfig.owner_session_id == principal.session_id
    )
    routing = (
        await session.execute(
            select(RoutingConfig).where(owner_filter, RoutingConfig.role == "embedding")
        )
    ).scalar_one_or_none()
    if routing is None:
        return
    routed_cfg = catalog.get_embedding_profile_by_model(routing.provider_id, routing.model_id)
    if routed_cfg is None or routed_cfg.space_key != expected_space_key:
        msg = (
            "Active embedding routing differs from workspace embedding space; "
            "re-indexing is required."
        )
        raise ReindexRequiredError(msg)


async def resolve_and_validate_embedding_space(  # noqa: PLR0913
    session_factory: async_sessionmaker[AsyncSession],
    *,
    workspace_id: UUID,
    settings: Settings,
    catalog: CatalogService,
    principal: Principal | None = None,
    explicit_profile_id: UUID | None = None,
) -> ResolvedEmbeddingSpace:
    """Resolve workspace embedding space and fail fast with REINDEX_REQUIRED on any mismatch.

    For ``is_demo=True`` workspaces without an explicit ``explicit_profile_id`` override, resolves
    against Demo's own bound ``workspace.embedding_profile_id`` so a visitor's personal embedding
    override does not break the read-only Demo workspace.
    """
    supported = frozenset(settings.SUPPORTED_INDEXED_EMBEDDING_DIMS)
    async with session_factory() as session:
        ws = await session.get(Workspace, workspace_id)
        if ws is None:
            msg = f"Workspace '{workspace_id}' not found."
            raise NotFoundError(msg)
        if ws.reindex_required:
            raise ReindexRequiredError
        if ws.embedding_profile_id is None:
            msg = "Workspace has no bound embedding profile; re-indexing is required."
            raise ReindexRequiredError(msg)

        ws_profile = await session.get(EmbeddingProfile, ws.embedding_profile_id)
        if ws_profile is None:
            msg = "Workspace embedding profile record is missing; re-indexing is required."
            raise ReindexRequiredError(msg)

        if explicit_profile_id is not None and explicit_profile_id != ws.embedding_profile_id:
            msg = (
                "Query embedding profile does not match workspace embedding space; "
                "re-indexing is required."
            )
            raise ReindexRequiredError(msg)

        if explicit_profile_id is None and not ws.is_demo and principal is not None:
            await _assert_caller_embedding_routing_matches(
                session,
                principal=principal,
                catalog=catalog,
                expected_space_key=ws_profile.space_key,
            )

        if ws_profile.dimensions not in supported or ws_profile.dimensions > MAX_HALFVEC_HNSW_DIMS:
            msg = (
                f"Workspace embedding dim {ws_profile.dimensions} is not indexed; "
                "re-indexing is required."
            )
            raise ReindexRequiredError(msg)

        profile_cfg = catalog.get_embedding_profile_by_space_key(ws_profile.space_key)
        if profile_cfg is None:
            msg = (
                f"Embedding profile '{ws_profile.space_key}' is missing from provider catalog; "
                "re-indexing is required."
            )
            raise ReindexRequiredError(msg)

        return ResolvedEmbeddingSpace(
            workspace_id=ws.id,
            profile_id=ws_profile.id,
            space_key=ws_profile.space_key,
            dimensions=ws_profile.dimensions,
            profile_config=profile_cfg,
        )


def _append_chunk_filter_sql(
    where_clauses: list[str],
    binds: list[Any],
    params: dict[str, Any],
    filters: RetrievalFilters,
) -> None:
    if filters.document_ids is not None:
        where_clauses.append("dc.document_id = ANY(:document_ids)")
        binds.append(bindparam("document_ids", type_=ARRAY(PG_UUID(as_uuid=True))))
        params["document_ids"] = list(filters.document_ids)
    if filters.tags is not None:
        where_clauses.append("dc.tags && :tags")
        binds.append(bindparam("tags", type_=ARRAY(Text())))
        params["tags"] = list(filters.tags)
    if filters.document_year is not None:
        where_clauses.append("dc.document_year = :document_year")
        params["document_year"] = filters.document_year


async def _run_fts_search(  # noqa: PLR0913
    session: AsyncSession,
    *,
    workspace_id: UUID,
    normalized_query: str,
    lookup_tokens: Sequence[str],
    filters: RetrievalFilters,
    limit: int,
) -> list[tuple[UUID, float]]:
    if not normalized_query or not has_meaningful_content(normalized_query):
        return []

    or_tokens = _extract_fts_or_tokens(normalized_query, lookup_tokens)
    where_clauses = [
        "dc.workspace_id = :workspace_id",
        "d.workspace_id = :workspace_id",
        "d.status NOT IN ('failed', 'cancelled')",
    ]
    binds: list[Any] = [
        bindparam("workspace_id", type_=PG_UUID(as_uuid=True)),
        bindparam("fts_query", type_=Text()),
    ]
    params: dict[str, Any] = {
        "workspace_id": workspace_id,
        "fts_query": normalized_query,
        "limit": limit,
    }
    _append_chunk_filter_sql(where_clauses, binds, params, filters)

    tsq_parts = ["websearch_to_tsquery('simple', :fts_query)"]
    for idx, tok in enumerate(or_tokens):
        param_name = f"or_tok_{idx}"
        tsq_parts.append(f"plainto_tsquery('simple', :{param_name})")
        binds.append(bindparam(param_name, type_=Text()))
        params[param_name] = tok

    combined_tsq_sql = " || ".join(tsq_parts)
    where_sql = " AND ".join(where_clauses)
    stmt = text(
        "WITH q AS (\n"
        f"    SELECT ({combined_tsq_sql}) AS tsq,\n"
        "           websearch_to_tsquery('simple', :fts_query) AS exact_tsq\n"
        ")\n"
        "SELECT dc.id AS chunk_id,\n"
        "       (ts_rank_cd(dc.search_vector, q.tsq, 32)\n"
        "        + CASE WHEN numnode(q.exact_tsq) > 0 AND dc.search_vector @@ q.exact_tsq "
        "THEN 0.25 ELSE 0.0 END) AS fts_score\n"
        "FROM document_chunks AS dc\n"
        "JOIN documents AS d ON d.id = dc.document_id\n"
        "CROSS JOIN q\n"
        f"WHERE {where_sql}\n"
        "  AND numnode(q.tsq) > 0\n"
        "  AND dc.search_vector @@ q.tsq\n"
        "ORDER BY fts_score DESC, dc.id ASC\n"
        "LIMIT :limit"
    ).bindparams(*binds)

    rows = (await session.execute(stmt, params)).mappings().all()
    return [(row["chunk_id"], float(row["fts_score"])) for row in rows]


async def _run_exact_code_search(  # noqa: PLR0913
    session: AsyncSession,
    *,
    workspace_id: UUID,
    normalized_query: str,
    lookup_tokens: Sequence[str],
    filters: RetrievalFilters,
    limit: int,
    similarity_threshold: float,
) -> list[tuple[UUID, float, tuple[str, ...]]]:
    if not normalized_query or not has_meaningful_content(normalized_query):
        return []

    await session.execute(
        text("SELECT set_config('pg_trgm.word_similarity_threshold', :thresh, true)"),
        {"thresh": f"{similarity_threshold:.4f}"},
    )
    await session.execute(
        text("SELECT set_config('pg_trgm.similarity_threshold', :thresh, true)"),
        {"thresh": f"{similarity_threshold:.4f}"},
    )

    where_clauses = [
        "dc.workspace_id = :workspace_id",
        "d.workspace_id = :workspace_id",
        "d.status NOT IN ('failed', 'cancelled')",
    ]
    binds: list[Any] = [
        bindparam("workspace_id", type_=PG_UUID(as_uuid=True)),
        bindparam("trgm_query", type_=Text()),
        bindparam("phrase_like", type_=Text()),
    ]
    params: dict[str, Any] = {
        "workspace_id": workspace_id,
        "trgm_query": normalized_query,
        "phrase_like": f"%{escape_like_pattern(normalized_query)}%",
        "fetch_limit": min(1000, limit * _EXACT_OVERSAMPLE_FACTOR),
    }
    _append_chunk_filter_sql(where_clauses, binds, params, filters)

    match_ors = [
        "dc.normalized_text ILIKE :phrase_like ESCAPE '\\'",
        "dc.normalized_text % :trgm_query",
        ":trgm_query <% dc.normalized_text",
    ]
    tok_idx = 0
    for token in lookup_tokens:
        for variant in _expand_like_variants(token):
            pname = f"code_like_{tok_idx}"
            tname = f"code_trgm_{tok_idx}"
            match_ors.append(f"dc.normalized_text ILIKE :{pname} ESCAPE '\\'")
            match_ors.append(f":{tname} <% dc.normalized_text")
            binds.append(bindparam(pname, type_=Text()))
            binds.append(bindparam(tname, type_=Text()))
            params[pname] = f"%{escape_like_pattern(variant)}%"
            params[tname] = variant
            tok_idx += 1

    where_sql = " AND ".join(where_clauses)
    match_sql = " OR ".join(match_ors)
    stmt = text(
        "SELECT dc.id AS chunk_id,\n"
        "       dc.normalized_text,\n"
        "       CASE WHEN dc.normalized_text ILIKE :phrase_like ESCAPE '\\' "
        "THEN 1 ELSE 0 END AS phrase_hit,\n"
        "       word_similarity(:trgm_query, dc.normalized_text) AS word_sim,\n"
        "       similarity(dc.normalized_text, :trgm_query) AS trgm_sim\n"
        "FROM document_chunks AS dc\n"
        "JOIN documents AS d ON d.id = dc.document_id\n"
        f"WHERE {where_sql}\n"
        f"  AND ({match_sql})\n"
        "ORDER BY phrase_hit DESC, word_sim DESC, trgm_sim DESC, dc.id ASC\n"
        "LIMIT :fetch_limit"
    ).bindparams(*binds)

    rows = (await session.execute(stmt, params)).mappings().all()
    scored: list[tuple[int, int, float, float, str, UUID, tuple[str, ...]]] = []
    for row in rows:
        chunk_id: UUID = row["chunk_id"]
        norm_text: str = row["normalized_text"]
        phrase_hit = int(row["phrase_hit"])
        word_sim = float(row["word_sim"])
        trgm_sim = float(row["trgm_sim"])
        exact_matches = count_exact_code_matches(norm_text, lookup_tokens)
        scored.append(
            (
                len(exact_matches),
                phrase_hit,
                word_sim,
                trgm_sim,
                str(chunk_id),
                chunk_id,
                exact_matches,
            )
        )

    scored.sort(key=lambda item: (-item[0], -item[1], -item[2], -item[3], item[4]))
    results: list[tuple[UUID, float, tuple[str, ...]]] = []
    for match_count, phrase_hit, word_sim, trgm_sim, _, chunk_id, exact_matches in scored[:limit]:
        composite = (match_count * 2.0) + (phrase_hit * 1.0) + word_sim + (0.25 * trgm_sim)
        results.append((chunk_id, composite, exact_matches))
    return results


async def _hydrate_chunks(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    chunk_ids: Sequence[UUID],
) -> dict[UUID, RetrievedChunk]:
    """Fetch narrow display/provenance columns only (zero embedding/search_vector egress)."""
    if not chunk_ids:
        return {}
    stmt = (
        select(
            DocumentChunk.id,
            DocumentChunk.document_id,
            Document.filename,
            Document.document_date,
            DocumentChunk.document_year,
            Document.doc_type,
            DocumentChunk.chunk_index,
            DocumentChunk.primary_page,
            DocumentChunk.page_numbers,
            DocumentChunk.table_group_id,
            DocumentChunk.section_heading,
            DocumentChunk.content,
            DocumentChunk.low_ocr_confidence,
            DocumentChunk.tags,
        )
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(
            DocumentChunk.workspace_id == workspace_id,
            Document.workspace_id == workspace_id,
            Document.status.notin_(_NON_SEARCHABLE_DOC_STATUSES),
            DocumentChunk.id.in_(list(chunk_ids)),
        )
    )
    rows = (await session.execute(stmt)).all()
    hydrated: dict[UUID, RetrievedChunk] = {}
    for row in rows:
        page_nums = tuple(row[8]) if row[8] else (row[7],)
        hydrated[row[0]] = RetrievedChunk(
            chunk_id=row[0],
            document_id=row[1],
            document_filename=row[2],
            document_date=row[3],
            document_year=row[4],
            doc_type=row[5],
            chunk_index=row[6],
            primary_page=row[7],
            page_numbers=page_nums,
            table_group_id=row[9],
            section_heading=row[10],
            content=row[11],
            low_ocr_confidence=bool(row[12]),
            tags=tuple(row[13]) if row[13] else (),
        )
    return hydrated


async def _embed_query_if_needed(  # noqa: PLR0913
    *,
    normalized_query: str,
    space: ResolvedEmbeddingSpace,
    model_router: ModelRouter,
    principal: Principal | None,
    query_embedding: Sequence[float] | None,
    on_failover: FailoverCallback | None,
) -> tuple[list[float], int]:
    if query_embedding is not None:
        return _validate_precomputed_embedding(query_embedding, space.dimensions), 0

    t0 = time.perf_counter()
    embed_res = await model_router.embed(
        EmbeddingRequest(
            texts=(normalized_query,),
            profile=space.profile_config,
            input_type="query",
        ),
        principal=principal,
        workspace_id=space.workspace_id,
        on_failover=on_failover,
    )
    latency_ms = max(0, int((time.perf_counter() - t0) * 1000))
    if not embed_res.vectors:
        msg = "Embedding provider returned no query vector."
        raise ProvenaValidationError(msg)
    return _validate_precomputed_embedding(embed_res.vectors[0], space.dimensions), latency_ms


async def vector_only_search(  # noqa: PLR0913
    session_factory: async_sessionmaker[AsyncSession],
    query: str,
    *,
    workspace_id: UUID,
    top_k: int,
    settings: Settings,
    catalog: CatalogService,
    model_router: ModelRouter,
    principal: Principal | None = None,
    filters: RetrievalFilters | None = None,
    embedding_profile_id: UUID | None = None,
    query_embedding: Sequence[float] | None = None,
    max_scan_tuples: int | None = None,
    on_failover: FailoverCallback | None = None,
) -> tuple[list[RetrievedChunk], ResolvedEmbeddingSpace, int]:
    """Execute dense halfvec cosine KNN only (zero FTS, trigram, diversity, or rerank)."""
    _require_positive_int(top_k, "top_k")
    active_filters = filters or RetrievalFilters()
    space = await resolve_and_validate_embedding_space(
        session_factory,
        workspace_id=workspace_id,
        settings=settings,
        catalog=catalog,
        principal=principal,
        explicit_profile_id=embedding_profile_id,
    )
    if active_filters.is_empty_match():
        return [], space, 0

    normalized_query = normalize_for_search(query)
    vec, embed_ms = await _embed_query_if_needed(
        normalized_query=normalized_query or query,
        space=space,
        model_router=model_router,
        principal=principal,
        query_embedding=query_embedding,
        on_failover=on_failover,
    )
    scan_limit = max_scan_tuples if max_scan_tuples is not None else settings.HNSW_MAX_SCAN_TUPLES

    t0 = time.perf_counter()
    async with session_factory() as session:
        matches = await query_chunk_embeddings(
            session,
            query_embedding=vec,
            embedding_dim=space.dimensions,
            workspace_id=space.workspace_id,
            embedding_profile_id=space.profile_id,
            limit=top_k,
            supported_dims=settings.SUPPORTED_INDEXED_EMBEDDING_DIMS,
            max_scan_tuples=scan_limit,
            document_ids=active_filters.document_ids,
            tags=active_filters.tags,
            document_year=active_filters.document_year,
            only_searchable_documents=True,
        )
        hydrated = await _hydrate_chunks(
            session,
            workspace_id=space.workspace_id,
            chunk_ids=[m.chunk_id for m in matches],
        )
    retrieval_ms = embed_ms + max(0, int((time.perf_counter() - t0) * 1000))

    results: list[RetrievedChunk] = []
    for rank, match in enumerate(matches, start=1):
        base = hydrated.get(match.chunk_id)
        if base is None:
            continue
        results.append(
            replace(
                base,
                semantic_distance=match.distance,
                semantic_rank=rank,
                final_score=max(-1.0, min(1.0, 1.0 - match.distance)),
                selected_via="vector_only",
            )
        )
    return results, space, retrieval_ms


async def hybrid_search_candidates(  # noqa: PLR0913
    session_factory: async_sessionmaker[AsyncSession],
    query: str,
    *,
    workspace_id: UUID,
    settings: Settings,
    catalog: CatalogService,
    model_router: ModelRouter,
    principal: Principal | None = None,
    filters: RetrievalFilters | None = None,
    hybrid_config: HybridSearchConfig | None = None,
    embedding_profile_id: UUID | None = None,
    query_embedding: Sequence[float] | None = None,
    on_failover: FailoverCallback | None = None,
) -> HybridSearchCandidates:
    """Run semantic halfvec KNN + simple FTS + exact-code/trigram channels with pre-filtering."""
    active_filters = filters or RetrievalFilters()
    cfg = hybrid_config if hybrid_config is not None else HybridSearchConfig.from_settings(settings)

    space = await resolve_and_validate_embedding_space(
        session_factory,
        workspace_id=workspace_id,
        settings=settings,
        catalog=catalog,
        principal=principal,
        explicit_profile_id=embedding_profile_id,
    )
    if active_filters.is_empty_match():
        return HybridSearchCandidates(
            embedding_space=space,
            semantic_hits=(),
            fts_hits=(),
            exact_hits=(),
            candidates=(),
            query_embedding_latency_ms=0,
            retrieval_latency_ms=0,
        )

    normalized_query = normalize_for_search(query)
    lookup_tokens = extract_exact_lookup_tokens(query)
    vec, embed_ms = await _embed_query_if_needed(
        normalized_query=normalized_query or query,
        space=space,
        model_router=model_router,
        principal=principal,
        query_embedding=query_embedding,
        on_failover=on_failover,
    )

    t0 = time.perf_counter()
    async with session_factory() as session:
        semantic_matches = await query_chunk_embeddings(
            session,
            query_embedding=vec,
            embedding_dim=space.dimensions,
            workspace_id=space.workspace_id,
            embedding_profile_id=space.profile_id,
            limit=cfg.semantic_top_k,
            supported_dims=settings.SUPPORTED_INDEXED_EMBEDDING_DIMS,
            max_scan_tuples=cfg.max_scan_tuples,
            document_ids=active_filters.document_ids,
            tags=active_filters.tags,
            document_year=active_filters.document_year,
            only_searchable_documents=True,
        )
        async with session.begin():
            fts_matches = await _run_fts_search(
                session,
                workspace_id=space.workspace_id,
                normalized_query=normalized_query,
                lookup_tokens=lookup_tokens,
                filters=active_filters,
                limit=cfg.fts_top_k,
            )
            exact_matches = await _run_exact_code_search(
                session,
                workspace_id=space.workspace_id,
                normalized_query=normalized_query,
                lookup_tokens=lookup_tokens,
                filters=active_filters,
                limit=cfg.exact_top_k,
                similarity_threshold=cfg.trgm_similarity_threshold,
            )

        all_ids: list[UUID] = list(
            dict.fromkeys(
                [
                    *(m.chunk_id for m in semantic_matches),
                    *(cid for cid, _ in fts_matches),
                    *(cid for cid, _, _ in exact_matches),
                ]
            )
        )
        hydrated = await _hydrate_chunks(
            session,
            workspace_id=space.workspace_id,
            chunk_ids=all_ids,
        )
    retrieval_ms = max(0, int((time.perf_counter() - t0) * 1000))

    sem_by_id: dict[UUID, tuple[int, float]] = {
        m.chunk_id: (rank, m.distance) for rank, m in enumerate(semantic_matches, start=1)
    }
    fts_by_id: dict[UUID, tuple[int, float]] = {
        cid: (rank, score) for rank, (cid, score) in enumerate(fts_matches, start=1)
    }
    exact_by_id: dict[UUID, tuple[int, float, tuple[str, ...]]] = {
        cid: (rank, score, codes) for rank, (cid, score, codes) in enumerate(exact_matches, start=1)
    }

    def _enrich(chunk_id: UUID, default_via: str) -> RetrievedChunk | None:
        base = hydrated.get(chunk_id)
        if base is None:
            return None
        sem_info = sem_by_id.get(chunk_id)
        fts_info = fts_by_id.get(chunk_id)
        exact_info = exact_by_id.get(chunk_id)
        return replace(
            base,
            semantic_rank=sem_info[0] if sem_info else None,
            semantic_distance=sem_info[1] if sem_info else None,
            fts_rank=fts_info[0] if fts_info else None,
            fts_score=fts_info[1] if fts_info else None,
            exact_rank=exact_info[0] if exact_info else None,
            exact_score=exact_info[1] if exact_info else None,
            exact_code_matches=exact_info[2] if exact_info else (),
            selected_via=default_via,
        )

    semantic_hits = tuple(
        c for m in semantic_matches if (c := _enrich(m.chunk_id, "vector_only")) is not None
    )
    fts_hits = tuple(c for cid, _ in fts_matches if (c := _enrich(cid, "fts")) is not None)
    exact_hits = tuple(
        c for cid, _, _ in exact_matches if (c := _enrich(cid, "exact_code")) is not None
    )
    candidates = tuple(c for cid in all_ids if (c := _enrich(cid, "hybrid")) is not None)

    return HybridSearchCandidates(
        embedding_space=space,
        semantic_hits=semantic_hits,
        fts_hits=fts_hits,
        exact_hits=exact_hits,
        candidates=candidates,
        query_embedding_latency_ms=embed_ms,
        retrieval_latency_ms=retrieval_ms,
    )
