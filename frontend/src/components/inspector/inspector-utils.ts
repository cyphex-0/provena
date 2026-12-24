import type { PageDetailResponse } from "@/lib/api/endpoints/inspector";
import type { CitationPayload } from "@/lib/schemas/sse";

export const MAX_HIGHLIGHT_EXCERPT_CHARS = 500;

export type PageAssetItem = PageDetailResponse["assets"][number];

export interface FormattedPageNumbers {
  label: string;
  pages: number[];
  primaryPage: number;
  isMultiPage: boolean;
  isRange: boolean;
}

export function formatPageNumbersLabel(
  primaryPage: number,
  pageNumbers: readonly number[],
): FormattedPageNumbers {
  const safePrimary = Number.isInteger(primaryPage) && primaryPage >= 1 ? primaryPage : 1;
  const valid = pageNumbers.filter((page) => Number.isInteger(page) && page >= 1);
  const pages = valid.length > 0 ? Array.from(new Set(valid)).sort((a, b) => a - b) : [safePrimary];

  if (pages.length === 1) {
    return {
      label: `Page ${pages[0]}`,
      pages,
      primaryPage: safePrimary,
      isMultiPage: false,
      isRange: false,
    };
  }

  let isContiguous = true;
  for (let i = 1; i < pages.length; i += 1) {
    if (pages[i]! !== pages[i - 1]! + 1) {
      isContiguous = false;
      break;
    }
  }

  const label = isContiguous
    ? `Pages ${pages[0]}–${pages[pages.length - 1]}`
    : `Pages ${pages.join(", ")}`;

  return {
    label,
    pages,
    primaryPage: safePrimary,
    isMultiPage: true,
    isRange: isContiguous,
  };
}

/**
 * Builds the Screen 4 Side-by-Side Document Inspector deep link:
 * `/documents/[documentId]?page=<primary_page>&highlight=<excerpt>&workspace=<workspaceId>`
 * - Clamps `primary_page >= 1`.
 * - Omits `highlight` when `excerpt` is blank/whitespace; caps non-empty excerpts at 500 chars
 *   (matching backend `DEFAULT_MAX_EXCERPT_CHARS`).
 * - Omits `workspace` when `null`, `undefined`, or empty.
 */
export function buildDocumentInspectorHref(
  citation: Pick<CitationPayload, "document_id" | "primary_page" | "excerpt">,
  workspaceId?: string | null,
): string {
  const safePage =
    Number.isInteger(citation.primary_page) && citation.primary_page >= 1
      ? citation.primary_page
      : 1;
  const params = new URLSearchParams();
  params.set("page", String(safePage));

  const trimmedExcerpt = citation.excerpt.trim();
  if (trimmedExcerpt.length > 0) {
    params.set("highlight", trimmedExcerpt.slice(0, MAX_HIGHLIGHT_EXCERPT_CHARS));
  }

  const trimmedWorkspace = workspaceId?.trim();
  if (trimmedWorkspace) {
    params.set("workspace", trimmedWorkspace);
  }

  return `/documents/${encodeURIComponent(citation.document_id)}?${params.toString()}`;
}

/**
 * Computes a proportional timing bar width percentage (0..100), avoiding `NaN`/`Infinity`
 * when all steps report `0 ms`.
 */
export function computeTimingBarWidthPercent(durationMs: number, maxDurationMs: number): number {
  if (
    !Number.isFinite(durationMs) ||
    !Number.isFinite(maxDurationMs) ||
    durationMs <= 0 ||
    maxDurationMs <= 0
  ) {
    return 0;
  }
  const raw = Math.round((durationMs / maxDurationMs) * 100);
  return Math.min(100, Math.max(3, raw));
}

export interface FailoverTraceDetail {
  fromProvider: string | null;
  toProvider: string | null;
  reasonCode: string | null;
}

export interface ExtractedTraceSummary {
  note: string | null;
  subQueries: string[];
  rewriteQuery: string | null;
  failover: FailoverTraceDetail | null;
}

function readNonEmptyString(record: Record<string, unknown>, key: string): string | null {
  const value = record[key];
  if (typeof value !== "string") {
    return null;
  }
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : null;
}

function readStringArray(record: Record<string, unknown>, key: string): string[] {
  const value = record[key];
  if (!Array.isArray(value)) {
    return [];
  }
  const result: string[] = [];
  for (const item of value) {
    if (typeof item === "string") {
      const trimmed = item.trim();
      if (trimmed.length > 0) {
        result.push(trimmed);
      }
    }
  }
  return result;
}

function asRecord(value: unknown): Record<string, unknown> | null {
  if (value !== null && typeof value === "object" && !Array.isArray(value)) {
    return value as Record<string, unknown>;
  }
  return null;
}

export function extractTraceSummaryDetails(
  summary: Record<string, unknown> | null | undefined,
): ExtractedTraceSummary {
  if (!summary) {
    return { note: null, subQueries: [], rewriteQuery: null, failover: null };
  }

  const outputRec = asRecord(summary.output);
  const note =
    readNonEmptyString(summary, "note") ??
    (outputRec ? readNonEmptyString(outputRec, "note") : null);

  const subQueries =
    readStringArray(summary, "sub_queries").length > 0
      ? readStringArray(summary, "sub_queries")
      : outputRec
        ? readStringArray(outputRec, "sub_queries")
        : [];

  const rewriteQuery =
    readNonEmptyString(summary, "rewrite_query") ??
    (outputRec ? readNonEmptyString(outputRec, "rewrite_query") : null);

  const fromProvider =
    readNonEmptyString(summary, "from_provider") ??
    (outputRec ? readNonEmptyString(outputRec, "from_provider") : null);
  const toProvider =
    readNonEmptyString(summary, "to_provider") ??
    (outputRec ? readNonEmptyString(outputRec, "to_provider") : null);
  const reasonCode =
    readNonEmptyString(summary, "reason_code") ??
    (outputRec ? readNonEmptyString(outputRec, "reason_code") : null);

  const failover =
    fromProvider || toProvider || reasonCode ? { fromProvider, toProvider, reasonCode } : null;

  return { note, subQueries, rewriteQuery, failover };
}

export function isCropAsset(asset: PageAssetItem): boolean {
  return asset.asset_type === "chart_crop" || asset.asset_type === "diagram_crop";
}

export function humanizeStepType(stepType: string): string {
  const cleaned = stepType.trim().replace(/[_-]+/g, " ");
  if (!cleaned) {
    return "Step";
  }
  return cleaned.replace(/\b[a-z]/g, (ch) => ch.toUpperCase());
}
