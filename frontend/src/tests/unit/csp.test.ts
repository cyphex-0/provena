import { describe, expect, it } from "vitest";

import { buildCspHeader, generateNonce, parseOrigin } from "@/lib/csp";

describe("parseOrigin", () => {
  it("extracts exact origin for valid http and https URLs", () => {
    expect(parseOrigin("http://localhost:8000/api/v1")).toBe("http://localhost:8000");
    expect(parseOrigin("https://provena-api.onrender.com/")).toBe(
      "https://provena-api.onrender.com",
    );
    expect(parseOrigin("  https://s3.ap-southeast-1.neon.tech/bucket  ")).toBe(
      "https://s3.ap-southeast-1.neon.tech",
    );
  });

  it("returns null for relative paths, empty strings, wildcards, non-http schemes, or invalid URLs", () => {
    expect(parseOrigin(undefined)).toBeNull();
    expect(parseOrigin("")).toBeNull();
    expect(parseOrigin("   ")).toBeNull();
    expect(parseOrigin("/api/v1")).toBeNull();
    expect(parseOrigin("/documents/123")).toBeNull();
    expect(parseOrigin("https://*.onrender.com")).toBeNull();
    expect(parseOrigin("javascript:alert(1)")).toBeNull();
    expect(parseOrigin("data:text/plain,hello")).toBeNull();
    expect(parseOrigin("not-a-url")).toBeNull();
  });
});

describe("generateNonce", () => {
  it("generates distinct 128-bit Base64 nonces without invalid CSP characters", () => {
    const first = generateNonce();
    const second = generateNonce();

    expect(first).not.toBe(second);
    expect(Buffer.from(first, "base64").byteLength).toBe(16);
    expect(first).toMatch(/^[A-Za-z0-9+/]+={0,2}$/);
  });
});

describe("buildCspHeader", () => {
  it("builds strict production HTTPS CSP with API and conditional S3 origins", () => {
    const csp = buildCspHeader({
      nonce: "dGVzdG5vbmNlMTIzNDU2",
      isDev: false,
      isHttps: true,
      apiBaseUrl: "https://api.example.com/api/v1",
      s3Origin: "https://s3.example.com/bucket",
    });

    expect(csp).toContain("default-src 'self'");
    expect(csp).toContain("object-src 'none'");
    expect(csp).toContain("base-uri 'self'");
    expect(csp).toContain("form-action 'self'");
    expect(csp).toContain("frame-ancestors 'none'");
    expect(csp).toContain(
      "script-src 'self' 'nonce-dGVzdG5vbmNlMTIzNDU2' 'strict-dynamic' 'wasm-unsafe-eval' https://challenges.cloudflare.com",
    );
    expect(csp).not.toContain("'unsafe-eval'");
    expect(csp).toContain("style-src 'self' 'nonce-dGVzdG5vbmNlMTIzNDU2'");
    expect(csp).toContain("style-src-attr 'unsafe-inline'");
    expect(csp).toContain("worker-src 'self' blob:");
    expect(csp).toContain(
      "img-src 'self' blob: data: https://api.example.com https://s3.example.com",
    );
    expect(csp).toContain("connect-src 'self' https://api.example.com https://s3.example.com");
    expect(csp).toContain("frame-src https://challenges.cloudflare.com");
    expect(csp).toContain("upgrade-insecure-requests");
  });

  it("omits S3 origin, wildcards, and upgrade-insecure-requests on local HTTP Docker", () => {
    const csp = buildCspHeader({
      nonce: "YWJjZGVmMDEyMzQ1Njc4OQ==",
      isDev: false,
      isHttps: false,
      apiBaseUrl: "http://localhost:8000",
      s3Origin: "",
    });

    expect(csp).toContain("img-src 'self' blob: data: http://localhost:8000");
    expect(csp).toContain("connect-src 'self' http://localhost:8000");
    expect(csp).not.toContain("*");
    expect(csp).not.toContain("upgrade-insecure-requests");
  });

  it("includes 'unsafe-eval' only in development and ignores relative apiBaseUrl", () => {
    const csp = buildCspHeader({
      nonce: "ZGV2bm9uY2UxMjM0NTY3OA==",
      isDev: true,
      isHttps: false,
      apiBaseUrl: "/api/v1",
      s3Origin: undefined,
    });

    expect(csp).toContain("'unsafe-eval'");
    expect(csp).toContain("connect-src 'self';");
    expect(csp).toContain("img-src 'self' blob: data:;");
  });

  it("supports styleAllowUnsafeInline toggle when runtime style tags lack nonce props", () => {
    const csp = buildCspHeader({
      nonce: "c3R5bGVub25jZTEyMzQ1Ng==",
      isDev: false,
      isHttps: true,
      styleAllowUnsafeInline: true,
    });

    expect(csp).toContain("style-src 'self' 'unsafe-inline'");
    expect(csp).not.toContain("style-src-attr");
  });
});
