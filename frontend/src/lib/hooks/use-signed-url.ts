"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useMemo } from "react";

import {
  getAssetUrl,
  getDocumentOriginalUrl,
  getDocumentPageDetail,
  type MintedUrlResponse,
  type PageDetailResponse,
} from "@/lib/api/endpoints/inspector";
import { computeSignedUrlStaleTimeMs, createSignedUrlRefresher } from "@/lib/state/query-client";
import { queryKeys } from "@/lib/state/query-keys";

function shortestPageUrlTtlSeconds(detail: PageDetailResponse): number | null {
  const candidates: number[] = [];
  if (detail.page_render) {
    candidates.push(detail.page_render.expires_in);
  }
  for (const asset of detail.assets) {
    candidates.push(asset.expires_in);
  }
  if (candidates.length === 0) {
    return null;
  }
  return Math.min(...candidates);
}

export function useOriginalDocumentUrl(documentId: string | null, enabled = true) {
  const queryClient = useQueryClient();
  const queryKey = useMemo(() => queryKeys.documents.originalUrl(documentId ?? ""), [documentId]);

  const query = useQuery<MintedUrlResponse>({
    queryKey,
    queryFn: ({ signal }) => getDocumentOriginalUrl(documentId as string, { signal }),
    enabled: Boolean(documentId) && enabled,
    staleTime: (q) => (q.state.data ? computeSignedUrlStaleTimeMs(q.state.data.expires_in) : 0),
    gcTime: 10 * 60_000,
  });

  const refreshOnce = useMemo(
    () =>
      documentId
        ? createSignedUrlRefresher(queryClient, queryKey, () => getDocumentOriginalUrl(documentId))
        : async () => null,
    [documentId, queryClient, queryKey],
  );

  const refresh = useCallback(async () => {
    if (!documentId) {
      return null;
    }
    await queryClient.invalidateQueries({ queryKey, exact: true, refetchType: "none" });
    return queryClient.fetchQuery({
      queryKey,
      queryFn: () => getDocumentOriginalUrl(documentId),
      staleTime: 0,
      retry: false,
    });
  }, [documentId, queryClient, queryKey]);

  return { ...query, refreshOnce, refresh };
}

export function useAssetUrl(assetId: string | null, enabled = true) {
  const queryClient = useQueryClient();
  const queryKey = useMemo(() => queryKeys.assets.url(assetId ?? ""), [assetId]);

  const query = useQuery<MintedUrlResponse>({
    queryKey,
    queryFn: ({ signal }) => getAssetUrl(assetId as string, { signal }),
    enabled: Boolean(assetId) && enabled,
    staleTime: (q) => (q.state.data ? computeSignedUrlStaleTimeMs(q.state.data.expires_in) : 0),
    gcTime: 10 * 60_000,
  });

  const refreshOnce = useMemo(
    () =>
      assetId
        ? createSignedUrlRefresher(queryClient, queryKey, () => getAssetUrl(assetId))
        : async () => null,
    [assetId, queryClient, queryKey],
  );

  return { ...query, refreshOnce };
}

export function useDocumentPageDetail(
  documentId: string | null,
  pageNumber: number | null,
  enabled = true,
) {
  const queryClient = useQueryClient();
  const queryKey = useMemo(
    () => queryKeys.documents.pageDetail(documentId ?? "", pageNumber ?? 0),
    [documentId, pageNumber],
  );

  const query = useQuery<PageDetailResponse>({
    queryKey,
    queryFn: ({ signal }) =>
      getDocumentPageDetail(documentId as string, pageNumber as number, { signal }),
    enabled: Boolean(documentId) && pageNumber !== null && pageNumber >= 1 && enabled,
    staleTime: (q) => {
      if (!q.state.data) {
        return 0;
      }
      const ttl = shortestPageUrlTtlSeconds(q.state.data);
      return ttl === null ? 60_000 : computeSignedUrlStaleTimeMs(ttl);
    },
  });

  const refresh = useCallback(async () => {
    if (!documentId || pageNumber === null || pageNumber < 1) {
      return null;
    }
    await queryClient.invalidateQueries({ queryKey, exact: true, refetchType: "none" });
    return queryClient.fetchQuery({
      queryKey,
      queryFn: () => getDocumentPageDetail(documentId, pageNumber),
      staleTime: 0,
      retry: false,
    });
  }, [documentId, pageNumber, queryClient, queryKey]);

  return { ...query, refresh };
}
