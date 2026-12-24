/**
 * Stateless Content Security Policy builder shared by `src/proxy.ts` and unit tests.
 * Keeps zero mutable globals so Next.js 16 proxy execution stays isolated and predictable.
 */

export interface CspOptions {
  nonce: string;
  isDev: boolean;
  isHttps: boolean;
  apiBaseUrl?: string;
  s3Origin?: string;
  /**
   * When true, `style-src` allows `'unsafe-inline'` instead of `'nonce-...'` so libraries
   * that inject runtime `<style>` tags without a nonce prop (e.g., toast/chart styles) do not break.
   * When false, `<style>` tags require the per-request nonce while `style-src-attr 'unsafe-inline'`
   * still permits DOM `style=""` attributes used by Radix positioning, Progress, Recharts, and pdfjs-dist.
   */
  styleAllowUnsafeInline?: boolean;
}

/**
 * Parses an absolute http(s) URL string into its exact `origin` (scheme + host + optional port).
 * Returns `null` for empty values, relative paths (covered by `'self'`), non-http(s) schemes,
 * wildcard strings, or malformed URLs.
 */
export function parseOrigin(raw?: string): string | null {
  if (!raw) {
    return null;
  }

  const trimmed = raw.trim();
  if (!trimmed || trimmed.startsWith("/") || trimmed.includes("*")) {
    return null;
  }

  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      return null;
    }
    return parsed.origin;
  } catch {
    return null;
  }
}

/**
 * Generates a 128-bit cryptographically random Base64 nonce using Web Crypto APIs,
 * compatible with both Node.js and Edge runtimes without Node-only `Buffer` calls.
 */
export function generateNonce(): string {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);

  let binary = "";
  for (let i = 0; i < bytes.length; i += 1) {
    binary += String.fromCharCode(bytes[i] as number);
  }
  return btoa(binary);
}

function appendUnique(target: string[], value: string | null): void {
  if (value && !target.includes(value)) {
    target.push(value);
  }
}

export function buildCspHeader(options: CspOptions): string {
  const { nonce, isDev, isHttps, apiBaseUrl, s3Origin, styleAllowUnsafeInline = false } = options;

  const parsedApiOrigin = parseOrigin(apiBaseUrl);
  const parsedS3Origin = parseOrigin(s3Origin);

  const scriptSrc = [
    "'self'",
    `'nonce-${nonce}'`,
    "'strict-dynamic'",
    "'wasm-unsafe-eval'",
    "https://challenges.cloudflare.com",
  ];
  if (isDev) {
    scriptSrc.push("'unsafe-eval'");
  }

  const directives: string[] = [
    "default-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
    `script-src ${scriptSrc.join(" ")}`,
  ];

  if (styleAllowUnsafeInline) {
    directives.push("style-src 'self' 'unsafe-inline'");
  } else {
    directives.push(`style-src 'self' 'nonce-${nonce}'`);
    directives.push("style-src-attr 'unsafe-inline'");
  }

  const imgSrc = ["'self'", "blob:", "data:"];
  appendUnique(imgSrc, parsedApiOrigin);
  appendUnique(imgSrc, parsedS3Origin);

  const connectSrc = ["'self'"];
  appendUnique(connectSrc, parsedApiOrigin);
  appendUnique(connectSrc, parsedS3Origin);

  directives.push(
    "font-src 'self'",
    "worker-src 'self' blob:",
    `img-src ${imgSrc.join(" ")}`,
    `connect-src ${connectSrc.join(" ")}`,
    "frame-src https://challenges.cloudflare.com",
  );

  // Local Docker runs NODE_ENV=production over plain http://localhost:3000; only emit
  // upgrade-insecure-requests on HTTPS requests so plain-HTTP local requests never break.
  if (isHttps) {
    directives.push("upgrade-insecure-requests");
  }

  return directives.join("; ");
}
