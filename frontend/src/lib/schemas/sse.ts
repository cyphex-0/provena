import { z } from "./zod-config";

import {
  ConfidenceSchema,
  ConflictRelationSchema,
  ConflictStatusSchema,
  DocumentStatusSchema,
  ErrorCodeSchema,
  ExtractionModeSchema,
  FailoverReasonCodeSchema,
  PageStatusSchema,
  PipelineModeSchema,
  TraceStepStatusSchema,
  TraceStepTypeSchema,
  UtcDateTimeSchema,
  UuidSchema,
} from "./common";

/** Loose object matching `additionalProperties: true` in `sse-events.schema.json`. */
export const ConflictItemSchema = z.looseObject({
  document_id: UuidSchema,
  document_filename: z.string().min(1),
  primary_page: z.number().int().min(1),
  claim: z.string().min(1),
  effective_date: z.string().nullable().optional(),
  relation: ConflictRelationSchema.nullable().optional(),
});

export const ConflictSummarySchema = z.looseObject({
  summary: z.string().min(1),
  items: z.array(ConflictItemSchema).optional(),
});

export const TraceStepSummarySchema = z.looseObject({
  note: z.string().nullable().optional(),
  sub_queries: z.array(z.string().min(1)).optional(),
  rewrite_query: z.string().nullable().optional(),
  input: z.union([z.record(z.string(), z.unknown()), z.string(), z.null()]).optional(),
  output: z.union([z.record(z.string(), z.unknown()), z.string(), z.null()]).optional(),
});

export const MetaPayloadSchema = z.strictObject({
  message_id: UuidSchema,
  conversation_id: UuidSchema,
  pipeline_mode: PipelineModeSchema,
  is_cached_demo: z.boolean(),
  auto_title: z.string().min(1).nullable().optional(),
});

export const StatusPayloadSchema = z.strictObject({
  stage: z.string().min(1),
  label: z.string().min(1),
  doc_count: z.number().int().min(0),
  referenced_files: z.array(z.string().min(1)),
});

export const TraceStepPayloadSchema = z.strictObject({
  step_order: z.number().int().min(0),
  step_type: TraceStepTypeSchema,
  label: z.string().min(1),
  referenced_files: z.array(z.string().min(1)),
  retrieved_count: z.number().int().min(0),
  kept_count: z.number().int().min(0),
  duration_ms: z.number().int().min(0),
  status: TraceStepStatusSchema,
  summary: TraceStepSummarySchema,
});

export const TokenPayloadSchema = z.strictObject({
  delta: z.string().min(1),
});

export const CitationPayloadSchema = z.strictObject({
  citation_key: z.string().min(1),
  document_id: UuidSchema,
  document_filename: z.string().min(1),
  primary_page: z.number().int().min(1),
  page_numbers: z
    .array(z.number().int().min(1))
    .min(1)
    .refine((pages) => new Set(pages).size === pages.length, {
      message: "page_numbers must be unique.",
    }),
  section_heading: z.string().nullable(),
  excerpt: z.string().min(1),
  low_ocr_confidence: z.boolean(),
});

export const FailoverToastPayloadSchema = z.strictObject({
  from_provider: z.string().min(1),
  to_provider: z.string().min(1),
  reason_code: FailoverReasonCodeSchema,
  message: z.string().min(1),
});

export const DonePayloadSchema = z.strictObject({
  message_id: UuidSchema,
  confidence: ConfidenceSchema,
  cross_checked_doc_count: z.number().int().min(0),
  conflict_status: ConflictStatusSchema,
  conflict_summary: ConflictSummarySchema.nullable().optional(),
  abstained: z.boolean(),
  provider_id: z.string().min(1).nullable(),
  model_id: z.string().min(1).nullable(),
  latency_ms: z.number().int().min(0),
  input_tokens: z.number().int().min(0),
  output_tokens: z.number().int().min(0),
  estimated_cost_usd: z.number().min(0).nullable(),
  citations: z.array(CitationPayloadSchema),
  is_cached_demo: z.boolean(),
});

export const SseErrorPayloadSchema = z.strictObject({
  code: ErrorCodeSchema,
  message: z.string().min(1),
  retry_after_seconds: z.number().int().min(0).nullable().optional(),
  partial_saved: z.boolean(),
});

export const DocStatusPayloadSchema = z.strictObject({
  document_id: UuidSchema,
  status: DocumentStatusSchema,
  page_count: z.number().int().min(0),
  ready_pages: z.number().int().min(0),
  failed_pages: z.number().int().min(0),
  pending_vision_pages: z.number().int().min(0),
  current_stage: z.string().min(1),
  message: z.string(),
});

export const PageProgressPayloadSchema = z.strictObject({
  document_id: UuidSchema,
  page_number: z.number().int().min(1),
  status: PageStatusSchema,
  extraction_mode: ExtractionModeSchema.nullable(),
  low_ocr_confidence: z.boolean(),
  error_message: z.string().nullable().optional(),
});

export const HeartbeatPayloadSchema = z.strictObject({
  ts: UtcDateTimeSchema,
});

export const ChatStreamEventSchema = z.discriminatedUnion("event", [
  z.strictObject({ event: z.literal("meta"), data: MetaPayloadSchema }),
  z.strictObject({ event: z.literal("status"), data: StatusPayloadSchema }),
  z.strictObject({ event: z.literal("trace_step"), data: TraceStepPayloadSchema }),
  z.strictObject({ event: z.literal("token"), data: TokenPayloadSchema }),
  z.strictObject({ event: z.literal("citation"), data: CitationPayloadSchema }),
  z.strictObject({ event: z.literal("failover_toast"), data: FailoverToastPayloadSchema }),
  z.strictObject({ event: z.literal("done"), data: DonePayloadSchema }),
  z.strictObject({ event: z.literal("error"), data: SseErrorPayloadSchema }),
]);

export const IngestionStreamEventSchema = z.discriminatedUnion("event", [
  z.strictObject({ event: z.literal("doc_status"), data: DocStatusPayloadSchema }),
  z.strictObject({ event: z.literal("page_progress"), data: PageProgressPayloadSchema }),
  z.strictObject({ event: z.literal("heartbeat"), data: HeartbeatPayloadSchema }),
]);

export type MetaPayload = z.infer<typeof MetaPayloadSchema>;
export type StatusPayload = z.infer<typeof StatusPayloadSchema>;
export type TraceStepPayload = z.infer<typeof TraceStepPayloadSchema>;
export type TokenPayload = z.infer<typeof TokenPayloadSchema>;
export type CitationPayload = z.infer<typeof CitationPayloadSchema>;
export type FailoverToastPayload = z.infer<typeof FailoverToastPayloadSchema>;
export type DonePayload = z.infer<typeof DonePayloadSchema>;
export type SseErrorPayload = z.infer<typeof SseErrorPayloadSchema>;
export type DocStatusPayload = z.infer<typeof DocStatusPayloadSchema>;
export type PageProgressPayload = z.infer<typeof PageProgressPayloadSchema>;
export type HeartbeatPayload = z.infer<typeof HeartbeatPayloadSchema>;

export type ChatStreamEvent = z.infer<typeof ChatStreamEventSchema>;
export type IngestionStreamEvent = z.infer<typeof IngestionStreamEventSchema>;
