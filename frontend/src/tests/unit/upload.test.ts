import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api/errors";
import { uploadDocumentDirect, uploadDocumentPresigned } from "@/lib/api/upload";
import { resetFrontendEnvCache } from "@/lib/schemas/env";
import { authStore, resetAuthStoreForTests } from "@/lib/state/auth-store";

const WS_ID = "11111111-1111-4111-8111-111111111111";
const DOC_ID = "22222222-2222-4222-8222-222222222222";
const JOB_ID = "33333333-3333-4333-8333-333333333333";

interface RecordedXhr {
  method: string;
  url: string;
  headers: Record<string, string>;
  withCredentials: boolean;
  body: unknown;
  aborted: boolean;
}

function createFakeXhrClass(
  recorder: RecordedXhr[],
  behavior: {
    status: number;
    responseText?: string;
    progressSteps?: Array<{ loaded: number; total: number }>;
    hangForAbort?: boolean;
  },
) {
  return class FakeXmlHttpRequest {
    status = behavior.status;
    responseText = behavior.responseText ?? "";
    withCredentials = false;
    upload: { onprogress: ((ev: ProgressEvent) => void) | null } = { onprogress: null };
    onload: (() => void) | null = null;
    onerror: (() => void) | null = null;
    onabort: (() => void) | null = null;
    private record: RecordedXhr = {
      method: "",
      url: "",
      headers: {},
      withCredentials: false,
      body: null,
      aborted: false,
    };

    open(method: string, url: string) {
      this.record.method = method;
      this.record.url = url;
    }

    setRequestHeader(key: string, value: string) {
      this.record.headers[key] = value;
    }

    getResponseHeader() {
      return null;
    }

    getAllResponseHeaders() {
      return "";
    }

    abort() {
      this.record.aborted = true;
      this.onabort?.();
    }

    send(body: unknown) {
      this.record.withCredentials = this.withCredentials;
      this.record.body = body;
      recorder.push(this.record);
      if (behavior.hangForAbort) {
        return;
      }
      queueMicrotask(() => {
        for (const step of behavior.progressSteps ?? []) {
          this.upload.onprogress?.({
            lengthComputable: true,
            loaded: step.loaded,
            total: step.total,
          } as ProgressEvent);
        }
        this.onload?.();
      });
    }
  };
}

function sampleUploadResponse() {
  return {
    document: {
      id: DOC_ID,
      workspace_id: WS_ID,
      filename: "policy.pdf",
      sanitized_filename: "policy.pdf",
      content_sha256: "a".repeat(64),
      mime_type: "application/pdf",
      doc_type: "pdf",
      size_bytes: 100,
      page_count: 1,
      status: "queued",
      tags: ["policy"],
      document_date: null,
      document_year: null,
      date_source: "unknown",
      version_label: null,
      version_group_id: null,
      created_at: "2026-12-25T00:00:00Z",
      updated_at: "2026-12-25T00:00:00Z",
    },
    job_id: JOB_ID,
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  resetFrontendEnvCache();
  resetAuthStoreForTests();
});

describe("uploadDocumentPresigned", () => {
  it("PUTs directly to S3 with exact signed headers, progress events, and no auth header, then commits", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_BASE_URL", "https://api.example.com");
    vi.stubEnv("NEXT_PUBLIC_AUTH_TRANSPORT", "bearer");
    vi.stubEnv("NEXT_PUBLIC_UPLOAD_STRATEGY", "presigned_s3");
    resetFrontendEnvCache();
    authStore.getState().setSessionToken("tok-upload");

    const xhrs: RecordedXhr[] = [];
    vi.stubGlobal(
      "XMLHttpRequest",
      createFakeXhrClass(xhrs, {
        status: 200,
        progressSteps: [
          { loaded: 50, total: 100 },
          { loaded: 100, total: 100 },
        ],
      }),
    );

    const calls: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        calls.push(url);
        if (url.endsWith("/upload-url")) {
          return new Response(
            JSON.stringify({
              upload_url: "https://s3.neon.example/bucket/workspaces/ws/tmp/policy.pdf?X-Amz=1",
              storage_key: "workspaces/ws/tmp/policy.pdf",
              expires_in: 900,
              headers: {
                "Content-Type": "application/pdf",
                "Content-Disposition": 'inline; filename="policy.pdf"',
              },
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        return new Response(JSON.stringify(sampleUploadResponse()), {
          status: 202,
          headers: { "Content-Type": "application/json" },
        });
      }),
    );

    const progress: number[] = [];
    const file = new File(["%PDF-1.7"], "policy.pdf", { type: "application/pdf" });
    const res = await uploadDocumentPresigned({
      workspaceId: WS_ID,
      file,
      contentSha256: "a".repeat(64),
      tags: ["policy"],
      onProgress: (p) => progress.push(p.percent),
    });

    expect(res.job_id).toBe(JOB_ID);
    expect(calls).toEqual([
      `https://api.example.com/api/v1/workspaces/${WS_ID}/documents/upload-url`,
      `https://api.example.com/api/v1/workspaces/${WS_ID}/documents/commit-upload`,
    ]);
    expect(xhrs).toHaveLength(1);
    expect(xhrs[0]?.method).toBe("PUT");
    expect(xhrs[0]?.withCredentials).toBe(false);
    expect(xhrs[0]?.headers.Authorization).toBeUndefined();
    expect(xhrs[0]?.headers["Content-Type"]).toBe("application/pdf");
    expect(xhrs[0]?.headers["Content-Disposition"]).toBe('inline; filename="policy.pdf"');
    expect(progress).toEqual([50, 100]);
  });

  it("does not call commit-upload if presigned PUT fails", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_BASE_URL", "https://api.example.com");
    resetFrontendEnvCache();

    const xhrs: RecordedXhr[] = [];
    vi.stubGlobal("XMLHttpRequest", createFakeXhrClass(xhrs, { status: 403 }));

    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          upload_url: "https://s3.neon.example/put",
          storage_key: "key",
          expires_in: 900,
          headers: { "Content-Type": "application/pdf" },
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    const file = new File(["bytes"], "doc.pdf", { type: "application/pdf" });
    await expect(
      uploadDocumentPresigned({ workspaceId: WS_ID, file, contentSha256: "b".repeat(64) }),
    ).rejects.toBeInstanceOf(ApiError);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("aborts presigned PUT cleanly when AbortSignal fires", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_BASE_URL", "https://api.example.com");
    resetFrontendEnvCache();

    const xhrs: RecordedXhr[] = [];
    vi.stubGlobal("XMLHttpRequest", createFakeXhrClass(xhrs, { status: 200, hangForAbort: true }));
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            upload_url: "https://s3.neon.example/put",
            storage_key: "key",
            expires_in: 900,
            headers: { "Content-Type": "application/pdf" },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      ),
    );

    const controller = new AbortController();
    const file = new File(["bytes"], "doc.pdf", { type: "application/pdf" });
    const promise = uploadDocumentPresigned({
      workspaceId: WS_ID,
      file,
      contentSha256: "c".repeat(64),
      signal: controller.signal,
    });
    await new Promise((r) => setTimeout(r, 10));
    controller.abort();

    await expect(promise).rejects.toMatchObject({ name: "AbortError" });
    expect(xhrs[0]?.aborted).toBe(true);
  });
});

describe("uploadDocumentDirect", () => {
  it("normalizes /api/v1 base URL, appends repeated tags FormData fields, and attaches bearer auth", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_BASE_URL", "http://localhost:8000/api/v1/");
    vi.stubEnv("NEXT_PUBLIC_AUTH_TRANSPORT", "bearer");
    vi.stubEnv("NEXT_PUBLIC_UPLOAD_STRATEGY", "direct_backend");
    resetFrontendEnvCache();
    authStore.getState().setSessionToken("tok-direct");

    const xhrs: RecordedXhr[] = [];
    vi.stubGlobal(
      "XMLHttpRequest",
      createFakeXhrClass(xhrs, {
        status: 202,
        responseText: JSON.stringify(sampleUploadResponse()),
        progressSteps: [{ loaded: 10, total: 20 }],
      }),
    );

    const progress: number[] = [];
    const file = new File(["hello"], "policy.pdf", { type: "application/pdf" });
    const res = await uploadDocumentDirect({
      workspaceId: WS_ID,
      file,
      tags: ["circular", "brpd"],
      resolution: "keep_separate",
      onProgress: (p) => progress.push(p.percent),
    });

    expect(res.document.id).toBe(DOC_ID);
    expect(xhrs[0]?.url).toBe(`http://localhost:8000/api/v1/workspaces/${WS_ID}/documents/upload`);
    expect(xhrs[0]?.withCredentials).toBe(false);
    expect(xhrs[0]?.headers.Authorization).toBe("Bearer tok-direct");
    const body = xhrs[0]?.body as FormData;
    expect(body.getAll("tags")).toEqual(["circular", "brpd"]);
    expect(body.get("resolution")).toBe("keep_separate");
    expect(progress).toEqual([50]);
  });
});
