"""Deterministic OpenAPI 3.1 snapshot exporter and drift checker.

Constructs ``create_app(settings=...)`` with safe offline non-secret dummy defaults
so ``uv run python scripts/export_openapi.py --check`` runs deterministically in
any clean keyless shell or CI runner without requiring ``.env`` or a database.
"""

from __future__ import annotations

import argparse
import base64
import difflib
import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from provena.core.config import Settings
from provena.main import create_app

if TYPE_CHECKING:
    from collections.abc import Sequence

DEFAULT_OUTPUT_PATH: Path = (
    Path(__file__).resolve().parents[2] / "contracts" / "openapi.snapshot.json"
)
_DUMMY_KEK_B64 = base64.b64encode(b"\x00" * 32).decode("ascii")
_DUMMY_DSN = "postgresql+asyncpg://openapi-export-only@127.0.0.1:5432/openapi"
_MAX_DIFF_PREVIEW_LINES = 80


def build_offline_openapi_settings() -> Settings:
    """Build deterministic non-secret dummy Settings for offline OpenAPI export."""
    return Settings(
        APP_ENV="test",
        PUBLIC_FRONTEND_ORIGIN="http://localhost:3000",
        PUBLIC_BACKEND_ORIGIN="http://localhost:8000",
        DATABASE_URL=_DUMMY_DSN,
        DATABASE_URL_DIRECT=_DUMMY_DSN,
        DB_POOL_MODE="direct",
        DB_SSL_MODE="disable",
        STORAGE_BACKEND="local",
        LOCAL_STORAGE_PATH="data/storage",
        ASSET_URL_SIGNING_KEY="openapi-export-dummy-asset-key-00",
        UPLOAD_STRATEGY="direct_backend",
        AUTH_TRANSPORT="cookie",
        COOKIE_SECURE=False,
        BYOK_KEK_KEYS=json.dumps({"v1": _DUMMY_KEK_B64}),
        BYOK_ACTIVE_KEK_VERSION="v1",
        BYOK_FINGERPRINT_KEY="openapi-export-dummy-fingerprint0",
        ALLOW_PRIVATE_CUSTOM_ENDPOINTS=False,
        ALLOW_HTTP_CUSTOM_ENDPOINTS=False,
        JOB_RUNNER_MODE="inprocess_db",
        WEB_CONCURRENCY=1,
        TURNSTILE_MODE="off",
    )


def render_openapi_snapshot() -> str:
    """Return canonical deterministic OpenAPI 3.1 JSON (sorted keys, UTF-8, LF)."""
    app = create_app(settings=build_offline_openapi_settings(), start_job_runner=False)
    schema = app.openapi()
    return json.dumps(schema, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export or verify contracts/openapi.snapshot.json deterministically."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help="Destination path for the OpenAPI JSON snapshot.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify the snapshot matches live create_app().openapi() without writing.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    output_path: Path = args.output
    expected_text = render_openapi_snapshot()
    expected_bytes = expected_text.encode("utf-8")

    if args.check:
        if not output_path.is_file():
            print(f"ERROR: OpenAPI snapshot missing at {output_path}", file=sys.stderr)
            return 1
        actual_bytes = output_path.read_bytes()
        if actual_bytes == expected_bytes:
            print(f"OK: OpenAPI snapshot matches live schema ({output_path}).")
            return 0
        actual_text = actual_bytes.decode("utf-8", errors="replace")
        diff_lines = list(
            difflib.unified_diff(
                actual_text.splitlines(),
                expected_text.splitlines(),
                fromfile=str(output_path),
                tofile="live:create_app().openapi()",
                lineterm="",
            )
        )
        preview = "\n".join(diff_lines[:_MAX_DIFF_PREVIEW_LINES])
        print(
            f"ERROR: OpenAPI snapshot drift detected ({output_path}).\n{preview}",
            file=sys.stderr,
        )
        if len(diff_lines) > _MAX_DIFF_PREVIEW_LINES:
            print(
                f"... ({len(diff_lines) - _MAX_DIFF_PREVIEW_LINES} more diff lines)",
                file=sys.stderr,
            )
        return 1

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(expected_text)
    print(f"OK: Wrote deterministic OpenAPI snapshot to {output_path}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
