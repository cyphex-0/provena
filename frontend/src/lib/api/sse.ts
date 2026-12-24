import type { z } from "zod";

import {
  ChatStreamEventSchema,
  IngestionStreamEventSchema,
  type ChatStreamEvent,
  type HeartbeatPayload,
  type IngestionStreamEvent,
} from "@/lib/schemas/sse";

import { apiRawFetch, type QueryParams } from "./client";
import { ApiError, isAbortError, parseErrorEnvelope } from "./errors";
import type { components } from "./generated/schema";

export interface RawSseFrame {
  event: string;
  data: string;
  id?: string;
}

export interface SseParserCallbacks {
  onEvent: (frame: RawSseFrame) => void;
  onComment?: (comment: string) => void;
}

export interface SseParser {
  feed: (chunk: Uint8Array) => void;
  flush: () => void;
}

/**
 * Incremental UTF-8 SSE frame parser designed for arbitrary network chunk boundaries
 * (including 1-byte splits inside 3-byte Bengali UTF-8 codepoints and split CRLF pairs).
 * Consumes bytes decoded from `fetch` + `ReadableStream`.
 */
export function createSseParser(callbacks: SseParserCallbacks): SseParser {
  const decoder = new TextDecoder("utf-8", { fatal: false });
  let lineBuffer = "";
  let pendingCarriageReturn = false;

  let currentEvent = "message";
  let dataLines: string[] = [];
  let currentId: string | undefined;

  const dispatchBufferedEvent = () => {
    if (dataLines.length === 0) {
      currentEvent = "message";
      currentId = undefined;
      return;
    }
    const frame: RawSseFrame = {
      event: currentEvent,
      data: dataLines.join("\n"),
      ...(currentId !== undefined ? { id: currentId } : {}),
    };
    currentEvent = "message";
    dataLines = [];
    currentId = undefined;
    callbacks.onEvent(frame);
  };

  const processLine = (line: string) => {
    if (line === "") {
      dispatchBufferedEvent();
      return;
    }

    if (line.startsWith(":")) {
      const comment = line.slice(1).startsWith(" ") ? line.slice(2) : line.slice(1);
      callbacks.onComment?.(comment);
      return;
    }

    const colonIdx = line.indexOf(":");
    const field = colonIdx === -1 ? line : line.slice(0, colonIdx);
    let value = colonIdx === -1 ? "" : line.slice(colonIdx + 1);
    if (value.startsWith(" ")) {
      value = value.slice(1);
    }

    switch (field) {
      case "event":
        currentEvent = value || "message";
        break;
      case "data":
        dataLines.push(value);
        break;
      case "id":
        if (!value.includes("\0")) {
          currentId = value;
        }
        break;
      default:
        // Ignore unknown fields (`retry:` etc.) cleanly per SSE framing rules.
        break;
    }
  };

  const consumeText = (text: string) => {
    let i = 0;
    if (pendingCarriageReturn) {
      pendingCarriageReturn = false;
      if (text[0] === "\n") {
        i = 1;
      }
    }

    for (; i < text.length; i += 1) {
      const ch = text[i];
      if (ch === "\r") {
        processLine(lineBuffer);
        lineBuffer = "";
        if (i + 1 < text.length && text[i + 1] === "\n") {
          i += 1;
        } else if (i + 1 === text.length) {
          pendingCarriageReturn = true;
        }
      } else if (ch === "\n") {
        processLine(lineBuffer);
        lineBuffer = "";
      } else {
        lineBuffer += ch;
      }
    }
  };

  return {
    feed(chunk: Uint8Array) {
      if (chunk.byteLength === 0) {
        return;
      }
      consumeText(decoder.decode(chunk, { stream: true }));
    },

    flush() {
      const tail = decoder.decode();
      if (tail) {
        consumeText(tail);
      }
      if (lineBuffer.length > 0) {
        processLine(lineBuffer);
        lineBuffer = "";
      }
      // Flush any complete buffered event on EOF even without a trailing blank line.
      dispatchBufferedEvent();
    },
  };
}

export interface StreamSseOptions<TEvent extends { event: string; data: unknown }> {
  schema: z.ZodType<TEvent>;
  method?: "GET" | "POST";
  query?: QueryParams;
  body?: unknown;
  headers?: HeadersInit;
  signal?: AbortSignal;
  skipAuthRecovery?: boolean;
  onEvent: (event: TEvent) => void;
  onHeartbeat?: (payload: HeartbeatPayload) => void;
  onComment?: (comment: string) => void;
  onError?: (error: ApiError, details: { partialSaved: boolean }) => void;
}

function mergeSignals(caller?: AbortSignal): {
  signal: AbortSignal;
  abort: () => void;
  cleanup: () => void;
} {
  const internal = new AbortController();
  const onCallerAbort = () => internal.abort(caller?.reason);

  if (caller) {
    if (caller.aborted) {
      internal.abort(caller.reason);
    } else {
      caller.addEventListener("abort", onCallerAbort, { once: true });
    }
  }

  return {
    signal: internal.signal,
    abort: () => internal.abort(),
    cleanup: () => {
      caller?.removeEventListener("abort", onCallerAbort);
    },
  };
}

/**
 * Streams server-sent events via `fetch` + `ReadableStream` + `AbortController`.
 * Supports `POST` bodies, `Authorization: Bearer` headers, multi-byte UTF-8 Bengali
 * chunk splits, keepalive comments, Zod schema validation, and clean abort cancellation.
 */
export async function streamSse<TEvent extends { event: string; data: unknown }>(
  path: string,
  options: StreamSseOptions<TEvent>,
): Promise<void> {
  const headers = new Headers(options.headers);
  if (!headers.has("Accept")) {
    headers.set("Accept", "text/event-stream");
  }

  const merged = mergeSignals(options.signal);
  let reader: ReadableStreamDefaultReader<Uint8Array> | null = null;

  try {
    if (merged.signal.aborted) {
      return;
    }

    const response = await apiRawFetch(path, {
      method: options.method ?? "GET",
      query: options.query,
      body: options.body,
      headers,
      signal: merged.signal,
      skipAuthRecovery: options.skipAuthRecovery,
    });

    if (!response.ok) {
      throw await parseErrorEnvelope(response);
    }

    if (!response.body) {
      throw new ApiError({
        code: "INTERNAL_ERROR",
        status: response.status,
        message: "Streaming response did not include a readable body.",
        requestId: response.headers.get("X-Request-ID"),
      });
    }

    reader = response.body.getReader();

    const parser = createSseParser({
      onComment: options.onComment,
      onEvent: (frame) => {
        if (merged.signal.aborted) {
          return;
        }
        let parsedJson: unknown;
        try {
          parsedJson = JSON.parse(frame.data);
        } catch {
          options.onError?.(
            new ApiError({
              code: "INTERNAL_ERROR",
              status: response.status,
              message: "Received a malformed streaming event payload.",
              requestId: response.headers.get("X-Request-ID"),
            }),
            { partialSaved: false },
          );
          return;
        }

        const validated = options.schema.safeParse({ event: frame.event, data: parsedJson });
        if (!validated.success) {
          options.onError?.(
            new ApiError({
              code: "INTERNAL_ERROR",
              status: response.status,
              message: "Received a streaming event that did not match the API contract.",
              details: validated.error.issues,
              requestId: response.headers.get("X-Request-ID"),
            }),
            { partialSaved: false },
          );
          return;
        }

        const event = validated.data;
        if (event.event === "heartbeat") {
          options.onHeartbeat?.(event.data as HeartbeatPayload);
          return;
        }

        if (event.event === "error") {
          const payload = event.data as {
            code: ApiError["code"];
            message: string;
            retry_after_seconds?: number | null;
            partial_saved: boolean;
          };
          const apiErr = new ApiError({
            code: payload.code,
            status: response.status,
            serverMessage: payload.message,
            retryAfterSeconds: payload.retry_after_seconds ?? null,
            requestId: response.headers.get("X-Request-ID"),
          });
          options.onError?.(apiErr, { partialSaved: payload.partial_saved });
          return;
        }

        options.onEvent(event);
      },
    });

    while (true) {
      if (merged.signal.aborted) {
        break;
      }
      const { value, done } = await reader.read();
      if (done) {
        break;
      }
      if (value) {
        parser.feed(value);
      }
      if (merged.signal.aborted) {
        break;
      }
    }

    if (!merged.signal.aborted) {
      parser.flush();
    }
  } catch (error) {
    if (isAbortError(error) || merged.signal.aborted) {
      return;
    }
    throw error;
  } finally {
    if (reader) {
      if (merged.signal.aborted) {
        await reader.cancel().catch(() => {});
      }
      try {
        reader.releaseLock();
      } catch {
        // Reader may already be released or errored.
      }
    }
    merged.cleanup();
  }
}

export type ChatQueryRequest = components["schemas"]["ChatQueryRequest"];
export type ChatQueryInput = Omit<ChatQueryRequest, "pipeline_mode"> & {
  pipeline_mode?: ChatQueryRequest["pipeline_mode"];
};

export interface StreamChatQueryOptions {
  signal?: AbortSignal;
  onEvent: (event: ChatStreamEvent) => void;
  onHeartbeat?: (payload: HeartbeatPayload) => void;
  onComment?: (comment: string) => void;
  onError?: (error: ApiError, details: { partialSaved: boolean }) => void;
}

export function streamChatQuery(
  conversationId: string,
  payload: ChatQueryInput,
  options: StreamChatQueryOptions,
): Promise<void> {
  const normalizedBody: ChatQueryRequest = {
    ...payload,
    pipeline_mode: payload.pipeline_mode ?? "provena",
  };
  return streamSse<ChatStreamEvent>(
    `/api/v1/conversations/${encodeURIComponent(conversationId)}/query`,
    {
      method: "POST",
      body: normalizedBody,
      schema: ChatStreamEventSchema,
      signal: options.signal,
      onEvent: options.onEvent,
      onHeartbeat: options.onHeartbeat,
      onComment: options.onComment,
      onError: options.onError,
    },
  );
}

export interface StreamIngestionEventsOptions {
  documentId?: string;
  signal?: AbortSignal;
  onEvent: (event: IngestionStreamEvent) => void;
  onHeartbeat?: (payload: HeartbeatPayload) => void;
  onComment?: (comment: string) => void;
  onError?: (error: ApiError, details: { partialSaved: boolean }) => void;
}

export function streamIngestionEvents(
  workspaceId: string,
  options: StreamIngestionEventsOptions,
): Promise<void> {
  return streamSse<IngestionStreamEvent>(
    `/api/v1/workspaces/${encodeURIComponent(workspaceId)}/documents/events`,
    {
      method: "GET",
      query: { document_id: options.documentId },
      schema: IngestionStreamEventSchema,
      signal: options.signal,
      onEvent: options.onEvent,
      onHeartbeat: options.onHeartbeat,
      onComment: options.onComment,
      onError: options.onError,
    },
  );
}
