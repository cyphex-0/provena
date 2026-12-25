import type { NextConfig } from "next";

/**
 * Per-request nonce CSP lives in `src/proxy.ts` (Next.js 16 replacement for `middleware.ts`).
 * Trade-off: reading `x-nonce` via `await headers()` in `src/app/layout.tsx` opts routes into
 * dynamic SSR rendering (disabling static/ISR caching and PPR on Vercel Hobby).
 *
 * Static-caching fallback (if public routes ever need CDN static caching without nonces):
 * remove `src/proxy.ts` and `await headers()` in `layout.tsx`, then define a static `headers()`
 * rule here using `'unsafe-inline'` for `script-src`/`style-src` plus `'wasm-unsafe-eval'`,
 * `worker-src 'self' blob:`, API/S3 origins, and `https://challenges.cloudflare.com`.
 */
const nextConfig: NextConfig = {
  output: process.env.VERCEL ? undefined : "standalone",
  poweredByHeader: false,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
    resolveAlias: {
      canvas: "./empty-module.ts",
    },
  },
};

export default nextConfig;
