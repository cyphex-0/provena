"use client";

import { AlertTriangle, ArrowRight, FileText, GitCompareArrows } from "lucide-react";

import type { ConflictStatus } from "@/lib/schemas/common";
import { useUiStore } from "@/lib/state/ui-store";
import { cn } from "@/lib/utils";

import {
  toCitationPayload,
  type CitationItem,
  type NormalizedConflictItem,
  type NormalizedConflictSummary,
} from "./types";

export interface ConflictBannerProps {
  status: ConflictStatus;
  summary: NormalizedConflictSummary | null;
  citations: readonly CitationItem[];
  className?: string;
}

const RELATION_LABEL_MAP: Record<string, string> = {
  supersedes: "Supersedes",
  amends: "Amends",
  dated_override: "Dated Override",
  references: "References",
  contradicts: "Contradicts",
};

function findMatchingCitation(
  item: NormalizedConflictItem,
  citations: readonly CitationItem[],
): CitationItem | null {
  return (
    citations.find(
      (c) =>
        (c.document_id &&
          c.document_id === item.document_id &&
          c.primary_page === item.primary_page) ||
        (c.document_filename === item.document_filename && c.primary_page === item.primary_page),
    ) ??
    citations.find(
      (c) =>
        (c.document_id && c.document_id === item.document_id) ||
        c.document_filename === item.document_filename,
    ) ??
    null
  );
}

function ConflictSourceLink({
  item,
  citations,
}: {
  item: NormalizedConflictItem;
  citations: readonly CitationItem[];
}) {
  const selectCitation = useUiStore((s) => s.selectCitation);
  const label = `${item.document_filename}, p.${item.primary_page}`;

  const matched = findMatchingCitation(item, citations);
  const payload = matched
    ? toCitationPayload(matched)
    : toCitationPayload({
        citation_key: `conflict-${item.document_id}-${item.primary_page}`,
        document_id: item.document_id,
        document_filename: item.document_filename,
        primary_page: item.primary_page,
        page_numbers: [item.primary_page],
        section_heading: null,
        excerpt: item.claim,
        low_ocr_confidence: false,
      });

  if (!payload) {
    return (
      <span
        translate="no"
        className="inline-flex min-w-0 items-center gap-1 text-xs font-medium opacity-90"
      >
        <FileText className="size-3 shrink-0" aria-hidden="true" />
        <span className="truncate">{label}</span>
      </span>
    );
  }

  return (
    <button
      type="button"
      onClick={() => selectCitation(payload)}
      className="hover:bg-background/50 focus-visible:ring-ring/35 inline-flex max-w-full cursor-pointer items-center gap-1 rounded px-1 py-0.5 text-left text-xs font-medium underline underline-offset-2 outline-none focus-visible:ring-2"
      title={`Inspect ${label}`}
    >
      <FileText className="size-3 shrink-0" aria-hidden="true" />
      <span className="truncate" translate="no">
        {label}
      </span>
    </button>
  );
}

/**
 * Full-border tonal conflict callout without any one-sided accent stripe.
 * Renders an old → new timeline for `update_detected` and side-by-side sources
 * for `unresolved_conflict`.
 */
export function ConflictBanner({ status, summary, citations, className }: ConflictBannerProps) {
  if (status === "none") {
    return null;
  }

  const isUpdate = status === "update_detected";
  const items = summary?.items ?? [];
  const orderedItems = isUpdate
    ? [...items].sort((a, b) => {
        if (a.effective_date && b.effective_date) {
          return a.effective_date.localeCompare(b.effective_date);
        }
        if (a.effective_date) {
          return -1;
        }
        if (b.effective_date) {
          return 1;
        }
        return 0;
      })
    : items;

  return (
    <aside
      role="note"
      aria-label={isUpdate ? "Update Detected" : "Unresolved Conflict"}
      data-slot="conflict-banner"
      data-conflict-status={status}
      className={cn(
        "rounded-xl border p-3.5 text-xs leading-relaxed",
        isUpdate
          ? "border-status-conflict-border bg-status-conflict-bg text-status-conflict-fg"
          : "border-status-unresolved-border bg-status-unresolved-bg text-status-unresolved-fg",
        className,
      )}
    >
      <div className="flex items-start gap-2.5">
        {isUpdate ? (
          <GitCompareArrows className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
        ) : (
          <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
        )}
        <div className="min-w-0 flex-1 space-y-2">
          <div className="space-y-0.5">
            <p className="text-xs font-semibold tracking-tight">
              {isUpdate ? "Update Detected" : "Unresolved Conflict"}
            </p>
            {summary?.summary ? <p className="leading-relaxed">{summary.summary}</p> : null}
          </div>

          {orderedItems.length > 0 ? (
            isUpdate ? (
              <div
                data-slot="conflict-timeline"
                className="border-status-conflict-border/60 flex flex-col gap-2 border-t pt-2.5 sm:flex-row sm:flex-wrap sm:items-stretch"
              >
                {orderedItems.map((item, idx) => (
                  <div
                    key={`${item.document_id}-${item.primary_page}-${idx}`}
                    className="flex min-w-0 flex-1 items-start gap-2"
                  >
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        {item.effective_date ? (
                          <span className="font-mono text-[11px] font-semibold tabular-nums">
                            {item.effective_date}
                          </span>
                        ) : null}
                        {item.relation ? (
                          <span className="border-status-conflict-border bg-background/55 rounded-full border px-1.5 py-0.5 text-[10px] font-medium">
                            {RELATION_LABEL_MAP[item.relation] ?? item.relation}
                          </span>
                        ) : null}
                      </div>
                      <p className="text-foreground/95 leading-snug">{item.claim}</p>
                      <ConflictSourceLink item={item} citations={citations} />
                    </div>

                    {idx < orderedItems.length - 1 ? (
                      <ArrowRight
                        className="mt-1 hidden size-3.5 shrink-0 opacity-80 sm:block"
                        aria-hidden="true"
                      />
                    ) : null}
                  </div>
                ))}
              </div>
            ) : (
              <div
                data-slot="conflict-comparison"
                className="border-status-unresolved-border/60 grid grid-cols-1 gap-3 border-t pt-2.5 sm:grid-cols-2"
              >
                {orderedItems.map((item, idx) => (
                  <div
                    key={`${item.document_id}-${item.primary_page}-${idx}`}
                    className={cn(
                      "min-w-0 space-y-1",
                      idx > 0 &&
                        "border-status-unresolved-border/45 border-t pt-2 sm:border-t-0 sm:pt-0",
                    )}
                  >
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="border-status-unresolved-border bg-background/55 rounded-full border px-1.5 py-0.5 text-[10px] font-medium">
                        Source {idx + 1}
                      </span>
                      {item.effective_date ? (
                        <span className="font-mono text-[11px] tabular-nums">
                          {item.effective_date}
                        </span>
                      ) : null}
                    </div>
                    <p className="text-foreground/95 leading-snug">{item.claim}</p>
                    <ConflictSourceLink item={item} citations={citations} />
                  </div>
                ))}
              </div>
            )
          ) : null}
        </div>
      </div>
    </aside>
  );
}
