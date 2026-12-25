import { QueryClient, type QueryKey } from "@tanstack/react-query";

import { ApiError, isAbortError } from "@/lib/api/errors";

export interface SignedUrlPayload {
  url: string;
  expires_in: number;
  content_type: string;
}

export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        gcTime: 5 * 60_000,
        refetchOnWindowFocus: false,
        retry: (failureCount, error) => {
          if (failureCount >= 2 || isAbortError(error)) {
            return false;
          }
          if (error instanceof ApiError) {
            return error.retryable && error.status >= 500;
          }
          return true;
        },
      },
      mutations: {
        retry: false,
      },
    },
  });
}

/**
 * Computes a TanStack Query `staleTime` strictly less than `expires_in * 1000`
 * so cached presigned S3 or HMAC URLs are proactively refreshed before expiry.
 */
export function computeSignedUrlStaleTimeMs(
  expiresInSeconds: number,
  safetyBufferSeconds = 60,
): number {
  if (!Number.isFinite(expiresInSeconds) || expiresInSeconds <= 0) {
    return 0;
  }
  const ttlMs = Math.floor(expiresInSeconds * 1000);
  const bufferCap = Math.min(Math.max(0, safetyBufferSeconds) * 1000, Math.floor(ttlMs * 0.2));
  const candidate = Math.min(ttlMs - Math.max(1, bufferCap), Math.floor(ttlMs * 0.85));
  return Math.max(0, Math.min(candidate, ttlMs - 1));
}

export function isSignedUrlExpired(
  expiresAtMs: number,
  bufferMs = 30_000,
  nowMs: number = Date.now(),
): boolean {
  return nowMs + bufferMs >= expiresAtMs;
}

export function defaultIsUrlAuthError(error: unknown): boolean {
  if (isAbortError(error)) {
    return false;
  }
  if (error instanceof Response) {
    return error.status === 401 || error.status === 403;
  }
  if (error instanceof ApiError) {
    return error.status === 401 || error.status === 403;
  }
  if (error !== null && typeof error === "object" && "status" in error) {
    const status = (error as { status: unknown }).status;
    return status === 401 || status === 403;
  }
  return false;
}

export interface FetchWithOneShotUrlRefreshOptions<
  TResult,
  TUrl extends SignedUrlPayload = SignedUrlPayload,
> {
  queryClient: QueryClient;
  queryKey: QueryKey;
  getFreshUrl: () => Promise<TUrl>;
  executeWithUrl: (url: string, metadata: TUrl) => Promise<TResult>;
  isUrlAuthError?: (error: unknown) => boolean;
}

/**
 * Executes a resource fetch against a cached signed URL and performs **exactly one**
 * cache invalidation + re-mint + retry on `403`/`401` expiry errors.
 * Never loops infinitely and never retries non-auth errors (`404`, `500`, `AbortError`).
 */
export async function fetchWithOneShotUrlRefresh<
  TResult,
  TUrl extends SignedUrlPayload = SignedUrlPayload,
>(options: FetchWithOneShotUrlRefreshOptions<TResult, TUrl>): Promise<TResult> {
  const isAuthError = options.isUrlAuthError ?? defaultIsUrlAuthError;

  const current = await options.queryClient.fetchQuery({
    queryKey: options.queryKey,
    queryFn: options.getFreshUrl,
  });

  try {
    return await options.executeWithUrl(current.url, current);
  } catch (error) {
    if (!isAuthError(error)) {
      throw error;
    }

    await options.queryClient.invalidateQueries({
      queryKey: options.queryKey,
      exact: true,
      refetchType: "none",
    });
    const refreshed = await options.queryClient.fetchQuery({
      queryKey: options.queryKey,
      queryFn: options.getFreshUrl,
      staleTime: 0,
      retry: false,
    });
    return options.executeWithUrl(refreshed.url, refreshed);
  }
}

/**
 * Loop-safe one-shot URL refresher suited for `<img>` / `pdfjs-dist` `onError` handlers.
 * Remembers every failed URL it has already refreshed so a persistent `403` never loops.
 */
export function createSignedUrlRefresher<TUrl extends SignedUrlPayload = SignedUrlPayload>(
  queryClient: QueryClient,
  queryKey: QueryKey,
  fetcher: () => Promise<TUrl>,
): (failedUrl: string) => Promise<TUrl | null> {
  const refreshedUrls = new Set<string>();

  return async (failedUrl: string) => {
    if (refreshedUrls.has(failedUrl)) {
      return null;
    }
    refreshedUrls.add(failedUrl);
    await queryClient.invalidateQueries({ queryKey, exact: true, refetchType: "none" });
    return queryClient.fetchQuery({
      queryKey,
      queryFn: fetcher,
      staleTime: 0,
      retry: false,
    });
  };
}
