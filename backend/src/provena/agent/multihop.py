from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

import regex
from sqlalchemy import select

from provena.core.normalization import fold_bengali_numerals, normalize_text
from provena.db.models.document import Document, DocumentRelation
from provena.retrieval.hybrid import (
    HybridSearchConfig,
    RetrievalFilters,
    RetrievedChunk,
    extract_exact_lookup_tokens,
    hybrid_search_candidates,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import date
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from provena.agent.trace import DecisionTrace
    from provena.auth.service import Principal
    from provena.core.config import Settings
    from provena.providers.catalog import CatalogService
    from provena.providers.router import FailoverCallback, ModelRouter
    from provena.retrieval.contracts import TraceStepRecord

_NON_SEARCHABLE_STATUSES: tuple[str, ...] = ("failed", "cancelled")
_USER_MAX_HOPS_CAP = 3
_DEMO_HARD_MAX_HOPS = 2
_MAX_TARGETS_PER_HOP = 4
_MIN_MATCH_TOKEN_LEN = 3

_REFERENCE_MENTION_RES: tuple[regex.Pattern[str], ...] = (
    regex.compile(
        r"(?:see|refer\s+to|per|according\s+to|as\s+per|pursuant\s+to|vide)\s+"
        r"([A-Za-z0-9][A-Za-z0-9_\-./ ]{1,48}?)"
        r"(?=[,.;:()\[\]\n]|(?:\s+(?:for|and|to|in|on|under|with|which|that)\b)|$)",
        regex.IGNORECASE,
    ),
    regex.compile(
        r"\b((?:Annexure|Annex|Appendix|Schedule|Circular|Policy|Directive|Memo|Notice|BRPD)"
        r"[\s\-_]+[A-Za-z0-9][A-Za-z0-9\-_./]{0,24})",
        regex.IGNORECASE,
    ),
    regex.compile(
        r"((?:সংযুক্তি|পরিপত্র|বিজ্ঞপ্তি|তফসিল)[\s\-_]+[\p{L}\p{N}\p{M}\-_./]{1,24})",
    ),
)
_FILE_EXT_RE = re.compile(r"\.[A-Za-z0-9]{1,8}$")
_ALNUM_SEP_RE = re.compile(r"[^a-z0-9\u0980-\u09ff]+")
_HAS_ALPHA_RE = re.compile(r"[a-z\u0980-\u09ff]")
_HAS_DIGIT_RE = re.compile(r"[0-9]")
_PART_SPLIT_RE = re.compile(r"[\s\-_./]+")


@dataclass(frozen=True)
class WorkspaceDocRef:
    """Narrow searchable document metadata used by multi-hop and conflict resolution."""

    id: UUID
    filename: str
    sanitized_filename: str
    tags: tuple[str, ...]
    document_date: date | None
    document_year: int | None


@dataclass(frozen=True)
class DocumentRelationEdge:
    """Directed relation edge loaded from document_relations."""

    source_document_id: UUID
    target_document_id: UUID
    relation_type: str


@dataclass(frozen=True)
class HopReferenceTrail:
    """Discovered cross-document reference trail to fetch on a subsequent hop."""

    target_document_id: UUID
    target_filename: str
    trigger_text: str
    match_source: Literal["filename", "tag", "relation", "code_token"]


@dataclass(frozen=True)
class MultiHopResult:
    """Merged Hop-1..N chunks and trace records produced by multi-hop traversal."""

    chunks: tuple[RetrievedChunk, ...]
    hop_count: int
    discovered_trails: tuple[HopReferenceTrail, ...]
    hop_steps: tuple[TraceStepRecord, ...]
    total_retrieval_ms: int


def compute_effective_max_hops(
    requested_max_hops: int,
    *,
    is_demo: bool,
    demo_max_hops: int,
    user_max_hops_cap: int = _USER_MAX_HOPS_CAP,
) -> int:
    """Enforce bounded hop ceiling (strictly <= 2 in Demo; <= configured cap otherwise)."""
    req = max(1, int(requested_max_hops))
    if is_demo:
        demo_cap = max(1, min(int(demo_max_hops), _DEMO_HARD_MAX_HOPS))
        return max(1, min(req, demo_cap))
    user_cap = max(1, min(int(user_max_hops_cap), _USER_MAX_HOPS_CAP))
    return max(1, min(req, user_cap))


def _canonical_slug(value: str) -> str:
    folded = fold_bengali_numerals(normalize_text(value)).casefold()
    return _ALNUM_SEP_RE.sub("", folded)


def _filename_stem(filename: str) -> str:
    return _FILE_EXT_RE.sub("", filename).strip()


def _tokenize_parts(value: str) -> frozenset[str]:
    folded = fold_bengali_numerals(normalize_text(value)).casefold()
    return frozenset(p for p in _PART_SPLIT_RE.split(folded) if p)


def extract_reference_mentions(text: str) -> tuple[str, ...]:
    """Extract English & Bengali cross-document reference phrases and code tokens."""
    if not text:
        return ()
    norm = normalize_text(text)
    seen: set[str] = set()
    mentions: list[str] = []

    def _add(raw: str) -> None:
        cleaned = raw.strip(" \t\r\n.,;:()[]\"'")
        if len(cleaned) < _MIN_MATCH_TOKEN_LEN:
            return
        key = fold_bengali_numerals(cleaned).casefold()
        if key not in seen:
            seen.add(key)
            mentions.append(cleaned)

    for pattern in _REFERENCE_MENTION_RES:
        for match in pattern.finditer(norm):
            _add(match.group(1))
    for code in extract_exact_lookup_tokens(norm):
        _add(code)
    return tuple(mentions)


def _doc_matches_mention(
    mention: str,
    *,
    filename_slug: str,
    filename_parts: frozenset[str],
    tag_slugs: tuple[str, ...],
) -> Literal["filename", "tag", "code_token"] | None:
    mention_slug = _canonical_slug(mention)
    if len(mention_slug) < _MIN_MATCH_TOKEN_LEN:
        return None

    # 1. Exact tag slug match (e.g., "annexure-b", "brpd-14")
    if any(ts and (mention_slug == ts or ts in mention_slug) for ts in tag_slugs):
        return "tag"

    # 2. Filename stem substring match (e.g., "Annexure-B" in "Annexure_B_Interest_Rates_2024")
    if mention_slug in filename_slug:
        return "filename"

    # 3. Alphanumeric code matching both letter prefix and digit token in filename parts
    mention_parts = _tokenize_parts(mention)
    alpha_parts = [p for p in mention_parts if _HAS_ALPHA_RE.search(p) and not p.isdigit()]
    digit_parts = [p for p in mention_parts if p.isdigit()]
    if (
        alpha_parts
        and digit_parts
        and all(ap in filename_parts for ap in alpha_parts)
        and all(dp in filename_parts for dp in digit_parts)
    ):
        return "code_token"

    # Also handle joined tokens like "BRPD14" -> ("brpd", "14")
    if (
        len(mention_parts) == 1
        and _HAS_ALPHA_RE.search(mention_slug)
        and _HAS_DIGIT_RE.search(mention_slug)
    ):
        split_alpha = re.findall(r"[a-z\u0980-\u09ff]+", mention_slug)
        split_digits = re.findall(r"[0-9]+", mention_slug)
        if (
            split_alpha
            and split_digits
            and all(len(a) >= 2 and a in filename_parts for a in split_alpha)  # noqa: PLR2004
            and all(d in filename_parts for d in split_digits)
        ):
            return "code_token"
    return None


def _collect_relation_trails(
    relations: Sequence[DocumentRelationEdge],
    docs_by_id: dict[UUID, WorkspaceDocRef],
    *,
    already_doc_ids: set[UUID],
    allowed_doc_ids: set[UUID] | None,
) -> dict[UUID, HopReferenceTrail]:
    discovered: dict[UUID, HopReferenceTrail] = {}
    for edge in relations:
        candidate_id: UUID | None = None
        if edge.source_document_id in already_doc_ids:
            candidate_id = edge.target_document_id
        elif edge.target_document_id in already_doc_ids:
            candidate_id = edge.source_document_id
        if (
            candidate_id is None
            or candidate_id in already_doc_ids
            or candidate_id in discovered
            or candidate_id not in docs_by_id
            or (allowed_doc_ids is not None and candidate_id not in allowed_doc_ids)
        ):
            continue
        target = docs_by_id[candidate_id]
        discovered[target.id] = HopReferenceTrail(
            target_document_id=target.id,
            target_filename=target.filename,
            trigger_text=f"relation:{edge.relation_type}",
            match_source="relation",
        )
    return discovered


def resolve_reference_trails(
    passages: Sequence[RetrievedChunk],
    workspace_docs: Sequence[WorkspaceDocRef],
    relations: Sequence[DocumentRelationEdge],
    *,
    already_doc_ids: set[UUID],
    allowed_doc_ids: set[UUID] | None = None,
) -> list[HopReferenceTrail]:
    """Resolve unseen workspace docs referenced in passages or linked by document_relations."""
    docs_by_id = {d.id: d for d in workspace_docs}
    discovered = _collect_relation_trails(
        relations,
        docs_by_id,
        already_doc_ids=already_doc_ids,
        allowed_doc_ids=allowed_doc_ids,
    )

    doc_index = [
        (
            doc,
            _canonical_slug(_filename_stem(doc.filename)),
            _tokenize_parts(_filename_stem(doc.filename)),
            tuple(
                _canonical_slug(t)
                for t in doc.tags
                if len(_canonical_slug(t)) >= _MIN_MATCH_TOKEN_LEN
            ),
        )
        for doc in workspace_docs
        if doc.id not in already_doc_ids
        and doc.id not in discovered
        and (allowed_doc_ids is None or doc.id in allowed_doc_ids)
    ]
    for passage in passages:
        for mention in extract_reference_mentions(passage.content):
            for doc, fn_slug, fn_parts, tag_slugs in doc_index:
                if doc.id in discovered:
                    continue
                match_kind = _doc_matches_mention(
                    mention,
                    filename_slug=fn_slug,
                    filename_parts=fn_parts,
                    tag_slugs=tag_slugs,
                )
                if match_kind is not None:
                    discovered[doc.id] = HopReferenceTrail(
                        target_document_id=doc.id,
                        target_filename=doc.filename,
                        trigger_text=mention,
                        match_source=match_kind,
                    )

    return sorted(
        discovered.values(),
        key=lambda t: (t.target_filename.casefold(), str(t.target_document_id)),
    )


async def load_workspace_doc_catalog(
    session_factory: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
) -> tuple[list[WorkspaceDocRef], list[DocumentRelationEdge]]:
    """Fetch narrow searchable Document metadata + DocumentRelation edges in a short read TX."""
    async with session_factory() as session:
        doc_rows = (
            await session.execute(
                select(
                    Document.id,
                    Document.filename,
                    Document.sanitized_filename,
                    Document.tags,
                    Document.document_date,
                    Document.document_year,
                ).where(
                    Document.workspace_id == workspace_id,
                    Document.status.notin_(_NON_SEARCHABLE_STATUSES),
                )
            )
        ).all()
        rel_rows = (
            await session.execute(
                select(
                    DocumentRelation.source_document_id,
                    DocumentRelation.target_document_id,
                    DocumentRelation.relation_type,
                ).where(DocumentRelation.workspace_id == workspace_id)
            )
        ).all()

    docs = [
        WorkspaceDocRef(
            id=row[0],
            filename=row[1],
            sanitized_filename=row[2],
            tags=tuple(row[3]) if row[3] else (),
            document_date=row[4],
            document_year=row[5],
        )
        for row in doc_rows
    ]
    edges = [
        DocumentRelationEdge(
            source_document_id=row[0],
            target_document_id=row[1],
            relation_type=row[2],
        )
        for row in rel_rows
    ]
    return docs, edges


async def execute_multihop_retrieval(  # noqa: PLR0913
    query: str,
    initial_chunks: Sequence[RetrievedChunk],
    *,
    session_factory: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    workspace_docs: Sequence[WorkspaceDocRef],
    relations: Sequence[DocumentRelationEdge],
    settings: Settings,
    catalog: CatalogService,
    model_router: ModelRouter,
    trace: DecisionTrace,
    principal: Principal | None = None,
    base_filters: RetrievalFilters | None = None,
    hybrid_config: HybridSearchConfig | None = None,
    embedding_profile_id: UUID | None = None,
    query_embedding: Sequence[float] | None = None,
    effective_max_hops: int = 2,
    on_failover: FailoverCallback | None = None,
) -> MultiHopResult:
    """Follow cross-doc reference trails up to effective_max_hops with scope enforcement."""
    merged: dict[UUID, RetrievedChunk] = {c.chunk_id: c for c in initial_chunks}
    frontier: list[RetrievedChunk] = list(initial_chunks)
    seen_doc_ids: set[UUID] = {c.document_id for c in initial_chunks}
    active_filters = base_filters or RetrievalFilters()
    allowed_doc_ids = (
        set(active_filters.document_ids) if active_filters.document_ids is not None else None
    )

    all_trails: list[HopReferenceTrail] = []
    hop_steps: list[TraceStepRecord] = []
    total_ms = 0
    hops_executed = 1

    for hop_number in range(2, max(1, effective_max_hops) + 1):
        trails = resolve_reference_trails(
            frontier,
            workspace_docs,
            relations,
            already_doc_ids=seen_doc_ids,
            allowed_doc_ids=allowed_doc_ids,
        )
        if not trails:
            break
        selected_trails = trails[:_MAX_TARGETS_PER_HOP]
        target_ids = tuple(t.target_document_id for t in selected_trails)
        target_files = tuple(t.target_filename for t in selected_trails)
        all_trails.extend(selected_trails)

        await trace.emit_status(
            "search_hop",
            f"Cross-checking {', '.join(target_files)}...",
            doc_count=len(seen_doc_ids) + len(target_ids),
            referenced_files=target_files,
        )

        hop_filters = RetrievalFilters(
            document_ids=target_ids,
            tags=active_filters.tags,
            document_year=active_filters.document_year,
        )
        t0 = time.perf_counter()
        cand_res = await hybrid_search_candidates(
            session_factory,
            query,
            workspace_id=workspace_id,
            settings=settings,
            catalog=catalog,
            model_router=model_router,
            principal=principal,
            filters=hop_filters,
            hybrid_config=hybrid_config,
            embedding_profile_id=embedding_profile_id,
            query_embedding=query_embedding,
            on_failover=on_failover,
        )
        hop_ms = max(0, int((time.perf_counter() - t0) * 1000))
        total_ms += hop_ms
        hops_executed = hop_number

        new_chunks: list[RetrievedChunk] = []
        # Take top 2 chunks per referenced target document to prevent flooding
        per_doc_counts: dict[UUID, int] = {}
        for chunk in cand_res.candidates:
            if chunk.chunk_id in merged:
                continue
            count = per_doc_counts.get(chunk.document_id, 0)
            if count >= 2:  # noqa: PLR2004
                continue
            merged[chunk.chunk_id] = chunk
            new_chunks.append(chunk)
            per_doc_counts[chunk.document_id] = count + 1
            seen_doc_ids.add(chunk.document_id)

        step = await trace.record_and_emit(
            step_type="search_hop",
            label=f"Hop-{hop_number} reference trail follow-up",
            referenced_files=target_files,
            retrieved_count=len(cand_res.candidates),
            kept_count=len(new_chunks),
            duration_ms=hop_ms,
            status="ok" if new_chunks else "warning",
            summary={
                "note": f"Followed {len(selected_trails)} reference trail(s) on hop {hop_number}.",
                "output": {
                    "hop": hop_number,
                    "triggers": [t.trigger_text for t in selected_trails],
                },
            },
        )
        hop_steps.append(step)
        frontier = new_chunks
        if not frontier:
            break

    return MultiHopResult(
        chunks=tuple(merged.values()),
        hop_count=hops_executed,
        discovered_trails=tuple(all_trails),
        hop_steps=tuple(hop_steps),
        total_retrieval_ms=total_ms,
    )
