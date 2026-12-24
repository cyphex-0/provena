import { apiRequest } from "../client";
import type { components } from "../generated/schema";

export type PageIndexResponse = components["schemas"]["PageIndexResponse"];
export type PageDetailResponse = components["schemas"]["PageDetailResponse"];
export type MintedUrlResponse = components["schemas"]["MintedUrlResponse"];

export function listDocumentPages(
  documentId: string,
  options?: { signal?: AbortSignal },
): Promise<PageIndexResponse> {
  return apiRequest<PageIndexResponse>(
    `/api/v1/documents/${encodeURIComponent(documentId)}/pages`,
    { method: "GET", signal: options?.signal },
  );
}

export function getDocumentPageDetail(
  documentId: string,
  pageNumber: number,
  options?: { signal?: AbortSignal },
): Promise<PageDetailResponse> {
  return apiRequest<PageDetailResponse>(
    `/api/v1/documents/${encodeURIComponent(documentId)}/pages/${encodeURIComponent(String(pageNumber))}`,
    { method: "GET", signal: options?.signal },
  );
}

export function getDocumentOriginalUrl(
  documentId: string,
  options?: { signal?: AbortSignal },
): Promise<MintedUrlResponse> {
  return apiRequest<MintedUrlResponse>(
    `/api/v1/documents/${encodeURIComponent(documentId)}/original-url`,
    { method: "GET", signal: options?.signal },
  );
}

export function getAssetUrl(
  assetId: string,
  options?: { signal?: AbortSignal },
): Promise<MintedUrlResponse> {
  return apiRequest<MintedUrlResponse>(`/api/v1/assets/${encodeURIComponent(assetId)}/url`, {
    method: "GET",
    signal: options?.signal,
  });
}
