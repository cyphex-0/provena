from __future__ import annotations

import ast
import json
import math
import re
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from seed.seed_demo import (
    DEMO_SEED_NAMESPACE,
    _resolve_engine_and_storage,
    deterministic_uuid,
)

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND_ROOT = REPO_ROOT / "backend"
SEED_DIR = BACKEND_ROOT / "seed"
CORPUS_DIR = SEED_DIR / "demo_corpus"
SEED_SCRIPT = SEED_DIR / "seed_demo.py"
MANIFEST_PATH = CORPUS_DIR / "corpus_manifest.json"
STARTERS_PATH = CORPUS_DIR / "starter_prompts_cache.json"
GOLDEN_PATH = SEED_DIR / "demo_golden_dataset.json"
CATALOG_PATH = BACKEND_ROOT / "config" / "provider_catalog.json"
SSE_SCHEMA_PATH = REPO_ROOT / "contracts" / "sse-events.schema.json"

_INLINE_MARKER_RE = re.compile(r"\[\[([^\]]+)\]\]")
_CITATION_KEY_RE = re.compile(r"^c[1-9][0-9]*$")
_ASSET_REF_RE = re.compile(r"provena-asset:([A-Za-z0-9_.-]+)")


def _make_def_validator(def_name: str) -> Draft202012Validator:
    schema = json.loads(SSE_SCHEMA_PATH.read_text(encoding="utf-8"))
    sub_schema = {"$defs": schema["$defs"], "$ref": f"#/$defs/{def_name}"}
    return Draft202012Validator(sub_schema)


def test_seed_script_has_zero_forbidden_imports() -> None:
    source = SEED_SCRIPT.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(SEED_SCRIPT))
    forbidden_prefixes = (
        "provena.ingestion",
        "provena.evaluation",
        "provena.providers.router",
    )
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    for mod in imported:
        for prefix in forbidden_prefixes:
            is_forbidden = mod == prefix or mod.startswith(prefix + ".")
            assert not is_forbidden, f"Forbidden import '{mod}' in seed_demo.py"
    assert "ModelRouter" not in source


def test_corpus_manifest_and_static_assets_are_valid() -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))

    profile = manifest["embedding_profile"]
    matching = [p for p in catalog["embedding_profiles"] if p["space_key"] == profile["space_key"]]
    assert len(matching) == 1
    assert matching[0]["enabled"] is True
    dims = matching[0]["indexed_dims"]
    assert profile["dimensions"] == dims

    docs = manifest["documents"]
    assert 3 <= len(docs) <= 5
    doc_keys = {d["key"] for d in docs}
    for doc in docs:
        pdf_path = CORPUS_DIR / doc["file"]
        assert pdf_path.is_file(), f"Missing static PDF: {pdf_path}"
        assert pdf_path.read_bytes().startswith(b"%PDF-1.")

    relations = manifest["relations"]
    assert any(r["relation_type"] == "supersedes" for r in relations)
    for rel in relations:
        assert rel["source_doc_key"] in doc_keys
        assert rel["target_doc_key"] in doc_keys
        assert rel["source_doc_key"] != rel["target_doc_key"]

    asset_keys: set[str] = set()
    for asset in manifest["assets"]:
        asset_path = CORPUS_DIR / asset["file"]
        assert asset_path.is_file(), f"Missing static asset: {asset_path}"
        assert asset_path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
        asset_keys.add(asset["key"])

    pages = manifest["pages"]
    assert any(p["low_ocr_confidence"] is True for p in pages)
    assert any(p["triage_reason"] == "bijoy_broken_cmap" for p in pages)
    referenced_assets: set[str] = set()
    for page in pages:
        referenced_assets.update(_ASSET_REF_RE.findall(page["markdown_content"]))
    assert referenced_assets
    assert referenced_assets.issubset(asset_keys)

    chunks = manifest["chunks"]
    assert len(chunks) >= 6
    assert any(len(c["page_numbers"]) > 1 and c.get("table_group_id") for c in chunks)
    for chunk in chunks:
        assert chunk["primary_page"] in chunk["page_numbers"]
        assert chunk["doc_key"] in doc_keys
        vec = chunk["embedding"]
        assert isinstance(vec, list)
        assert len(vec) == dims
        assert all(isinstance(v, (int, float)) and math.isfinite(v) for v in vec)
        norm = math.sqrt(sum(float(v) * float(v) for v in vec))
        assert abs(norm - 1.0) < 1e-4


def test_starter_prompts_match_sse_schema_and_citation_wire_rule() -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    doc_ids_by_key = {
        d["key"]: str(deterministic_uuid(f"document:{d['key']}", DEMO_SEED_NAMESPACE))
        for d in manifest["documents"]
    }
    doc_names_by_key = {d["key"]: d["filename"] for d in manifest["documents"]}

    starters: list[dict[str, Any]] = json.loads(STARTERS_PATH.read_text(encoding="utf-8"))
    assert len(starters) == 3
    ids = [s["id"] for s in starters]
    assert set(ids) == {"exact_lookup_table", "multi_doc_conflict", "unanswerable_trap"}

    status_validator = _make_def_validator("status_payload")
    trace_validator = _make_def_validator("trace_step_payload")
    citation_validator = _make_def_validator("citation_payload")
    done_validator = _make_def_validator("done_payload")

    for entry in starters:
        for req_key in ("id", "badge_type", "title", "prompt", "sort_order", "payload"):
            assert req_key in entry
        payload = entry["payload"]
        for status_evt in payload["status_events"]:
            status_validator.validate(status_evt)
        for trace_evt in payload["trace_steps"]:
            trace_validator.validate(trace_evt)

        resolved_citations: list[dict[str, Any]] = []
        valid_keys: set[str] = set()
        for raw_cit in payload["citations"]:
            key = raw_cit["citation_key"]
            assert _CITATION_KEY_RE.match(key), f"Invalid citation key: {key}"
            valid_keys.add(key)
            cit = {
                "citation_key": key,
                "document_id": doc_ids_by_key[raw_cit["doc_key"]],
                "document_filename": doc_names_by_key[raw_cit["doc_key"]],
                "primary_page": raw_cit["primary_page"],
                "page_numbers": raw_cit["page_numbers"],
                "section_heading": raw_cit["section_heading"],
                "excerpt": raw_cit["excerpt"],
                "low_ocr_confidence": raw_cit["low_ocr_confidence"],
            }
            citation_validator.validate(cit)
            resolved_citations.append(cit)

        content_md = payload["content_markdown"]
        markers = set(_INLINE_MARKER_RE.findall(content_md))
        assert markers == valid_keys, f"{entry['id']}: markers {markers} != keys {valid_keys}"

        done_evt = dict(payload["done"])
        done_evt["message_id"] = str(
            deterministic_uuid(f"starter_msg:{entry['id']}", DEMO_SEED_NAMESPACE)
        )
        done_evt["citations"] = resolved_citations
        done_evt["is_cached_demo"] = True
        done_validator.validate(done_evt)

        if entry["id"] == "unanswerable_trap":
            assert done_evt["abstained"] is True
            assert done_evt["confidence"] == "not_found"
            assert not resolved_citations
        elif entry["id"] == "multi_doc_conflict":
            assert done_evt["conflict_status"] == "update_detected"
            assert done_evt["cross_checked_doc_count"] >= 2


def test_golden_eval_dataset_has_35_plus_cases_and_ab_runs() -> None:
    golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    assert "static" in golden["fixture_notice"].lower()
    cases = golden["cases"]
    assert len(cases) >= 35
    categories = {c["category"] for c in cases}
    assert categories == {
        "single_doc",
        "multi_doc_cross_check",
        "scanned_table",
        "unanswerable",
    }
    case_codes = [c["case_code"] for c in cases]
    assert len(case_codes) == len(set(case_codes))
    for case in cases:
        if case["category"] == "unanswerable":
            assert case["should_abstain"] is True
        else:
            assert case["should_abstain"] is False
            assert len(case["expected_sources"]) >= 1

    runs = golden["runs"]
    modes = {r["pipeline_mode"] for r in runs}
    assert modes == {"basic_baseline", "provena"}
    for run in runs:
        assert run["total_cases"] == len(cases)
        assert run["completed_cases"] == len(cases)
        assert len(run["results"]) == len(cases)
        assert {res["case_code"] for res in run["results"]} == set(case_codes)
        assert run["avg_inference_latency_ms"] is not None
        assert run["avg_pacing_delay_ms"] is not None
        assert run["avg_inference_latency_ms"] != run["avg_pacing_delay_ms"]


@pytest.mark.unit
@pytest.mark.parametrize("backend_value", ["s3", "S3", "gcs"])
def test_resolve_storage_refuses_silent_local_fallback_when_settings_missing(
    monkeypatch: pytest.MonkeyPatch,
    backend_value: str,
) -> None:
    monkeypatch.setenv("STORAGE_BACKEND", backend_value)
    dummy_engine: Any = object()
    with pytest.raises(ValueError, match="STORAGE_BACKEND"):
        _resolve_engine_and_storage(settings=None, engine=dummy_engine, storage=None)


@pytest.mark.unit
def test_resolve_storage_defaults_to_local_when_unset(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.delenv("STORAGE_BACKEND", raising=False)
    monkeypatch.setenv("LOCAL_STORAGE_PATH", str(tmp_path))
    dummy_engine: Any = object()
    resolved_engine, owns_engine, resolved_storage = _resolve_engine_and_storage(
        settings=None,
        engine=dummy_engine,
        storage=None,
    )
    assert resolved_engine is dummy_engine
    assert owns_engine is False
    assert resolved_storage.__class__.__name__ == "LocalObjectStorage"
