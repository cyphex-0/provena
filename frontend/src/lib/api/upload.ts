import { getFrontendEnv, type UploadStrategy } from "@/lib/schemas/env";
import { getBearerToken, recoverFromUnauthorized } from "@/lib/state/auth-store";

import { apiRequest, buildApiUrl } from "./client";
import { ApiError, parseErrorPayload } from "./errors";
import type { components } from "./generated/schema";

export type UploadResolution = "keep_separate" | "supersede";
export type UploadUrlResponse = components["schemas"]["UploadUrlResponse"];
export type DocumentUploadResponse = components["schemas"]["DocumentUploadResponse"];

export interface UploadProgress {
  loaded: number;
  total: number;
  percent: number;
}

export interface UploadDocumentParams {
  workspaceId: string;
  file: File;
  contentSha256?: string;
  resolution?: UploadResolution | null;
  matchedDocumentId?: string | null;
  tags?: string[];
  signal?: AbortSignal;
  onProgress?: (progress: UploadProgress) => void;
  strategy?: UploadStrategy;
}

function createAbortError(): DOMException {
  return new DOMException("Upload aborted", "AbortError");
}

function parseXhrHeaders(rawHeaders: string): Headers {
  const headers = new Headers();
  if (!rawHeaders) {
    return headers;
  }
  for (const line of rawHeaders.split(/\r?\n/)) {
    const idx = line.indexOf(":");
    if (idx > 0) {
      headers.append(line.slice(0, idx).trim(), line.slice(idx + 1).trim());
    }
  }
  return headers;
}

export async function computeFileSha256(file: Blob): Promise<string> {
  const buffer = await file.arrayBuffer();
  const digest = await crypto.subtle.digest("SHA-256", buffer);
  const bytes = new Uint8Array(digest);
  let hex = "";
  for (let i = 0; i < bytes.length; i += 1) {
    hex += (bytes[i] as number).toString(16).padStart(2, "0");
  }
  return hex;
}

function runXhrRequest(options: {
  method: "PUT" | "POST";
  url: string;
  body: Document | XMLHttpRequestBodyInit;
  headers: Record<string, string>;
  withCredentials: boolean;
  signal?: AbortSignal;
  onProgress?: (progress: UploadProgress) => void;
}): Promise<{ status: number; responseText: string; headers: Headers }> {
  return new Promise((resolve, reject) => {
    if (options.signal?.aborted) {
      reject(createAbortError());
      return;
    }

    const xhr = new XMLHttpRequest();
    const onAbort = () => {
      xhr.abort();
    };
    const cleanup = () => {
      options.signal?.removeEventListener("abort", onAbort);
    };

    xhr.open(options.method, options.url, true);
    xhr.withCredentials = options.withCredentials;

    for (const [key, value] of Object.entries(options.headers)) {
      xhr.setRequestHeader(key, value);
    }

    xhr.upload.onprogress = (event) => {
      if (!event.lengthComputable || event.total <= 0) {
        return;
      }
      const percent = Math.min(100, Math.round((event.loaded / event.total) * 100));
      options.onProgress?.({ loaded: event.loaded, total: event.total, percent });
    };

    xhr.onload = () => {
      cleanup();
      resolve({
        status: xhr.status,
        responseText: xhr.responseText ?? "",
        headers: parseXhrHeaders(xhr.getAllResponseHeaders()),
      });
    };

    xhr.onerror = () => {
      cleanup();
      reject(
        new ApiError({
          code: "INTERNAL_ERROR",
          status: 0,
          message: "Network error interrupted the file upload.",
        }),
      );
    };

    xhr.onabort = () => {
      cleanup();
      reject(createAbortError());
    };

    options.signal?.addEventListener("abort", onAbort, { once: true });
    xhr.send(options.body);
  });
}

/**
 * Cloud primary strategy (`presigned_s3`): requests a SigV4 PUT URL, uploads bytes directly
 * to Neon Object Storage / R2 forwarding exact signed `Content-Type` and `Content-Disposition`
 * headers (never proxying 50 MB through Vercel), then commits via `POST /documents/commit-upload`.
 */
export async function uploadDocumentPresigned(
  params: Omit<UploadDocumentParams, "strategy">,
): Promise<DocumentUploadResponse> {
  const contentSha256 = params.contentSha256 ?? (await computeFileSha256(params.file));
  const ws = encodeURIComponent(params.workspaceId);

  const presigned = await apiRequest<UploadUrlResponse>(
    `/api/v1/workspaces/${ws}/documents/upload-url`,
    {
      method: "POST",
      body: {
        filename: params.file.name,
        content_type: params.file.type || null,
        size_bytes: params.file.size,
        content_sha256: contentSha256,
        resolution: params.resolution ?? null,
        matched_document_id: params.matchedDocumentId ?? null,
      },
      signal: params.signal,
    },
  );

  // Forward exact signed headers verbatim; NEVER attach Provena Authorization or cookies to S3 PUT.
  const putHeaders: Record<string, string> = {};
  for (const [key, value] of Object.entries(presigned.headers)) {
    putHeaders[key] = value;
  }

  const putResult = await runXhrRequest({
    method: "PUT",
    url: presigned.upload_url,
    body: params.file,
    headers: putHeaders,
    withCredentials: false,
    signal: params.signal,
    onProgress: params.onProgress,
  });

  if (putResult.status < 200 || putResult.status >= 300) {
    throw parseErrorPayload({
      status: putResult.status,
      bodyText: putResult.responseText,
      headers: putResult.headers,
    });
  }

  return apiRequest<DocumentUploadResponse>(`/api/v1/workspaces/${ws}/documents/commit-upload`, {
    method: "POST",
    body: {
      storage_key: presigned.storage_key,
      filename: params.file.name,
      size_bytes: params.file.size,
      content_sha256: contentSha256,
      resolution: params.resolution ?? null,
      matched_document_id: params.matchedDocumentId ?? null,
      tags: params.tags ?? [],
    },
    signal: params.signal,
  });
}

/**
 * Local Docker default strategy (`direct_backend`): multipart upload sent directly to FastAPI
 * via `XMLHttpRequest` for byte-level progress, reusing `client.ts`'s `buildApiUrl`.
 * Appends repeated `"tags"` entries matching FastAPI `Annotated[list[str] | None, Form()]`.
 */
export async function uploadDocumentDirect(
  params: Omit<UploadDocumentParams, "strategy">,
): Promise<DocumentUploadResponse> {
  const formData = new FormData();
  formData.append("file", params.file, params.file.name);
  if (params.resolution) {
    formData.append("resolution", params.resolution);
  }
  if (params.matchedDocumentId) {
    formData.append("matched_document_id", params.matchedDocumentId);
  }
  for (const tag of params.tags ?? []) {
    formData.append("tags", tag);
  }

  const url = buildApiUrl(
    `/api/v1/workspaces/${encodeURIComponent(params.workspaceId)}/documents/upload`,
  );
  const env = getFrontendEnv();

  const sendOnce = async () => {
    const headers: Record<string, string> = {};
    let bearerToken: string | null = null;
    if (env.authTransport === "bearer") {
      bearerToken = getBearerToken();
      if (bearerToken) {
        headers.Authorization = `Bearer ${bearerToken}`;
      }
    }
    const result = await runXhrRequest({
      method: "POST",
      url,
      body: formData,
      headers,
      withCredentials: env.authTransport === "cookie",
      signal: params.signal,
      onProgress: params.onProgress,
    });
    return { result, bearerToken };
  };

  let attempt = await sendOnce();
  if (
    attempt.result.status === 401 &&
    !attempt.result.responseText.includes('"PROVIDER_AUTH_FAILED"')
  ) {
    const outcome = await recoverFromUnauthorized({ failedToken: attempt.bearerToken });
    if (outcome === "bootstrapped" || outcome === "retry_with_current") {
      attempt = await sendOnce();
    }
  }

  if (attempt.result.status < 200 || attempt.result.status >= 300) {
    throw parseErrorPayload({
      status: attempt.result.status,
      bodyText: attempt.result.responseText,
      headers: attempt.result.headers,
    });
  }

  return JSON.parse(attempt.result.responseText) as DocumentUploadResponse;
}

export function uploadDocument(params: UploadDocumentParams): Promise<DocumentUploadResponse> {
  const strategy = params.strategy ?? getFrontendEnv().uploadStrategy;
  return strategy === "presigned_s3"
    ? uploadDocumentPresigned(params)
    : uploadDocumentDirect(params);
}
