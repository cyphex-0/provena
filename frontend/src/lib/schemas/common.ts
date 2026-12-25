import { z } from "./zod-config";

/** Canonical hyphenated UUID regex matching `contracts/sse-events.schema.json`. */
export const UUID_PATTERN =
  /^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/;

/** RFC 3339 / ISO-8601 UTC timestamp regex matching `contracts/sse-events.schema.json`. */
export const UTC_DATETIME_PATTERN =
  /^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])T([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9](\.[0-9]{1,9})?(Z|\+00:00)$/;

export const UuidSchema = z.string().regex(UUID_PATTERN, "Must be a valid UUID string.");
export const UtcDateTimeSchema = z
  .string()
  .regex(UTC_DATETIME_PATTERN, "Must be a valid UTC RFC 3339 timestamp.");

export const ALL_ERROR_CODES = [
  "VALIDATION_ERROR",
  "UNAUTHORIZED",
  "FORBIDDEN",
  "DEMO_READ_ONLY",
  "NOT_FOUND",
  "FILE_TOO_LARGE",
  "TOO_MANY_FILES",
  "UNSUPPORTED_FILE_TYPE",
  "ENCRYPTED_OR_CORRUPTED_FILE",
  "DUPLICATE_SKIPPED",
  "VERSION_CONFLICT",
  "WORKSPACE_EMPTY",
  "REINDEX_REQUIRED",
  "ALL_PROVIDERS_RATE_LIMITED",
  "DEMO_QUOTA_EXHAUSTED",
  "DEMO_RATE_LIMITED",
  "TURNSTILE_REQUIRED",
  "TURNSTILE_FAILED",
  "SSRF_BLOCKED",
  "PROVIDER_AUTH_FAILED",
  "PROVIDER_TIMEOUT",
  "VISION_LIMIT_REACHED",
  "EXPORT_PDF_FALLBACK_REQUIRED",
  "INTERNAL_ERROR",
] as const;

export const ErrorCodeSchema = z.enum(ALL_ERROR_CODES);
export type ErrorCode = z.infer<typeof ErrorCodeSchema>;

export const ErrorEnvelopeSchema = z.object({
  code: ErrorCodeSchema,
  message: z.string().min(1),
  details: z.unknown().optional(),
  request_id: z.string().min(1),
  retry_after_seconds: z.number().int().min(0).nullable().optional(),
});
export type ErrorEnvelope = z.infer<typeof ErrorEnvelopeSchema>;

export const PipelineModeSchema = z.enum(["provena", "basic_baseline"]);
export type PipelineMode = z.infer<typeof PipelineModeSchema>;

export const ConfidenceSchema = z.enum(["high", "medium", "not_found"]);
export type Confidence = z.infer<typeof ConfidenceSchema>;

export const ConflictStatusSchema = z.enum(["none", "update_detected", "unresolved_conflict"]);
export type ConflictStatus = z.infer<typeof ConflictStatusSchema>;

export const ConflictRelationSchema = z.enum([
  "supersedes",
  "amends",
  "references",
  "contradicts",
  "dated_override",
]);
export type ConflictRelation = z.infer<typeof ConflictRelationSchema>;

export const TraceStepTypeSchema = z.enum([
  "classify",
  "followup_resolve",
  "decompose",
  "search_hop",
  "rerank",
  "conflict_check",
  "self_grade",
  "rewrite",
  "synthesize",
  "verify_citations",
  "failover",
]);
export type TraceStepType = z.infer<typeof TraceStepTypeSchema>;

export const TraceStepStatusSchema = z.enum(["running", "ok", "skipped", "warning", "error"]);
export type TraceStepStatus = z.infer<typeof TraceStepStatusSchema>;

export const FailoverReasonCodeSchema = z.enum([
  "rate_limited",
  "quota_exhausted",
  "timeout",
  "provider_5xx",
  "connection_error",
  "provider_auth_failed",
  "invalid_response",
  "token_budget_exceeded",
  "cooldown_skip",
  "model_unavailable",
]);
export type FailoverReasonCode = z.infer<typeof FailoverReasonCodeSchema>;

export const DocumentStatusSchema = z.enum([
  "queued",
  "triage",
  "processing",
  "partial",
  "pending_vision_limit",
  "ready",
  "failed",
  "cancelled",
]);
export type DocumentStatus = z.infer<typeof DocumentStatusSchema>;

export const PageStatusSchema = z.enum([
  "queued",
  "processing",
  "ready",
  "failed",
  "pending_vision_limit",
  "skipped",
]);
export type PageStatus = z.infer<typeof PageStatusSchema>;

export const ExtractionModeSchema = z.enum(["digital", "vision", "skipped_blank", "text_direct"]);
export type ExtractionMode = z.infer<typeof ExtractionModeSchema>;
