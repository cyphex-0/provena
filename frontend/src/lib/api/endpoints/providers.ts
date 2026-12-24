import { apiRequest } from "../client";
import type { components, paths } from "../generated/schema";

export type ProviderCatalogResponse = components["schemas"]["ProviderCatalogResponse"];
export type ProviderSettingsResponse = components["schemas"]["ProviderSettingsResponse"];
export type CredentialUpsertRequest = components["schemas"]["CredentialUpsertRequest"];
export type CredentialCardResponse = components["schemas"]["CredentialCardResponse"];
export type CredentialDeleteResponse = components["schemas"]["CredentialDeleteResponse"];
export type TestConnectionRequest = components["schemas"]["TestConnectionRequest"];
export type ProbeResponse = components["schemas"]["ProbeResponse"];
export type RoutingUpdateRequest = components["schemas"]["RoutingUpdateRequest"];
export type RoutingUpdateResponse = components["schemas"]["RoutingUpdateResponse"];
export type FallbackOrderUpdateRequest = components["schemas"]["FallbackOrderUpdateRequest"];
export type FallbackGroupResponse = components["schemas"]["FallbackGroupResponse"];
export type ProviderUsageQuery = paths["/api/v1/providers/usage"]["get"]["parameters"]["query"];
export type UsageResponse = components["schemas"]["UsageResponse"];

export function getProviderCatalog(signal?: AbortSignal): Promise<ProviderCatalogResponse> {
  return apiRequest<ProviderCatalogResponse>("/api/v1/providers/catalog", {
    method: "GET",
    signal,
  });
}

export function getProviderSettings(signal?: AbortSignal): Promise<ProviderSettingsResponse> {
  return apiRequest<ProviderSettingsResponse>("/api/v1/providers/settings", {
    method: "GET",
    signal,
  });
}

export function putProviderCredential(
  providerId: string,
  payload: CredentialUpsertRequest,
  signal?: AbortSignal,
): Promise<CredentialCardResponse> {
  return apiRequest<CredentialCardResponse>(
    `/api/v1/providers/${encodeURIComponent(providerId)}/credential`,
    { method: "PUT", body: payload, signal },
  );
}

export function deleteProviderCredential(
  providerId: string,
  signal?: AbortSignal,
): Promise<CredentialDeleteResponse> {
  return apiRequest<CredentialDeleteResponse>(
    `/api/v1/providers/${encodeURIComponent(providerId)}/credential`,
    { method: "DELETE", signal },
  );
}

export function testProviderConnection(
  providerId: string,
  payload?: TestConnectionRequest,
  signal?: AbortSignal,
): Promise<ProbeResponse> {
  return apiRequest<ProbeResponse>(`/api/v1/providers/${encodeURIComponent(providerId)}/test`, {
    method: "POST",
    body: payload ?? null,
    signal,
  });
}

export function putRoutingMatrix(
  payload: RoutingUpdateRequest,
  signal?: AbortSignal,
): Promise<RoutingUpdateResponse> {
  return apiRequest<RoutingUpdateResponse>("/api/v1/providers/routing", {
    method: "PUT",
    body: payload,
    signal,
  });
}

export function putFallbackOrder(
  payload: FallbackOrderUpdateRequest,
  signal?: AbortSignal,
): Promise<FallbackGroupResponse> {
  return apiRequest<FallbackGroupResponse>("/api/v1/providers/fallback-order", {
    method: "PUT",
    body: payload,
    signal,
  });
}

export function getProviderUsage(
  query?: ProviderUsageQuery,
  signal?: AbortSignal,
): Promise<UsageResponse> {
  return apiRequest<UsageResponse>("/api/v1/providers/usage", {
    method: "GET",
    query,
    signal,
  });
}
