import type { DocumentItem } from "@/lib/api/endpoints/documents";
import { ApiError, ERROR_COPY_MAP } from "@/lib/api/errors";
import type { UploadResolution } from "@/lib/api/upload";
import type { ExtractionMode, PageStatus } from "@/lib/schemas/common";

export const DEFAULT_MAX_UPLOAD_SIZE_MB = 50;
export const DEFAULT_MAX_FILES_PER_BATCH = 10;
export const BYTES_PER_MB = 1024 * 1024;
export const ALL_FILTER_SENTINEL = "__all__";
export const ENCRYPTED_OR_CORRUPTED_COPY = "Cannot read encrypted/corrupted file.";

export const ALLOWED_DOCUMENT_EXTENSIONS = [
  ".pdf",
  ".png",
  ".jpg",
  ".jpeg",
  ".webp",
  ".md",
  ".txt",
  ".csv",
] as const;

export const ALLOWED_EXTENSIONS_ACCEPT = ALLOWED_DOCUMENT_EXTENSIONS.join(",");
export const ALLOWED_TYPES_LABEL = "PDF, PNG, JPG, JPEG, WebP, MD, TXT, CSV";

export interface FilterOption {
  value: string;
  label: string;
}

export const PRIMARY_STATUS_FILTER_OPTIONS: readonly FilterOption[] = [
  { value: "ready", label: "Ready" },
  { value: "processing", label: "Processing" },
  { value: "partial", label: "Partial" },
  { value: "pending_vision_limit", label: "Pending Vision" },
  { value: "failed", label: "Failed" },
];

export const EXTRA_STATUS_LABELS: Record<string, string> = {
  queued: "Queued",
  triage: "Triage",
  cancelled: "Cancelled",
};

export const DOC_TYPE_FILTER_OPTIONS: readonly FilterOption[] = [
  { value: "digital", label: "Digital" },
  { value: "scanned", label: "Scanned" },
  { value: "mixed", label: "Mixed" },
  { value: "image", label: "Image" },
  { value: "csv", label: "CSV" },
  { value: "markdown", label: "Markdown" },
  { value: "text", label: "Text" },
];

export const PIPELINE_STAGES = [
  { id: "queued", label: "Queued" },
  { id: "triage", label: "Triage" },
  { id: "fast_parsing", label: "Fast-Parsing" },
  { id: "vision_parsing", label: "Vision-Parsing" },
  { id: "indexing", label: "Indexing" },
  { id: "ready", label: "Ready" },
] as const;

export type PipelineStageId = (typeof PIPELINE_STAGES)[number]["id"];

export interface RejectedUploadItem {
  id: string;
  filename: string;
  reason: string;
  code: string;
}

export interface ActiveUploadItem {
  id: string;
  filename: string;
  loaded: number;
  total: number;
  percent: number;
  phase: "hashing" | "preflight" | "uploading";
}

export interface VersionConflictItem {
  id: string;
  file: File;
  contentSha256: string;
  matchedDocumentId: string | null;
  matchedFilename: string | null;
  tags?: string[];
}

export interface LivePageProgress {
  page_number: number;
  status: PageStatus;
  extraction_mode: ExtractionMode | null;
  low_ocr_confidence: boolean;
  error_message: string | null;
}

export interface LiveQueueDocState {
  document_id: string;
  filename: string;
  status: string;
  page_count: number;
  ready_pages: number;
  failed_pages: number;
  pending_vision_pages: number;
  current_stage: string;
  message: string;
  pages: Record<number, LivePageProgress>;
}

export interface ClientValidationFailure {
  code: "FILE_TOO_LARGE" | "UNSUPPORTED_FILE_TYPE" | "VALIDATION_ERROR";
  message: string;
}

export type ConflictResolutionHandler = (
  conflict: VersionConflictItem,
  resolution: UploadResolution,
) => Promise<void> | void;

const ACTIVE_STATUS_SET = new Set(["queued", "triage", "processing"]);
const TERMINAL_STATUS_SET = new Set([
  "ready",
  "partial",
  "pending_vision_limit",
  "failed",
  "cancelled",
]);

export function isActiveDocumentStatus(status: string): boolean {
  return ACTIVE_STATUS_SET.has(status);
}

export function isTerminalDocumentStatus(status: string): boolean {
  return TERMINAL_STATUS_SET.has(status);
}

export function getFileExtension(filename: string): string {
  const dotIdx = filename.lastIndexOf(".");
  if (dotIdx <= 0 || dotIdx === filename.length - 1) {
    return "";
  }
  return filename.slice(dotIdx).toLowerCase();
}

export function validateClientBatch(fileCount: number, maxFilesPerBatch: number): string | null {
  if (fileCount > maxFilesPerBatch) {
    return `Too many files selected (${fileCount} of ${maxFilesPerBatch} max per batch). Select up to ${maxFilesPerBatch} files at a time.`;
  }
  return null;
}

export function validateClientFile(
  file: File,
  maxUploadSizeMb: number,
): ClientValidationFailure | null {
  const ext = getFileExtension(file.name);
  if (!(ALLOWED_DOCUMENT_EXTENSIONS as readonly string[]).includes(ext)) {
    return {
      code: "UNSUPPORTED_FILE_TYPE",
      message: `${ERROR_COPY_MAP.UNSUPPORTED_FILE_TYPE.userMessage} Supported: ${ALLOWED_TYPES_LABEL}.`,
    };
  }
  if (file.size <= 0) {
    return {
      code: "VALIDATION_ERROR",
      message: "File is empty and cannot be indexed.",
    };
  }
  const maxBytes = maxUploadSizeMb * BYTES_PER_MB;
  if (file.size > maxBytes) {
    return {
      code: "FILE_TOO_LARGE",
      message: `Exceeds the ${maxUploadSizeMb} MB per-file limit.`,
    };
  }
  return null;
}

export function formatRejectionReason(
  errorCode: string | null | undefined,
  fallbackMessage?: string | null,
): string {
  if (errorCode === "ENCRYPTED_OR_CORRUPTED_FILE") {
    return ENCRYPTED_OR_CORRUPTED_COPY;
  }
  if (errorCode && errorCode in ERROR_COPY_MAP) {
    return ERROR_COPY_MAP[errorCode as keyof typeof ERROR_COPY_MAP].userMessage;
  }
  if (fallbackMessage && fallbackMessage.trim()) {
    return fallbackMessage.trim();
  }
  return "File could not be processed.";
}

export function extractConflictDetails(error: ApiError): {
  matchedDocumentId: string | null;
  matchedFilename: string | null;
} {
  if (!error.details || typeof error.details !== "object") {
    return { matchedDocumentId: null, matchedFilename: null };
  }
  const details = error.details as Record<string, unknown>;
  return {
    matchedDocumentId:
      typeof details.matched_document_id === "string" && details.matched_document_id.trim()
        ? details.matched_document_id
        : null,
    matchedFilename:
      typeof details.matched_filename === "string" && details.matched_filename.trim()
        ? details.matched_filename
        : null,
  };
}

export function resolvePipelineStageIndex(doc: LiveQueueDocState): number {
  const stage = doc.current_stage.toLowerCase();
  const status = doc.status.toLowerCase();

  if (status === "ready") {
    return 5;
  }
  if (status === "queued" || stage === "queued") {
    return 0;
  }
  if (status === "triage" || stage === "triage") {
    return 1;
  }
  if (stage.includes("index")) {
    return 4;
  }
  if (stage.includes("vision") || status === "pending_vision_limit") {
    return 3;
  }

  const pageValues = Object.values(doc.pages);
  if (pageValues.some((p) => p.extraction_mode === "vision" && p.status !== "skipped")) {
    return 3;
  }
  if (stage.includes("fast") || stage.includes("digital") || stage === "processing") {
    return 2;
  }
  if (status === "partial" || status === "failed" || status === "cancelled") {
    return pageValues.length > 0 ? 4 : 2;
  }
  return 0;
}

export function resolveDocumentStatusLabel(doc: {
  status: string;
  page_count: number;
  ready_pages: number;
}): {
  label: string;
  variant: "high" | "medium" | "crossChecked" | "unresolved" | "notFound";
} {
  switch (doc.status) {
    case "ready":
      return { label: "Ready", variant: "high" };
    case "partial":
      return {
        label: doc.page_count > 0 ? `Partial (${doc.ready_pages}/${doc.page_count})` : "Partial",
        variant: "medium",
      };
    case "pending_vision_limit":
      return { label: "Pending Vision Limit", variant: "medium" };
    case "queued":
      return { label: "Queued", variant: "crossChecked" };
    case "triage":
      return { label: "Triage", variant: "crossChecked" };
    case "processing":
      return { label: "Processing", variant: "crossChecked" };
    case "failed":
      return { label: "Failed", variant: "unresolved" };
    case "cancelled":
      return { label: "Cancelled", variant: "notFound" };
    default:
      return { label: doc.status, variant: "notFound" };
  }
}

export function formatRetryFailedLabel(failedPages: number): string {
  return failedPages > 0 ? `Retry Failed Pages (${failedPages})` : "Retry Failed Pages";
}

export function formatDocumentDate(isoDate: string | null | undefined): string {
  if (!isoDate) {
    return "—";
  }
  const parsed = new Date(isoDate);
  if (Number.isNaN(parsed.getTime())) {
    return "—";
  }
  try {
    return new Intl.DateTimeFormat(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
    }).format(parsed);
  } catch {
    return isoDate.slice(0, 10);
  }
}

export function buildInspectHref(documentId: string, workspaceId: string): string {
  return `/documents/${encodeURIComponent(documentId)}?workspace=${encodeURIComponent(workspaceId)}`;
}

export function buildFilenameByIdMap(documents: readonly DocumentItem[]): Map<string, string> {
  const map = new Map<string, string>();
  for (const doc of documents) {
    map.set(doc.id, doc.filename);
  }
  return map;
}

export function buildStatusFilterOptions(facets?: Record<string, number>): FilterOption[] {
  const options = [...PRIMARY_STATUS_FILTER_OPTIONS];
  if (!facets) {
    return options;
  }
  const existing = new Set(options.map((opt) => opt.value));
  for (const [key, count] of Object.entries(facets)) {
    if (count > 0 && !existing.has(key) && key in EXTRA_STATUS_LABELS) {
      options.push({ value: key, label: EXTRA_STATUS_LABELS[key] ?? key });
      existing.add(key);
    }
  }
  return options;
}

export function seedLiveQueueFromDocuments(
  documents: readonly DocumentItem[],
  previous: Record<string, LiveQueueDocState>,
  dismissedIds: ReadonlySet<string>,
): Record<string, LiveQueueDocState> {
  const next: Record<string, LiveQueueDocState> = { ...previous };
  for (const doc of documents) {
    if (dismissedIds.has(doc.id)) {
      continue;
    }
    const existing = next[doc.id];
    const shouldSeed =
      isActiveDocumentStatus(doc.status) ||
      doc.status === "partial" ||
      doc.status === "pending_vision_limit" ||
      doc.status === "failed";

    if (!shouldSeed && !existing) {
      continue;
    }

    if (existing) {
      // Preserve live SSE page_progress and stage messages when REST refreshes.
      next[doc.id] = {
        ...existing,
        filename: doc.filename,
        page_count: Math.max(existing.page_count, doc.page_count),
      };
      continue;
    }

    next[doc.id] = {
      document_id: doc.id,
      filename: doc.filename,
      status: doc.status,
      page_count: doc.page_count,
      ready_pages: doc.ready_pages,
      failed_pages: doc.failed_pages,
      pending_vision_pages: doc.pending_vision_pages,
      current_stage: doc.status,
      message: doc.error_message ?? buildStageFallbackMessage(doc),
      pages: {},
    };
  }
  return next;
}

export function buildStageFallbackMessage(doc: {
  status: string;
  page_count: number;
  ready_pages: number;
  failed_pages: number;
  pending_vision_pages: number;
}): string {
  switch (doc.status) {
    case "queued":
      return "Queued for ingestion.";
    case "triage":
      return "Classifying document pages.";
    case "processing":
      return doc.page_count > 0
        ? `Processed ${doc.ready_pages}/${doc.page_count} pages.`
        : "Processing document pages.";
    case "partial":
      return `Partial (${doc.ready_pages}/${doc.page_count} ready, ${doc.failed_pages} failed).`;
    case "pending_vision_limit":
      return `Paused at Vision quota limit (${doc.pending_vision_pages} pages remaining).`;
    case "ready":
      return `Ready (${doc.ready_pages}/${doc.page_count} pages).`;
    case "cancelled":
      return "Ingestion cancelled.";
    default:
      return "Document ingestion failed.";
  }
}

export function computeUploadPercent(loaded: number, total: number): number {
  if (!Number.isFinite(total) || total <= 0 || !Number.isFinite(loaded) || loaded <= 0) {
    return 0;
  }
  return Math.min(100, Math.round((loaded / total) * 100));
}

export function makeLocalId(prefix: string): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `${prefix}-${crypto.randomUUID()}`;
  }
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;
}
