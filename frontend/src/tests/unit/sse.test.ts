import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api/errors";
import { createSseParser, streamChatQuery, streamIngestionEvents } from "@/lib/api/sse";
import { resetFrontendEnvCache } from "@/lib/schemas/env";
import { ChatStreamEventSchema, IngestionStreamEventSchema } from "@/lib/schemas/sse";
import { authStore, resetAuthStoreForTests } from "@/lib/state/auth-store";

const encoder = new TextEncoder();

const MSG_ID = "11111111-1111-4111-8111-111111111111";
const CONV_ID = "22222222-2222-4222-8222-222222222222";
const DOC_ID = "33333333-3333-4333-8333-333333333333";

function makeChunkedStream(chunks: Uint8Array[]): ReadableStream<Uint8Array> {
  return new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(chunk);
      }
      controller.close();
    },
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  resetFrontendEnvCache();
  resetAuthStoreForTests();
});

describe("createSseParser", () => {
  it("decodes multi-byte Bengali UTF-8 codepoints split across 1-byte chunks", () => {
    const bengaliText = "বাংলাদেশ ব্যাংক BRPD-14?";
    const raw =
      `event: token\ndata: ${JSON.stringify({ delta: bengaliText })}\n\n` +
      `event: status\ndata: ${JSON.stringify({ stage: "synthesize", label: "Drafting...", doc_count: 2, referenced_files: ["BRPD_14.pdf"] })}\n\n`;
    const bytes = encoder.encode(raw);

    // Confirm multi-byte UTF-8 Bengali bytes are actually present before slicing 1 byte at a time.
    expect(bytes.byteLength).toBeGreaterThan(raw.length);

    const events: Array<{ event: string; data: string }> = [];
    const parser = createSseParser({
      onEvent: (frame) => events.push({ event: frame.event, data: frame.data }),
    });

    for (let i = 0; i < bytes.byteLength; i += 1) {
      parser.feed(bytes.subarray(i, i + 1));
    }
    parser.flush();

    expect(events).toHaveLength(2);
    expect(events[0]?.event).toBe("token");
    expect(JSON.parse(events[0]?.data ?? "{}")).toEqual({ delta: bengaliText });
    expect(events[1]?.event).toBe("status");
  });

  it("handles CRLF boundaries, split CR/LF pairs, multi-line data, and skips comments", () => {
    const comments: string[] = [];
    const events: Array<{ event: string; data: string; id?: string }> = [];
    const parser = createSseParser({
      onEvent: (frame) => events.push(frame),
      onComment: (text) => comments.push(text),
    });

    parser.feed(encoder.encode(": keepalive\r"));
    parser.feed(encoder.encode("\n\r\n"));
    parser.feed(encoder.encode("id: 42\r\nevent: token\r\ndata: line1\r\ndata: line2\r\n\r\n"));
    parser.flush();

    expect(comments).toEqual(["keepalive"]);
    expect(events).toEqual([{ event: "token", data: "line1\nline2", id: "42" }]);
  });

  it("flushes a complete buffered event on EOF even without a trailing blank line", () => {
    const events: Array<{ event: string; data: string }> = [];
    const parser = createSseParser({
      onEvent: (frame) => events.push({ event: frame.event, data: frame.data }),
    });

    parser.feed(encoder.encode('event: token\ndata: {"delta":"final"}'));
    expect(events).toHaveLength(0);

    parser.flush();
    expect(events).toEqual([{ event: "token", data: '{"delta":"final"}' }]);
  });
});

describe("streamChatQuery", () => {
  it("parses all 8 chat SSE events and skips keepalive comments", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_BASE_URL", "http://localhost:8000");
    vi.stubEnv("NEXT_PUBLIC_AUTH_TRANSPORT", "bearer");
    resetFrontendEnvCache();
    authStore.getState().setSessionToken("tok-sse");

    const frames = [
      ": keepalive\n\n",
      `event: meta\ndata: ${JSON.stringify({
        message_id: MSG_ID,
        conversation_id: CONV_ID,
        pipeline_mode: "provena",
        is_cached_demo: false,
        auto_title: "BRPD-14 summary",
      })}\n\n`,
      `event: status\ndata: ${JSON.stringify({
        stage: "search_hop",
        label: "Cross-checking BRPD_14.pdf...",
        doc_count: 1,
        referenced_files: ["BRPD_14.pdf"],
      })}\n\n`,
      `event: trace_step\ndata: ${JSON.stringify({
        step_order: 1,
        step_type: "classify",
        label: "Classified query",
        referenced_files: [],
        retrieved_count: 0,
        kept_count: 0,
        duration_ms: 12,
        status: "ok",
        summary: { note: "regulatory lookup" },
      })}\n\n`,
      `event: token\ndata: ${JSON.stringify({ delta: "বাংলাদেশ ব্যাংকের নিয়ম [[c1]]" })}\n\n`,
      `event: citation\ndata: ${JSON.stringify({
        citation_key: "c1",
        document_id: DOC_ID,
        document_filename: "BRPD_14.pdf",
        primary_page: 2,
        page_numbers: [2, 3],
        section_heading: "Limits",
        excerpt: "Excerpt text",
        low_ocr_confidence: false,
      })}\n\n`,
      `event: failover_toast\ndata: ${JSON.stringify({
        from_provider: "groq",
        to_provider: "gemini",
        reason_code: "rate_limited",
        message: "Switched provider",
      })}\n\n`,
      `event: done\ndata: ${JSON.stringify({
        message_id: MSG_ID,
        confidence: "high",
        cross_checked_doc_count: 1,
        conflict_status: "none",
        conflict_summary: null,
        abstained: false,
        provider_id: "gemini",
        model_id: "test-model",
        latency_ms: 420,
        input_tokens: 100,
        output_tokens: 50,
        estimated_cost_usd: 0,
        citations: [],
        is_cached_demo: false,
      })}\n\n`,
    ].join("");

    const allBytes = encoder.encode(frames);
    // Split every 7 bytes to cut right across UTF-8 Bengali bytes and JSON boundaries.
    const chunks: Uint8Array[] = [];
    for (let i = 0; i < allBytes.length; i += 7) {
      chunks.push(allBytes.subarray(i, i + 7));
    }

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      expect(String(input)).toBe(`http://localhost:8000/api/v1/conversations/${CONV_ID}/query`);
      const headers = new Headers(init?.headers);
      expect(headers.get("Authorization")).toBe("Bearer tok-sse");
      expect(headers.get("Accept")).toBe("text/event-stream");
      return new Response(makeChunkedStream(chunks), {
        status: 200,
        headers: { "Content-Type": "text/event-stream; charset=utf-8" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    const seen: string[] = [];
    const tokens: string[] = [];

    await streamChatQuery(
      CONV_ID,
      { prompt: "BRPD-14?", pipeline_mode: "provena" },
      {
        onEvent: (event) => {
          expect(ChatStreamEventSchema.safeParse(event).success).toBe(true);
          seen.push(event.event);
          if (event.event === "token") {
            tokens.push(event.data.delta);
          }
        },
      },
    );

    expect(seen).toEqual([
      "meta",
      "status",
      "trace_step",
      "token",
      "citation",
      "failover_toast",
      "done",
    ]);
    expect(tokens.join("")).toBe("বাংলাদেশ ব্যাংকের নিয়ম [[c1]]");
  });

  it("classifies retryable vs fatal SSE error events", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_BASE_URL", "http://localhost:8000");
    resetFrontendEnvCache();

    const makeBody = (code: string, retryAfter: number | null) =>
      `event: error\ndata: ${JSON.stringify({
        code,
        message: "server msg",
        retry_after_seconds: retryAfter,
        partial_saved: false,
      })}\n\n`;

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          makeChunkedStream([encoder.encode(makeBody("ALL_PROVIDERS_RATE_LIMITED", 18))]),
          {
            status: 200,
            headers: { "Content-Type": "text/event-stream" },
          },
        ),
      )
      .mockResolvedValueOnce(
        new Response(makeChunkedStream([encoder.encode(makeBody("WORKSPACE_EMPTY", null))]), {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        }),
      );
    vi.stubGlobal("fetch", fetchMock);

    const received: Array<{ code: string; retryable: boolean; retryAfterSeconds: number | null }> =
      [];
    await streamChatQuery(
      CONV_ID,
      { prompt: "Hello" },
      {
        onEvent: () => {},
        onError: (err) => {
          received.push({
            code: err.code,
            retryable: err.retryable,
            retryAfterSeconds: err.retryAfterSeconds,
          });
        },
      },
    );
    await streamChatQuery(
      CONV_ID,
      { prompt: "Hello" },
      {
        onEvent: () => {},
        onError: (err) => {
          received.push({
            code: err.code,
            retryable: err.retryable,
            retryAfterSeconds: err.retryAfterSeconds,
          });
        },
      },
    );

    expect(received).toEqual([
      { code: "ALL_PROVIDERS_RATE_LIMITED", retryable: true, retryAfterSeconds: 18 },
      { code: "WORKSPACE_EMPTY", retryable: false, retryAfterSeconds: null },
    ]);
  });

  it("aborts cleanly via AbortController and cancels reader", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_BASE_URL", "http://localhost:8000");
    resetFrontendEnvCache();

    const controller = new AbortController();
    const cancelSpy = vi.fn().mockResolvedValue(undefined);
    let emitted = false;

    const stream = new ReadableStream<Uint8Array>({
      pull(ctrl) {
        if (!emitted) {
          emitted = true;
          ctrl.enqueue(encoder.encode('event: token\ndata: {"delta":"first"}\n\n'));
        }
      },
      cancel: cancelSpy,
    });

    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(stream, {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        }),
      ),
    );

    const events: string[] = [];
    await streamChatQuery(
      CONV_ID,
      { prompt: "Stream test" },
      {
        signal: controller.signal,
        onEvent: (event) => {
          events.push(event.event);
          controller.abort();
        },
      },
    );

    expect(events).toEqual(["token"]);
    expect(cancelSpy).toHaveBeenCalledTimes(1);
  });

  it("throws ApiError on pre-stream JSON ErrorEnvelope rejection", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_BASE_URL", "http://localhost:8000");
    resetFrontendEnvCache();

    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            code: "DEMO_RATE_LIMITED",
            message: "Slow down",
            details: null,
            request_id: MSG_ID,
            retry_after_seconds: 30,
          }),
          {
            status: 429,
            headers: {
              "Content-Type": "application/json",
              "Retry-After": "45",
            },
          },
        ),
      ),
    );

    await expect(
      streamChatQuery(CONV_ID, { prompt: "Hi" }, { onEvent: () => {} }),
    ).rejects.toSatisfy((err: unknown) => {
      return (
        err instanceof ApiError &&
        err.code === "DEMO_RATE_LIMITED" &&
        err.retryAfterSeconds === 45 &&
        err.retryable === true
      );
    });
  });
});

describe("streamIngestionEvents", () => {
  it("parses doc_status and page_progress while routing heartbeat separately", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_BASE_URL", "http://localhost:8000");
    resetFrontendEnvCache();

    const body = [
      `event: doc_status\ndata: ${JSON.stringify({
        document_id: DOC_ID,
        status: "processing",
        page_count: 3,
        ready_pages: 1,
        failed_pages: 0,
        pending_vision_pages: 0,
        current_stage: "ocr",
        message: "Parsing page 2",
      })}\n\n`,
      `event: page_progress\ndata: ${JSON.stringify({
        document_id: DOC_ID,
        page_number: 1,
        status: "ready",
        extraction_mode: "digital",
        low_ocr_confidence: false,
        error_message: null,
      })}\n\n`,
      `event: heartbeat\ndata: ${JSON.stringify({ ts: "2026-12-25T00:00:00Z" })}\n\n`,
    ].join("");

    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (input: RequestInfo | URL) => {
        expect(String(input)).toBe(
          `http://localhost:8000/api/v1/workspaces/${CONV_ID}/documents/events?document_id=${DOC_ID}`,
        );
        return new Response(makeChunkedStream([encoder.encode(body)]), {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        });
      }),
    );

    const events: string[] = [];
    const heartbeats: string[] = [];

    await streamIngestionEvents(CONV_ID, {
      documentId: DOC_ID,
      onEvent: (ev) => {
        expect(IngestionStreamEventSchema.safeParse(ev).success).toBe(true);
        events.push(ev.event);
      },
      onHeartbeat: (hb) => heartbeats.push(hb.ts),
    });

    expect(events).toEqual(["doc_status", "page_progress"]);
    expect(heartbeats).toEqual(["2026-12-25T00:00:00Z"]);
  });
});
