import { ALL_ERROR_CODES, ErrorEnvelopeSchema, type ErrorCode } from "@/lib/schemas/common";
import { formatRetryCountdown } from "@/lib/utils/format";

export { ALL_ERROR_CODES, type ErrorCode };

export interface ErrorCopyDescriptor {
  userMessage: string;
  actionHint: string;
  retryable: boolean;
}

/** Complete actionable copy registry for all 24 stable machine error codes (`docs/master-api-contract.md §4.2`). */
export const ERROR_COPY_MAP: Record<ErrorCode, ErrorCopyDescriptor> = {
  VALIDATION_ERROR: {
    userMessage: "Some submitted details are invalid.",
    actionHint: "Check the highlighted fields and try again.",
    retryable: false,
  },
  UNAUTHORIZED: {
    userMessage: "Your session has expired or could not be verified.",
    actionHint: "Refresh the page or sign in again to continue.",
    retryable: false,
  },
  FORBIDDEN: {
    userMessage: "You do not have permission to perform this action.",
    actionHint: "Switch to a workspace you own or verify your session.",
    retryable: false,
  },
  DEMO_READ_ONLY: {
    userMessage: "The shared Demo Workspace is read-only.",
    actionHint: "Create your own workspace to upload, edit, or run live evaluations.",
    retryable: false,
  },
  NOT_FOUND: {
    userMessage: "The requested item could not be found.",
    actionHint: "It may have been deleted or belongs to another workspace.",
    retryable: false,
  },
  FILE_TOO_LARGE: {
    userMessage: "This file exceeds the maximum allowed upload size.",
    actionHint: "Compress or split the document and upload again.",
    retryable: false,
  },
  TOO_MANY_FILES: {
    userMessage: "Too many files were selected in a single batch.",
    actionHint: "Upload fewer files at a time and try again.",
    retryable: false,
  },
  UNSUPPORTED_FILE_TYPE: {
    userMessage: "This file type is not supported.",
    actionHint: "Upload PDF, PNG, JPG, WebP, Markdown, TXT, or CSV files.",
    retryable: false,
  },
  ENCRYPTED_OR_CORRUPTED_FILE: {
    userMessage: "Cannot read encrypted or corrupted file.",
    actionHint: "Remove the password or re-export the file before uploading.",
    retryable: false,
  },
  DUPLICATE_SKIPPED: {
    userMessage: "Already indexed — skipped to save quota.",
    actionHint: "Open the existing document in your library instead.",
    retryable: false,
  },
  VERSION_CONFLICT: {
    userMessage: "A document with this filename already exists with different content.",
    actionHint: "Choose whether to keep it separate or mark it as a superseding update.",
    retryable: false,
  },
  WORKSPACE_EMPTY: {
    userMessage: "Upload at least one document to start querying.",
    actionHint: "Add files in the Document Library or load the sample pack.",
    retryable: false,
  },
  REINDEX_REQUIRED: {
    userMessage: "This workspace uses an older embedding space.",
    actionHint: "Re-index the workspace before running new queries or evaluations.",
    retryable: false,
  },
  ALL_PROVIDERS_RATE_LIMITED: {
    userMessage: "All active AI providers are temporarily rate-limited.",
    actionHint: "Wait for cooldown to finish or add your own API key in Settings.",
    retryable: true,
  },
  DEMO_QUOTA_EXHAUSTED: {
    userMessage: "The daily shared demo quota has been reached.",
    actionHint: "Try again after reset or add your own API key in Settings.",
    retryable: true,
  },
  DEMO_RATE_LIMITED: {
    userMessage: "You have reached the temporary Demo query rate limit.",
    actionHint: "Pause briefly before sending another custom Demo question.",
    retryable: true,
  },
  TURNSTILE_REQUIRED: {
    userMessage: "Quick verification is required for custom Demo queries.",
    actionHint: "Complete the verification check and resend your question.",
    retryable: false,
  },
  TURNSTILE_FAILED: {
    userMessage: "Verification failed or expired.",
    actionHint: "Complete a fresh verification check and try again.",
    retryable: true,
  },
  SSRF_BLOCKED: {
    userMessage: "That custom endpoint URL is blocked by security policy.",
    actionHint: "Use a public HTTPS endpoint (private/local network hosts are blocked).",
    retryable: false,
  },
  PROVIDER_AUTH_FAILED: {
    userMessage: "The AI provider rejected the configured API key.",
    actionHint: "Update your key in Settings and run Test Connection.",
    retryable: false,
  },
  PROVIDER_TIMEOUT: {
    userMessage: "The AI provider timed out before completing the response.",
    actionHint: "Retry the request or switch provider priority in Settings.",
    retryable: true,
  },
  VISION_LIMIT_REACHED: {
    userMessage: "Vision parsing paused after reaching the per-job page limit.",
    actionHint: "Completed pages are indexed — select Continue Vision Parsing or add a BYOK key.",
    retryable: false,
  },
  EXPORT_PDF_FALLBACK_REQUIRED: {
    userMessage: "PDF export is temporarily unavailable or timed out.",
    actionHint: "Download the Markdown report instead for instant export.",
    retryable: false,
  },
  INTERNAL_ERROR: {
    userMessage: "An unexpected server error occurred.",
    actionHint: "Please try again in a moment.",
    retryable: true,
  },
};

export function formatErrorMessage(code: ErrorCode, retryAfterSeconds?: number | null): string {
  const base = ERROR_COPY_MAP[code].userMessage;
  if (
    retryAfterSeconds !== null &&
    retryAfterSeconds !== undefined &&
    Number.isFinite(retryAfterSeconds) &&
    retryAfterSeconds > 0 &&
    (code === "ALL_PROVIDERS_RATE_LIMITED" ||
      code === "DEMO_QUOTA_EXHAUSTED" ||
      code === "DEMO_RATE_LIMITED")
  ) {
    return `${base} Retry in ${formatRetryCountdown(retryAfterSeconds)}.`;
  }
  return base;
}

/**
 * Parses HTTP `Retry-After` headers supporting both integer delta-seconds and HTTP-date strings.
 * Returns `null` when missing, negative, or unparseable.
 */
export function parseRetryAfterSeconds(headerValue: string | null): number | null {
  if (!headerValue) {
    return null;
  }
  const trimmed = headerValue.trim();
  if (!trimmed) {
    return null;
  }
  if (/^-?\d+$/.test(trimmed)) {
    const parsed = Number.parseInt(trimmed, 10);
    return parsed >= 0 ? parsed : null;
  }
  const timestamp = Date.parse(trimmed);
  if (Number.isNaN(timestamp)) {
    return null;
  }
  const delta = Math.ceil((timestamp - Date.now()) / 1000);
  return Math.max(0, delta);
}

export interface ApiErrorInit {
  code: ErrorCode;
  status: number;
  message?: string;
  serverMessage?: string | null;
  details?: unknown;
  requestId?: string | null;
  retryAfterSeconds?: number | null;
}

export class ApiError extends Error {
  readonly code: ErrorCode;
  readonly status: number;
  readonly serverMessage: string | null;
  readonly details: unknown;
  readonly requestId: string | null;
  readonly retryAfterSeconds: number | null;
  readonly retryable: boolean;
  readonly actionHint: string;

  constructor(init: ApiErrorInit) {
    const descriptor = ERROR_COPY_MAP[init.code];
    const retryAfterSeconds = init.retryAfterSeconds ?? null;
    const message = init.message ?? formatErrorMessage(init.code, retryAfterSeconds);
    super(message);
    this.name = "ApiError";
    this.code = init.code;
    this.status = init.status;
    this.serverMessage = init.serverMessage ?? null;
    this.details = init.details ?? null;
    this.requestId = init.requestId ?? null;
    this.retryAfterSeconds = retryAfterSeconds;
    this.retryable = descriptor.retryable;
    this.actionHint = descriptor.actionHint;
  }
}

function fallbackCodeFromStatus(status: number): ErrorCode {
  switch (status) {
    case 400:
    case 422:
      return "VALIDATION_ERROR";
    case 401:
      return "UNAUTHORIZED";
    case 403:
      return "FORBIDDEN";
    case 404:
      return "NOT_FOUND";
    case 413:
      return "FILE_TOO_LARGE";
    case 415:
      return "UNSUPPORTED_FILE_TYPE";
    case 429:
      return "ALL_PROVIDERS_RATE_LIMITED";
    case 504:
      return "PROVIDER_TIMEOUT";
    default:
      return "INTERNAL_ERROR";
  }
}

export function isAbortError(error: unknown): boolean {
  return (
    (error instanceof DOMException && error.name === "AbortError") ||
    (error instanceof Error && error.name === "AbortError")
  );
}

/**
 * Shared error parser for both `fetch` (`client.ts` / `sse.ts`) and `XMLHttpRequest` (`upload.ts`).
 * Never leaks raw HTML error pages or stack traces into user-facing messages.
 */
export function parseErrorPayload(input: {
  status: number;
  bodyText: string;
  headers: Headers;
}): ApiError {
  const headerRetryAfter = parseRetryAfterSeconds(input.headers.get("Retry-After"));
  const headerRequestId = input.headers.get("X-Request-ID")?.trim() || null;

  if (input.bodyText.trim()) {
    try {
      const json: unknown = JSON.parse(input.bodyText);
      const envelope = ErrorEnvelopeSchema.safeParse(json);
      if (envelope.success) {
        const retryAfter = headerRetryAfter ?? envelope.data.retry_after_seconds ?? null;
        return new ApiError({
          code: envelope.data.code,
          status: input.status,
          message: formatErrorMessage(envelope.data.code, retryAfter),
          serverMessage: envelope.data.message,
          details: envelope.data.details ?? null,
          requestId: envelope.data.request_id || headerRequestId,
          retryAfterSeconds: retryAfter,
        });
      }

      if (
        json !== null &&
        typeof json === "object" &&
        "detail" in json &&
        Array.isArray((json as { detail: unknown }).detail)
      ) {
        return new ApiError({
          code: "VALIDATION_ERROR",
          status: input.status,
          details: (json as { detail: unknown }).detail,
          requestId: headerRequestId,
          retryAfterSeconds: headerRetryAfter,
        });
      }
    } catch {
      // Non-JSON / HTML proxy error body falls through to safe status-mapped copy.
    }
  }

  const code = fallbackCodeFromStatus(input.status);
  return new ApiError({
    code,
    status: input.status,
    requestId: headerRequestId,
    retryAfterSeconds: headerRetryAfter,
  });
}

export async function parseErrorEnvelope(response: Response): Promise<ApiError> {
  let bodyText = "";
  try {
    bodyText = await response.text();
  } catch {
    bodyText = "";
  }
  return parseErrorPayload({
    status: response.status,
    bodyText,
    headers: response.headers,
  });
}
