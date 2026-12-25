"""Idempotent static-fixture canonical Demo Corpus & Golden Eval seed CLI (P09).

Strictly static-fixture driven:
- ZERO imports from provena.ingestion or provena.evaluation.
- ZERO live AI / router / HTTP calls ($0 seed cost).
- Replaced by live pipeline outputs during the post-P18 re-seed gate.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid5

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from provena.core.config import (
    DEFAULT_INDEXED_EMBEDDING_DIMS,
    Settings,
    load_provider_catalog,
    load_settings,
)
from provena.core.normalization import normalize_for_search
from provena.db.dsn import (
    get_database_url_direct_from_env,
    get_db_ssl_mode_from_env,
)
from provena.db.models.document import (
    Document,
    DocumentAsset,
    DocumentChunk,
    DocumentPage,
    DocumentRelation,
)
from provena.db.models.eval import EvalCase, EvalDataset, EvalResult, EvalRun
from provena.db.models.ops import DemoResponseCache
from provena.db.models.workspace import EmbeddingProfile, Workspace
from provena.db.session import (
    create_db_engine,
    create_session_factory,
    serialize_halfvec_literal,
)
from provena.demo.guard import compute_demo_cache_key
from provena.storage.base import ObjectStorage, create_object_storage
from provena.storage.local import LocalObjectStorage

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

DEMO_SEED_NAMESPACE = UUID("6f3f6c1e-8d4b-5e9a-b7c1-2a9d0e4f8c11")
DEFAULT_SEED_DIR = Path(__file__).resolve().parent
_ASSET_REF_RE = re.compile(r"provena-asset:([A-Za-z0-9_.-]+)")


def deterministic_uuid(logical_key: str, namespace: UUID = DEMO_SEED_NAMESPACE) -> UUID:
    """Derive a stable UUID5 for idempotent upserts across repeated seed executions."""
    return uuid5(namespace, logical_key)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sanitize_inline_disposition(filename: str) -> str:
    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", filename)
    return f'inline; filename="{safe_name}"'


def compute_corpus_hash(
    *,
    docs_with_sha: list[tuple[str, str]],
    relations: list[dict[str, Any]],
    embedding_space_key: str,
) -> str:
    """Compute canonical SHA-256 hash tying Demo starter cache rows to corpus identity."""
    canonical = {
        "embedding_space_key": embedding_space_key,
        "documents": sorted(docs_with_sha),
        "relations": sorted(
            (r["source_doc_key"], r["target_doc_key"], r["relation_type"]) for r in relations
        ),
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _resolve_asset_markdown_refs(markdown: str, asset_id_by_key: dict[str, UUID]) -> str:
    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        asset_id = asset_id_by_key.get(key)
        if asset_id is None:
            msg = f"Unknown provena-asset key '{key}' referenced in demo page markdown."
            raise ValueError(msg)
        return f"provena-asset:{asset_id}"

    return _ASSET_REF_RE.sub(_replace, markdown)


def _validate_manifest_against_catalog(
    manifest: dict[str, Any],
    *,
    catalog_path: str,
    pricing_path: str,
    supported_dims: list[int],
) -> None:
    catalog = load_provider_catalog(
        catalog_path,
        pricing_path=pricing_path,
        supported_indexed_embedding_dims=supported_dims,
    )
    target = manifest["embedding_profile"]
    matched = [p for p in catalog.embedding_profiles if p.space_key == target["space_key"]]
    if len(matched) != 1 or not matched[0].enabled:
        msg = f"Demo embedding profile '{target['space_key']}' missing or disabled in catalog."
        raise ValueError(msg)
    cat_profile = matched[0]
    if (
        cat_profile.provider_id != target["provider_id"]
        or cat_profile.model_id != target["model_id"]
        or cat_profile.indexed_dims != target["dimensions"]
        or cat_profile.normalization_mode != target["normalization_mode"]
    ):
        msg = f"Demo embedding profile '{target['space_key']}' mismatches provider_catalog.json."
        raise ValueError(msg)
    if target["dimensions"] not in supported_dims:
        msg = (
            f"Demo embedding dim {target['dimensions']} not in "
            f"SUPPORTED_INDEXED_EMBEDDING_DIMS ({supported_dims})."
        )
        raise ValueError(msg)


async def _upsert_embedding_profile(db: AsyncSession, profile_cfg: dict[str, Any]) -> UUID:
    existing_id = await db.scalar(
        select(EmbeddingProfile.id).where(EmbeddingProfile.space_key == profile_cfg["space_key"])
    )
    if existing_id is not None:
        return existing_id

    profile_id = deterministic_uuid(f"embedding_profile:{profile_cfg['space_key']}")
    stmt = pg_insert(EmbeddingProfile).values(
        id=profile_id,
        provider_id=profile_cfg["provider_id"],
        model_id=profile_cfg["model_id"],
        dimensions=int(profile_cfg["dimensions"]),
        normalization_mode=profile_cfg["normalization_mode"],
        space_key=profile_cfg["space_key"],
        is_active_default=bool(profile_cfg["is_active_default"]),
    )
    await db.execute(stmt.on_conflict_do_nothing(index_elements=[EmbeddingProfile.space_key]))
    resolved_id = await db.scalar(
        select(EmbeddingProfile.id).where(EmbeddingProfile.space_key == profile_cfg["space_key"])
    )
    assert resolved_id is not None  # noqa: S101
    return resolved_id


async def _upsert_demo_workspace(
    db: AsyncSession,
    *,
    ws_meta: dict[str, Any],
    embedding_profile_id: UUID,
    demo_corpus_hash: str,
    now: datetime,
) -> UUID:
    existing_id = await db.scalar(select(Workspace.id).where(Workspace.is_demo.is_(True)))
    if existing_id is not None:
        ws = await db.get(Workspace, existing_id)
        assert ws is not None  # noqa: S101
        ws.name = ws_meta["name"]
        ws.description = ws_meta["description"]
        ws.embedding_profile_id = embedding_profile_id
        ws.demo_corpus_hash = demo_corpus_hash
        ws.reindex_required = False
        ws.updated_at = now
        await db.flush()
        return ws.id

    ws_id = deterministic_uuid("workspace:canonical_demo")
    db.add(
        Workspace(
            id=ws_id,
            owner_user_id=None,
            owner_session_id=None,
            name=ws_meta["name"],
            description=ws_meta["description"],
            is_demo=True,
            embedding_profile_id=embedding_profile_id,
            reindex_required=False,
            demo_corpus_hash=demo_corpus_hash,
            created_at=now,
            updated_at=now,
        )
    )
    await db.flush()
    return ws_id


async def _upsert_documents_and_relations(
    db: AsyncSession,
    *,
    workspace_id: UUID,
    manifest: dict[str, Any],
    doc_bytes_by_key: dict[str, tuple[bytes, str, str]],
    now: datetime,
) -> dict[str, UUID]:
    doc_id_by_key: dict[str, UUID] = {}
    for doc_cfg in manifest["documents"]:
        key = doc_cfg["key"]
        doc_id = deterministic_uuid(f"document:{key}")
        doc_id_by_key[key] = doc_id
        raw_bytes, sha256, storage_key = doc_bytes_by_key[key]
        doc_date = (
            date.fromisoformat(doc_cfg["document_date"]) if doc_cfg.get("document_date") else None
        )
        stmt = pg_insert(Document).values(
            id=doc_id,
            workspace_id=workspace_id,
            filename=doc_cfg["filename"],
            sanitized_filename=doc_cfg["filename"],
            content_sha256=sha256,
            mime_type=doc_cfg["mime_type"],
            doc_type=doc_cfg["doc_type"],
            size_bytes=len(raw_bytes),
            page_count=int(doc_cfg["page_count"]),
            status="ready",
            tags=list(doc_cfg["tags"]),
            document_date=doc_date,
            document_year=int(doc_cfg["document_year"]),
            date_source=doc_cfg["date_source"],
            version_label=doc_cfg.get("version_label"),
            version_group_id=None,
            original_storage_key=storage_key,
            error_code=None,
            error_message=None,
            created_at=now,
            updated_at=now,
        )
        await db.execute(
            stmt.on_conflict_do_update(
                index_elements=[Document.id],
                set_={
                    "workspace_id": workspace_id,
                    "filename": stmt.excluded.filename,
                    "sanitized_filename": stmt.excluded.sanitized_filename,
                    "content_sha256": stmt.excluded.content_sha256,
                    "mime_type": stmt.excluded.mime_type,
                    "doc_type": stmt.excluded.doc_type,
                    "size_bytes": stmt.excluded.size_bytes,
                    "page_count": stmt.excluded.page_count,
                    "status": "ready",
                    "tags": stmt.excluded.tags,
                    "document_date": stmt.excluded.document_date,
                    "document_year": stmt.excluded.document_year,
                    "date_source": stmt.excluded.date_source,
                    "version_label": stmt.excluded.version_label,
                    "original_storage_key": stmt.excluded.original_storage_key,
                    "updated_at": now,
                },
            )
        )

    for rel_cfg in manifest["relations"]:
        rel_id = deterministic_uuid(
            f"relation:{rel_cfg['source_doc_key']}:{rel_cfg['target_doc_key']}:{rel_cfg['relation_type']}"
        )
        rel_stmt = pg_insert(DocumentRelation).values(
            id=rel_id,
            workspace_id=workspace_id,
            source_document_id=doc_id_by_key[rel_cfg["source_doc_key"]],
            target_document_id=doc_id_by_key[rel_cfg["target_doc_key"]],
            relation_type=rel_cfg["relation_type"],
            created_by=rel_cfg["created_by"],
        )
        await db.execute(rel_stmt.on_conflict_do_nothing(constraint="uq_document_relations_edge"))

    return doc_id_by_key


async def _upsert_assets_pages_chunks(  # noqa: PLR0913 — explicit seed parameters
    db: AsyncSession,
    *,
    workspace_id: UUID,
    embedding_profile_id: UUID,
    manifest: dict[str, Any],
    doc_id_by_key: dict[str, UUID],
    asset_bytes_by_key: dict[str, tuple[bytes, str]],
    supported_dims: list[int],
    now: datetime,
) -> None:
    asset_id_by_key: dict[str, UUID] = {}
    asset_storage_key_by_key: dict[str, str] = {}
    for asset_cfg in manifest["assets"]:
        key = asset_cfg["key"]
        asset_id = deterministic_uuid(f"asset:{key}")
        asset_id_by_key[key] = asset_id
        raw_bytes, storage_key = asset_bytes_by_key[key]
        asset_storage_key_by_key[key] = storage_key
        a_stmt = pg_insert(DocumentAsset).values(
            id=asset_id,
            workspace_id=workspace_id,
            document_id=doc_id_by_key[asset_cfg["doc_key"]],
            page_number=int(asset_cfg["page_number"]),
            asset_type=asset_cfg["asset_type"],
            crop_bbox_json=asset_cfg.get("crop_bbox_json"),
            caption=asset_cfg.get("caption"),
            storage_key=storage_key,
            mime_type=asset_cfg["mime_type"],
            byte_size=len(raw_bytes),
            created_at=now,
        )
        await db.execute(
            a_stmt.on_conflict_do_update(
                index_elements=[DocumentAsset.id],
                set_={
                    "workspace_id": workspace_id,
                    "storage_key": a_stmt.excluded.storage_key,
                    "caption": a_stmt.excluded.caption,
                    "crop_bbox_json": a_stmt.excluded.crop_bbox_json,
                    "mime_type": a_stmt.excluded.mime_type,
                    "byte_size": a_stmt.excluded.byte_size,
                },
            )
        )

    for page_cfg in manifest["pages"]:
        doc_key = page_cfg["doc_key"]
        page_num = int(page_cfg["page_number"])
        page_id = deterministic_uuid(f"page:{doc_key}:{page_num}")
        resolved_md = _resolve_asset_markdown_refs(page_cfg["markdown_content"], asset_id_by_key)
        render_key = (
            asset_storage_key_by_key[page_cfg["render_asset_key"]]
            if page_cfg.get("render_asset_key")
            else None
        )
        p_stmt = pg_insert(DocumentPage).values(
            id=page_id,
            workspace_id=workspace_id,
            document_id=doc_id_by_key[doc_key],
            page_number=page_num,
            extraction_mode=page_cfg["extraction_mode"],
            triage_reason=page_cfg["triage_reason"],
            status=page_cfg["status"],
            markdown_content=resolved_md,
            ocr_confidence=page_cfg.get("ocr_confidence"),
            low_ocr_confidence=bool(page_cfg["low_ocr_confidence"]),
            has_tables=bool(page_cfg["has_tables"]),
            has_charts=bool(page_cfg["has_charts"]),
            render_storage_key=render_key,
            attempt_count=1,
            last_error=None,
            updated_at=now,
        )
        await db.execute(
            p_stmt.on_conflict_do_update(
                constraint="uq_document_pages_doc_page",
                set_={
                    "workspace_id": workspace_id,
                    "extraction_mode": p_stmt.excluded.extraction_mode,
                    "triage_reason": p_stmt.excluded.triage_reason,
                    "status": p_stmt.excluded.status,
                    "markdown_content": p_stmt.excluded.markdown_content,
                    "ocr_confidence": p_stmt.excluded.ocr_confidence,
                    "low_ocr_confidence": p_stmt.excluded.low_ocr_confidence,
                    "has_tables": p_stmt.excluded.has_tables,
                    "has_charts": p_stmt.excluded.has_charts,
                    "render_storage_key": p_stmt.excluded.render_storage_key,
                    "updated_at": now,
                },
            )
        )

    dim = int(manifest["embedding_profile"]["dimensions"])
    if dim not in supported_dims:
        msg = f"Embedding dim {dim} is not in supported_dims={supported_dims}."
        raise ValueError(msg)

    for chunk_cfg in manifest["chunks"]:
        chunk_id = deterministic_uuid(f"chunk:{chunk_cfg['key']}")
        content = str(chunk_cfg["content"])
        norm_text = normalize_for_search(content)
        c_stmt = pg_insert(DocumentChunk).values(
            id=chunk_id,
            workspace_id=workspace_id,
            document_id=doc_id_by_key[chunk_cfg["doc_key"]],
            chunk_index=int(chunk_cfg["chunk_index"]),
            primary_page=int(chunk_cfg["primary_page"]),
            page_numbers=[int(p) for p in chunk_cfg["page_numbers"]],
            table_group_id=chunk_cfg.get("table_group_id"),
            section_heading=chunk_cfg.get("section_heading"),
            content=content,
            normalized_text=norm_text,
            token_count=int(chunk_cfg["token_count"]),
            low_ocr_confidence=bool(chunk_cfg["low_ocr_confidence"]),
            document_year=int(chunk_cfg["document_year"]),
            tags=list(chunk_cfg["tags"]),
            created_at=now,
        )
        await db.execute(
            c_stmt.on_conflict_do_update(
                index_elements=[DocumentChunk.id],
                set_={
                    "workspace_id": workspace_id,
                    "primary_page": c_stmt.excluded.primary_page,
                    "page_numbers": c_stmt.excluded.page_numbers,
                    "table_group_id": c_stmt.excluded.table_group_id,
                    "section_heading": c_stmt.excluded.section_heading,
                    "content": c_stmt.excluded.content,
                    "normalized_text": c_stmt.excluded.normalized_text,
                    "token_count": c_stmt.excluded.token_count,
                    "low_ocr_confidence": c_stmt.excluded.low_ocr_confidence,
                    "document_year": c_stmt.excluded.document_year,
                    "tags": c_stmt.excluded.tags,
                },
            )
        )
        vec_literal = serialize_halfvec_literal(chunk_cfg["embedding"], dim)
        await db.execute(
            text(
                """
                INSERT INTO chunk_embeddings
                    (chunk_id, embedding_profile_id, workspace_id, embedding_dim, embedding)
                VALUES
                    (:chunk_id, :profile_id, :workspace_id, :dim, CAST(:vec AS halfvec))
                ON CONFLICT (chunk_id, embedding_profile_id) DO UPDATE
                SET workspace_id = EXCLUDED.workspace_id,
                    embedding_dim = EXCLUDED.embedding_dim,
                    embedding = EXCLUDED.embedding
                """
            ),
            {
                "chunk_id": chunk_id,
                "profile_id": embedding_profile_id,
                "workspace_id": workspace_id,
                "dim": dim,
                "vec": vec_literal,
            },
        )


async def _upsert_starter_cache(  # noqa: PLR0913 — explicit seed parameters
    db: AsyncSession,
    *,
    demo_corpus_hash: str,
    starters: list[dict[str, Any]],
    manifest: dict[str, Any],
    doc_id_by_key: dict[str, UUID],
    cache_ttl_seconds: int,
    now: datetime,
) -> None:
    doc_filename_by_key = {d["key"]: d["filename"] for d in manifest["documents"]}
    expires_at = now + timedelta(seconds=cache_ttl_seconds)

    for entry in starters:
        starter_id = str(entry["id"])
        cache_key = compute_demo_cache_key(demo_corpus_hash, starter_id)
        raw_payload = entry["payload"]

        resolved_citations: list[dict[str, Any]] = []
        for raw_cit in raw_payload["citations"]:
            d_key = raw_cit["doc_key"]
            resolved_citations.append(
                {
                    "citation_key": raw_cit["citation_key"],
                    "document_id": str(doc_id_by_key[d_key]),
                    "document_filename": doc_filename_by_key[d_key],
                    "primary_page": int(raw_cit["primary_page"]),
                    "page_numbers": [int(p) for p in raw_cit["page_numbers"]],
                    "section_heading": raw_cit["section_heading"],
                    "excerpt": raw_cit["excerpt"],
                    "low_ocr_confidence": bool(raw_cit["low_ocr_confidence"]),
                }
            )

        done_payload = dict(raw_payload["done"])
        done_payload["message_id"] = str(deterministic_uuid(f"starter_msg:{starter_id}"))
        done_payload["citations"] = resolved_citations
        done_payload["is_cached_demo"] = True

        stored_payload: dict[str, Any] = {
            "starter_meta": {
                "badge_type": entry["badge_type"],
                "title": entry["title"],
                "prompt": entry["prompt"],
                "sort_order": int(entry["sort_order"]),
            },
            "status_events": raw_payload["status_events"],
            "trace_steps": raw_payload["trace_steps"],
            "content_markdown": raw_payload["content_markdown"],
            "citations": resolved_citations,
            "done": done_payload,
        }

        stmt = pg_insert(DemoResponseCache).values(
            cache_key=cache_key,
            starter_prompt_id=starter_id,
            demo_corpus_hash=demo_corpus_hash,
            payload_json=stored_payload,
            expires_at=expires_at,
            hit_count=0,
            created_at=now,
        )
        # Preserve existing hit_count across idempotent re-seed executions.
        await db.execute(
            stmt.on_conflict_do_update(
                index_elements=[DemoResponseCache.cache_key],
                set_={
                    "starter_prompt_id": stmt.excluded.starter_prompt_id,
                    "demo_corpus_hash": stmt.excluded.demo_corpus_hash,
                    "payload_json": stmt.excluded.payload_json,
                    "expires_at": stmt.excluded.expires_at,
                },
            )
        )


async def _upsert_golden_eval_dataset(
    db: AsyncSession,
    *,
    workspace_id: UUID,
    golden: dict[str, Any],
    now: datetime,
) -> tuple[UUID, int, int]:
    ds_meta = golden["dataset"]
    dataset_id = deterministic_uuid("eval_dataset:canonical_demo")
    ds_stmt = pg_insert(EvalDataset).values(
        id=dataset_id,
        workspace_id=workspace_id,
        name=ds_meta["name"],
        description=ds_meta["description"],
        is_seeded_demo=True,
        created_at=now,
        updated_at=now,
    )
    await db.execute(
        ds_stmt.on_conflict_do_update(
            index_elements=[EvalDataset.id],
            set_={
                "workspace_id": workspace_id,
                "name": ds_stmt.excluded.name,
                "description": ds_stmt.excluded.description,
                "is_seeded_demo": True,
                "updated_at": now,
            },
        )
    )

    case_id_by_code: dict[str, UUID] = {}
    for case in golden["cases"]:
        code = str(case["case_code"])
        case_id = deterministic_uuid(f"eval_case:{code}")
        case_id_by_code[code] = case_id
        c_stmt = pg_insert(EvalCase).values(
            id=case_id,
            dataset_id=dataset_id,
            case_code=code,
            category=case["category"],
            question=case["question"],
            expected_answer=case["expected_answer"],
            expected_sources_json=list(case["expected_sources"]),
            should_abstain=bool(case["should_abstain"]),
            created_at=now,
            updated_at=now,
        )
        await db.execute(
            c_stmt.on_conflict_do_update(
                constraint="uq_eval_cases_dataset_code",
                set_={
                    "category": c_stmt.excluded.category,
                    "question": c_stmt.excluded.question,
                    "expected_answer": c_stmt.excluded.expected_answer,
                    "expected_sources_json": c_stmt.excluded.expected_sources_json,
                    "should_abstain": c_stmt.excluded.should_abstain,
                    "updated_at": now,
                },
            )
        )

    run_count = 0
    for run in golden["runs"]:
        mode = str(run["pipeline_mode"])
        run_id = deterministic_uuid(f"eval_run:{mode}")
        r_stmt = pg_insert(EvalRun).values(
            id=run_id,
            dataset_id=dataset_id,
            workspace_id=workspace_id,
            pipeline_mode=mode,
            status=run["status"],
            pacing_delay_ms=int(run["pacing_delay_ms"]),
            judge_provider_id=run.get("judge_provider_id"),
            judge_model_id=run.get("judge_model_id"),
            total_cases=int(run["total_cases"]),
            completed_cases=int(run["completed_cases"]),
            avg_retrieval_recall=run.get("avg_retrieval_recall"),
            avg_faithfulness=run.get("avg_faithfulness"),
            avg_answer_correctness=run.get("avg_answer_correctness"),
            abstain_accuracy=run.get("abstain_accuracy"),
            avg_inference_latency_ms=run.get("avg_inference_latency_ms"),
            avg_pacing_delay_ms=run.get("avg_pacing_delay_ms"),
            total_cost_usd=Decimal(str(run["total_cost_usd"])),
            started_at=datetime.fromisoformat(run["started_at"]),
            completed_at=datetime.fromisoformat(run["completed_at"]),
            error_summary=run.get("error_summary"),
            created_at=datetime.fromisoformat(run["started_at"]),
        )
        await db.execute(
            r_stmt.on_conflict_do_update(
                index_elements=[EvalRun.id],
                set_={
                    "workspace_id": workspace_id,
                    "status": r_stmt.excluded.status,
                    "total_cases": r_stmt.excluded.total_cases,
                    "completed_cases": r_stmt.excluded.completed_cases,
                    "avg_retrieval_recall": r_stmt.excluded.avg_retrieval_recall,
                    "avg_faithfulness": r_stmt.excluded.avg_faithfulness,
                    "avg_answer_correctness": r_stmt.excluded.avg_answer_correctness,
                    "abstain_accuracy": r_stmt.excluded.abstain_accuracy,
                    "avg_inference_latency_ms": r_stmt.excluded.avg_inference_latency_ms,
                    "avg_pacing_delay_ms": r_stmt.excluded.avg_pacing_delay_ms,
                    "total_cost_usd": r_stmt.excluded.total_cost_usd,
                },
            )
        )
        for res in run["results"]:
            case_code = str(res["case_code"])
            res_id = deterministic_uuid(f"eval_result:{mode}:{case_code}")
            res_stmt = pg_insert(EvalResult).values(
                id=res_id,
                run_id=run_id,
                case_id=case_id_by_code[case_code],
                status=res["status"],
                actual_answer=res.get("actual_answer"),
                abstained=res.get("abstained"),
                confidence=res.get("confidence"),
                retrieved_sources_json=list(res["retrieved_sources_json"]),
                trace_snapshot_json=list(res["trace_snapshot_json"]),
                retrieval_recall=res.get("retrieval_recall"),
                citation_hit_rate=res.get("citation_hit_rate"),
                faithfulness=res.get("faithfulness"),
                answer_correctness=res.get("answer_correctness"),
                abstain_correct=res.get("abstain_correct"),
                inference_latency_ms=res.get("inference_latency_ms"),
                pacing_delay_ms=res.get("pacing_delay_ms"),
                judge_latency_ms=res.get("judge_latency_ms"),
                estimated_cost_usd=(
                    Decimal(str(res["estimated_cost_usd"]))
                    if res.get("estimated_cost_usd") is not None
                    else None
                ),
                judge_rationale=res.get("judge_rationale"),
                root_cause_tag=res["root_cause_tag"],
                root_cause_note=res.get("root_cause_note"),
                attempt_count=int(res["attempt_count"]),
                updated_at=now,
            )
            await db.execute(
                res_stmt.on_conflict_do_update(
                    constraint="uq_eval_results_run_case",
                    set_={
                        "status": res_stmt.excluded.status,
                        "actual_answer": res_stmt.excluded.actual_answer,
                        "abstained": res_stmt.excluded.abstained,
                        "confidence": res_stmt.excluded.confidence,
                        "retrieved_sources_json": res_stmt.excluded.retrieved_sources_json,
                        "retrieval_recall": res_stmt.excluded.retrieval_recall,
                        "citation_hit_rate": res_stmt.excluded.citation_hit_rate,
                        "faithfulness": res_stmt.excluded.faithfulness,
                        "answer_correctness": res_stmt.excluded.answer_correctness,
                        "abstain_correct": res_stmt.excluded.abstain_correct,
                        "inference_latency_ms": res_stmt.excluded.inference_latency_ms,
                        "pacing_delay_ms": res_stmt.excluded.pacing_delay_ms,
                        "judge_latency_ms": res_stmt.excluded.judge_latency_ms,
                        "estimated_cost_usd": res_stmt.excluded.estimated_cost_usd,
                        "root_cause_tag": res_stmt.excluded.root_cause_tag,
                        "root_cause_note": res_stmt.excluded.root_cause_note,
                        "updated_at": now,
                    },
                )
            )
        run_count += 1

    return dataset_id, len(case_id_by_code), run_count


def _resolve_seed_options(settings: Settings | None) -> tuple[list[int], str, str, int]:
    if settings is not None:
        return (
            list(settings.SUPPORTED_INDEXED_EMBEDDING_DIMS),
            settings.PROVIDER_CATALOG_PATH,
            settings.PRICING_CATALOG_PATH,
            settings.DEMO_CACHE_TTL_SECONDS,
        )
    raw_dims = os.environ.get("SUPPORTED_INDEXED_EMBEDDING_DIMS")
    supported_dims = (
        [int(x) for x in json.loads(raw_dims)] if raw_dims else list(DEFAULT_INDEXED_EMBEDDING_DIMS)
    )
    return (
        supported_dims,
        os.environ.get("PROVIDER_CATALOG_PATH", "config/provider_catalog.json"),
        os.environ.get("PRICING_CATALOG_PATH", "config/pricing_catalog.json"),
        int(os.environ.get("DEMO_CACHE_TTL_SECONDS", "86400")),
    )


async def _upload_static_artifacts(
    storage: ObjectStorage,
    *,
    workspace_id: UUID,
    corpus_dir: Path,
    manifest: dict[str, Any],
    raw_doc_map: dict[str, tuple[bytes, str]],
) -> tuple[dict[str, tuple[bytes, str, str]], dict[str, tuple[bytes, str]]]:
    doc_bytes_by_key: dict[str, tuple[bytes, str, str]] = {}
    for doc_cfg in manifest["documents"]:
        d_key = doc_cfg["key"]
        doc_id = deterministic_uuid(f"document:{d_key}")
        raw_bytes, sha = raw_doc_map[d_key]
        storage_key = f"workspaces/{workspace_id}/documents/{doc_id}/{doc_cfg['filename']}"
        await storage.put_stream(
            storage_key,
            BytesIO(raw_bytes),
            content_type=doc_cfg["mime_type"],
            content_disposition=_sanitize_inline_disposition(doc_cfg["filename"]),
        )
        doc_bytes_by_key[d_key] = (raw_bytes, sha, storage_key)

    asset_bytes_by_key: dict[str, tuple[bytes, str]] = {}
    for asset_cfg in manifest["assets"]:
        a_key = asset_cfg["key"]
        asset_id = deterministic_uuid(f"asset:{a_key}")
        raw_asset = (corpus_dir / asset_cfg["file"]).read_bytes()
        ext = Path(asset_cfg["file"]).suffix or ".png"
        storage_key = f"workspaces/{workspace_id}/assets/{asset_id}{ext}"
        await storage.put_stream(
            storage_key,
            BytesIO(raw_asset),
            content_type=asset_cfg["mime_type"],
            content_disposition=_sanitize_inline_disposition(Path(asset_cfg["file"]).name),
        )
        asset_bytes_by_key[a_key] = (raw_asset, storage_key)
    return doc_bytes_by_key, asset_bytes_by_key


def _resolve_engine_and_storage(
    *,
    settings: Settings | None,
    engine: AsyncEngine | None,
    storage: ObjectStorage | None,
) -> tuple[AsyncEngine, bool, ObjectStorage]:
    if engine is None:
        db_url = (
            settings.DATABASE_URL_DIRECT.get_secret_value()
            if settings is not None
            else get_database_url_direct_from_env()
        )
        ssl_mode = settings.DB_SSL_MODE if settings is not None else get_db_ssl_mode_from_env()
        resolved_engine = create_db_engine(db_url, pool_mode="pgbouncer", ssl_mode=ssl_mode)
        owns_engine = True
    else:
        resolved_engine = engine
        owns_engine = False

    if storage is not None:
        resolved_storage = storage
    elif settings is not None:
        resolved_storage = create_object_storage(settings)
    else:
        raw_backend = os.environ.get("STORAGE_BACKEND", "local").strip() or "local"
        if raw_backend.lower() == "s3":
            msg = (
                "STORAGE_BACKEND='s3' requires full backend Settings env vars "
                "(BYOK_*, DATABASE_URL, DATABASE_URL_DIRECT, and S3_*) when running "
                "seed_demo.py without an explicit ObjectStorage instance; refusing "
                "silent fallback to LocalObjectStorage."
            )
            raise ValueError(msg)
        if raw_backend != "local":
            msg = (
                f"Unsupported STORAGE_BACKEND={raw_backend!r} in seed_demo.py; "
                "expected 'local' or 's3'."
            )
            raise ValueError(msg)
        resolved_storage = LocalObjectStorage(os.environ.get("LOCAL_STORAGE_PATH", "/data/storage"))
    return resolved_engine, owns_engine, resolved_storage


async def run_seed(
    *,
    settings: Settings | None = None,
    engine: AsyncEngine | None = None,
    storage: ObjectStorage | None = None,
    seed_dir: Path = DEFAULT_SEED_DIR,
) -> dict[str, Any]:
    """Load static fixtures into ObjectStorage and Postgres idempotently ($0 / 0 AI calls)."""
    corpus_dir = seed_dir / "demo_corpus"
    manifest = json.loads((corpus_dir / "corpus_manifest.json").read_text(encoding="utf-8"))
    starters: list[dict[str, Any]] = json.loads(
        (corpus_dir / "starter_prompts_cache.json").read_text(encoding="utf-8")
    )
    golden = json.loads((seed_dir / "demo_golden_dataset.json").read_text(encoding="utf-8"))

    supported_dims, catalog_path, pricing_path, cache_ttl_seconds = _resolve_seed_options(settings)
    _validate_manifest_against_catalog(
        manifest,
        catalog_path=catalog_path,
        pricing_path=pricing_path,
        supported_dims=supported_dims,
    )

    resolved_engine, owns_engine, resolved_storage = _resolve_engine_and_storage(
        settings=settings,
        engine=engine,
        storage=storage,
    )
    now = datetime.now(UTC)
    session_factory = create_session_factory(resolved_engine)

    try:
        raw_doc_map: dict[str, tuple[bytes, str]] = {}
        temp_docs: list[tuple[str, str]] = []
        for doc_cfg in manifest["documents"]:
            raw_bytes = (corpus_dir / doc_cfg["file"]).read_bytes()
            sha = _sha256_bytes(raw_bytes)
            raw_doc_map[doc_cfg["key"]] = (raw_bytes, sha)
            temp_docs.append((sha, doc_cfg["filename"]))
        corpus_hash = compute_corpus_hash(
            docs_with_sha=temp_docs,
            relations=manifest["relations"],
            embedding_space_key=manifest["embedding_profile"]["space_key"],
        )

        async with session_factory() as db, db.begin():
            profile_id = await _upsert_embedding_profile(db, manifest["embedding_profile"])
            ws_id = await _upsert_demo_workspace(
                db,
                ws_meta=manifest["workspace"],
                embedding_profile_id=profile_id,
                demo_corpus_hash=corpus_hash,
                now=now,
            )

        # Upload static PDFs and PNG assets OUTSIDE any open DB transaction.
        doc_bytes_by_key, asset_bytes_by_key = await _upload_static_artifacts(
            resolved_storage,
            workspace_id=ws_id,
            corpus_dir=corpus_dir,
            manifest=manifest,
            raw_doc_map=raw_doc_map,
        )

        async with session_factory() as db, db.begin():
            doc_id_by_key = await _upsert_documents_and_relations(
                db,
                workspace_id=ws_id,
                manifest=manifest,
                doc_bytes_by_key=doc_bytes_by_key,
                now=now,
            )
            await _upsert_assets_pages_chunks(
                db,
                workspace_id=ws_id,
                embedding_profile_id=profile_id,
                manifest=manifest,
                doc_id_by_key=doc_id_by_key,
                asset_bytes_by_key=asset_bytes_by_key,
                supported_dims=supported_dims,
                now=now,
            )
            await _upsert_starter_cache(
                db,
                demo_corpus_hash=corpus_hash,
                starters=starters,
                manifest=manifest,
                doc_id_by_key=doc_id_by_key,
                cache_ttl_seconds=cache_ttl_seconds,
                now=now,
            )
            dataset_id, eval_case_count, eval_run_count = await _upsert_golden_eval_dataset(
                db,
                workspace_id=ws_id,
                golden=golden,
                now=now,
            )

        return {
            "status": "seeded",
            "workspace_id": str(ws_id),
            "demo_corpus_hash": corpus_hash,
            "embedding_profile_id": str(profile_id),
            "embedding_space_key": manifest["embedding_profile"]["space_key"],
            "embedding_dim": int(manifest["embedding_profile"]["dimensions"]),
            "document_count": len(manifest["documents"]),
            "documents": [d["filename"] for d in manifest["documents"]],
            "page_count": len(manifest["pages"]),
            "asset_count": len(manifest["assets"]),
            "chunk_count": len(manifest["chunks"]),
            "starter_prompt_count": len(starters),
            "eval_dataset_id": str(dataset_id),
            "eval_case_count": eval_case_count,
            "eval_run_count": eval_run_count,
            "live_ai_calls": 0,
        }
    finally:
        if owns_engine:
            await resolved_engine.dispose()


def _try_load_full_settings() -> Settings | None:
    required_for_full = (
        "BYOK_KEK_KEYS",
        "BYOK_ACTIVE_KEK_VERSION",
        "BYOK_FINGERPRINT_KEY",
        "DATABASE_URL",
        "DATABASE_URL_DIRECT",
    )
    if all(os.environ.get(key) for key in required_for_full):
        return load_settings()
    return None


def main() -> None:
    summary = asyncio.run(run_seed(settings=_try_load_full_settings()))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
