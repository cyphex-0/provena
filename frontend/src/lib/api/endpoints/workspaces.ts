import { apiRequest } from "../client";
import type { components } from "../generated/schema";

export type WorkspaceListResponse = components["schemas"]["WorkspaceListResponse"];
export type WorkspaceSummary = components["schemas"]["WorkspaceSummary"];
export type WorkspaceCreateRequest = components["schemas"]["WorkspaceCreateRequest"];
export type WorkspaceUpdateRequest = components["schemas"]["WorkspaceUpdateRequest"];
export type WorkspaceDeleteResponse = components["schemas"]["WorkspaceDeleteResponse"];
export type LoadSampleResponse = components["schemas"]["LoadSampleResponse"];
export type WorkspaceReindexRequest = components["schemas"]["WorkspaceReindexRequest"];
export type WorkspaceReindexResponse = components["schemas"]["WorkspaceReindexResponse"];

export function listWorkspaces(signal?: AbortSignal): Promise<WorkspaceListResponse> {
  return apiRequest<WorkspaceListResponse>("/api/v1/workspaces", {
    method: "GET",
    signal,
  });
}

export function createWorkspace(
  payload: WorkspaceCreateRequest,
  signal?: AbortSignal,
): Promise<WorkspaceSummary> {
  return apiRequest<WorkspaceSummary>("/api/v1/workspaces", {
    method: "POST",
    body: payload,
    signal,
  });
}

export function updateWorkspace(
  workspaceId: string,
  payload: WorkspaceUpdateRequest,
  signal?: AbortSignal,
): Promise<WorkspaceSummary> {
  return apiRequest<WorkspaceSummary>(`/api/v1/workspaces/${encodeURIComponent(workspaceId)}`, {
    method: "PATCH",
    body: payload,
    signal,
  });
}

export function deleteWorkspace(
  workspaceId: string,
  signal?: AbortSignal,
): Promise<WorkspaceDeleteResponse> {
  return apiRequest<WorkspaceDeleteResponse>(
    `/api/v1/workspaces/${encodeURIComponent(workspaceId)}`,
    { method: "DELETE", signal },
  );
}

export function loadSampleDocuments(
  workspaceId: string,
  signal?: AbortSignal,
): Promise<LoadSampleResponse> {
  return apiRequest<LoadSampleResponse>(
    `/api/v1/workspaces/${encodeURIComponent(workspaceId)}/load-sample`,
    { method: "POST", signal },
  );
}

export function reindexWorkspace(
  workspaceId: string,
  payload?: WorkspaceReindexRequest,
  signal?: AbortSignal,
): Promise<WorkspaceReindexResponse> {
  return apiRequest<WorkspaceReindexResponse>(
    `/api/v1/workspaces/${encodeURIComponent(workspaceId)}/reindex`,
    { method: "POST", body: payload ?? null, signal },
  );
}
