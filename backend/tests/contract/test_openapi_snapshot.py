from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from scripts.export_openapi import DEFAULT_OUTPUT_PATH, render_openapi_snapshot

pytestmark = pytest.mark.contract

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
_EXPORT_SCRIPT = _BACKEND_ROOT / "scripts" / "export_openapi.py"
_SECRET_AND_DSN_PATTERN = re.compile(
    r"AIza[0-9A-Za-z\-_]{10,}"
    r"|sk-proj-[0-9A-Za-z\-_]{10,}"
    r"|sk-or-[0-9A-Za-z\-_]{10,}"
    r"|sk-ant-[0-9A-Za-z\-_]{10,}"
    r"|gsk_[0-9A-Za-z\-_]{10,}"
    r"|jina_[0-9A-Za-z\-_]{10,}"
    r"|cfut_[0-9A-Za-z\-_]{10,}"
    r"|postgres(?:ql)?(?:\+[a-z0-9_]+)?://[^/\s\"']+:"
    r"|rediss?://[^/\s\"']*:"
)
_NON_JSON_STREAM_OR_BINARY_OPS: frozenset[tuple[str, str]] = frozenset(
    {
        ("/api/v1/workspaces/{workspace_id}/documents/events", "get"),
        ("/api/v1/documents/{document_id}/original", "get"),
        ("/api/v1/assets/{asset_id}", "get"),
        ("/api/v1/conversations/{conversation_id}/query", "post"),
        ("/api/v1/messages/{message_id}/export", "post"),
        ("/api/v1/conversations/{conversation_id}/export", "post"),
        ("/api/v1/eval/datasets/{dataset_id}/export", "get"),
    }
)


def _strip_provena_env() -> dict[str, str]:
    clean: dict[str, str] = {}
    for key, value in os.environ.items():
        if key.startswith(
            (
                "DATABASE_URL",
                "TEST_DATABASE_URL",
                "DB_",
                "BYOK_",
                "ASSET_URL_",
                "S3_",
                "SYSTEM_",
                "STORAGE_",
                "UPLOAD_",
                "AUTH_",
                "COOKIE_",
                "TURNSTILE_",
                "PUBLIC_",
                "INTERNAL_",
                "REDIS_",
                "JOB_RUNNER_",
                "WEB_CONCURRENCY",
                "APP_ENV",
            )
        ):
            continue
        clean[key] = value
    return clean


def _get_json_success_schema(operation: dict[str, Any]) -> dict[str, Any] | None:
    responses = operation.get("responses", {})
    for code in ("200", "201", "202"):
        resp = responses.get(code)
        if not isinstance(resp, dict):
            continue
        content = resp.get("content", {})
        app_json = content.get("application/json")
        if isinstance(app_json, dict) and isinstance(app_json.get("schema"), dict):
            return app_json["schema"]
    return None


def _is_bare_untyped_object(schema: dict[str, Any]) -> bool:
    if not schema:
        return True
    if "$ref" in schema:
        return False
    return (
        schema.get("type") == "object"
        and "properties" not in schema
        and schema.get("additionalProperties") is True
    )


def test_openapi_snapshot_matches_live_app_deterministically() -> None:
    assert DEFAULT_OUTPUT_PATH.is_file()
    raw_bytes = DEFAULT_OUTPUT_PATH.read_bytes()
    assert not raw_bytes.startswith(b"\xef\xbb\xbf")
    assert b"\r" not in raw_bytes

    snapshot_text = raw_bytes.decode("utf-8")
    assert snapshot_text == render_openapi_snapshot()

    snapshot = json.loads(snapshot_text)
    assert snapshot["openapi"] == "3.1.0"
    assert snapshot["info"]["title"] == "Provena API"
    assert snapshot["info"]["version"] != "0.0.0-placeholder"
    assert "x-provena-snapshot-status" not in snapshot

    proc = subprocess.run(  # noqa: S603
        [sys.executable, str(_EXPORT_SCRIPT), "--check"],
        cwd=str(_BACKEND_ROOT),
        env=_strip_provena_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"


def test_openapi_snapshot_typed_routes_invariants_and_hygiene() -> None:
    raw_text = DEFAULT_OUTPUT_PATH.read_text(encoding="utf-8")
    assert _SECRET_AND_DSN_PATTERN.search(raw_text) is None

    snapshot = json.loads(raw_text)
    paths: dict[str, dict[str, Any]] = snapshot["paths"]
    components: dict[str, Any] = snapshot["components"]["schemas"]

    assert len(paths) == 57
    ops: list[tuple[str, str, dict[str, Any]]] = []
    op_ids: list[str] = []
    for path, methods in paths.items():
        assert path.startswith("/api/v1/"), f"Unexpected non-/api/v1 path: {path}"
        for method, op in methods.items():
            ops.append((path, method, op))
            op_id = op.get("operationId")
            assert isinstance(op_id, str)
            assert op_id
            op_ids.append(op_id)

    assert len(ops) == 66
    assert len(op_ids) == len(set(op_ids)), "Duplicate operationId detected in OpenAPI snapshot"

    # Zero 302 redirects advertised on authenticated JSON URL-minting routes.
    for mint_path in (
        "/api/v1/documents/{document_id}/original-url",
        "/api/v1/assets/{asset_id}/url",
    ):
        responses = paths[mint_path]["get"]["responses"]
        assert "200" in responses
        assert "302" not in responses
        assert "307" not in responses

    # Lock Option B concrete $ref Pydantic schemas for /providers/catalog and /eval/compare.
    catalog_schema = _get_json_success_schema(paths["/api/v1/providers/catalog"]["get"])
    assert catalog_schema == {"$ref": "#/components/schemas/ProviderCatalogResponse"}
    catalog_def = components["ProviderCatalogResponse"]
    assert set(catalog_def["required"]) == {
        "providers",
        "models",
        "embedding_profiles",
        "supported_indexed_embedding_dims",
        "pricing_summary",
    }

    compare_schema = _get_json_success_schema(paths["/api/v1/eval/compare"]["get"])
    assert compare_schema == {"$ref": "#/components/schemas/EvalCompareResponse"}
    compare_def = components["EvalCompareResponse"]
    assert set(compare_def["required"]) == {"baseline", "candidate", "deltas", "by_category"}
    assert (
        compare_def["properties"]["baseline"]["$ref"]
        == "#/components/schemas/EvalCompareRunSideResponse"
    )
    assert (
        compare_def["properties"]["candidate"]["$ref"]
        == "#/components/schemas/EvalCompareRunSideResponse"
    )
    assert (
        compare_def["properties"]["deltas"]["$ref"]
        == "#/components/schemas/EvalCompareDeltasResponse"
    )

    # All 59 REST JSON operations must expose concrete non-empty typed schemas.
    json_ops = [
        (path, method, op)
        for path, method, op in ops
        if (path, method) not in _NON_JSON_STREAM_OR_BINARY_OPS
    ]
    assert len(json_ops) == 59
    for path, method, op in json_ops:
        success_schema = _get_json_success_schema(op)
        assert success_schema is not None, (
            f"Missing JSON success schema for {method.upper()} {path}"
        )
        assert not _is_bare_untyped_object(success_schema), (
            f"Untyped bare object schema for {method.upper()} {path}: {success_schema}"
        )
