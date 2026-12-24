const UNSAFE_FILENAME_CHARS_RE = /[\u0000-\u001F\u007F<>:"/\\|?*]+/g;

function sanitizeDownloadFilename(raw: string): string | null {
  const withoutPaths = raw.replaceAll("\\", "/").split("/").pop() ?? "";
  const cleaned = withoutPaths.replace(UNSAFE_FILENAME_CHARS_RE, "").trim();
  if (!cleaned || cleaned === "." || cleaned === "..") {
    return null;
  }
  return cleaned.slice(0, 200);
}

/**
 * Extracts a safe basename from a `Content-Disposition` header, supporting both
 * RFC 5987 `filename*=UTF-8''...` and quoted/unquoted `filename=...`.
 */
export function extractFilenameFromContentDisposition(header: string | null): string | null {
  if (!header) {
    return null;
  }

  const extMatch = /filename\*\s*=\s*(?:UTF-8''|utf-8'')([^;]+)/i.exec(header);
  if (extMatch?.[1]) {
    const rawEncoded = extMatch[1].trim().replace(/^"(.*)"$/, "$1");
    try {
      const decoded = decodeURIComponent(rawEncoded);
      return sanitizeDownloadFilename(decoded);
    } catch {
      return sanitizeDownloadFilename(rawEncoded);
    }
  }

  const basicMatch = /filename\s*=\s*(?:"([^"]*)"|([^;\s]+))/i.exec(header);
  const candidate = basicMatch?.[1] ?? basicMatch?.[2] ?? "";
  return candidate ? sanitizeDownloadFilename(candidate) : null;
}

export function triggerBlobDownload(blob: Blob, filename: string): void {
  const safeName = sanitizeDownloadFilename(filename) ?? "download";
  const objectUrl = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = objectUrl;
  anchor.download = safeName;
  anchor.rel = "noopener";
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => {
    URL.revokeObjectURL(objectUrl);
  }, 0);
}

/**
 * Named download fallback for presigned S3 GET URLs that may omit or ignore
 * `response-content-disposition` overrides.
 */
export async function downloadFromSignedUrl(
  url: string,
  fallbackFilename: string,
  signal?: AbortSignal,
): Promise<void> {
  const response = await fetch(url, {
    method: "GET",
    credentials: "omit",
    signal,
  });
  if (!response.ok) {
    throw response;
  }
  const blob = await response.blob();
  const filename =
    extractFilenameFromContentDisposition(response.headers.get("Content-Disposition")) ??
    fallbackFilename;
  triggerBlobDownload(blob, filename);
}
