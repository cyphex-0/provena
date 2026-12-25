"use client";

import { ChevronLeft, ChevronRight, X } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { EvalResultItem } from "@/lib/api/endpoints/evals";
import { formatDurationMs, formatPercent } from "@/lib/utils/format";

import {
  ALL_FILTER_SENTINEL,
  EVAL_CATEGORY_META,
  EVAL_CATEGORY_ORDER,
  EVAL_RESULT_STATUS_ORDER,
  getCategoryLabel,
  getResultStatusMeta,
  getRootCauseLabel,
} from "./eval-utils";

export interface EvalResultsTableProps {
  items: readonly EvalResultItem[];
  total: number;
  page: number;
  pageSize: number;
  hasMore: boolean;
  categoryFilter: string;
  statusFilter: string;
  selectedResultId: string | null;
  isLoading: boolean;
  isError: boolean;
  onCategoryChange: (value: string) => void;
  onStatusChange: (value: string) => void;
  onClearFilters: () => void;
  onSelectResult: (item: EvalResultItem) => void;
  onPageChange: (nextPage: number) => void;
  onRetry: () => void;
}

export function EvalResultsTable({
  items,
  total,
  page,
  pageSize,
  hasMore,
  categoryFilter,
  statusFilter,
  selectedResultId,
  isLoading,
  isError,
  onCategoryChange,
  onStatusChange,
  onClearFilters,
  onSelectResult,
  onPageChange,
  onRetry,
}: EvalResultsTableProps) {
  const hasFilters = categoryFilter !== "all" || statusFilter !== "all";
  const totalPages = Math.max(1, Math.ceil(total / Math.max(1, pageSize)));

  return (
    <section
      aria-label="Evaluation test results"
      data-slot="eval-results-table"
      className="border-border bg-card overflow-hidden rounded-xl border"
    >
      <div className="border-border flex flex-col gap-3 border-b p-4 sm:flex-row sm:flex-wrap sm:items-center sm:justify-between">
        <div className="flex flex-wrap items-center gap-2.5">
          <h2 className="text-foreground text-sm font-semibold">Test Results</h2>
          <span className="text-muted-foreground font-mono text-xs tabular-nums">
            {total === 1 ? "1 case" : `${total} cases`}
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Select
            value={categoryFilter === "all" ? ALL_FILTER_SENTINEL : categoryFilter}
            onValueChange={(val) => onCategoryChange(val === ALL_FILTER_SENTINEL ? "all" : val)}
          >
            <SelectTrigger aria-label="Filter by category" size="sm" className="min-w-[160px]">
              <SelectValue placeholder="All Categories" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL_FILTER_SENTINEL}>All Categories</SelectItem>
              {EVAL_CATEGORY_ORDER.map((cat) => (
                <SelectItem key={cat} value={cat}>
                  {EVAL_CATEGORY_META[cat].label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>

          <Select
            value={statusFilter === "all" ? ALL_FILTER_SENTINEL : statusFilter}
            onValueChange={(val) => onStatusChange(val === ALL_FILTER_SENTINEL ? "all" : val)}
          >
            <SelectTrigger aria-label="Filter by status" size="sm" className="min-w-[140px]">
              <SelectValue placeholder="All Statuses" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL_FILTER_SENTINEL}>All Statuses</SelectItem>
              {EVAL_RESULT_STATUS_ORDER.map((status) => (
                <SelectItem key={status} value={status}>
                  {getResultStatusMeta(status).label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>

          {hasFilters ? (
            <Button type="button" variant="ghost" size="sm" onClick={onClearFilters}>
              <X className="size-3.5" aria-hidden="true" />
              <span>Clear filters</span>
            </Button>
          ) : null}
        </div>
      </div>

      {isLoading ? (
        <div className="space-y-2.5 p-4">
          {Array.from({ length: 5 }).map((_, idx) => (
            <Skeleton key={idx} className="h-10 w-full" />
          ))}
        </div>
      ) : isError ? (
        <div className="flex flex-col items-center justify-center gap-3 px-4 py-10 text-center">
          <p className="text-status-unresolved-fg text-sm">Could not load evaluation results.</p>
          <Button type="button" variant="outline" size="sm" onClick={onRetry}>
            Retry
          </Button>
        </div>
      ) : items.length === 0 ? (
        <div className="flex flex-col items-center justify-center gap-3 px-4 py-12 text-center">
          <p className="text-foreground text-sm font-medium">
            {hasFilters
              ? "No results match the active filters."
              : "No evaluation results recorded for this run yet."}
          </p>
          {hasFilters ? (
            <Button type="button" variant="outline" size="sm" onClick={onClearFilters}>
              Clear filters
            </Button>
          ) : null}
        </div>
      ) : (
        <>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="w-24">Case</TableHead>
                <TableHead className="w-40">Category</TableHead>
                <TableHead className="min-w-[220px]">Question</TableHead>
                <TableHead className="w-28">Status</TableHead>
                <TableHead className="w-20 text-right">Recall</TableHead>
                <TableHead className="w-20 text-right">Faith.</TableHead>
                <TableHead className="w-20 text-right">Correct.</TableHead>
                <TableHead className="w-24 text-right">Latency</TableHead>
                <TableHead className="w-28">Root Cause</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {items.map((item) => {
                const statusMeta = getResultStatusMeta(item.status);
                const isSelected = selectedResultId === item.id;
                const rootCauseLabel =
                  item.root_cause_tag && item.root_cause_tag !== "none"
                    ? getRootCauseLabel(item.root_cause_tag)
                    : null;

                return (
                  <TableRow
                    key={item.id}
                    data-state={isSelected ? "selected" : undefined}
                    className="cursor-pointer"
                    onClick={() => onSelectResult(item)}
                  >
                    <TableCell className="font-mono text-xs font-medium">
                      <button
                        type="button"
                        aria-label={`Open case ${item.case_code}`}
                        onClick={(e) => {
                          e.stopPropagation();
                          onSelectResult(item);
                        }}
                        className="text-primary focus-visible:ring-ring/35 cursor-pointer rounded-sm underline-offset-2 outline-none hover:underline focus-visible:ring-2"
                      >
                        {item.case_code}
                      </button>
                      {item.should_abstain ? (
                        <Badge variant="notFound" className="ml-1.5 px-1.5 py-0 text-[10px]">
                          Abstain
                        </Badge>
                      ) : null}
                    </TableCell>
                    <TableCell className="text-xs whitespace-nowrap">
                      <Badge variant="outline" className="text-[11px]">
                        {getCategoryLabel(item.category)}
                      </Badge>
                    </TableCell>
                    <TableCell className="max-w-md text-xs">
                      <p
                        className="text-foreground line-clamp-2 leading-snug"
                        title={item.question}
                      >
                        {item.question}
                      </p>
                    </TableCell>
                    <TableCell>
                      <Badge variant={statusMeta.variant}>{statusMeta.label}</Badge>
                    </TableCell>
                    <TableCell className="text-right font-mono text-xs tabular-nums">
                      {formatPercent(item.retrieval_recall)}
                    </TableCell>
                    <TableCell className="text-right font-mono text-xs tabular-nums">
                      {formatPercent(item.faithfulness)}
                    </TableCell>
                    <TableCell className="text-right font-mono text-xs tabular-nums">
                      {formatPercent(item.answer_correctness)}
                    </TableCell>
                    <TableCell className="text-right font-mono text-xs tabular-nums">
                      {item.inference_latency_ms !== null &&
                      Number.isFinite(item.inference_latency_ms)
                        ? formatDurationMs(item.inference_latency_ms)
                        : "—"}
                    </TableCell>
                    <TableCell className="text-xs">
                      {rootCauseLabel ? (
                        <Badge variant="medium" className="text-[11px]">
                          {rootCauseLabel}
                        </Badge>
                      ) : (
                        <span className="text-muted-foreground">—</span>
                      )}
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>

          {totalPages > 1 ? (
            <div className="border-border flex items-center justify-between gap-2 border-t px-4 py-2.5 text-xs">
              <span className="text-muted-foreground tabular-nums">
                Page {page} of {totalPages}
              </span>
              <div className="flex items-center gap-1.5">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={page <= 1}
                  onClick={() => onPageChange(Math.max(1, page - 1))}
                >
                  <ChevronLeft className="size-3.5" aria-hidden="true" />
                  <span>Prev</span>
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={!hasMore && page >= totalPages}
                  onClick={() => onPageChange(page + 1)}
                >
                  <span>Next</span>
                  <ChevronRight className="size-3.5" aria-hidden="true" />
                </Button>
              </div>
            </div>
          ) : null}
        </>
      )}
    </section>
  );
}
