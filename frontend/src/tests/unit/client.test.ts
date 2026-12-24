import { afterEach, describe, expect, it, vi } from "vitest";

import { apiDownload, apiRawFetch, apiRequest, buildApiUrl } from "@/lib/api/client";
import {
  ALL_ERROR_CODES,
  ApiError,
  ERROR_COPY_MAP,
  formatErrorMessage,
  parseErrorPayload,
  parseRetryAfterSeconds,
} from "@/lib/api/errors";
import { resetFrontendEnvCache } from "@/lib/schemas/env";
import { authStore, resetAuthStoreForTests, setAuthTransportHooks } from "@/lib/state/auth-store";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  resetFrontendEnvCache();
  resetAuthStoreForTests();
});

describe("ERROR_COPY_MAP and Retry-After parsing", () => {
  it("maps all 24 machine error codes to safe, non-empty copy and action hints", () => {
    expect(ALL_ERROR_CODES).toHaveLength(24);
    for (const code of ALL_ERROR_CODES) {
      const entry = ERROR_COPY_MAP[code];
      expect(entry, `missing mapping for ${code}`).toBeDefined();
      expect(entry.userMessage.trim().length).toBeGreaterThan(5);
      expect(entry.actionHint.trim().length).toBeGreaterThan(5);
      expect(typeof entry.retryable).toBe("boolean");
    }

    expect(formatErrorMessage("ALL_PROVIDERS_RATE_LIMITED", 42)).toContain("42s");
    expect(formatErrorMessage("DEMO_RATE_LIMITED", 15)).toContain("15s");
  });

  it("parses Retry-After integer delta seconds and HTTP-date headers", () => {
    expect(parseRetryAfterSeconds("120")).toBe(120);
    expect(parseRetryAfterSeconds(" 0 ")).toBe(0);
    expect(parseRetryAfterSeconds("-5")).toBeNull();
    expect(parseRetryAfterSeconds("not-a-date")).toBeNull();
    expect(parseRetryAfterSeconds(null)).toBeNull();

    const futureDate = new Date(Date.now() + 25_000).toUTCString();
    const parsed = parseRetryAfterSeconds(futureDate);
    expect(parsed).not.toBeNull();
    expect(parsed as number).toBeGreaterThanOrEqual(20);
    expect(parsed as number).toBeLessThanOrEqual(30);
  });

  it("parses ErrorEnvelope, FastAPI HTTPValidationError, and non-JSON HTML proxy errors safely", () => {
    const envErr = parseErrorPayload({
      status: 429,
      bodyText: JSON.stringify({
        code: "DEMO_QUOTA_EXHAUSTED",
        message: "Daily quota hit",
        details: { scope: "global" },
        request_id: "req-123",
        retry_after_seconds: 600,
      }),
      headers: new Headers({ "Retry-After": "900", "X-Request-ID": "hdr-req" }),
    });
    expect(envErr.code).toBe("DEMO_QUOTA_EXHAUSTED");
    expect(envErr.retryAfterSeconds).toBe(900);
    expect(envErr.requestId).toBe("req-123");
    expect(envErr.retryable).toBe(true);

    const validationErr = parseErrorPayload({
      status: 422,
      bodyText: JSON.stringify({
        detail: [{ loc: ["body", "prompt"], msg: "Field required", type: "missing" }],
      }),
      headers: new Headers({ "X-Request-ID": "req-val" }),
    });
    expect(validationErr.code).toBe("VALIDATION_ERROR");
    expect(validationErr.requestId).toBe("req-val");

    const htmlErr = parseErrorPayload({
      status: 502,
      bodyText: "<html><body>Traceback secret stack</body></html>",
      headers: new Headers(),
    });
    expect(htmlErr.code).toBe("INTERNAL_ERROR");
    expect(htmlErr.message).not.toContain("<html>");
    expect(htmlErr.message).not.toContain("Traceback");
  });
});

describe("buildApiUrl", () => {
  it("normalizes base URL and avoids duplicate /api/v1 prefixes", () => {
    vi.stubEnv("NEXT_PUBLIC_API_BASE_URL", "http://localhost:8000/api/v1/");
    resetFrontendEnvCache();
    expect(buildApiUrl("/api/v1/workspaces", { page: 2, empty: undefined, nil: null })).toBe(
      "http://localhost:8000/api/v1/workspaces?page=2",
    );
    expect(buildApiUrl("/documents", { tag: ["a", "b"] })).toBe(
      "http://localhost:8000/api/v1/documents?tag=a&tag=b",
    );
  });
});

describe("apiRequest auth transport and 401 recovery", () => {
  it("uses credentials: include with no Authorization header in cookie mode", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_BASE_URL", "http://localhost:8000");
    vi.stubEnv("NEXT_PUBLIC_AUTH_TRANSPORT", "cookie");
    resetFrontendEnvCache();
    authStore.getState().setSessionToken("should-not-send");

    const fetchMock = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      expect(init?.credentials).toBe("include");
      expect(new Headers(init?.headers).get("Authorization")).toBeNull();
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    await expect(apiRequest<{ ok: boolean }>("/api/v1/auth/me")).resolves.toEqual({ ok: true });
  });

  it("uses credentials: omit and Authorization: Bearer in bearer mode", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_BASE_URL", "https://api.example.com");
    vi.stubEnv("NEXT_PUBLIC_AUTH_TRANSPORT", "bearer");
    resetFrontendEnvCache();
    authStore.getState().setSessionToken("tok-abc");

    const fetchMock = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      expect(init?.credentials).toBe("omit");
      expect(new Headers(init?.headers).get("Authorization")).toBe("Bearer tok-abc");
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    await expect(apiRequest<{ ok: boolean }>("/api/v1/auth/me")).resolves.toEqual({ ok: true });
  });

  it("returns undefined cleanly on 204, 205, or empty body without SyntaxError", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_BASE_URL", "http://localhost:8000");
    resetFrontendEnvCache();

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response(null, { status: 204 }))
      .mockResolvedValueOnce(new Response(null, { status: 205 }))
      .mockResolvedValueOnce(new Response("", { status: 200, headers: { "Content-Length": "0" } }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(apiRequest<void>("/api/v1/noop-204")).resolves.toBeUndefined();
    await expect(apiRequest<void>("/api/v1/noop-205")).resolves.toBeUndefined();
    await expect(apiRequest<void>("/api/v1/noop-empty")).resolves.toBeUndefined();
  });

  it("does NOT clear bearer session when PROVIDER_AUTH_FAILED (502) occurs", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_BASE_URL", "https://api.example.com");
    vi.stubEnv("NEXT_PUBLIC_AUTH_TRANSPORT", "bearer");
    resetFrontendEnvCache();
    authStore.getState().setSessionToken("valid-session");

    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            code: "PROVIDER_AUTH_FAILED",
            message: "Bad BYOK key",
            request_id: "req-byok",
          }),
          { status: 502, headers: { "Content-Type": "application/json" } },
        ),
      ),
    );

    await expect(apiRequest("/api/v1/providers/settings")).rejects.toMatchObject({
      code: "PROVIDER_AUTH_FAILED",
      status: 502,
    });
    expect(authStore.getState().token).toBe("valid-session");
  });

  it("cancels discarded 401 body, re-bootstraps once, and retries once without looping", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_BASE_URL", "https://api.example.com");
    vi.stubEnv("NEXT_PUBLIC_AUTH_TRANSPORT", "bearer");
    resetFrontendEnvCache();
    authStore.getState().setSessionToken("stale-token");

    const cancelSpy = vi.fn().mockResolvedValue(undefined);
    const bootstrapMock = vi.fn(async () => {
      authStore.getState().setSessionToken("fresh-token");
      return "fresh-token";
    });
    setAuthTransportHooks({ bootstrapAnonymous: bootstrapMock });

    const seenAuth: Array<string | null> = [];
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      const auth = new Headers(init?.headers).get("Authorization");
      seenAuth.push(auth);
      if (auth === "Bearer stale-token") {
        const body = new ReadableStream<Uint8Array>({
          cancel: cancelSpy,
          start(ctrl) {
            ctrl.enqueue(new TextEncoder().encode('{"code":"UNAUTHORIZED"}'));
          },
        });
        return new Response(body, {
          status: 401,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(JSON.stringify({ recovered: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    const res = await apiRawFetch("/api/v1/workspaces");
    expect(res.ok).toBe(true);
    expect(cancelSpy).toHaveBeenCalledTimes(1);
    expect(bootstrapMock).toHaveBeenCalledTimes(1);
    expect(seenAuth).toEqual(["Bearer stale-token", "Bearer fresh-token"]);
  });

  it("stops retrying after one 401 recovery attempt", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_BASE_URL", "https://api.example.com");
    vi.stubEnv("NEXT_PUBLIC_AUTH_TRANSPORT", "bearer");
    resetFrontendEnvCache();
    authStore.getState().setSessionToken("stale-1");

    const bootstrapMock = vi.fn(async () => {
      authStore.getState().setSessionToken("still-bad");
      return "still-bad";
    });
    setAuthTransportHooks({ bootstrapAnonymous: bootstrapMock });

    const fetchMock = vi.fn(async () => {
      return new Response(
        JSON.stringify({ code: "UNAUTHORIZED", message: "Expired", request_id: "r1" }),
        { status: 401, headers: { "Content-Type": "application/json" } },
      );
    });
    vi.stubGlobal("fetch", fetchMock);

    await expect(apiRequest("/api/v1/workspaces")).rejects.toBeInstanceOf(ApiError);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(bootstrapMock).toHaveBeenCalledTimes(1);
  });
});

describe("apiDownload", () => {
  it("downloads blobs and parses RFC 5987 Content-Disposition filename safely", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_BASE_URL", "http://localhost:8000");
    resetFrontendEnvCache();

    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response("# Report", {
          status: 200,
          headers: {
            "Content-Type": "text/markdown; charset=utf-8",
            "Content-Disposition": "attachment; filename*=UTF-8''..%2Fprovena-report.md",
          },
        }),
      ),
    );

    const result = await apiDownload("/api/v1/messages/abc/export", {
      method: "POST",
      body: { format: "markdown" },
    });
    expect(result.filename).toBe("provena-report.md");
    expect(result.contentType).toContain("text/markdown");
    expect(result.blob.size).toBeGreaterThan(0);
  });
});
