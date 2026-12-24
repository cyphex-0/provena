from __future__ import annotations

import json
from typing import Any

import pytest

from provena.core.errors import ErrorCode, ProvenaValidationError
from provena.evaluation.dataset_service import (
    export_dataset_csv,
    export_dataset_json,
    parse_and_validate_import,
)

pytestmark = pytest.mark.unit


def test_parse_csv_rejects_missing_headers_with_row_field_errors() -> None:
    bad_csv = "case_code,category,question\nT-01,single_doc,What is the cap?\n"
    with pytest.raises(ProvenaValidationError) as exc_info:
        parse_and_validate_import(fmt="csv", payload=bad_csv)
    err = exc_info.value
    assert err.code == ErrorCode.VALIDATION_ERROR
    assert isinstance(err.details, list)
    fields = {item["field"] for item in err.details}
    assert {"expected_answer", "expected_sources", "should_abstain"}.issubset(fields)
    assert all(item["row"] == 1 for item in err.details)


def test_parse_csv_collects_all_row_and_field_errors_without_short_circuiting() -> None:
    bad_csv = (
        "case_code,category,question,expected_answer,expected_sources,should_abstain\n"
        'T-01,bad_category,Q1,A1,"[{""filename"":""a.pdf"",""pages"":[1]}]",false\n'
        'T-02,single_doc,,A2,"not-json",maybe\n'
        'T-03,scanned_table,Q3,A3,"[{""filename"":""a.pdf"",""pages"":[0,true]}]",false\n'
        'T-01,single_doc,Q4,A4,"[]",false'
    )
    with pytest.raises(ProvenaValidationError) as exc_info:
        parse_and_validate_import(fmt="csv", payload=bad_csv)

    details = exc_info.value.details
    assert isinstance(details, list)
    pairs = {(item["row"], item["field"]) for item in details}
    # Row 2 (line 2): invalid category
    assert (2, "category") in pairs
    # Row 3 (line 3): empty question, bad JSON expected_sources, invalid should_abstain
    assert (3, "question") in pairs
    assert (3, "expected_sources") in pairs
    assert (3, "should_abstain") in pairs
    # Row 4 (line 4): invalid page numbers (0 and bool)
    assert (4, "expected_sources") in pairs
    # Row 5 (line 5): duplicate case_code T-01
    assert (5, "case_code") in pairs


def test_parse_json_rejects_duplicate_and_existing_case_codes() -> None:
    payload: dict[str, Any] = {
        "cases": [
            {
                "case_code": "T-10",
                "category": "single_doc",
                "question": "Q1?",
                "expected_answer": "A1.",
                "expected_sources": [{"filename": "doc.pdf", "pages": [1]}],
                "should_abstain": False,
            },
            {
                "case_code": "T-10",
                "category": "multi_doc_cross_check",
                "question": "Q2?",
                "expected_answer": "A2.",
                "expected_sources": [{"filename": "doc.pdf", "pages": [1]}],
                "should_abstain": False,
            },
        ]
    }
    with pytest.raises(ProvenaValidationError) as exc_info:
        parse_and_validate_import(fmt="json", payload=payload, existing_case_codes={"T-10"})

    details = exc_info.value.details
    assert isinstance(details, list)
    rows_fields = {(d["row"], d["field"]) for d in details}
    assert (1, "case_code") in rows_fields
    assert (2, "case_code") in rows_fields


def test_parse_csv_and_export_round_trip_preserves_bengali_quotes_and_negative_values() -> None:
    original_cases = [
        {
            "case_code": "T-01",
            "category": "scanned_table",
            "question": 'বাংলাদেশ ব্যাংক "BRPD-14" সার্কুলারে হারের পরিবর্তন কত?',
            "expected_answer": "-5.00%, effective 2025-02-01\nSee Annexure-B.",
            "expected_sources": [{"filename": "Rate_Table.pdf", "pages": [1, 2]}],
            "should_abstain": False,
        },
        {
            "case_code": "T-02",
            "category": "unanswerable",
            "question": "What is the CEO's personal email address?",
            "expected_answer": "Not found in the corpus.",
            "expected_sources": [],
            "should_abstain": True,
        },
    ]

    csv_text = export_dataset_csv(original_cases)
    parsed_from_csv = parse_and_validate_import(fmt="csv", payload="\ufeff" + csv_text)
    assert len(parsed_from_csv.cases) == 2
    assert [c.model_dump() for c in parsed_from_csv.cases] == original_cases

    re_exported_csv = export_dataset_csv([c.model_dump() for c in parsed_from_csv.cases])
    assert re_exported_csv == csv_text


def test_json_import_export_round_trip_matches_verbatim() -> None:
    dataset_meta = {
        "id": "00000000-0000-0000-0000-000000000001",
        "name": "Golden Set",
        "description": "Round-trip verification dataset",
        "is_seeded_demo": False,
    }
    cases = [
        {
            "case_code": "T-01",
            "category": "multi_doc_cross_check",
            "question": "Compare 2023 vs 2025 ceilings.",
            "expected_answer": "Increased from BDT 50 lakh to BDT 75 lakh.",
            "expected_sources": [
                {"filename": "SME_Loan_Policy_2023.pdf", "pages": [1]},
                {"filename": "BRPD_Circular_14_2025.pdf", "pages": [1]},
            ],
            "should_abstain": False,
        },
        {
            "case_code": "T-02",
            "category": "unanswerable",
            "question": "What is the Mars branch code?",
            "expected_answer": "Not found.",
            "expected_sources": [],
            "should_abstain": True,
        },
    ]

    exported = export_dataset_json(dataset_meta, cases)
    raw_json = json.dumps(exported, ensure_ascii=False)
    parsed = parse_and_validate_import(fmt="json", payload=raw_json)
    assert [c.model_dump() for c in parsed.cases] == cases
    assert parsed.name == "Golden Set"
    assert parsed.description == "Round-trip verification dataset"


def test_parse_json_top_level_array_and_reject_non_bool_should_abstain() -> None:
    raw = json.dumps(
        [
            {
                "case_code": "T-01",
                "category": "single_doc",
                "question": "Valid?",
                "expected_answer": "Yes.",
                "expected_sources": [{"filename": "a.pdf", "pages": [1]}],
                "should_abstain": "false",
            }
        ]
    )
    with pytest.raises(ProvenaValidationError) as exc_info:
        parse_and_validate_import(fmt="json", payload=raw)
    assert exc_info.value.details == [
        {
            "row": 1,
            "field": "should_abstain",
            "message": "should_abstain must be a boolean (true/false).",
        }
    ]
