import { apiRequest } from "../client";
import type { components, paths } from "../generated/schema";
import { streamIngestionEvents, type StreamIngestionEventsOptions } from "../sse";
import {
  uploadDocument,
  uploadDocumentDirect,
  uploadDocumentPresigned,
  type UploadDocumentParams,
} from "../upload";

export type DocumentListQuery =
  paths["/api/v1/workspaces/{workspace_id}/documents"]["get"]["parameters"]["query"];
export type DocumentListResponse = components["schemas"]["DocumentListResponse"];
export type DocumentItem = components["schemas"]["DocumentItem"];
export type PreflightRequest = components["schemas"]["PreflightRequest"];
export type PreflightResponse = components["schemas"]["PreflightResponse"];
export type UploadUrlRequest = components["schemas"]["UploadUrlRequest"];
export type UploadUrlResponse = components["schemas"]["UploadUrlResponse"];
export type CommitUploadRequest = components["schemas"]["CommitUploadRequest"];
export type DocumentUploadResponse = components["schemas"]["DocumentUploadResponse"];
export type DocumentPatchRequest = components["schemas"]["DocumentPatchRequest"];
export type DocumentCancelResponse = components["schemas"]["DocumentCancelResponse"];
export type DocumentRetryResponse = components["schemas"]["DocumentRetryResponse"];
export type DocumentReindexResponse = components["schemas"]["DocumentReindexResponse"];
export type ContinueVisionRequest = components["schemas"]["ContinueVisionRequest"];
export type DocumentDeleteResponse = components["schemas"]["DocumentDeleteResponse"];
export type BulkDocumentsRequest = components["schemas"]["BulkDocumentsRequest"];
export type BulkDocumentsResponse = components["schemas"]["BulkDocumentsResponse"];

export { streamIngestionEvents, uploadDocument, uploadDocumentDirect, uploadDocumentPresigned };
export type { StreamIngestionEventsOptions, UploadDocumentParams };

export function listDocuments(
  workspaceId: string,
  query?: DocumentListQuery,
  signal?: AbortSignal,
): Promise<DocumentListResponse> {
  return apiRequest<DocumentListResponse>(
    `/api/v1/workspaces/${encodeURIComponent(workspaceId)}/documents`,
    { method: "GET", query, signal },
  );
}

export function preflightDocuments(
  workspaceId: string,
  payload: PreflightRequest,
  signal?: AbortSignal,
): Promise<PreflightResponse> {
  return apiRequest<PreflightResponse>(
    `/api/v1/workspaces/${encodeURIComponent(workspaceId)}/documents/preflight`,
    { method: "POST", body: payload, signal },
  );
}

export function createUploadUrl(
  workspaceId: string,
  payload: UploadUrlRequest,
  signal?: AbortSignal,
): Promise<UploadUrlResponse> {
  return apiRequest<UploadUrlResponse>(
    `/api/v1/workspaces/${encodeURIComponent(workspaceId)}/documents/upload-url`,
    { method: "POST", body: payload, signal },
  );
}

export function commitUpload(
  workspaceId: string,
  payload: CommitUploadRequest,
  signal?: AbortSignal,
): Promise<DocumentUploadResponse> {
  return apiRequest<DocumentUploadResponse>(
    `/api/v1/workspaces/${encodeURIComponent(workspaceId)}/documents/commit-upload`,
    { method: "POST", body: payload, signal },
  );
}

export function patchDocument(
  documentId: string,
  payload: DocumentPatchRequest,
  signal?: AbortSignal,
): Promise<DocumentItem> {
  return apiRequest<DocumentItem>(`/api/v1/documents/${encodeURIComponent(documentId)}`, {
    method: "PATCH",
    body: payload,
    signal,
  });
}

export function cancelDocument(
  documentId: string,
  signal?: AbortSignal,
): Promise<DocumentCancelResponse> {
  return apiRequest<DocumentCancelResponse>(
    `/api/v1/documents/${encodeURIComponent(documentId)}/cancel`,
    { method: "POST", signal },
  );
}

export function retryFailedPages(
  documentId: string,
  signal?: AbortSignal,
): Promise<DocumentRetryResponse> {
  return apiRequest<DocumentRetryResponse>(
    `/api/v1/documents/${encodeURIComponent(documentId)}/retry-failed-pages`,
    { method: "POST", signal },
  );
}

export function continueVision(
  documentId: string,
  payload?: ContinueVisionRequest,
  signal?: AbortSignal,
): Promise<DocumentRetryResponse> {
  return apiRequest<DocumentRetryResponse>(
    `/api/v1/documents/${encodeURIComponent(documentId)}/continue-vision`,
    { method: "POST", body: payload ?? null, signal },
  );
}

export function reindexDocument(
  documentId: string,
  signal?: AbortSignal,
): Promise<DocumentReindexResponse> {
  return apiRequest<DocumentReindexResponse>(
    `/api/v1/documents/${encodeURIComponent(documentId)}/reindex`,
    { method: "POST", signal },
  );
}

export function deleteDocument(
  documentId: string,
  signal?: AbortSignal,
): Promise<DocumentDeleteResponse> {
  return apiRequest<DocumentDeleteResponse>(`/api/v1/documents/${encodeURIComponent(documentId)}`, {
    method: "DELETE",
    signal,
  });
}

export function bulkDocuments(
  workspaceId: string,
  payload: BulkDocumentsRequest,
  signal?: AbortSignal,
): Promise<BulkDocumentsResponse> {
  return apiRequest<BulkDocumentsResponse>(
    `/api/v1/workspaces/${encodeURIComponent(workspaceId)}/documents/bulk`,
    { method: "POST", body: payload, signal },
  );
}
