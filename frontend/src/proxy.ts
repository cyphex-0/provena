import { type NextRequest, NextResponse } from "next/server";

import { buildCspHeader, generateNonce } from "@/lib/csp";

/**
 * Next.js 16 CSP proxy (replaces deprecated `middleware.ts`).
 *
 * Rendering trade-off:
 * Issuing a fresh per-request nonce and reading `x-nonce` via `await headers()` in
 * `src/app/layout.tsx` forces dynamic SSR rendering for every matched route, disabling
 * static/ISR caching and Partial Prerendering (PPR) on Vercel Hobby. If public routes
 * later require static CDN caching, see the documented static CSP fallback in `next.config.ts`.
 *
 * `style-src` note:
 * Verified in P20 against installed `sonner@2.0.8` (`dist/index.mjs` `__insertCSS()` injects
 * an un-nonced `<style>` tag at module load with no nonce API). Radix UI, Recharts, and
 * `pdfjs-dist` also emit inline `style=""` attributes. Therefore `styleAllowUnsafeInline` is
 * set to `true` while `script-src` remains strictly nonce-locked (`'nonce-...' 'strict-dynamic'`).
 */
function isHttpsRequest(request: NextRequest): boolean {
  const forwardedProto = request.headers.get("x-forwarded-proto");
  if (forwardedProto) {
    const primary = forwardedProto.split(",")[0]?.trim().toLowerCase();
    return primary === "https";
  }
  return request.nextUrl.protocol === "https:";
}

export function proxy(request: NextRequest): NextResponse {
  const nonce = generateNonce();
  const contentSecurityPolicy = buildCspHeader({
    nonce,
    isDev: process.env.NODE_ENV === "development",
    isHttps: isHttpsRequest(request),
    apiBaseUrl: process.env.NEXT_PUBLIC_API_BASE_URL,
    s3Origin: process.env.NEXT_PUBLIC_S3_ORIGIN,
    styleAllowUnsafeInline: true,
  });

  const requestHeaders = new Headers(request.headers);
  requestHeaders.set("x-nonce", nonce);
  requestHeaders.set("Content-Security-Policy", contentSecurityPolicy);

  const response = NextResponse.next({
    request: {
      headers: requestHeaders,
    },
  });

  response.headers.set("Content-Security-Policy", contentSecurityPolicy);
  response.headers.set("X-Content-Type-Options", "nosniff");
  response.headers.set("Referrer-Policy", "strict-origin-when-cross-origin");
  response.headers.set("Permissions-Policy", "camera=(), microphone=(), geolocation=()");

  return response;
}

export const config = {
  matcher: [
    {
      source: "/((?!_next/static|_next/image|favicon\\.ico|pdf\\.worker\\.min\\.mjs).*)",
      missing: [
        { type: "header", key: "next-router-prefetch" },
        { type: "header", key: "purpose", value: "prefetch" },
      ],
    },
  ],
};
