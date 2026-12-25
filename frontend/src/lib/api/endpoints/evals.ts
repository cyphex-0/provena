import { apiDownload, apiRequest, type ApiDownloadResult } from "../client";
import type { components, paths } from "../generated/schema";

export type EvalDatasetListResponse = components["schemas"]["EvalDatasetListResponse"];
export type EvalDatasetSummary = components["schemas"]["EvalDatasetSummary"];
export type EvalDatasetCreateRequest = components["schemas"]["EvalDatasetCreateRequest"];
export type EvalDatasetImportRequest = components["schemas"]["EvalDatasetImportRequest"];
export type EvalDatasetImportResponse = components["schemas"]["EvalDatasetImportResponse"];
export type EvalCaseCreateRequest = components["schemas"]["EvalCaseCreateRequest"];
export type EvalCaseUpdateRequest = components["schemas"]["EvalCaseUpdateRequest"];
export type EvalCaseItem = components["schemas"]["EvalCaseItem"];
export type EvalCaseDeleteResponse = components["schemas"]["EvalCaseDeleteResponse"];
export type EvalRunCreateRequest = components["schemas"]["EvalRunCreateRequest"];
export type EvalRunQueuedResponse = components["schemas"]["EvalRunQueuedResponse"];
export type EvalRunResumeResponse = components["schemas"]["EvalRunResumeResponse"];
export type EvalRunCancelResponse = components["schemas"]["EvalRunCancelResponse"];
export type EvalRunListResponse = components["schemas"]["EvalRunListResponse"];
export type EvalRunSummary = components["schemas"]["EvalRunSummary"];
export type EvalRunDetailQuery = paths["/api/v1/eval/runs/{run_id}"]["get"]["parameters"]["query"];
export type EvalRunDetailResponse = components["schemas"]["EvalRunDetailResponse"];
export type EvalCompareQuery = paths["/api/v1/eval/compare"]["get"]["parameters"]["query"];
export type EvalCompareResponse = components["schemas"]["EvalCompareResponse"];
export type EvalCompareDeltasResponse = components["schemas"]["EvalCompareDeltasResponse"];
export type EvalResultPatchRequest = components["schemas"]["EvalResultPatchRequest"];
export type EvalResultItem = components["schemas"]["EvalResultItem"];

export function listEvalDatasets(
  workspaceId: string,
  signal?: AbortSignal,
): Promise<EvalDatasetListResponse> {
  return apiRequest<EvalDatasetListResponse>(
    `/api/v1/workspaces/${encodeURIComponent(workspaceId)}/eval/datasets`,
    { method: "GET", signal },
  );
}

export function createEvalDataset(
  workspaceId: string,
  payload: EvalDatasetCreateRequest,
  signal?: AbortSignal,
): Promise<EvalDatasetSummary> {
  return apiRequest<EvalDatasetSummary>(
    `/api/v1/workspaces/${encodeURIComponent(workspaceId)}/eval/datasets`,
    { method: "POST", body: payload, signal },
  );
}

export function importEvalDataset(
  payload: EvalDatasetImportRequest,
  signal?: AbortSignal,
): Promise<EvalDatasetImportResponse> {
  return apiRequest<EvalDatasetImportResponse>("/api/v1/eval/datasets/import", {
    method: "POST",
    body: payload,
    signal,
  });
}

export function exportEvalDataset(
  datasetId: string,
  format: "csv" | "json",
  signal?: AbortSignal,
): Promise<ApiDownloadResult> {
  return apiDownload(`/api/v1/eval/datasets/${encodeURIComponent(datasetId)}/export`, {
    method: "GET",
    query: { format },
    signal,
  });
}

export function createEvalCase(
  datasetId: string,
  payload: EvalCaseCreateRequest,
  signal?: AbortSignal,
): Promise<EvalCaseItem> {
  return apiRequest<EvalCaseItem>(`/api/v1/eval/datasets/${encodeURIComponent(datasetId)}/cases`, {
    method: "POST",
    body: payload,
    signal,
  });
}

export function updateEvalCase(
  caseId: string,
  payload: EvalCaseUpdateRequest,
  signal?: AbortSignal,
): Promise<EvalCaseItem> {
  return apiRequest<EvalCaseItem>(`/api/v1/eval/cases/${encodeURIComponent(caseId)}`, {
    method: "PATCH",
    body: payload,
    signal,
  });
}

export function deleteEvalCase(
  caseId: string,
  signal?: AbortSignal,
): Promise<EvalCaseDeleteResponse> {
  return apiRequest<EvalCaseDeleteResponse>(`/api/v1/eval/cases/${encodeURIComponent(caseId)}`, {
    method: "DELETE",
    signal,
  });
}

export function createEvalRun(
  datasetId: string,
  payload: EvalRunCreateRequest,
  signal?: AbortSignal,
): Promise<EvalRunQueuedResponse> {
  return apiRequest<EvalRunQueuedResponse>(
    `/api/v1/eval/datasets/${encodeURIComponent(datasetId)}/runs`,
    { method: "POST", body: payload, signal },
  );
}

export function resumeEvalRun(runId: string, signal?: AbortSignal): Promise<EvalRunResumeResponse> {
  return apiRequest<EvalRunResumeResponse>(
    `/api/v1/eval/runs/${encodeURIComponent(runId)}/resume`,
    { method: "POST", signal },
  );
}

export function cancelEvalRun(runId: string, signal?: AbortSignal): Promise<EvalRunCancelResponse> {
  return apiRequest<EvalRunCancelResponse>(
    `/api/v1/eval/runs/${encodeURIComponent(runId)}/cancel`,
    { method: "POST", signal },
  );
}

export function listEvalRuns(
  datasetId: string,
  signal?: AbortSignal,
): Promise<EvalRunListResponse> {
  return apiRequest<EvalRunListResponse>(
    `/api/v1/eval/datasets/${encodeURIComponent(datasetId)}/runs`,
    { method: "GET", signal },
  );
}

export function getEvalRunDetail(
  runId: string,
  query?: EvalRunDetailQuery,
  signal?: AbortSignal,
): Promise<EvalRunDetailResponse> {
  return apiRequest<EvalRunDetailResponse>(`/api/v1/eval/runs/${encodeURIComponent(runId)}`, {
    method: "GET",
    query,
    signal,
  });
}

export function compareEvalRuns(
  query: EvalCompareQuery,
  signal?: AbortSignal,
): Promise<EvalCompareResponse> {
  return apiRequest<EvalCompareResponse>("/api/v1/eval/compare", {
    method: "GET",
    query,
    signal,
  });
}

export function patchEvalResult(
  resultId: string,
  payload: EvalResultPatchRequest,
  signal?: AbortSignal,
): Promise<EvalResultItem> {
  return apiRequest<EvalResultItem>(`/api/v1/eval/results/${encodeURIComponent(resultId)}`, {
    method: "PATCH",
    body: payload,
    signal,
  });
}
