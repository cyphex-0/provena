import type { components } from "@/lib/api/generated/schema";
import {
  ConflictRelationSchema,
  UUID_PATTERN,
  type Confidence,
  type ConflictRelation,
  type ConflictStatus,
} from "@/lib/schemas/common";
import {
  ConflictSummarySchema,
  type CitationPayload,
  type StatusPayload,
  type TraceStepPayload,
} from "@/lib/schemas/sse";
import type { InspectorTab } from "@/lib/state/ui-store";

export type CitationItem = components["schemas"]["CitationItem"];
export type MessageItem = components["schemas"]["MessageItem"];

export type ScopeMode = "all" | "documents" | "tags";

export interface ChatScopeSelection {
  mode: ScopeMode;
  documentIds: string[];
  tags: string[];
}

export const DEFAULT_CHAT_SCOPE: ChatScopeSelection = {
  mode: "all",
  documentIds: [],
  tags: [],
};

/** Matches `_SEARCHABLE_DOC_STATUSES` in `backend/src/provena/api/v1/chat.py`. */
export const SEARCHABLE_DOC_STATUSES: ReadonlySet<string> = new Set([
  "ready",
  "partial",
  "pending_vision_limit",
]);

export interface NormalizedConflictItem {
  document_id: string;
  document_filename: string;
  primary_page: number;
  claim: string;
  effective_date: string | null;
  relation: ConflictRelation | null;
}

export interface NormalizedConflictSummary {
  summary: string;
  items: NormalizedConflictItem[];
}

export type ChatMessageStatus = "streaming" | "complete" | "stopped" | "error";

export interface ChatMessageEntry {
  id: string;
  serverMessageId: string | null;
  role: "user" | "assistant";
  contentMarkdown: string;
  status: ChatMessageStatus;
  confidence: Confidence | null;
  crossCheckedDocCount: number;
  conflictStatus: ConflictStatus;
  conflictSummary: NormalizedConflictSummary | null;
  abstained: boolean;
  isCachedDemo: boolean;
  pipelineMode: string;
  providerId: string | null;
  modelId: string | null;
  latencyMs: number | null;
  inputTokens: number;
  outputTokens: number;
  estimatedCostUsd: number | null;
  citations: CitationItem[];
  traceStepCount: number;
  errorCode: string | null;
  errorMessage: string | null;
  createdAt: string;
  liveStatus: StatusPayload | null;
}

export type RateLimitErrorCode =
  "ALL_PROVIDERS_RATE_LIMITED" | "DEMO_QUOTA_EXHAUSTED" | "DEMO_RATE_LIMITED";

export interface RateLimitBannerState {
  code: RateLimitErrorCode;
  message: string;
  retryAfterSeconds: number;
  expiresAtMs: number;
}

/**
 * Contract exposed by `ChatWorkbench` (`P24`) so the Right Dual-Tab Inspector Pane (`P25`)
 * mounts cleanly without modifying Center Pane internals.
 */
export interface RightInspectorSlotProps {
  open: boolean;
  tab: InspectorTab;
  activeCitation: CitationPayload | null;
  activeTraceMessageId: string | null;
  streamingTraceMessageId?: string | null;
  streamingTraceSteps: TraceStepPayload[];
  isTraceStreaming: boolean;
  workspaceId: string | null;
  onClose: () => void;
  onTabChange: (tab: InspectorTab) => void;
}

export function normalizeConfidence(raw: string | null | undefined): Confidence | null {
  if (raw === "high" || raw === "medium" || raw === "not_found") {
    return raw;
  }
  return null;
}

export function normalizeConflictStatus(raw: string | null | undefined): ConflictStatus {
  if (raw === "update_detected" || raw === "unresolved_conflict") {
    return raw;
  }
  return "none";
}

export function normalizeConflictSummary(raw: unknown): NormalizedConflictSummary | null {
  if (!raw || typeof raw !== "object") {
    return null;
  }
  const parsed = ConflictSummarySchema.safeParse(raw);
  if (!parsed.success) {
    return null;
  }
  const items: NormalizedConflictItem[] = [];
  for (const item of parsed.data.items ?? []) {
    const relationParsed = item.relation ? ConflictRelationSchema.safeParse(item.relation) : null;
    items.push({
      document_id: item.document_id,
      document_filename: item.document_filename,
      primary_page: item.primary_page,
      claim: item.claim,
      effective_date: item.effective_date ?? null,
      relation: relationParsed?.success ? relationParsed.data : null,
    });
  }
  return {
    summary: parsed.data.summary,
    items,
  };
}

export function normalizeMessageStatus(raw: string): ChatMessageStatus {
  if (raw === "streaming" || raw === "stopped" || raw === "error") {
    return raw;
  }
  return "complete";
}

export function fromMessageItem(item: MessageItem): ChatMessageEntry {
  return {
    id: item.id,
    serverMessageId: item.id,
    role: item.role === "user" ? "user" : "assistant",
    contentMarkdown: item.content_markdown,
    status: normalizeMessageStatus(item.status),
    confidence: normalizeConfidence(item.confidence),
    crossCheckedDocCount: item.cross_checked_doc_count,
    conflictStatus: normalizeConflictStatus(item.conflict_status),
    conflictSummary: normalizeConflictSummary(item.conflict_summary),
    abstained: item.abstained,
    isCachedDemo: item.is_cached_demo,
    pipelineMode: item.pipeline_mode,
    providerId: item.provider_id,
    modelId: item.model_id,
    latencyMs: item.latency_ms,
    inputTokens: item.input_tokens,
    outputTokens: item.output_tokens,
    estimatedCostUsd: item.estimated_cost_usd,
    citations: item.citations,
    traceStepCount: item.trace_step_count,
    errorCode: item.error_code,
    errorMessage: null,
    createdAt: item.created_at,
    liveStatus: null,
  };
}

/**
 * Converts a persisted `CitationItem` (nullable `document_id`) into the strict
 * `CitationPayload` shape required by `useUiStore.selectCitation`. Returns `null`
 * if the source document has been deleted or lacks a valid UUID.
 */
export function toCitationPayload(citation: CitationItem): CitationPayload | null {
  if (!citation.document_id || !UUID_PATTERN.test(citation.document_id)) {
    return null;
  }
  const uniquePages = Array.from(
    new Set(citation.page_numbers.filter((page) => Number.isInteger(page) && page >= 1)),
  );
  const safePages =
    uniquePages.length > 0
      ? uniquePages
      : [
          Number.isInteger(citation.primary_page) && citation.primary_page >= 1
            ? citation.primary_page
            : 1,
        ];

  return {
    citation_key: citation.citation_key,
    document_id: citation.document_id,
    document_filename: citation.document_filename,
    primary_page:
      Number.isInteger(citation.primary_page) && citation.primary_page >= 1
        ? citation.primary_page
        : safePages[0]!,
    page_numbers: safePages,
    section_heading: citation.section_heading,
    excerpt: citation.excerpt,
    low_ocr_confidence: citation.low_ocr_confidence,
  };
}

export function isRateLimitErrorCode(code: string): code is RateLimitErrorCode {
  return (
    code === "ALL_PROVIDERS_RATE_LIMITED" ||
    code === "DEMO_QUOTA_EXHAUSTED" ||
    code === "DEMO_RATE_LIMITED"
  );
}
