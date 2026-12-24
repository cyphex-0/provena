from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from provena.auth.dependencies import (
    get_workspace_for_mutation,
    get_workspace_for_read,
    principal_owns_workspace,
)
from provena.core.errors import DemoReadOnlyError, NotFoundError, ProvenaValidationError
from provena.core.normalization import to_nfc
from provena.db.models.eval import (
    EVAL_CATEGORIES,
    ROOT_CAUSE_TAGS,
    EvalCase,
    EvalDataset,
    EvalResult,
    EvalRun,
)
from provena.db.models.workspace import Workspace

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from sqlalchemy.ext.asyncio import AsyncSession

    from provena.auth.service import Principal

ImportFormat = Literal["csv", "json"]

CSV_COLUMNS: tuple[str, ...] = (
    "case_code",
    "category",
    "question",
    "expected_answer",
    "expected_sources",
    "should_abstain",
)
_VALID_CATEGORIES: frozenset[str] = frozenset(EVAL_CATEGORIES)
_VALID_ROOT_CAUSE_TAGS: frozenset[str] = frozenset(ROOT_CAUSE_TAGS)
_MAX_DATASET_NAME_LEN = 200
_MAX_DATASET_DESC_LEN = 1000
_MAX_CASE_CODE_LEN = 64
_MAX_TEXT_FIELD_LEN = 10_000
_MAX_NOTE_LEN = 2000


class ExpectedSourceItem(BaseModel):
    """Schema-validated expected source document + page list."""

    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1)
    pages: list[int] = Field(default_factory=list)


class NormalizedEvalCase(BaseModel):
    """Canonical validated eval case payload shared across CRUD and import/export."""

    model_config = ConfigDict(extra="forbid")

    case_code: str
    category: str
    question: str
    expected_answer: str
    expected_sources: list[dict[str, Any]]
    should_abstain: bool


@dataclass(frozen=True)
class ParsedImportDataset:
    """Validated dataset import batch ready for atomic DB persistence."""

    cases: tuple[NormalizedEvalCase, ...]
    name: str | None = None
    description: str | None = None


def _row_error(row: int, field: str, message: str) -> dict[str, Any]:
    return {"row": row, "field": field, "message": message}


def clean_dataset_name(raw: str | None) -> str:
    if raw is None:
        msg = "Dataset name must not be empty."
        raise ProvenaValidationError(msg)
    cleaned = to_nfc(raw).strip()
    if not cleaned:
        msg = "Dataset name must not be empty."
        raise ProvenaValidationError(msg)
    if len(cleaned) > _MAX_DATASET_NAME_LEN:
        msg = f"Dataset name must be at most {_MAX_DATASET_NAME_LEN} characters."
        raise ProvenaValidationError(msg)
    return cleaned


def clean_dataset_description(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = to_nfc(raw).strip()
    if len(cleaned) > _MAX_DATASET_DESC_LEN:
        msg = f"Dataset description must be at most {_MAX_DATASET_DESC_LEN} characters."
        raise ProvenaValidationError(msg)
    return cleaned or None


def validate_root_cause_tag(tag: str) -> str:
    cleaned = tag.strip()
    if cleaned not in _VALID_ROOT_CAUSE_TAGS:
        allowed = ", ".join(ROOT_CAUSE_TAGS)
        msg = f"Invalid root_cause_tag '{tag}'. Must be one of: {allowed}."
        raise ProvenaValidationError(msg)
    return cleaned


def clean_root_cause_note(note: str | None) -> str | None:
    if note is None:
        return None
    cleaned = to_nfc(note).strip()
    if len(cleaned) > _MAX_NOTE_LEN:
        msg = f"root_cause_note must be at most {_MAX_NOTE_LEN} characters."
        raise ProvenaValidationError(msg)
    return cleaned or None


def _validate_expected_sources(
    raw: Any,
    *,
    row: int,
    errors: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        errors.append(_row_error(row, "expected_sources", "expected_sources must be a JSON array."))
        return []

    normalized: list[dict[str, Any]] = []
    for idx, entry in enumerate(raw):
        if not isinstance(entry, dict):
            errors.append(
                _row_error(
                    row,
                    "expected_sources",
                    f"Entry #{idx + 1} must be an object with 'filename' and 'pages'.",
                )
            )
            continue
        raw_filename = entry.get("filename")
        if not isinstance(raw_filename, str) or not to_nfc(raw_filename).strip():
            errors.append(
                _row_error(
                    row,
                    "expected_sources",
                    f"Entry #{idx + 1} requires a non-empty string 'filename'.",
                )
            )
            continue
        filename = to_nfc(raw_filename).strip()

        raw_pages = entry.get("pages", [])
        if not isinstance(raw_pages, list):
            errors.append(
                _row_error(
                    row,
                    "expected_sources",
                    f"Entry #{idx + 1} 'pages' must be a list of positive integers.",
                )
            )
            continue

        pages: list[int] = []
        bad_page = False
        for page in raw_pages:
            if isinstance(page, bool) or not isinstance(page, int) or page < 1:
                errors.append(
                    _row_error(
                        row,
                        "expected_sources",
                        f"Entry #{idx + 1} contains invalid page number {page!r}; "
                        "pages must be positive integers.",
                    )
                )
                bad_page = True
                break
            if page not in pages:
                pages.append(page)
        if bad_page:
            continue

        normalized.append({"filename": filename, "pages": sorted(pages)})
    return normalized


def _parse_bool_field(
    raw: Any,
    *,
    from_csv: bool,
    row: int,
    errors: list[dict[str, Any]],
) -> bool:
    if from_csv:
        if isinstance(raw, str):
            lowered = raw.strip().lower()
            if lowered == "true":
                return True
            if lowered == "false":
                return False
        errors.append(
            _row_error(row, "should_abstain", "should_abstain must be 'true' or 'false'.")
        )
        return False

    if isinstance(raw, bool):
        return raw
    errors.append(
        _row_error(row, "should_abstain", "should_abstain must be a boolean (true/false).")
    )
    return False


def _validate_non_empty_text(
    raw: Any,
    *,
    field: str,
    max_len: int,
    row: int,
    errors: list[dict[str, Any]],
) -> str:
    if not isinstance(raw, str):
        errors.append(_row_error(row, field, f"{field} must be a string."))
        return ""
    cleaned = to_nfc(raw).strip()
    if not cleaned:
        errors.append(_row_error(row, field, f"{field} must not be empty."))
        return ""
    if len(cleaned) > max_len:
        errors.append(_row_error(row, field, f"{field} exceeds maximum length of {max_len}."))
        return ""
    return cleaned


def _validate_single_case_mapping(  # noqa: PLR0912, PLR0913
    raw: Mapping[str, Any],
    *,
    row: int,
    from_csv: bool,
    seen_codes: set[str],
    existing_codes: set[str],
    errors: list[dict[str, Any]],
) -> NormalizedEvalCase | None:
    before_count = len(errors)

    code = _validate_non_empty_text(
        raw.get("case_code"),
        field="case_code",
        max_len=_MAX_CASE_CODE_LEN,
        row=row,
        errors=errors,
    )
    if code:
        if code in existing_codes:
            errors.append(
                _row_error(row, "case_code", f"case_code '{code}' already exists in dataset.")
            )
        elif code in seen_codes:
            errors.append(_row_error(row, "case_code", f"Duplicate case_code '{code}' in import."))
        else:
            seen_codes.add(code)

    raw_category = raw.get("category")
    category = to_nfc(raw_category).strip() if isinstance(raw_category, str) else ""
    if category not in _VALID_CATEGORIES:
        allowed = ", ".join(EVAL_CATEGORIES)
        errors.append(
            _row_error(row, "category", f"Invalid category {raw_category!r}. Allowed: {allowed}.")
        )

    question = _validate_non_empty_text(
        raw.get("question"),
        field="question",
        max_len=_MAX_TEXT_FIELD_LEN,
        row=row,
        errors=errors,
    )
    expected_answer = _validate_non_empty_text(
        raw.get("expected_answer"),
        field="expected_answer",
        max_len=_MAX_TEXT_FIELD_LEN,
        row=row,
        errors=errors,
    )

    raw_sources = raw.get("expected_sources")
    if from_csv:
        if not isinstance(raw_sources, str):
            errors.append(
                _row_error(row, "expected_sources", "expected_sources must be a JSON array string.")
            )
            parsed_sources: Any = None
        else:
            raw_sources_str = raw_sources.strip()
            if not raw_sources_str:
                errors.append(
                    _row_error(row, "expected_sources", "expected_sources must not be empty.")
                )
                parsed_sources = None
            else:
                try:
                    parsed_sources = json.loads(raw_sources_str)
                except ValueError:
                    errors.append(
                        _row_error(row, "expected_sources", "expected_sources is not valid JSON.")
                    )
                    parsed_sources = None
        sources = (
            _validate_expected_sources(parsed_sources, row=row, errors=errors)
            if parsed_sources is not None
            else []
        )
    else:
        sources = _validate_expected_sources(raw_sources, row=row, errors=errors)

    should_abstain = _parse_bool_field(
        raw.get("should_abstain"),
        from_csv=from_csv,
        row=row,
        errors=errors,
    )

    if len(errors) > before_count:
        return None

    return NormalizedEvalCase(
        case_code=code,
        category=category,
        question=question,
        expected_answer=expected_answer,
        expected_sources=sources,
        should_abstain=should_abstain,
    )


def validate_single_case_input(  # noqa: PLR0913
    *,
    case_code: str,
    category: str,
    question: str,
    expected_answer: str,
    expected_sources: list[dict[str, Any]],
    should_abstain: bool,
    existing_codes: set[str] | None = None,
) -> NormalizedEvalCase:
    """Validate one eval case for POST/PATCH CRUD endpoints."""
    errors: list[dict[str, Any]] = []
    case = _validate_single_case_mapping(
        {
            "case_code": case_code,
            "category": category,
            "question": question,
            "expected_answer": expected_answer,
            "expected_sources": expected_sources,
            "should_abstain": should_abstain,
        },
        row=1,
        from_csv=False,
        seen_codes=set(),
        existing_codes=existing_codes or set(),
        errors=errors,
    )
    if errors or case is None:
        msg = "Invalid evaluation case payload."
        raise ProvenaValidationError(msg, details=errors)
    return case


def _validate_csv_headers(raw_headers: list[str]) -> list[str]:
    headers = [to_nfc(h).strip() for h in raw_headers]
    header_errors = [
        _row_error(1, col, f"Missing required CSV column '{col}'.")
        for col in CSV_COLUMNS
        if col not in headers
    ]
    expected_set = set(CSV_COLUMNS)
    header_errors.extend(
        _row_error(1, col or "<empty>", f"Unexpected CSV column '{col}'.")
        for col in headers
        if col not in expected_set
    )
    if len(headers) != len(set(headers)):
        header_errors.append(_row_error(1, "header", "CSV header contains duplicate column names."))
    if header_errors:
        msg = "CSV header validation failed."
        raise ProvenaValidationError(msg, details=header_errors)
    return headers


def _parse_csv_import(
    payload: Any,
    *,
    existing_codes: set[str],
) -> ParsedImportDataset:
    if not isinstance(payload, str):
        msg = "CSV import payload must be a UTF-8 string."
        raise ProvenaValidationError(
            msg,
            details=[_row_error(1, "payload", "Expected CSV string payload.")],
        )

    cleaned_csv = payload.lstrip("\ufeff")
    if not cleaned_csv.strip():
        msg = "CSV import payload must not be empty."
        raise ProvenaValidationError(
            msg,
            details=[_row_error(1, "payload", "CSV payload is empty.")],
        )

    reader = csv.reader(io.StringIO(cleaned_csv, newline=""))
    try:
        raw_headers = next(reader)
    except StopIteration:
        msg = "CSV import payload is missing a header row."
        raise ProvenaValidationError(
            msg,
            details=[_row_error(1, "header", "Missing CSV header row.")],
        ) from None

    headers = _validate_csv_headers(raw_headers)
    errors: list[dict[str, Any]] = []
    cases: list[NormalizedEvalCase] = []
    seen_codes: set[str] = set()

    for line_num, row_values in enumerate(reader, start=2):
        if not row_values or all(not cell.strip() for cell in row_values):
            continue
        if len(row_values) != len(headers):
            errors.append(
                _row_error(
                    line_num,
                    "row",
                    f"Expected {len(headers)} columns, got {len(row_values)}.",
                )
            )
            continue
        row_map = dict(zip(headers, row_values, strict=True))
        validated = _validate_single_case_mapping(
            row_map,
            row=line_num,
            from_csv=True,
            seen_codes=seen_codes,
            existing_codes=existing_codes,
            errors=errors,
        )
        if validated is not None:
            cases.append(validated)

    if errors:
        msg = "CSV import validation failed."
        raise ProvenaValidationError(msg, details=errors)
    if not cases:
        msg = "CSV import contains zero data rows."
        raise ProvenaValidationError(
            msg,
            details=[_row_error(1, "payload", "At least one evaluation case row is required.")],
        )
    return ParsedImportDataset(cases=tuple(cases))


def _unwrap_json_cases(raw_obj: Any) -> tuple[list[Any], str | None, str | None]:
    if isinstance(raw_obj, list):
        return raw_obj, None, None
    if not isinstance(raw_obj, dict):
        msg = "JSON import payload must be an array or an object with a 'cases' array."
        raise ProvenaValidationError(
            msg,
            details=[_row_error(1, "payload", "Expected JSON array or dataset object.")],
        )

    name: str | None = None
    description: str | None = None
    ds_meta = raw_obj.get("dataset")
    if isinstance(ds_meta, dict):
        if isinstance(ds_meta.get("name"), str) and ds_meta["name"].strip():
            name = to_nfc(ds_meta["name"]).strip()
        if isinstance(ds_meta.get("description"), str):
            description = to_nfc(ds_meta["description"]).strip() or None
    if isinstance(raw_obj.get("name"), str) and raw_obj["name"].strip():
        name = to_nfc(raw_obj["name"]).strip()
    if isinstance(raw_obj.get("description"), str):
        description = to_nfc(raw_obj["description"]).strip() or None
    if "cases" not in raw_obj or not isinstance(raw_obj["cases"], list):
        msg = "JSON dataset object must contain a 'cases' array."
        raise ProvenaValidationError(
            msg,
            details=[_row_error(1, "cases", "Expected array under 'cases'.")],
        )
    return raw_obj["cases"], name, description


def _parse_json_import(
    payload: Any,
    *,
    existing_codes: set[str],
) -> ParsedImportDataset:
    raw_obj: Any = payload
    if isinstance(payload, str):
        stripped = payload.lstrip("\ufeff").strip()
        if not stripped:
            msg = "JSON import payload must not be empty."
            raise ProvenaValidationError(
                msg,
                details=[_row_error(1, "payload", "JSON payload is empty.")],
            )
        try:
            raw_obj = json.loads(stripped)
        except ValueError as exc:
            msg = "JSON import payload is malformed."
            raise ProvenaValidationError(
                msg,
                details=[_row_error(1, "payload", "Payload is not valid JSON.")],
            ) from exc

    raw_cases, name, description = _unwrap_json_cases(raw_obj)
    errors: list[dict[str, Any]] = []
    cases: list[NormalizedEvalCase] = []
    seen_codes: set[str] = set()

    for idx, item in enumerate(raw_cases, start=1):
        if not isinstance(item, dict):
            errors.append(_row_error(idx, "row", "Each case entry must be a JSON object."))
            continue
        validated = _validate_single_case_mapping(
            item,
            row=idx,
            from_csv=False,
            seen_codes=seen_codes,
            existing_codes=existing_codes,
            errors=errors,
        )
        if validated is not None:
            cases.append(validated)

    if errors:
        msg = "JSON import validation failed."
        raise ProvenaValidationError(msg, details=errors)
    if not cases:
        msg = "JSON import contains zero evaluation cases."
        raise ProvenaValidationError(
            msg,
            details=[_row_error(1, "cases", "At least one evaluation case is required.")],
        )
    return ParsedImportDataset(cases=tuple(cases), name=name, description=description)


def parse_and_validate_import(
    *,
    fmt: ImportFormat,
    payload: Any,
    existing_case_codes: Iterable[str] | None = None,
) -> ParsedImportDataset:
    """Strictly validate a CSV or JSON Golden Dataset payload, reporting all row/field errors."""
    existing = set(existing_case_codes) if existing_case_codes is not None else set()
    if fmt == "csv":
        return _parse_csv_import(payload, existing_codes=existing)
    return _parse_json_import(payload, existing_codes=existing)


def export_dataset_csv(cases: Sequence[Mapping[str, Any]]) -> str:
    """Losslessly serialize eval cases to RFC-4180 UTF-8 CSV (LF line endings)."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    for case in cases:
        sources_json = json.dumps(
            case.get("expected_sources", []),
            ensure_ascii=False,
            separators=(",", ":"),
        )
        abstain_str = "true" if bool(case.get("should_abstain", False)) else "false"
        writer.writerow(
            [
                str(case["case_code"]),
                str(case["category"]),
                str(case["question"]),
                str(case["expected_answer"]),
                sources_json,
                abstain_str,
            ]
        )
    return buffer.getvalue()


def export_dataset_json(
    dataset_meta: Mapping[str, Any],
    cases: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Serialize dataset metadata and cases into a re-importable JSON dict."""
    return {
        "dataset": {
            "id": str(dataset_meta["id"]),
            "name": str(dataset_meta["name"]),
            "description": dataset_meta.get("description"),
            "is_seeded_demo": bool(dataset_meta.get("is_seeded_demo", False)),
        },
        "cases": [
            {
                "case_code": str(case["case_code"]),
                "category": str(case["category"]),
                "question": str(case["question"]),
                "expected_answer": str(case["expected_answer"]),
                "expected_sources": list(case.get("expected_sources", [])),
                "should_abstain": bool(case.get("should_abstain", False)),
            }
            for case in cases
        ],
    }


def _check_ws_read(ws: Workspace, principal: Principal) -> None:
    if ws.is_demo or principal_owns_workspace(principal, ws):
        return
    msg = "Resource not found."
    raise NotFoundError(msg)


def _check_ws_mutation(
    ws: Workspace, principal: Principal, *, is_seeded_demo: bool = False
) -> None:
    if ws.is_demo or is_seeded_demo:
        raise DemoReadOnlyError
    if not principal_owns_workspace(principal, ws):
        msg = "Resource not found."
        raise NotFoundError(msg)


async def get_dataset_for_read(
    dataset_id: UUID,
    principal: Principal,
    session: AsyncSession,
) -> tuple[EvalDataset, Workspace]:
    row = (
        await session.execute(
            select(EvalDataset, Workspace)
            .join(Workspace, Workspace.id == EvalDataset.workspace_id)
            .where(EvalDataset.id == dataset_id)
        )
    ).one_or_none()
    if row is None:
        msg = "Evaluation dataset not found."
        raise NotFoundError(msg)
    dataset, ws = row
    _check_ws_read(ws, principal)
    return dataset, ws


async def get_dataset_for_mutation(
    dataset_id: UUID,
    principal: Principal,
    session: AsyncSession,
) -> tuple[EvalDataset, Workspace]:
    row = (
        await session.execute(
            select(EvalDataset, Workspace)
            .join(Workspace, Workspace.id == EvalDataset.workspace_id)
            .where(EvalDataset.id == dataset_id)
        )
    ).one_or_none()
    if row is None:
        msg = "Evaluation dataset not found."
        raise NotFoundError(msg)
    dataset, ws = row
    _check_ws_mutation(ws, principal, is_seeded_demo=dataset.is_seeded_demo)
    return dataset, ws


async def get_case_for_mutation(
    case_id: UUID,
    principal: Principal,
    session: AsyncSession,
) -> tuple[EvalCase, EvalDataset, Workspace]:
    row = (
        await session.execute(
            select(EvalCase, EvalDataset, Workspace)
            .join(EvalDataset, EvalDataset.id == EvalCase.dataset_id)
            .join(Workspace, Workspace.id == EvalDataset.workspace_id)
            .where(EvalCase.id == case_id)
        )
    ).one_or_none()
    if row is None:
        msg = "Evaluation case not found."
        raise NotFoundError(msg)
    case, dataset, ws = row
    _check_ws_mutation(ws, principal, is_seeded_demo=dataset.is_seeded_demo)
    return case, dataset, ws


async def get_run_for_read(
    run_id: UUID,
    principal: Principal,
    session: AsyncSession,
) -> tuple[EvalRun, EvalDataset, Workspace]:
    row = (
        await session.execute(
            select(EvalRun, EvalDataset, Workspace)
            .join(EvalDataset, EvalDataset.id == EvalRun.dataset_id)
            .join(Workspace, Workspace.id == EvalRun.workspace_id)
            .where(EvalRun.id == run_id)
        )
    ).one_or_none()
    if row is None:
        msg = "Evaluation run not found."
        raise NotFoundError(msg)
    run, dataset, ws = row
    _check_ws_read(ws, principal)
    return run, dataset, ws


async def get_run_for_mutation(
    run_id: UUID,
    principal: Principal,
    session: AsyncSession,
    *,
    for_update: bool = False,
) -> tuple[EvalRun, EvalDataset, Workspace]:
    stmt = (
        select(EvalRun, EvalDataset, Workspace)
        .join(EvalDataset, EvalDataset.id == EvalRun.dataset_id)
        .join(Workspace, Workspace.id == EvalRun.workspace_id)
        .where(EvalRun.id == run_id)
    )
    if for_update:
        stmt = stmt.with_for_update(of=EvalRun)
    row = (await session.execute(stmt)).one_or_none()
    if row is None:
        msg = "Evaluation run not found."
        raise NotFoundError(msg)
    run, dataset, ws = row
    _check_ws_mutation(ws, principal, is_seeded_demo=dataset.is_seeded_demo)
    return run, dataset, ws


async def get_result_for_mutation(
    result_id: UUID,
    principal: Principal,
    session: AsyncSession,
) -> tuple[EvalResult, EvalRun, EvalDataset, Workspace]:
    row = (
        await session.execute(
            select(EvalResult, EvalRun, EvalDataset, Workspace)
            .join(EvalRun, EvalRun.id == EvalResult.run_id)
            .join(EvalDataset, EvalDataset.id == EvalRun.dataset_id)
            .join(Workspace, Workspace.id == EvalRun.workspace_id)
            .where(EvalResult.id == result_id)
        )
    ).one_or_none()
    if row is None:
        msg = "Evaluation result not found."
        raise NotFoundError(msg)
    result, run, dataset, ws = row
    _check_ws_mutation(ws, principal, is_seeded_demo=dataset.is_seeded_demo)
    return result, run, dataset, ws


async def list_workspace_datasets(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    principal: Principal,
) -> list[tuple[EvalDataset, int, int]]:
    await get_workspace_for_read(workspace_id, principal, session)
    case_counts = (
        select(EvalCase.dataset_id.label("ds_id"), func.count(EvalCase.id).label("case_count"))
        .group_by(EvalCase.dataset_id)
        .subquery()
    )
    run_counts = (
        select(EvalRun.dataset_id.label("ds_id"), func.count(EvalRun.id).label("run_count"))
        .group_by(EvalRun.dataset_id)
        .subquery()
    )
    stmt = (
        select(
            EvalDataset,
            func.coalesce(case_counts.c.case_count, 0),
            func.coalesce(run_counts.c.run_count, 0),
        )
        .outerjoin(case_counts, case_counts.c.ds_id == EvalDataset.id)
        .outerjoin(run_counts, run_counts.c.ds_id == EvalDataset.id)
        .where(EvalDataset.workspace_id == workspace_id)
        .order_by(
            EvalDataset.is_seeded_demo.desc(),
            EvalDataset.created_at.desc(),
            EvalDataset.id.desc(),
        )
    )
    rows = (await session.execute(stmt)).all()
    return [(ds, int(cc), int(rc)) for ds, cc, rc in rows]


async def create_dataset(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    principal: Principal,
    name: str,
    description: str | None = None,
) -> EvalDataset:
    ws = await get_workspace_for_mutation(workspace_id, principal, session)
    dataset = EvalDataset(
        id=uuid4(),
        workspace_id=ws.id,
        name=clean_dataset_name(name),
        description=clean_dataset_description(description),
        is_seeded_demo=False,
    )
    session.add(dataset)
    await session.flush()
    return dataset


async def import_dataset_cases(  # noqa: PLR0913
    session: AsyncSession,
    *,
    workspace_id: UUID,
    principal: Principal,
    fmt: ImportFormat,
    payload: Any,
    dataset_id: UUID | None = None,
    name: str | None = None,
    description: str | None = None,
) -> tuple[EvalDataset, list[EvalCase]]:
    """Validate and atomically import CSV/JSON eval cases into a new or existing dataset."""
    ws = await get_workspace_for_mutation(workspace_id, principal, session)
    existing_codes: set[str] = set()
    target_dataset: EvalDataset

    if dataset_id is not None:
        target_dataset, ds_ws = await get_dataset_for_mutation(dataset_id, principal, session)
        if ds_ws.id != ws.id:
            msg = "Evaluation dataset does not belong to the specified workspace."
            raise NotFoundError(msg)
        rows = (
            await session.execute(
                select(EvalCase.case_code).where(EvalCase.dataset_id == target_dataset.id)
            )
        ).scalars()
        existing_codes = set(rows.all())
        parsed = parse_and_validate_import(
            fmt=fmt, payload=payload, existing_case_codes=existing_codes
        )
    else:
        parsed = parse_and_validate_import(fmt=fmt, payload=payload)
        resolved_name = name if name is not None and name.strip() else parsed.name
        if resolved_name is None:
            msg = "Dataset name is required when importing into a new dataset."
            raise ProvenaValidationError(
                msg,
                details=[_row_error(1, "name", "Provide a non-empty dataset 'name'.")],
            )
        resolved_desc = description if description is not None else parsed.description
        target_dataset = EvalDataset(
            id=uuid4(),
            workspace_id=ws.id,
            name=clean_dataset_name(resolved_name),
            description=clean_dataset_description(resolved_desc),
            is_seeded_demo=False,
        )
        session.add(target_dataset)
        await session.flush()

    created_cases: list[EvalCase] = []
    for item in parsed.cases:
        case = EvalCase(
            id=uuid4(),
            dataset_id=target_dataset.id,
            case_code=item.case_code,
            category=item.category,
            question=item.question,
            expected_answer=item.expected_answer,
            expected_sources_json=item.expected_sources,
            should_abstain=item.should_abstain,
        )
        session.add(case)
        created_cases.append(case)
    await session.flush()
    return target_dataset, created_cases


async def load_dataset_cases(
    session: AsyncSession,
    *,
    dataset_id: UUID,
) -> list[EvalCase]:
    rows = (
        (
            await session.execute(
                select(EvalCase)
                .where(EvalCase.dataset_id == dataset_id)
                .order_by(EvalCase.case_code.asc(), EvalCase.id.asc())
            )
        )
        .scalars()
        .all()
    )
    return list(rows)
