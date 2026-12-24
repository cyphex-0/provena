import { getFrontendEnv } from "@/lib/schemas/env";
import { getBearerToken, recoverFromUnauthorized } from "@/lib/state/auth-store";
import { extractFilenameFromContentDisposition } from "@/lib/utils/download";

import { ApiError, parseErrorEnvelope } from "./errors";

export type QueryPrimitive = string | number | boolean | null | undefined;
export type QueryParams = Record<string, QueryPrimitive | QueryPrimitive[]>;

export interface ApiRequestOptions {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  query?: QueryParams;
  body?: unknown;
  headers?: HeadersInit;
  signal?: AbortSignal;
  /** Disable automatic single-shot `401` session recovery (e.g. on `/auth/session`, `/login`, `/logout`). */
  skipAuthRecovery?: boolean;
}

export interface ApiDownloadResult {
  blob: Blob;
  filename: string | null;
  contentType: string;
}

const API_PREFIX = "/api/v1";
const NO_AUTH_RECOVERY_PATHS = new Set([
  "/api/v1/auth/session",
  "/api/v1/auth/login",
  "/api/v1/auth/logout",
]);

function normalizeApiPath(rawPath: string): string {
  const withLeadingSlash = rawPath.startsWith("/") ? rawPath : `/${rawPath}`;
  if (withLeadingSlash === API_PREFIX || withLeadingSlash.startsWith(`${API_PREFIX}/`)) {
    return withLeadingSlash;
  }
  return `${API_PREFIX}${withLeadingSlash}`;
}

/**
 * Shared URL builder reused by `client.ts`, `sse.ts`, and `upload.ts` (`uploadDocumentDirect`).
 * Prevents duplicate `/api/v1/api/v1` prefixes when `NEXT_PUBLIC_API_BASE_URL` already includes `/api/v1`.
 */
export function buildApiUrl(path: string, query?: QueryParams): string {
  const base = getFrontendEnv().apiBaseUrl;
  const normalizedPath = normalizeApiPath(path);

  let fullPath: string;
  if (!base) {
    fullPath = normalizedPath;
  } else if (base.endsWith(API_PREFIX) && normalizedPath.startsWith(API_PREFIX)) {
    fullPath = `${base}${normalizedPath.slice(API_PREFIX.length)}`;
  } else {
    fullPath = `${base}${normalizedPath}`;
  }

  if (!query) {
    return fullPath;
  }

  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (Array.isArray(value)) {
      for (const item of value) {
        if (item !== undefined && item !== null) {
          params.append(key, String(item));
        }
      }
    } else if (value !== undefined && value !== null) {
      params.append(key, String(value));
    }
  }

  const qs = params.toString();
  return qs ? `${fullPath}?${qs}` : fullPath;
}

export function buildAuthRequestConfig(extraHeaders?: HeadersInit): {
  headers: Headers;
  credentials: RequestCredentials;
  bearerToken: string | null;
} {
  const env = getFrontendEnv();
  const headers = new Headers(extraHeaders);

  if (env.authTransport === "bearer") {
    const token = getBearerToken();
    if (token && !headers.has("Authorization")) {
      headers.set("Authorization", `Bearer ${token}`);
    }
    return { headers, credentials: "omit", bearerToken: token };
  }

  // `cookie` mode strictly relies on HttpOnly cookies and never sends Authorization.
  headers.delete("Authorization");
  return { headers, credentials: "include", bearerToken: null };
}

function serializeBody(body: unknown, headers: Headers): BodyInit | undefined {
  if (body === undefined || body === null) {
    return undefined;
  }
  if (
    typeof body === "string" ||
    body instanceof FormData ||
    body instanceof Blob ||
    body instanceof URLSearchParams ||
    body instanceof ArrayBuffer
  ) {
    return body;
  }
  if (!headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  return JSON.stringify(body);
}

function shouldRecoverFrom401(response: Response, path: string): boolean {
  if (response.status !== 401) {
    return false;
  }
  if (NO_AUTH_RECOVERY_PATHS.has(normalizeApiPath(path))) {
    return false;
  }
  // Backend maps upstream BYOK auth failures to 502 PROVIDER_AUTH_FAILED (never 401).
  // Check header synchronously so we never tee/buffer or block on an unclosed 401 body.
  return response.headers.get("X-Error-Code") !== "PROVIDER_AUTH_FAILED";
}

/**
 * Low-level authenticated fetch wrapper supporting `cookie` vs `bearer` transport
 * and single-shot `401` session recovery (cancelling the discarded `401` response body
 * before retrying).
 */
export async function apiRawFetch(
  path: string,
  options: ApiRequestOptions = {},
): Promise<Response> {
  const url = buildApiUrl(path, options.query);
  const method = options.method ?? "GET";

  const execute = async () => {
    const { headers, credentials, bearerToken } = buildAuthRequestConfig(options.headers);
    const body = serializeBody(options.body, headers);
    const response = await fetch(url, {
      method,
      headers,
      credentials,
      body,
      signal: options.signal,
    });
    return { response, bearerToken };
  };

  const first = await execute();

  if (options.skipAuthRecovery || !shouldRecoverFrom401(first.response, path)) {
    return first.response;
  }

  const outcome = await recoverFromUnauthorized({ failedToken: first.bearerToken });
  if (outcome === "bootstrapped" || outcome === "retry_with_current") {
    // Release the discarded 401 body stream before issuing the single recovered retry.
    first.response.body?.cancel().catch(() => {});
    const retried = await execute();
    return retried.response;
  }

  return first.response;
}

/**
 * Typed JSON API helper. Returns `undefined as T` cleanly on `204`/`205` or empty response
 * bodies (`Content-Length: 0` or empty text) without throwing a `SyntaxError`.
 */
export async function apiRequest<T>(path: string, options: ApiRequestOptions = {}): Promise<T> {
  const response = await apiRawFetch(path, options);
  if (!response.ok) {
    throw await parseErrorEnvelope(response);
  }

  if (response.status === 204 || response.status === 205) {
    return undefined as T;
  }

  const contentLength = response.headers.get("Content-Length");
  if (contentLength === "0") {
    return undefined as T;
  }

  const text = await response.text();
  if (!text.trim()) {
    return undefined as T;
  }

  try {
    return JSON.parse(text) as T;
  } catch {
    throw new ApiError({
      code: "INTERNAL_ERROR",
      status: response.status,
      message: "Received an unreadable response from the server.",
      requestId: response.headers.get("X-Request-ID"),
    });
  }
}

export async function apiDownload(
  path: string,
  options: ApiRequestOptions = {},
): Promise<ApiDownloadResult> {
  const response = await apiRawFetch(path, options);
  if (!response.ok) {
    throw await parseErrorEnvelope(response);
  }
  const blob = await response.blob();
  const filename = extractFilenameFromContentDisposition(
    response.headers.get("Content-Disposition"),
  );
  const contentType =
    response.headers.get("Content-Type") ?? blob.type ?? "application/octet-stream";
  return { blob, filename, contentType };
}
