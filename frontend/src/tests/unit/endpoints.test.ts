import { afterEach, describe, expect, it, vi } from "vitest";

import { getMe, loginAccount } from "@/lib/api/endpoints/auth";
import { exportMessage, listConversationMessages } from "@/lib/api/endpoints/chat";
import { getDemoOverview } from "@/lib/api/endpoints/demo";
import { listDocuments } from "@/lib/api/endpoints/documents";
import { compareEvalRuns, exportEvalDataset } from "@/lib/api/endpoints/evals";
import { getAssetUrl, getDocumentOriginalUrl } from "@/lib/api/endpoints/inspector";
import { getProviderCatalog, getProviderUsage } from "@/lib/api/endpoints/providers";
import { listWorkspaces } from "@/lib/api/endpoints/workspaces";
import { resetFrontendEnvCache } from "@/lib/schemas/env";
import { resetAuthStoreForTests } from "@/lib/state/auth-store";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  resetFrontendEnvCache();
  resetAuthStoreForTests();
});

describe("typed endpoint wrappers", () => {
  it("routes requests to exact OpenAPI paths, verbs, and serialized query parameters", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_BASE_URL", "http://localhost:8000");
    resetFrontendEnvCache();

    const calls: Array<{ url: string; method: string }> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        calls.push({ url, method: init?.method ?? "GET" });
        if (url.includes("/export")) {
          return new Response("csv,data", {
            status: 200,
            headers: {
              "Content-Type": "text/csv",
              "Content-Disposition": 'attachment; filename="eval.csv"',
            },
          });
        }
        return new Response(JSON.stringify({}), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }),
    );

    await getMe();
    await loginAccount({ email: "a@b.co", password: "pw", merge_anonymous_workspaces: false });
    await getDemoOverview();
    await listWorkspaces();
    await listDocuments("ws-1", { q: "brpd", page: 2, tag: undefined });
    await getDocumentOriginalUrl("doc-1");
    await getAssetUrl("asset-1");
    await listConversationMessages("conv-1", { page: 1, page_size: 50 });
    await exportMessage("msg-1", { format: "pdf" });
    await compareEvalRuns({ baseline_run_id: "r1", candidate_run_id: "r2" });
    await exportEvalDataset("ds-1", "csv");
    await getProviderCatalog();
    await getProviderUsage({ window: "7d" });

    expect(calls).toEqual([
      { url: "http://localhost:8000/api/v1/auth/me", method: "GET" },
      { url: "http://localhost:8000/api/v1/auth/login", method: "POST" },
      { url: "http://localhost:8000/api/v1/demo", method: "GET" },
      { url: "http://localhost:8000/api/v1/workspaces", method: "GET" },
      {
        url: "http://localhost:8000/api/v1/workspaces/ws-1/documents?q=brpd&page=2",
        method: "GET",
      },
      { url: "http://localhost:8000/api/v1/documents/doc-1/original-url", method: "GET" },
      { url: "http://localhost:8000/api/v1/assets/asset-1/url", method: "GET" },
      {
        url: "http://localhost:8000/api/v1/conversations/conv-1/messages?page=1&page_size=50",
        method: "GET",
      },
      { url: "http://localhost:8000/api/v1/messages/msg-1/export", method: "POST" },
      {
        url: "http://localhost:8000/api/v1/eval/compare?baseline_run_id=r1&candidate_run_id=r2",
        method: "GET",
      },
      { url: "http://localhost:8000/api/v1/eval/datasets/ds-1/export?format=csv", method: "GET" },
      { url: "http://localhost:8000/api/v1/providers/catalog", method: "GET" },
      { url: "http://localhost:8000/api/v1/providers/usage?window=7d", method: "GET" },
    ]);
  });
});
