from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from provena.api.deps import (
    ByokKeyringDep,
    CatalogServiceDep,
    CsrfCheckDep,
    DbSessionDep,
    PrincipalDep,
    SettingsDep,
)
from provena.core.config import (
    EmbeddingProfileConfig,
    ModelConfig,
    ModelRate,
    PrivacyTier,
    VisionPageRate,
)
from provena.providers.credentials import (
    CooldownEntry,
    CredentialCard,
    FallbackGroup,
    FallbackGroupEntry,
    FallbackItemInput,
    ProbeResult,
    ProviderUsageRow,
    RoutingAssignmentInput,
    RoutingEntry,
    UsageTotals,
    UsageWindow,
    delete_credential,
    get_provider_settings,
    get_provider_usage,
    owner_from_principal,
    probe_provider_connection,
    update_fallback_order,
    update_routing,
    upsert_credential,
)

router = APIRouter(prefix="/providers", tags=["providers"])

RoutingRole = Literal[
    "vision_parser",
    "fast_router",
    "final_synthesizer",
    "embedding",
    "reranker",
    "eval_judge",
]
FallbackRoleGroup = Literal["llm", "vision", "embedding", "reranker"]


class CredentialUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    api_key: SecretStr | None = None
    custom_base_url: str | None = None
    is_active: bool = True
    data_collection_deny: bool = False


class CredentialDeleteResponse(BaseModel):
    deleted: bool
    provider_id: str


class TestConnectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    api_key: SecretStr | None = None
    custom_base_url: str | None = None


class CredentialCardResponse(BaseModel):
    provider_id: str
    display_name: str
    has_key: bool
    masked_preview: str | None
    key_last4: str | None
    custom_base_url: str | None
    is_active: bool
    data_collection_deny: bool
    supports_data_collection_deny: bool
    requires_custom_base_url: bool
    has_system_key: bool
    privacy_tier: str
    privacy_notice: str
    last_test_status: str | None
    last_test_latency_ms: int | None
    last_test_error: str | None
    last_tested_at: datetime | None


class ProbeResponse(BaseModel):
    ok: bool
    latency_ms: int
    error_code: str | None = None
    error_message: str | None = None


class RoutingEntryResponse(BaseModel):
    provider_id: str
    model_id: str
    is_override: bool


class RoutingAssignmentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: RoutingRole
    provider_id: str | None = None
    model_id: str | None = None


class RoutingUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assignments: list[RoutingAssignmentBody] = Field(min_length=1)


class RoutingUpdateResponse(BaseModel):
    routing_matrix: dict[str, RoutingEntryResponse | None]
    reindex_required: bool
    affected_workspace_ids: list[UUID]


class FallbackItemBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_id: str
    model_id: str
    priority_order: int = Field(ge=0)
    is_enabled: bool = True


class FallbackOrderUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role_group: FallbackRoleGroup
    items: list[FallbackItemBody]


class FallbackItemResponse(BaseModel):
    provider_id: str
    model_id: str
    priority_order: int
    is_enabled: bool


class FallbackGroupResponse(BaseModel):
    role_group: str
    is_override: bool
    items: list[FallbackItemResponse]


class CooldownResponse(BaseModel):
    provider_id: str
    model_id: str
    scope_key: str
    failure_count: int
    cooldown_until: datetime | None
    last_error_code: str | None


class ProviderSettingsResponse(BaseModel):
    credentials: list[CredentialCardResponse]
    routing_matrix: dict[str, RoutingEntryResponse | None]
    fallback_priorities: list[FallbackGroupResponse]
    cooldowns: list[CooldownResponse]


class UsageTotalsResponse(BaseModel):
    requests: int
    input_tokens: int
    output_tokens: int
    failover_count: int
    estimated_cost_usd: float


class ProviderUsageRowResponse(BaseModel):
    provider_id: str
    requests: int
    input_tokens: int
    output_tokens: int
    failover_count: int
    rate_limited_count: int
    error_count: int
    estimated_cost_usd: float


class UsageResponse(BaseModel):
    window: UsageWindow
    totals: UsageTotalsResponse
    by_provider: list[ProviderUsageRowResponse]


class PublicProviderResponse(BaseModel):
    id: str
    display_name: str
    adapter_kind: str
    base_url: str | None
    supports_byok: bool
    supports_system_key: bool
    has_system_key: bool
    supports_data_collection_deny: bool
    requires_custom_base_url: bool
    privacy_tier: PrivacyTier
    privacy_notice: str


class PricingSummaryResponse(BaseModel):
    currency: str
    snapshot_date: date
    model_rates: dict[str, ModelRate]
    vision_page_rates: dict[str, VisionPageRate]


class ProviderCatalogResponse(BaseModel):
    providers: list[PublicProviderResponse]
    models: list[ModelConfig]
    embedding_profiles: list[EmbeddingProfileConfig]
    supported_indexed_embedding_dims: list[int]
    pricing_summary: PricingSummaryResponse


def _to_card_response(card: CredentialCard) -> CredentialCardResponse:
    return CredentialCardResponse(**card.__dict__)


def _to_probe_response(res: ProbeResult) -> ProbeResponse:
    return ProbeResponse(**res.__dict__)


def _to_matrix_response(
    matrix: dict[str, RoutingEntry | None],
) -> dict[str, RoutingEntryResponse | None]:
    return {
        role: RoutingEntryResponse(**entry.__dict__) if entry is not None else None
        for role, entry in matrix.items()
    }


def _to_fallback_group_response(group: FallbackGroup) -> FallbackGroupResponse:
    return FallbackGroupResponse(
        role_group=group.role_group,
        is_override=group.is_override,
        items=[_to_fallback_item_response(item) for item in group.items],
    )


def _to_fallback_item_response(item: FallbackGroupEntry) -> FallbackItemResponse:
    return FallbackItemResponse(**item.__dict__)


def _to_cooldown_response(cd: CooldownEntry) -> CooldownResponse:
    return CooldownResponse(**cd.__dict__)


def _to_usage_totals_response(totals: UsageTotals) -> UsageTotalsResponse:
    return UsageTotalsResponse(**totals.__dict__)


def _to_usage_row_response(row: ProviderUsageRow) -> ProviderUsageRowResponse:
    return ProviderUsageRowResponse(**row.__dict__)


@router.get("/catalog", response_model=ProviderCatalogResponse)
async def read_provider_catalog(catalog: CatalogServiceDep) -> ProviderCatalogResponse:
    return ProviderCatalogResponse.model_validate(catalog.to_public_payload())


@router.get("/settings", response_model=ProviderSettingsResponse)
async def read_provider_settings(
    db: DbSessionDep,
    principal: PrincipalDep,
    catalog: CatalogServiceDep,
) -> ProviderSettingsResponse:
    owner = owner_from_principal(principal)
    view = await get_provider_settings(db, owner=owner, catalog=catalog)
    return ProviderSettingsResponse(
        credentials=[_to_card_response(c) for c in view.credentials],
        routing_matrix=_to_matrix_response(view.routing_matrix),
        fallback_priorities=[_to_fallback_group_response(g) for g in view.fallback_priorities],
        cooldowns=[_to_cooldown_response(cd) for cd in view.cooldowns],
    )


@router.put("/routing", response_model=RoutingUpdateResponse)
async def put_routing_matrix(
    payload: RoutingUpdateRequest,
    db: DbSessionDep,
    principal: PrincipalDep,
    catalog: CatalogServiceDep,
    _csrf: CsrfCheckDep,
) -> RoutingUpdateResponse:
    owner = owner_from_principal(principal)
    result = await update_routing(
        db,
        owner=owner,
        assignments=[
            RoutingAssignmentInput(
                role=item.role,
                provider_id=item.provider_id,
                model_id=item.model_id,
            )
            for item in payload.assignments
        ],
        catalog=catalog,
    )
    return RoutingUpdateResponse(
        routing_matrix=_to_matrix_response(result.routing_matrix),
        reindex_required=result.reindex_required,
        affected_workspace_ids=result.affected_workspace_ids,
    )


@router.put("/fallback-order", response_model=FallbackGroupResponse)
async def put_fallback_order(
    payload: FallbackOrderUpdateRequest,
    db: DbSessionDep,
    principal: PrincipalDep,
    catalog: CatalogServiceDep,
    _csrf: CsrfCheckDep,
) -> FallbackGroupResponse:
    owner = owner_from_principal(principal)
    group = await update_fallback_order(
        db,
        owner=owner,
        role_group=payload.role_group,
        items=[
            FallbackItemInput(
                provider_id=item.provider_id,
                model_id=item.model_id,
                priority_order=item.priority_order,
                is_enabled=item.is_enabled,
            )
            for item in payload.items
        ],
        catalog=catalog,
    )
    return _to_fallback_group_response(group)


@router.get("/usage", response_model=UsageResponse)
async def read_provider_usage(
    db: DbSessionDep,
    principal: PrincipalDep,
    window: Annotated[UsageWindow, Query()] = "7d",
    from_ts: Annotated[datetime | None, Query(alias="from")] = None,
    to_ts: Annotated[datetime | None, Query(alias="to")] = None,
) -> UsageResponse:
    owner = owner_from_principal(principal)
    view = await get_provider_usage(
        db,
        owner=owner,
        window=window,
        from_ts=from_ts,
        to_ts=to_ts,
    )
    return UsageResponse(
        window=view.window,
        totals=_to_usage_totals_response(view.totals),
        by_provider=[_to_usage_row_response(r) for r in view.by_provider],
    )


@router.put("/{provider_id}/credential", response_model=CredentialCardResponse)
async def put_provider_credential(  # noqa: PLR0913, PLR0917 — FastAPI DI parameters
    provider_id: str,
    payload: CredentialUpsertRequest,
    db: DbSessionDep,
    settings: SettingsDep,
    principal: PrincipalDep,
    catalog: CatalogServiceDep,
    keyring: ByokKeyringDep,
    _csrf: CsrfCheckDep,
) -> CredentialCardResponse:
    owner = owner_from_principal(principal)
    raw_key = payload.api_key.get_secret_value() if payload.api_key is not None else None
    try:
        card = await upsert_credential(
            db,
            owner=owner,
            provider_id=provider_id,
            api_key=raw_key,
            custom_base_url=payload.custom_base_url,
            is_active=payload.is_active,
            data_collection_deny=payload.data_collection_deny,
            catalog=catalog,
            keyring=keyring,
            settings=settings,
        )
    finally:
        raw_key = None
    return _to_card_response(card)


@router.delete("/{provider_id}/credential", response_model=CredentialDeleteResponse)
async def remove_provider_credential(
    provider_id: str,
    db: DbSessionDep,
    principal: PrincipalDep,
    catalog: CatalogServiceDep,
    _csrf: CsrfCheckDep,
) -> CredentialDeleteResponse:
    owner = owner_from_principal(principal)
    await delete_credential(db, owner=owner, provider_id=provider_id, catalog=catalog)
    return CredentialDeleteResponse(deleted=True, provider_id=provider_id)


@router.post("/{provider_id}/test", response_model=ProbeResponse)
async def post_test_provider(  # noqa: PLR0913, PLR0917 — FastAPI DI parameters
    provider_id: str,
    db: DbSessionDep,
    settings: SettingsDep,
    principal: PrincipalDep,
    catalog: CatalogServiceDep,
    keyring: ByokKeyringDep,
    _csrf: CsrfCheckDep,
    payload: TestConnectionRequest | None = None,
) -> ProbeResponse:
    owner = owner_from_principal(principal)
    raw_key = (
        payload.api_key.get_secret_value()
        if payload is not None and payload.api_key is not None
        else None
    )
    custom_url = payload.custom_base_url if payload is not None else None
    try:
        result = await probe_provider_connection(
            db,
            owner=owner,
            provider_id=provider_id,
            api_key=raw_key,
            custom_base_url=custom_url,
            catalog=catalog,
            keyring=keyring,
            settings=settings,
        )
    finally:
        raw_key = None
    return _to_probe_response(result)
