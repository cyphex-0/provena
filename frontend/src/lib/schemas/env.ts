import { z } from "./zod-config";

const TRAILING_SLASHES_RE = /\/+$/;

function normalizeApiBaseUrl(raw: string): string | null {
  const trimmed = raw.trim();
  if (!trimmed) {
    return "";
  }
  if (trimmed.includes("*")) {
    return null;
  }
  if (trimmed.startsWith("/")) {
    if (trimmed.startsWith("//")) {
      return null;
    }
    return trimmed.replace(TRAILING_SLASHES_RE, "");
  }
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      return null;
    }
    return parsed.toString().replace(TRAILING_SLASHES_RE, "");
  } catch {
    return null;
  }
}

function normalizeS3Origin(raw: string): string | null {
  const trimmed = raw.trim();
  if (!trimmed) {
    return "";
  }
  if (trimmed.includes("*")) {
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

const ApiBaseUrlSchema = z
  .string()
  .optional()
  .default("")
  .transform((value, ctx) => {
    const normalized = normalizeApiBaseUrl(value);
    if (normalized === null) {
      ctx.addIssue({
        code: "custom",
        message:
          "NEXT_PUBLIC_API_BASE_URL must be empty, a relative path, or an http(s) URL without wildcards.",
      });
      return z.NEVER;
    }
    return normalized;
  });

const S3OriginSchema = z
  .string()
  .optional()
  .default("")
  .transform((value, ctx) => {
    const normalized = normalizeS3Origin(value);
    if (normalized === null) {
      ctx.addIssue({
        code: "custom",
        message: "NEXT_PUBLIC_S3_ORIGIN must be empty or a valid http(s) origin without wildcards.",
      });
      return z.NEVER;
    }
    return normalized;
  });

export const AuthTransportSchema = z.enum(["cookie", "bearer"]);
export const UploadStrategySchema = z.enum(["direct_backend", "presigned_s3"]);
export const TurnstileModeSchema = z.enum(["off", "optional"]);

export const FrontendEnvSchema = z.object({
  NEXT_PUBLIC_API_BASE_URL: ApiBaseUrlSchema,
  NEXT_PUBLIC_AUTH_TRANSPORT: AuthTransportSchema.optional().default("cookie"),
  NEXT_PUBLIC_UPLOAD_STRATEGY: UploadStrategySchema.optional().default("direct_backend"),
  NEXT_PUBLIC_S3_ORIGIN: S3OriginSchema,
  NEXT_PUBLIC_TURNSTILE_MODE: TurnstileModeSchema.optional().default("off"),
  NEXT_PUBLIC_TURNSTILE_SITE_KEY: z.string().optional().default(""),
});

export type AuthTransport = z.infer<typeof AuthTransportSchema>;
export type UploadStrategy = z.infer<typeof UploadStrategySchema>;
export type TurnstileMode = z.infer<typeof TurnstileModeSchema>;

export interface FrontendEnv {
  apiBaseUrl: string;
  authTransport: AuthTransport;
  uploadStrategy: UploadStrategy;
  s3Origin: string;
  turnstileMode: TurnstileMode;
  turnstileSiteKey: string;
}

export function parseFrontendEnv(raw: Record<string, string | undefined>): FrontendEnv {
  const parsed = FrontendEnvSchema.parse({
    NEXT_PUBLIC_API_BASE_URL: raw.NEXT_PUBLIC_API_BASE_URL || undefined,
    NEXT_PUBLIC_AUTH_TRANSPORT: raw.NEXT_PUBLIC_AUTH_TRANSPORT || undefined,
    NEXT_PUBLIC_UPLOAD_STRATEGY: raw.NEXT_PUBLIC_UPLOAD_STRATEGY || undefined,
    NEXT_PUBLIC_S3_ORIGIN: raw.NEXT_PUBLIC_S3_ORIGIN || undefined,
    NEXT_PUBLIC_TURNSTILE_MODE: raw.NEXT_PUBLIC_TURNSTILE_MODE || undefined,
    NEXT_PUBLIC_TURNSTILE_SITE_KEY: raw.NEXT_PUBLIC_TURNSTILE_SITE_KEY || undefined,
  });

  return {
    apiBaseUrl: parsed.NEXT_PUBLIC_API_BASE_URL,
    authTransport: parsed.NEXT_PUBLIC_AUTH_TRANSPORT,
    uploadStrategy: parsed.NEXT_PUBLIC_UPLOAD_STRATEGY,
    s3Origin: parsed.NEXT_PUBLIC_S3_ORIGIN,
    turnstileMode: parsed.NEXT_PUBLIC_TURNSTILE_MODE,
    turnstileSiteKey: parsed.NEXT_PUBLIC_TURNSTILE_SITE_KEY.trim(),
  };
}

let cachedEnv: FrontendEnv | null = null;

/**
 * Reads each `NEXT_PUBLIC_*` variable via static literal property access so
 * Next.js/Turbopack inlines build-time values into the client bundle.
 */
export function getFrontendEnv(): FrontendEnv {
  if (cachedEnv) {
    return cachedEnv;
  }
  cachedEnv = parseFrontendEnv({
    NEXT_PUBLIC_API_BASE_URL: process.env.NEXT_PUBLIC_API_BASE_URL,
    NEXT_PUBLIC_AUTH_TRANSPORT: process.env.NEXT_PUBLIC_AUTH_TRANSPORT,
    NEXT_PUBLIC_UPLOAD_STRATEGY: process.env.NEXT_PUBLIC_UPLOAD_STRATEGY,
    NEXT_PUBLIC_S3_ORIGIN: process.env.NEXT_PUBLIC_S3_ORIGIN,
    NEXT_PUBLIC_TURNSTILE_MODE: process.env.NEXT_PUBLIC_TURNSTILE_MODE,
    NEXT_PUBLIC_TURNSTILE_SITE_KEY: process.env.NEXT_PUBLIC_TURNSTILE_SITE_KEY,
  });
  return cachedEnv;
}

export function resetFrontendEnvCache(): void {
  cachedEnv = null;
}
