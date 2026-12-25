"""Offline + optional live /models catalog verification CLI.

Reads catalog paths, SUPPORTED_INDEXED_EMBEDDING_DIMS, and SYSTEM_* keys directly
from os.environ so it executes cleanly in P04 before .env or BYOK_KEK_KEYS exist.

Exit semantics:
  - Offline catalog gate failure: ALWAYS exit 1.
  - Configured provider key live check failure: ALWAYS exit 1.
  - Keyless providers: WARN and exit 0 without --strict; exit 1 with --strict
    for enabled default_routing providers.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

import httpx

from provena.core.config import (
    DEFAULT_INDEXED_EMBEDDING_DIMS,
    ProviderConfig,
    load_provider_catalog,
    resolve_backend_path,
    validate_catalog_offline,
)
from provena.core.errors import ProvenaError
from provena.core.http_client import create_ssrf_safe_client
from provena.core.logging import redact_text, registered_secret

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

CheckStatus = Literal["ok", "warn", "fail", "skip"]
HTTP_OK = 200
MAX_MODEL_LIST_PAGES = 10
OPENROUTER_EMBEDDINGS_MODELS_PATH = "/embeddings/models"


@dataclass(frozen=True)
class ProviderCheckResult:
    provider_id: str
    status: CheckStatus
    message: str
    checked_models: list[str] = field(default_factory=list)
    missing_models: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class VerificationReport:
    offline_errors: list[str]
    provider_results: list[ProviderCheckResult]
    exit_code: int


def _parse_dims(env: Mapping[str, str]) -> tuple[int, ...]:
    raw = env.get("SUPPORTED_INDEXED_EMBEDDING_DIMS")
    if not raw:
        return DEFAULT_INDEXED_EMBEDDING_DIMS
    parsed = json.loads(raw)
    if not isinstance(parsed, list) or not all(
        isinstance(item, int) and not isinstance(item, bool) for item in parsed
    ):
        msg = "SUPPORTED_INDEXED_EMBEDDING_DIMS must be a JSON array of integers."
        raise ValueError(msg)
    return tuple(parsed)


def _build_auth_headers(provider: ProviderConfig, api_key: str) -> dict[str, str]:
    if provider.auth_header_mode == "x_goog_api_key":
        return {"x-goog-api-key": api_key}
    if provider.auth_header_mode == "x_api_key_anthropic":
        return {"x-api-key": api_key, "anthropic-version": "2023-06-01"}
    return {"Authorization": f"Bearer {api_key}"}


def _extract_model_ids(payload: Any) -> set[str]:
    found: set[str] = set()
    if not isinstance(payload, dict):
        return found
    for key in ("data", "models", "result"):
        items = payload.get(key)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            for id_field in ("id", "name"):
                raw_id = item.get(id_field)
                if isinstance(raw_id, str) and raw_id:
                    found.add(raw_id)
                    if raw_id.startswith("models/"):
                        found.add(raw_id.removeprefix("models/"))
    return found


def _evaluate_models_response(
    provider_id: str,
    returned: set[str],
    expected_models: list[str],
) -> ProviderCheckResult:
    missing = [mid for mid in expected_models if returned and mid not in returned]
    if missing:
        return ProviderCheckResult(
            provider_id=provider_id,
            status="fail",
            message=f"{provider_id}: catalog models missing live: {', '.join(missing)}.",
            checked_models=expected_models,
            missing_models=missing,
        )
    return ProviderCheckResult(
        provider_id=provider_id,
        status="ok",
        message=f"{provider_id}: live check OK ({len(expected_models)} catalog model(s)).",
        checked_models=expected_models,
    )


async def _fetch_model_ids_paginated(
    client: httpx.AsyncClient,
    provider_id: str,
    url: str,
    headers: dict[str, str],
) -> set[str] | ProviderCheckResult:
    """Fetch model IDs from an endpoint, following Gemini-style nextPageToken pagination."""
    found: set[str] = set()
    page_token: str | None = None
    seen_tokens: set[str] = set()

    for _ in range(MAX_MODEL_LIST_PAGES):
        request_url = (
            str(httpx.URL(url).copy_merge_params({"pageToken": page_token}))
            if page_token is not None
            else url
        )
        response = await client.get(request_url, headers=headers)
        if response.status_code != HTTP_OK:
            safe_body = redact_text(response.text[:300])
            return ProviderCheckResult(
                provider_id=provider_id,
                status="fail",
                message=(
                    f"{provider_id}: live check failed with HTTP {response.status_code} "
                    f"({safe_body})."
                ),
            )
        try:
            payload = response.json()
        except ValueError as exc:
            return ProviderCheckResult(
                provider_id=provider_id,
                status="fail",
                message=f"{provider_id}: invalid JSON response ({redact_text(str(exc))}).",
            )
        found.update(_extract_model_ids(payload))
        next_token = payload.get("nextPageToken") if isinstance(payload, dict) else None
        if not isinstance(next_token, str) or not next_token or next_token in seen_tokens:
            break
        seen_tokens.add(next_token)
        page_token = next_token

    return found


async def _probe_provider(  # noqa: PLR0913
    client: httpx.AsyncClient,
    provider: ProviderConfig,
    api_key: str,
    account_id: str | None,
    expected_models: list[str],
    *,
    extra_models_paths: Sequence[str] = (),
) -> ProviderCheckResult:
    if not provider.base_url or not provider.models_path:
        return ProviderCheckResult(
            provider_id=provider.id,
            status="skip",
            message=f"{provider.id}: no live models endpoint configured in catalog.",
        )

    base_url = provider.base_url.rstrip("/")
    paths = [provider.models_path, *extra_models_paths]
    resolved_urls: list[str] = []
    for raw_path in paths:
        path = raw_path
        if "{account_id}" in path:
            if not account_id:
                return ProviderCheckResult(
                    provider_id=provider.id,
                    status="fail",
                    message=f"{provider.id}: missing required account ID env var.",
                )
            path = path.replace("{account_id}", account_id)
        resolved_urls.append(base_url + "/" + path.lstrip("/"))

    headers = _build_auth_headers(provider, api_key)
    returned_ids: set[str] = set()

    with registered_secret(api_key):
        try:
            for url in resolved_urls:
                fetched = await _fetch_model_ids_paginated(client, provider.id, url, headers)
                if isinstance(fetched, ProviderCheckResult):
                    return fetched
                returned_ids.update(fetched)
        except (httpx.HTTPError, ProvenaError) as exc:
            safe_err = redact_text(str(exc))
            return ProviderCheckResult(
                provider_id=provider.id,
                status="fail",
                message=f"{provider.id}: live check error ({safe_err}).",
            )
        return _evaluate_models_response(provider.id, returned_ids, expected_models)


def _extra_models_paths_for_provider(
    provider: ProviderConfig,
    catalog: Any,
) -> tuple[str, ...]:
    if provider.id == "openrouter" and any(
        m.provider_id == provider.id and m.enabled and m.model_kind == "embedding"
        for m in catalog.models
    ):
        return (OPENROUTER_EMBEDDINGS_MODELS_PATH,)
    return ()


async def run_verification(  # noqa: PLR0913
    *,
    env: Mapping[str, str] | None = None,
    catalog_path: str | Path | None = None,
    pricing_path: str | Path | None = None,
    strict: bool = False,
    timeout: float = 10.0,  # noqa: ASYNC109
    transport: httpx.AsyncBaseTransport | None = None,
) -> VerificationReport:
    """Run offline catalog gate plus optional live /models checks for configured keys."""
    effective_env = os.environ if env is None else env
    cat_path = resolve_backend_path(
        catalog_path or effective_env.get("PROVIDER_CATALOG_PATH", "config/provider_catalog.json")
    )
    price_path = resolve_backend_path(
        pricing_path or effective_env.get("PRICING_CATALOG_PATH", "config/pricing_catalog.json")
    )

    try:
        supported_dims = _parse_dims(effective_env)
        provider_raw = json.loads(cat_path.read_text(encoding="utf-8"))
        pricing_raw = json.loads(price_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return VerificationReport(
            offline_errors=[redact_text(str(exc))],
            provider_results=[],
            exit_code=1,
        )

    offline_errors = validate_catalog_offline(provider_raw, pricing_raw, supported_dims)
    if offline_errors:
        return VerificationReport(
            offline_errors=offline_errors,
            provider_results=[],
            exit_code=1,
        )

    catalog = load_provider_catalog(
        cat_path,
        pricing_path=price_path,
        supported_indexed_embedding_dims=supported_dims,
    )
    default_routing_providers = {
        ref.provider_id for ref in catalog.default_routing.values() if ref is not None
    }
    models_by_provider: dict[str, list[str]] = {}
    for model in catalog.models:
        if model.enabled:
            models_by_provider.setdefault(model.provider_id, []).append(model.model_id)

    results: list[ProviderCheckResult] = []
    any_fail = False
    strict_missing_default = False

    async with create_ssrf_safe_client(
        allow_private=False,
        allow_http=False,
        connect_timeout=min(timeout, 10.0),
        read_timeout=timeout,
        transport=transport,
    ) as client:
        for provider in catalog.providers:
            if not provider.supports_system_key or not provider.auth_env_var:
                continue
            api_key = effective_env.get(provider.auth_env_var, "").strip()
            account_id = (
                effective_env.get(provider.account_id_env_var, "").strip()
                if provider.account_id_env_var
                else None
            )
            if not api_key:
                is_default = provider.id in default_routing_providers
                if strict and is_default:
                    strict_missing_default = True
                results.append(
                    ProviderCheckResult(
                        provider_id=provider.id,
                        status="warn",
                        message=(
                            f"{provider.id}: API key ({provider.auth_env_var}) not configured; "
                            "skipping live check."
                        ),
                    )
                )
                continue

            res = await _probe_provider(
                client,
                provider,
                api_key,
                account_id or None,
                models_by_provider.get(provider.id, []),
                extra_models_paths=_extra_models_paths_for_provider(provider, catalog),
            )
            results.append(res)
            if res.status == "fail":
                any_fail = True

    exit_code = 1 if (any_fail or strict_missing_default) else 0
    return VerificationReport(
        offline_errors=[],
        provider_results=results,
        exit_code=exit_code,
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Validate Provena externalized catalogs offline and optionally probe /models."
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Fail (exit 1) if any enabled default_routing provider lacks live verification.",
    )
    parser.add_argument("--catalog-path", default=None, help="Override PROVIDER_CATALOG_PATH.")
    parser.add_argument("--pricing-path", default=None, help="Override PRICING_CATALOG_PATH.")
    parser.add_argument("--timeout", type=float, default=10.0, help="HTTP timeout in seconds.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    report = asyncio.run(
        run_verification(
            catalog_path=args.catalog_path,
            pricing_path=args.pricing_path,
            strict=args.strict,
            timeout=args.timeout,
        )
    )
    if report.offline_errors:
        print("FAIL: Offline catalog gate failed:", file=sys.stderr)
        for err in report.offline_errors:
            print(f"  - {err}", file=sys.stderr)
        return report.exit_code

    print("OK: Offline catalog gate passed.")
    for item in report.provider_results:
        print(f"{item.status.upper()}: {item.message}")
    if args.strict and report.exit_code != 0:
        print(
            "FAIL: --strict requires live verification for all default_routing providers.",
            file=sys.stderr,
        )
    return report.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
