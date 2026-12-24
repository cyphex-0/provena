import { describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api/errors";
import {
  computeSignedUrlStaleTimeMs,
  createQueryClient,
  createSignedUrlRefresher,
  fetchWithOneShotUrlRefresh,
  isSignedUrlExpired,
} from "@/lib/state/query-client";
import { queryKeys } from "@/lib/state/query-keys";

describe("computeSignedUrlStaleTimeMs", () => {
  it("keeps staleTime strictly less than expires_in * 1000 across TTL ranges", () => {
    for (const ttl of [1, 5, 10, 60, 900, 3600]) {
      const stale = computeSignedUrlStaleTimeMs(ttl);
      expect(stale).toBeGreaterThanOrEqual(0);
      expect(stale).toBeLessThan(ttl * 1000);
    }
    expect(computeSignedUrlStaleTimeMs(0)).toBe(0);
    expect(computeSignedUrlStaleTimeMs(-10)).toBe(0);
  });

  it("evaluates expiry against a safety buffer", () => {
    const now = 1_000_000;
    expect(isSignedUrlExpired(now + 10_000, 30_000, now)).toBe(true);
    expect(isSignedUrlExpired(now + 60_000, 30_000, now)).toBe(false);
  });
});

describe("fetchWithOneShotUrlRefresh", () => {
  it("refreshes once on 403 or 401 and succeeds on retry", async () => {
    const queryClient = createQueryClient();
    const key = queryKeys.documents.originalUrl("doc-1");

    const getFreshUrl = vi
      .fn()
      .mockResolvedValueOnce({
        url: "https://s3.example/expired",
        expires_in: 900,
        content_type: "application/pdf",
      })
      .mockResolvedValueOnce({
        url: "https://s3.example/fresh",
        expires_in: 900,
        content_type: "application/pdf",
      });

    const executeWithUrl = vi.fn(async (url: string) => {
      if (url.endsWith("/expired")) {
        throw new Response("Forbidden", { status: 403 });
      }
      return "pdf-bytes";
    });

    const result = await fetchWithOneShotUrlRefresh({
      queryClient,
      queryKey: key,
      getFreshUrl,
      executeWithUrl,
    });

    expect(result).toBe("pdf-bytes");
    expect(getFreshUrl).toHaveBeenCalledTimes(2);
    expect(executeWithUrl).toHaveBeenNthCalledWith(1, "https://s3.example/expired", {
      url: "https://s3.example/expired",
      expires_in: 900,
      content_type: "application/pdf",
    });
    expect(executeWithUrl).toHaveBeenNthCalledWith(2, "https://s3.example/fresh", {
      url: "https://s3.example/fresh",
      expires_in: 900,
      content_type: "application/pdf",
    });
  });

  it("never infinite-loops when refreshed URL also returns 401/403", async () => {
    const queryClient = createQueryClient();
    const key = queryKeys.assets.url("asset-1");

    const getFreshUrl = vi.fn().mockResolvedValue({
      url: "https://s3.example/always-403",
      expires_in: 900,
      content_type: "image/png",
    });
    const executeWithUrl = vi.fn().mockRejectedValue(
      new ApiError({
        code: "UNAUTHORIZED",
        status: 401,
        message: "Expired",
      }),
    );

    await expect(
      fetchWithOneShotUrlRefresh({ queryClient, queryKey: key, getFreshUrl, executeWithUrl }),
    ).rejects.toMatchObject({ status: 401 });

    expect(getFreshUrl).toHaveBeenCalledTimes(2);
    expect(executeWithUrl).toHaveBeenCalledTimes(2);
  });

  it("does not refresh on non-auth errors such as 404 or AbortError", async () => {
    const queryClient = createQueryClient();
    const key = queryKeys.assets.url("asset-2");
    const getFreshUrl = vi.fn().mockResolvedValue({
      url: "https://s3.example/ok",
      expires_in: 900,
      content_type: "image/png",
    });

    await expect(
      fetchWithOneShotUrlRefresh({
        queryClient,
        queryKey: key,
        getFreshUrl,
        executeWithUrl: async () => {
          throw new ApiError({ code: "NOT_FOUND", status: 404, message: "Missing" });
        },
      }),
    ).rejects.toMatchObject({ status: 404 });

    expect(getFreshUrl).toHaveBeenCalledTimes(1);
  });
});

describe("createSignedUrlRefresher", () => {
  it("refreshes a failed URL at most once to prevent onError loops", async () => {
    const queryClient = createQueryClient();
    const key = queryKeys.assets.url("asset-loop");
    const fetcher = vi.fn().mockResolvedValue({
      url: "https://s3.example/v2",
      expires_in: 900,
      content_type: "image/png",
    });
    const refresh = createSignedUrlRefresher(queryClient, key, fetcher);

    const first = await refresh("https://s3.example/v1");
    const second = await refresh("https://s3.example/v1");
    expect(first?.url).toBe("https://s3.example/v2");
    expect(second).toBeNull();
    expect(fetcher).toHaveBeenCalledTimes(1);
  });
});

describe("queryKeys", () => {
  it("generates deterministic hierarchical keys across all domains", () => {
    expect(queryKeys.workspaces.list()).toEqual(["workspaces", "list"]);
    expect(queryKeys.documents.pageDetail("doc-1", 3)).toEqual(["documents", "doc-1", "pages", 3]);
    expect(queryKeys.evals.compare("r1", "r2")).toEqual(["evals", "compare", "r1", "r2"]);
    expect(queryKeys.providers.catalog()).toEqual(["providers", "catalog"]);
  });
});
