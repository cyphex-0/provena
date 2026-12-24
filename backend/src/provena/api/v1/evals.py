from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from provena.api.deps import (
    CatalogServiceDep,
    CsrfCheckDep,
    DbSessionDep,
    JobRunnerDep,
    JobWakeupEventDep,
    PrincipalDep,
)
from provena.core.errors import ProvenaValidationError, ReindexRequiredError, WorkspaceEmptyError
from provena.db.models.document import Document
from provena.db.models.eval import (
    EVAL_CATEGORIES,
    EVAL_RESULT_STATUSES,
    EvalCase,
    EvalResult,
    EvalRun,
)
from provena.evaluation.compare import compare_eval_runs
from provena.evaluation.dataset_service import (
    ImportFormat,
    clean_root_cause_note,
    create_dataset,
    export_dataset_csv,
    export_dataset_json,
    get_case_for_mutation,
    get_dataset_for_mutation,
    get_dataset_for_read,
    get_result_for_mutation,
    get_run_for_mutation,
    get_run_for_read,
    import_dataset_cases,
    list_workspace_datasets,
    load_dataset_cases,
    validate_root_cause_tag,
    validate_single_case_input,
)
from provena.evaluation.metrics import (
    compute_run_aggregates,
    document_recall_at_k,
    page_recall_at_k,
)
from provena.evaluation.runner import SEARCHABLE_DOC_STATUSES, build_metric_snapshots
from provena.export.markdown_exporter import (
    build_safe_attachment_disposition,
    build_safe_export_filename,
)
from provena.jobs.repository import (
    RunEvalPayload,
    enqueue_job,
    has_active_job_for_target,
    notify_job_wakeup,
    request_cancel_eval_jobs,
)
from provena.retrieval.contracts import PipelineMode

router = APIRouter(tags=["evaluations"])

_VALID_CATEGORIES: frozenset[str] = frozenset(EVAL_CATEGORIES)
_VALID_RESULT_STATUSES: frozenset[str] = frozenset(EVAL_RESULT_STATUSES)
_RESUMABLE_STATUSES: frozenset[str] = frozenset({"paused_rate_limit", "failed"})
_MAX_PACING_DELAY_MS = 60_000


class EvalDatasetSummary(BaseModel):
    id: UUID
    workspace_id: UUID
    name: str
    description: str | None
    is_seeded_demo: bool
    case_count: int
    run_count: int
    created_at: datetime
    updated_at: datetime


class EvalDatasetListResponse(BaseModel):
    items: list[EvalDatasetSummary]


class EvalDatasetCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)


class EvalCaseItem(BaseModel):
    id: UUID
    dataset_id: UUID
    case_code: str
    category: str
    question: str
    expected_answer: str
    expected_sources: list[dict[str, Any]]
    should_abstain: bool
    created_at: datetime
    updated_at: datetime


class EvalCaseCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_code: str
    category: str
    question: str
    expected_answer: str
    expected_sources: list[dict[str, Any]] = Field(default_factory=list)
    should_abstain: bool = False


class EvalCaseUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_code: str | None = None
    category: str | None = None
    question: str | None = None
    expected_answer: str | None = None
    expected_sources: list[dict[str, Any]] | None = None
    should_abstain: bool | None = None


class EvalCaseDeleteResponse(BaseModel):
    deleted: bool
    case_id: UUID


class EvalDatasetImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workspace_id: UUID
    dataset_id: UUID | None = None
    name: str | None = None
    description: str | None = None
    format: ImportFormat
    payload: str | list[Any] | dict[str, Any]


class EvalDatasetImportResponse(BaseModel):
    dataset_id: UUID
    imported_count: int
    cases: list[EvalCaseItem]


class EvalRunCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pipeline_mode: PipelineMode
    pacing_delay_ms: int = Field(default=0, ge=0, le=_MAX_PACING_DELAY_MS)
    judge_provider_id: str | None = None
    judge_model_id: str | None = None


class EvalRunQueuedResponse(BaseModel):
    run_id: UUID
    job_id: UUID
    status: str
    total_cases: int


class EvalRunResumeResponse(BaseModel):
    run_id: UUID
    job_id: UUID
    status: str
    remaining_cases: int


class EvalRunCancelResponse(BaseModel):
    run_id: UUID
    status: str


class EvalRunSummary(BaseModel):
    id: UUID
    dataset_id: UUID
    workspace_id: UUID
    pipeline_mode: str
    status: str
    pacing_delay_ms: int
    judge_provider_id: str | None
    judge_model_id: str | None
    total_cases: int
    completed_cases: int
    avg_retrieval_recall: float | None
    avg_document_recall: float | None = None
    avg_page_recall: float | None = None
    avg_citation_hit_rate: float | None = None
    avg_faithfulness: float | None
    avg_answer_correctness: float | None
    abstain_accuracy: float | None
    abstain_precision: float | None = None
    abstain_recall: float | None = None
    avg_inference_latency_ms: float | None
    avg_pacing_delay_ms: float | None
    avg_judge_latency_ms: float | None = None
    total_cost_usd: float
    started_at: datetime | None
    completed_at: datetime | None
    error_summary: str | None
    created_at: datetime


class EvalRunListResponse(BaseModel):
    items: list[EvalRunSummary]


class EvalResultItem(BaseModel):
    id: UUID
    run_id: UUID
    case_id: UUID
    case_code: str
    category: str
    question: str
    expected_answer: str
    expected_sources: list[dict[str, Any]]
    should_abstain: bool
    status: str
    actual_answer: str | None
    abstained: bool | None
    confidence: str | None
    retrieved_sources: list[dict[str, Any]]
    trace_snapshot: list[dict[str, Any]]
    retrieval_recall: float | None
    document_recall: float | None
    page_recall: float | None
    citation_hit_rate: float | None
    faithfulness: float | None
    answer_correctness: float | None
    abstain_correct: bool | None
    inference_latency_ms: int | None
    pacing_delay_ms: int | None
    judge_latency_ms: int | None
    estimated_cost_usd: float | None
    judge_rationale: str | None
    root_cause_tag: str
    root_cause_note: str | None
    attempt_count: int
    updated_at: datetime


class EvalRunDetailResponse(BaseModel):
    run: EvalRunSummary
    items: list[EvalResultItem]
    total: int
    page: int
    page_size: int
    has_more: bool


class EvalResultPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    root_cause_tag: str
    root_cause_note: str | None = None


class EvalCompareMetricsResponse(BaseModel):
    total_cases: int
    completed_cases: int
    retrieval_recall: float | None
    document_recall: float | None
    page_recall: float | None
    citation_hit_rate: float | None
    faithfulness: float | None
    answer_correctness: float | None
    abstain_accuracy: float | None
    abstain_precision: float | None
    abstain_recall: float | None
    avg_inference_latency_ms: float | None
    avg_pacing_delay_ms: float | None
    avg_judge_latency_ms: float | None
    total_cost_usd: float


class EvalCompareRunSideResponse(EvalCompareMetricsResponse):
    id: str
    dataset_id: str
    pipeline_mode: str
    status: str
    avg_retrieval_recall: float | None
    avg_faithfulness: float | None
    avg_answer_correctness: float | None
    started_at: str | None
    completed_at: str | None


class EvalCompareDeltasResponse(BaseModel):
    retrieval_recall: float | None
    faithfulness: float | None
    answer_correctness: float | None
    abstain_accuracy: float | None
    avg_inference_latency_ms: float | None
    total_cost_usd: float


class EvalCompareCategoryResponse(BaseModel):
    case_count: int
    baseline: EvalCompareMetricsResponse
    candidate: EvalCompareMetricsResponse
    deltas: EvalCompareDeltasResponse


class EvalCompareResponse(BaseModel):
    baseline: EvalCompareRunSideResponse
    candidate: EvalCompareRunSideResponse
    deltas: EvalCompareDeltasResponse
    by_category: dict[str, EvalCompareCategoryResponse]


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _to_case_item(case: EvalCase) -> EvalCaseItem:
    return EvalCaseItem(
        id=case.id,
        dataset_id=case.dataset_id,
        case_code=case.case_code,
        category=case.category,
        question=case.question,
        expected_answer=case.expected_answer,
        expected_sources=list(case.expected_sources_json or []),
        should_abstain=case.should_abstain,
        created_at=case.created_at,
        updated_at=case.updated_at,
    )


def _to_run_summary(  # noqa: PLR0913
    run: EvalRun,
    *,
    doc_recall: float | None = None,
    page_recall: float | None = None,
    citation_hit_rate: float | None = None,
    abstain_precision: float | None = None,
    abstain_recall: float | None = None,
    avg_judge_latency_ms: float | None = None,
) -> EvalRunSummary:
    return EvalRunSummary(
        id=run.id,
        dataset_id=run.dataset_id,
        workspace_id=run.workspace_id,
        pipeline_mode=run.pipeline_mode,
        status=run.status,
        pacing_delay_ms=run.pacing_delay_ms,
        judge_provider_id=run.judge_provider_id,
        judge_model_id=run.judge_model_id,
        total_cases=run.total_cases,
        completed_cases=run.completed_cases,
        avg_retrieval_recall=run.avg_retrieval_recall,
        avg_document_recall=doc_recall,
        avg_page_recall=page_recall,
        avg_citation_hit_rate=citation_hit_rate,
        avg_faithfulness=run.avg_faithfulness,
        avg_answer_correctness=run.avg_answer_correctness,
        abstain_accuracy=run.abstain_accuracy,
        abstain_precision=abstain_precision,
        abstain_recall=abstain_recall,
        avg_inference_latency_ms=run.avg_inference_latency_ms,
        avg_pacing_delay_ms=run.avg_pacing_delay_ms,
        avg_judge_latency_ms=avg_judge_latency_ms,
        total_cost_usd=float(run.total_cost_usd),
        started_at=run.started_at,
        completed_at=run.completed_at,
        error_summary=run.error_summary,
        created_at=run.created_at,
    )


def _to_result_item(result: EvalResult, case: EvalCase) -> EvalResultItem:
    return EvalResultItem(
        id=result.id,
        run_id=result.run_id,
        case_id=result.case_id,
        case_code=case.case_code,
        category=case.category,
        question=case.question,
        expected_answer=case.expected_answer,
        expected_sources=list(case.expected_sources_json or []),
        should_abstain=case.should_abstain,
        status=result.status,
        actual_answer=result.actual_answer,
        abstained=result.abstained,
        confidence=result.confidence,
        retrieved_sources=list(result.retrieved_sources_json or []),
        trace_snapshot=list(result.trace_snapshot_json or []),
        retrieval_recall=result.retrieval_recall,
        document_recall=document_recall_at_k(
            case.expected_sources_json, result.retrieved_sources_json
        ),
        page_recall=page_recall_at_k(case.expected_sources_json, result.retrieved_sources_json),
        citation_hit_rate=result.citation_hit_rate,
        faithfulness=result.faithfulness,
        answer_correctness=result.answer_correctness,
        abstain_correct=result.abstain_correct,
        inference_latency_ms=result.inference_latency_ms,
        pacing_delay_ms=result.pacing_delay_ms,
        judge_latency_ms=result.judge_latency_ms,
        estimated_cost_usd=(
            float(result.estimated_cost_usd) if result.estimated_cost_usd is not None else None
        ),
        judge_rationale=result.judge_rationale,
        root_cause_tag=result.root_cause_tag,
        root_cause_note=result.root_cause_note,
        attempt_count=result.attempt_count,
        updated_at=result.updated_at,
    )


async def _ensure_workspace_ready_for_eval(
    session: DbSessionDep,
    *,
    workspace_id: UUID,
    reindex_required: bool,
) -> None:
    if reindex_required:
        raise ReindexRequiredError
    ready_count = int(
        (
            await session.execute(
                select(func.count(Document.id)).where(
                    Document.workspace_id == workspace_id,
                    Document.status.in_(SEARCHABLE_DOC_STATUSES),
                )
            )
        ).scalar_one()
        or 0
    )
    if ready_count == 0:
        raise WorkspaceEmptyError


def _validate_judge_pair(
    catalog: CatalogServiceDep,
    *,
    provider_id: str | None,
    model_id: str | None,
) -> tuple[str | None, str | None]:
    p_clean = provider_id.strip() if provider_id and provider_id.strip() else None
    m_clean = model_id.strip() if model_id and model_id.strip() else None
    if (p_clean is None) != (m_clean is None):
        msg = "Both judge_provider_id and judge_model_id must be provided together."
        raise ProvenaValidationError(msg)
    if p_clean is not None and m_clean is not None:
        catalog.validate_role_assignment("eval_judge", p_clean, m_clean)
    return p_clean, m_clean


@router.get(
    "/workspaces/{workspace_id}/eval/datasets",
    response_model=EvalDatasetListResponse,
)
async def list_datasets(
    workspace_id: UUID,
    db: DbSessionDep,
    principal: PrincipalDep,
) -> EvalDatasetListResponse:
    rows = await list_workspace_datasets(db, workspace_id=workspace_id, principal=principal)
    items = [
        EvalDatasetSummary(
            id=ds.id,
            workspace_id=ds.workspace_id,
            name=ds.name,
            description=ds.description,
            is_seeded_demo=ds.is_seeded_demo,
            case_count=cc,
            run_count=rc,
            created_at=ds.created_at,
            updated_at=ds.updated_at,
        )
        for ds, cc, rc in rows
    ]
    return EvalDatasetListResponse(items=items)


@router.post(
    "/workspaces/{workspace_id}/eval/datasets",
    response_model=EvalDatasetSummary,
    status_code=201,
)
async def create_eval_dataset(
    workspace_id: UUID,
    payload: EvalDatasetCreateRequest,
    db: DbSessionDep,
    principal: PrincipalDep,
    _csrf: CsrfCheckDep,
) -> EvalDatasetSummary:
    async with db.begin():
        ds = await create_dataset(
            db,
            workspace_id=workspace_id,
            principal=principal,
            name=payload.name,
            description=payload.description,
        )
    return EvalDatasetSummary(
        id=ds.id,
        workspace_id=ds.workspace_id,
        name=ds.name,
        description=ds.description,
        is_seeded_demo=ds.is_seeded_demo,
        case_count=0,
        run_count=0,
        created_at=ds.created_at,
        updated_at=ds.updated_at,
    )


@router.post(
    "/eval/datasets/import",
    response_model=EvalDatasetImportResponse,
    status_code=201,
)
async def import_eval_dataset(
    payload: EvalDatasetImportRequest,
    db: DbSessionDep,
    principal: PrincipalDep,
    _csrf: CsrfCheckDep,
) -> EvalDatasetImportResponse:
    async with db.begin():
        dataset, cases = await import_dataset_cases(
            db,
            workspace_id=payload.workspace_id,
            principal=principal,
            fmt=payload.format,
            payload=payload.payload,
            dataset_id=payload.dataset_id,
            name=payload.name,
            description=payload.description,
        )
    return EvalDatasetImportResponse(
        dataset_id=dataset.id,
        imported_count=len(cases),
        cases=[_to_case_item(c) for c in cases],
    )


@router.get("/eval/datasets/{dataset_id}/export")
async def export_eval_dataset(
    dataset_id: UUID,
    db: DbSessionDep,
    principal: PrincipalDep,
    fmt: Annotated[Literal["csv", "json"], Query(alias="format")] = "json",
) -> Response:
    dataset, _ws = await get_dataset_for_read(dataset_id, principal, db)
    cases = await load_dataset_cases(db, dataset_id=dataset.id)
    case_dicts = [
        {
            "case_code": c.case_code,
            "category": c.category,
            "question": c.question,
            "expected_answer": c.expected_answer,
            "expected_sources": list(c.expected_sources_json or []),
            "should_abstain": c.should_abstain,
        }
        for c in cases
    ]
    safe_name = build_safe_export_filename(dataset.name, suffix="eval-dataset", ext=fmt)
    headers = {
        "Content-Disposition": build_safe_attachment_disposition(safe_name),
        "X-Content-Type-Options": "nosniff",
    }
    if fmt == "csv":
        body = export_dataset_csv(case_dicts).encode("utf-8")
        return Response(content=body, media_type="text/csv; charset=utf-8", headers=headers)

    body_obj = export_dataset_json(
        {
            "id": dataset.id,
            "name": dataset.name,
            "description": dataset.description,
            "is_seeded_demo": dataset.is_seeded_demo,
        },
        case_dicts,
    )
    return Response(
        content=json.dumps(body_obj, ensure_ascii=False, indent=2).encode("utf-8"),
        media_type="application/json; charset=utf-8",
        headers=headers,
    )


@router.post(
    "/eval/datasets/{dataset_id}/cases",
    response_model=EvalCaseItem,
    status_code=201,
)
async def create_eval_case(
    dataset_id: UUID,
    payload: EvalCaseCreateRequest,
    db: DbSessionDep,
    principal: PrincipalDep,
    _csrf: CsrfCheckDep,
) -> EvalCaseItem:
    async with db.begin():
        dataset, _ws = await get_dataset_for_mutation(dataset_id, principal, db)
        existing_codes = set(
            (await db.execute(select(EvalCase.case_code).where(EvalCase.dataset_id == dataset.id)))
            .scalars()
            .all()
        )
        validated = validate_single_case_input(
            case_code=payload.case_code,
            category=payload.category,
            question=payload.question,
            expected_answer=payload.expected_answer,
            expected_sources=payload.expected_sources,
            should_abstain=payload.should_abstain,
            existing_codes=existing_codes,
        )
        case = EvalCase(
            id=uuid4(),
            dataset_id=dataset.id,
            case_code=validated.case_code,
            category=validated.category,
            question=validated.question,
            expected_answer=validated.expected_answer,
            expected_sources_json=validated.expected_sources,
            should_abstain=validated.should_abstain,
        )
        db.add(case)
        await db.flush()
    return _to_case_item(case)


@router.patch("/eval/cases/{case_id}", response_model=EvalCaseItem)
async def update_eval_case(
    case_id: UUID,
    payload: EvalCaseUpdateRequest,
    db: DbSessionDep,
    principal: PrincipalDep,
    _csrf: CsrfCheckDep,
) -> EvalCaseItem:
    async with db.begin():
        case, dataset, _ws = await get_case_for_mutation(case_id, principal, db)
        existing_codes = set(
            (
                await db.execute(
                    select(EvalCase.case_code).where(
                        EvalCase.dataset_id == dataset.id,
                        EvalCase.id != case.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        validated = validate_single_case_input(
            case_code=payload.case_code if payload.case_code is not None else case.case_code,
            category=payload.category if payload.category is not None else case.category,
            question=payload.question if payload.question is not None else case.question,
            expected_answer=(
                payload.expected_answer
                if payload.expected_answer is not None
                else case.expected_answer
            ),
            expected_sources=(
                payload.expected_sources
                if payload.expected_sources is not None
                else list(case.expected_sources_json or [])
            ),
            should_abstain=(
                payload.should_abstain
                if payload.should_abstain is not None
                else case.should_abstain
            ),
            existing_codes=existing_codes,
        )
        case.case_code = validated.case_code
        case.category = validated.category
        case.question = validated.question
        case.expected_answer = validated.expected_answer
        case.expected_sources_json = validated.expected_sources
        case.should_abstain = validated.should_abstain
        case.updated_at = _utc_now()
        await db.flush()
    return _to_case_item(case)


@router.delete("/eval/cases/{case_id}", response_model=EvalCaseDeleteResponse)
async def delete_eval_case(
    case_id: UUID,
    db: DbSessionDep,
    principal: PrincipalDep,
    _csrf: CsrfCheckDep,
) -> EvalCaseDeleteResponse:
    async with db.begin():
        case, _dataset, _ws = await get_case_for_mutation(case_id, principal, db)
        target_id = case.id
        await db.delete(case)
    return EvalCaseDeleteResponse(deleted=True, case_id=target_id)


@router.post(
    "/eval/datasets/{dataset_id}/runs",
    response_model=EvalRunQueuedResponse,
    status_code=202,
)
async def start_eval_run(  # noqa: PLR0913, PLR0917
    dataset_id: UUID,
    payload: EvalRunCreateRequest,
    db: DbSessionDep,
    principal: PrincipalDep,
    catalog: CatalogServiceDep,
    wakeup_event: JobWakeupEventDep,
    _csrf: CsrfCheckDep,
) -> EvalRunQueuedResponse:
    judge_provider_id, judge_model_id = _validate_judge_pair(
        catalog,
        provider_id=payload.judge_provider_id,
        model_id=payload.judge_model_id,
    )
    now = _utc_now()
    async with db.begin():
        dataset, ws = await get_dataset_for_mutation(dataset_id, principal, db)
        await _ensure_workspace_ready_for_eval(
            db, workspace_id=ws.id, reindex_required=ws.reindex_required
        )
        cases = await load_dataset_cases(db, dataset_id=dataset.id)
        if not cases:
            msg = "Cannot run evaluation on a dataset with zero cases."
            raise ProvenaValidationError(msg)

        run = EvalRun(
            id=uuid4(),
            dataset_id=dataset.id,
            workspace_id=ws.id,
            pipeline_mode=payload.pipeline_mode,
            status="queued",
            pacing_delay_ms=payload.pacing_delay_ms,
            judge_provider_id=judge_provider_id,
            judge_model_id=judge_model_id,
            total_cases=len(cases),
            completed_cases=0,
            created_at=now,
        )
        db.add(run)
        await db.flush()

        for case in cases:
            db.add(
                EvalResult(
                    id=uuid4(),
                    run_id=run.id,
                    case_id=case.id,
                    status="pending",
                    retrieved_sources_json=[],
                    trace_snapshot_json=[],
                    root_cause_tag="none",
                    attempt_count=0,
                    updated_at=now,
                )
            )
        job_payload = RunEvalPayload(
            run_id=run.id,
            dataset_id=dataset.id,
            workspace_id=ws.id,
            owner_user_id=principal.user_id,
            owner_session_id=None if principal.user_id is not None else principal.session_id,
        )
        job = await enqueue_job(
            db,
            job_type="run_eval",
            workspace_id=ws.id,
            target_id=run.id,
            payload_json=job_payload.model_dump(mode="json"),
            max_attempts=1,
            now=now,
        )
        run_id = run.id
        job_id = job.id
        total_cases = len(cases)

    # Strictly after DB commit so the idle runner always sees the queued job.
    notify_job_wakeup(wakeup_event)
    return EvalRunQueuedResponse(
        run_id=run_id,
        job_id=job_id,
        status="queued",
        total_cases=total_cases,
    )


@router.post(
    "/eval/runs/{run_id}/resume",
    response_model=EvalRunResumeResponse,
    status_code=202,
)
async def resume_eval_run(
    run_id: UUID,
    db: DbSessionDep,
    principal: PrincipalDep,
    wakeup_event: JobWakeupEventDep,
    _csrf: CsrfCheckDep,
) -> EvalRunResumeResponse:
    now = _utc_now()
    async with db.begin():
        # Lock EvalRun row to prevent duplicate run_eval jobs on concurrent double-clicks.
        run, dataset, ws = await get_run_for_mutation(run_id, principal, db, for_update=True)
        await _ensure_workspace_ready_for_eval(
            db, workspace_id=ws.id, reindex_required=ws.reindex_required
        )
        if run.status not in _RESUMABLE_STATUSES:
            msg = f"Cannot resume evaluation run with status '{run.status}'."
            raise ProvenaValidationError(msg)
        if await has_active_job_for_target(db, target_id=run.id, job_types=("run_eval",)):
            msg = "An active evaluation job is already queued or running for this run."
            raise ProvenaValidationError(msg)
        remaining = int(
            (
                await db.execute(
                    select(func.count(EvalResult.id)).where(
                        EvalResult.run_id == run.id,
                        EvalResult.status == "pending",
                    )
                )
            ).scalar_one()
            or 0
        )
        if remaining == 0:
            msg = "No pending evaluation cases remain to resume."
            raise ProvenaValidationError(msg)

        run.status = "queued"
        run.error_summary = None
        run.completed_at = None
        job_payload = RunEvalPayload(
            run_id=run.id,
            dataset_id=dataset.id,
            workspace_id=ws.id,
            owner_user_id=principal.user_id,
            owner_session_id=None if principal.user_id is not None else principal.session_id,
        )
        job = await enqueue_job(
            db,
            job_type="run_eval",
            workspace_id=ws.id,
            target_id=run.id,
            payload_json=job_payload.model_dump(mode="json"),
            max_attempts=1,
            now=now,
        )
        job_id = job.id

    notify_job_wakeup(wakeup_event)
    return EvalRunResumeResponse(
        run_id=run_id,
        job_id=job_id,
        status="queued",
        remaining_cases=remaining,
    )


@router.post("/eval/runs/{run_id}/cancel", response_model=EvalRunCancelResponse)
async def cancel_eval_run(
    run_id: UUID,
    db: DbSessionDep,
    principal: PrincipalDep,
    job_runner: JobRunnerDep,
    _csrf: CsrfCheckDep,
) -> EvalRunCancelResponse:
    now = _utc_now()
    async with db.begin():
        run, _dataset, _ws = await get_run_for_mutation(run_id, principal, db, for_update=True)
        if run.status == "completed":
            msg = "Cannot cancel an already completed evaluation run."
            raise ProvenaValidationError(msg)
        run.status = "cancelled"
        run.completed_at = run.completed_at or now
        primary_job_id, had_running = await request_cancel_eval_jobs(db, run_id=run.id, now=now)

    if had_running and primary_job_id is not None:
        job_runner.signal_cancel(primary_job_id)
    return EvalRunCancelResponse(run_id=run_id, status="cancelled")


@router.get("/eval/datasets/{dataset_id}/runs", response_model=EvalRunListResponse)
async def list_dataset_runs(
    dataset_id: UUID,
    db: DbSessionDep,
    principal: PrincipalDep,
) -> EvalRunListResponse:
    dataset, _ws = await get_dataset_for_read(dataset_id, principal, db)
    runs = list(
        (
            await db.execute(
                select(EvalRun)
                .where(EvalRun.dataset_id == dataset.id)
                .order_by(EvalRun.created_at.desc(), EvalRun.id.desc())
            )
        )
        .scalars()
        .all()
    )
    return EvalRunListResponse(items=[_to_run_summary(r) for r in runs])


@router.get("/eval/runs/{run_id}", response_model=EvalRunDetailResponse)
async def get_eval_run_detail(  # noqa: PLR0913, PLR0917
    run_id: UUID,
    db: DbSessionDep,
    principal: PrincipalDep,
    category: str | None = None,
    status: str | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> EvalRunDetailResponse:
    if category is not None and category not in _VALID_CATEGORIES:
        msg = f"Invalid category filter '{category}'."
        raise ProvenaValidationError(msg)
    if status is not None and status not in _VALID_RESULT_STATUSES:
        msg = f"Invalid status filter '{status}'."
        raise ProvenaValidationError(msg)

    run, _dataset, _ws = await get_run_for_read(run_id, principal, db)
    all_rows = list(
        (
            await db.execute(
                select(EvalResult, EvalCase)
                .join(EvalCase, EvalCase.id == EvalResult.case_id)
                .where(EvalResult.run_id == run.id)
                .order_by(EvalCase.case_code.asc(), EvalCase.id.asc())
            )
        ).all()
    )
    agg = compute_run_aggregates(build_metric_snapshots([(r, c) for r, c in all_rows]))
    run_summary = _to_run_summary(
        run,
        doc_recall=agg.avg_document_recall,
        page_recall=agg.avg_page_recall,
        citation_hit_rate=agg.avg_citation_hit_rate,
        abstain_precision=agg.abstain_precision,
        abstain_recall=agg.abstain_recall,
        avg_judge_latency_ms=agg.avg_judge_latency_ms,
    )

    filtered = [
        (r, c)
        for r, c in all_rows
        if (category is None or c.category == category) and (status is None or r.status == status)
    ]
    total = len(filtered)
    start = (page - 1) * page_size
    page_slice = filtered[start : start + page_size]
    return EvalRunDetailResponse(
        run=run_summary,
        items=[_to_result_item(r, c) for r, c in page_slice],
        total=total,
        page=page,
        page_size=page_size,
        has_more=(start + page_size) < total,
    )


@router.get("/eval/compare", response_model=EvalCompareResponse)
async def compare_runs(
    baseline_run_id: UUID,
    candidate_run_id: UUID,
    db: DbSessionDep,
    principal: PrincipalDep,
) -> EvalCompareResponse:
    result = await compare_eval_runs(
        db,
        baseline_run_id=baseline_run_id,
        candidate_run_id=candidate_run_id,
        principal=principal,
    )
    return EvalCompareResponse.model_validate(result)


@router.patch("/eval/results/{result_id}", response_model=EvalResultItem)
async def patch_eval_result(
    result_id: UUID,
    payload: EvalResultPatchRequest,
    db: DbSessionDep,
    principal: PrincipalDep,
    _csrf: CsrfCheckDep,
) -> EvalResultItem:
    tag = validate_root_cause_tag(payload.root_cause_tag)
    note = (
        clean_root_cause_note(payload.root_cause_note)
        if "root_cause_note" in payload.model_fields_set
        else None
    )
    async with db.begin():
        result, _run, _dataset, _ws = await get_result_for_mutation(result_id, principal, db)
        result.root_cause_tag = tag
        if "root_cause_note" in payload.model_fields_set:
            result.root_cause_note = note
        result.updated_at = _utc_now()
        case = await db.get(EvalCase, result.case_id)
        await db.flush()
    assert case is not None  # noqa: S101 — guaranteed by FK
    return _to_result_item(result, case)
