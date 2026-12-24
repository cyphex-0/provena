"use client";

import {
  Activity,
  AlertTriangle,
  ArrowRight,
  ArrowUpDown,
  CheckCircle2,
  ClipboardCheck,
  FileText,
  GitCompareArrows,
  Layers,
  Loader2,
  MessageSquareReply,
  MinusCircle,
  RefreshCw,
  Search,
  ShieldCheck,
  Shuffle,
  Split,
  Tag,
  XCircle,
  type LucideIcon,
} from "lucide-react";
import { useMemo } from "react";

import { Badge } from "@/components/ui/badge";
import { formatDurationMs } from "@/lib/utils/format";
import { cn } from "@/lib/utils";

import {
  computeTimingBarWidthPercent,
  extractTraceSummaryDetails,
  humanizeStepType,
} from "./inspector-utils";

/**
 * Shared read-model accepted by `TraceTimeline` so both live SSE `TraceStepPayload`,
 * OpenAPI REST `TraceStepItem`, and `P28` `eval_results.trace_snapshot_json` plug in
 * directly with zero casts.
 */
export interface TraceStepView {
  step_order: number;
  step_type: string;
  label: string;
  referenced_files: string[];
  retrieved_count: number;
  kept_count: number;
  duration_ms: number;
  status: string;
  summary?: Record<string, unknown> | null;
}

export interface TraceTimelineProps {
  /** Ordered (or unsorted — sorted internally by `step_order`) execution steps. */
  steps: readonly TraceStepView[];
  /** Shows a subtle live indicator while SSE `trace_step` events are still arriving. */
  isStreaming?: boolean;
  /** Visual density preset (`"default"` for `/chat` Inspector, `"compact"` for `P28` Eval Drawer). */
  density?: "default" | "compact";
  /** Optional total latency override; otherwise computed from `sum(step.duration_ms)`. */
  totalDurationMs?: number;
  /** Optional custom copy when `steps` is empty. */
  emptyMessage?: string;
  className?: string;
}

interface StepTypeMeta {
  label: string;
  icon: LucideIcon;
}

const STEP_TYPE_META: Readonly<Record<string, StepTypeMeta>> = {
  classify: { label: "Classify", icon: Tag },
  followup_resolve: { label: "Follow-up", icon: MessageSquareReply },
  decompose: { label: "Decompose", icon: Split },
  search_hop: { label: "Search Hop", icon: Search },
  rerank: { label: "Rerank", icon: ArrowUpDown },
  conflict_check: { label: "Conflict Check", icon: GitCompareArrows },
  self_grade: { label: "Self-Grade", icon: ClipboardCheck },
  rewrite: { label: "Query Rewrite", icon: RefreshCw },
  synthesize: { label: "Synthesize", icon: Layers },
  verify_citations: { label: "Verify Citations", icon: ShieldCheck },
  failover: { label: "Provider Failover", icon: Shuffle },
};

const DEFAULT_STEP_META: StepTypeMeta = {
  label: "Step",
  icon: Activity,
};

interface StepStatusMeta {
  label: string;
  badgeVariant: "crossChecked" | "high" | "notFound" | "medium" | "unresolved";
  barClass: string;
  nodeClass: string;
  icon: LucideIcon;
  spin?: boolean;
}

const STEP_STATUS_META: Readonly<Record<string, StepStatusMeta>> = {
  running: {
    label: "Running",
    badgeVariant: "crossChecked",
    barClass: "bg-status-crosscheck-solid",
    nodeClass: "border-status-crosscheck-border bg-status-crosscheck-bg text-status-crosscheck-fg",
    icon: Loader2,
    spin: true,
  },
  ok: {
    label: "OK",
    badgeVariant: "high",
    barClass: "bg-status-crosscheck-solid",
    nodeClass: "border-status-high-border bg-status-high-bg text-status-high-fg",
    icon: CheckCircle2,
  },
  skipped: {
    label: "Skipped",
    badgeVariant: "notFound",
    barClass: "bg-status-not-found-solid",
    nodeClass: "border-status-not-found-border bg-status-not-found-bg text-status-not-found-fg",
    icon: MinusCircle,
  },
  warning: {
    label: "Warning",
    badgeVariant: "medium",
    barClass: "bg-status-medium-solid",
    nodeClass: "border-status-medium-border bg-status-medium-bg text-status-medium-fg",
    icon: AlertTriangle,
  },
  error: {
    label: "Error",
    badgeVariant: "unresolved",
    barClass: "bg-status-unresolved-solid",
    nodeClass: "border-status-unresolved-border bg-status-unresolved-bg text-status-unresolved-fg",
    icon: XCircle,
  },
};

const DEFAULT_STATUS_META: StepStatusMeta = {
  label: "Recorded",
  badgeVariant: "notFound",
  barClass: "bg-status-not-found-solid",
  nodeClass: "border-border bg-surface-subtle text-muted-foreground",
  icon: Activity,
};

function resolveStepTypeMeta(stepType: string): StepTypeMeta {
  const known = STEP_TYPE_META[stepType];
  if (known) {
    return known;
  }
  return {
    label: humanizeStepType(stepType),
    icon: DEFAULT_STEP_META.icon,
  };
}

function resolveStepStatusMeta(status: string): StepStatusMeta {
  return STEP_STATUS_META[status] ?? DEFAULT_STATUS_META;
}

/**
 * Reusable step-by-step Decision Trace timeline for both `/chat` (`DecisionTraceTab`)
 * and `P28` (`/evals` Row Detail Drawer). Uses hairline row dividers and circular node
 * connectors — zero one-sided `border-l-*` accent stripes on cards or rows.
 */
export function TraceTimeline({
  steps,
  isStreaming = false,
  density = "default",
  totalDurationMs,
  emptyMessage = "No trace steps recorded yet.",
  className,
}: TraceTimelineProps) {
  const orderedSteps = useMemo(
    () => [...steps].sort((a, b) => a.step_order - b.step_order),
    [steps],
  );

  const { maxDurationMs, computedTotalMs } = useMemo(() => {
    let max = 0;
    let total = 0;
    for (const step of orderedSteps) {
      const safeMs =
        Number.isFinite(step.duration_ms) && step.duration_ms > 0 ? step.duration_ms : 0;
      total += safeMs;
      if (safeMs > max) {
        max = safeMs;
      }
    }
    return { maxDurationMs: max, computedTotalMs: total };
  }, [orderedSteps]);

  const displayedTotalMs =
    totalDurationMs !== undefined && Number.isFinite(totalDurationMs) && totalDurationMs >= 0
      ? totalDurationMs
      : computedTotalMs;
  const isCompact = density === "compact";

  if (orderedSteps.length === 0) {
    return (
      <div
        data-slot="trace-timeline"
        data-density={density}
        className={cn("text-muted-foreground py-8 text-center text-xs leading-relaxed", className)}
      >
        <p>{emptyMessage}</p>
      </div>
    );
  }

  return (
    <div
      data-slot="trace-timeline"
      data-density={density}
      className={cn("flex flex-col", className)}
    >
      <div className="border-border flex flex-wrap items-center justify-between gap-2 border-b pb-2.5 text-xs">
        <div className="flex items-center gap-2">
          <span className="text-foreground font-medium tabular-nums">
            {orderedSteps.length === 1 ? "1 step" : `${orderedSteps.length} steps`}
          </span>
          {isStreaming ? (
            <span className="text-status-crosscheck-fg inline-flex items-center gap-1.5 text-[11px] font-medium">
              <Loader2 className="size-3 animate-spin" aria-hidden="true" />
              <span>Tracing live…</span>
            </span>
          ) : null}
        </div>
        <span
          className="text-muted-foreground font-mono text-[11px] tabular-nums"
          title="Sum of step durations"
        >
          {formatDurationMs(displayedTotalMs)}
        </span>
      </div>

      <ol aria-label="Execution trace steps" className="divide-border flex flex-col divide-y">
        {orderedSteps.map((step, index) => {
          const typeMeta = resolveStepTypeMeta(step.step_type);
          const statusMeta = resolveStepStatusMeta(step.status);
          const TypeIcon = typeMeta.icon;
          const StatusIcon = statusMeta.icon;
          const safeDurationMs =
            Number.isFinite(step.duration_ms) && step.duration_ms > 0 ? step.duration_ms : 0;
          const barWidthPercent = computeTimingBarWidthPercent(safeDurationMs, maxDurationMs);
          const barClass =
            step.step_type === "failover" && step.status === "ok"
              ? "bg-status-medium-solid"
              : statusMeta.barClass;
          const details = extractTraceSummaryDetails(step.summary);
          const showCounts = step.retrieved_count > 0 || step.kept_count > 0;
          const hasNext = index < orderedSteps.length - 1;

          return (
            <li
              key={`${step.step_order}-${step.step_type}`}
              data-slot="trace-step-item"
              data-step-type={step.step_type}
              data-step-status={step.status}
              className={cn("flex gap-3", isCompact ? "py-2.5" : "py-3.5")}
            >
              <div className="flex shrink-0 flex-col items-center">
                <span
                  aria-hidden="true"
                  className={cn(
                    "inline-flex items-center justify-center rounded-full border",
                    isCompact ? "size-6" : "size-7",
                    statusMeta.nodeClass,
                  )}
                >
                  <TypeIcon className={isCompact ? "size-3" : "size-3.5"} aria-hidden="true" />
                </span>
                {hasNext ? (
                  <span aria-hidden="true" className="bg-border mt-1.5 w-px flex-1" />
                ) : null}
              </div>

              <div className="min-w-0 flex-1 space-y-2">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0 space-y-0.5">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-muted-foreground text-[11px] font-medium">
                        {typeMeta.label}
                      </span>
                      <Badge
                        variant={statusMeta.badgeVariant}
                        className="px-1.5 py-0 text-[10px] leading-4"
                      >
                        <StatusIcon
                          className={cn("size-2.5", statusMeta.spin && "animate-spin")}
                          aria-hidden="true"
                        />
                        <span>{statusMeta.label}</span>
                      </Badge>
                    </div>
                    <p
                      className={cn(
                        "text-foreground leading-snug font-medium break-words",
                        isCompact ? "text-xs" : "text-[13px]",
                      )}
                    >
                      {step.label}
                    </p>
                  </div>

                  <span className="text-muted-foreground shrink-0 font-mono text-[11px] tabular-nums">
                    {formatDurationMs(safeDurationMs)}
                  </span>
                </div>

                <div
                  aria-hidden="true"
                  className="bg-surface-subtle h-1.5 w-full overflow-hidden rounded-full"
                >
                  <div
                    data-slot="trace-timing-bar"
                    className={cn(
                      "h-full rounded-full transition-[width] duration-200 ease-[var(--ease-out-expo)]",
                      barClass,
                    )}
                    style={{ width: `${barWidthPercent}%` }}
                  />
                </div>

                {showCounts ? (
                  <div className="text-muted-foreground flex flex-wrap items-center gap-1.5 font-mono text-[11px] tabular-nums">
                    <span>{step.retrieved_count} retrieved</span>
                    <ArrowRight className="size-3 shrink-0 opacity-60" aria-hidden="true" />
                    <span className="text-foreground font-medium">{step.kept_count} kept</span>
                  </div>
                ) : null}

                {details.failover ? (
                  <div className="border-status-medium-border bg-status-medium-bg text-status-medium-fg flex flex-wrap items-center gap-1.5 rounded-md border px-2 py-1 text-[11px]">
                    {details.failover.fromProvider ? (
                      <span className="font-medium" translate="no">
                        {details.failover.fromProvider}
                      </span>
                    ) : null}
                    {details.failover.fromProvider && details.failover.toProvider ? (
                      <ArrowRight className="size-3 shrink-0" aria-hidden="true" />
                    ) : null}
                    {details.failover.toProvider ? (
                      <span className="font-medium" translate="no">
                        {details.failover.toProvider}
                      </span>
                    ) : null}
                    {details.failover.reasonCode ? (
                      <span className="border-status-medium-border/70 bg-background/60 rounded px-1.5 py-0.5 font-mono text-[10px]">
                        {details.failover.reasonCode}
                      </span>
                    ) : null}
                  </div>
                ) : null}

                {details.subQueries.length > 0 ? (
                  <ul className="border-border bg-surface-subtle/60 space-y-1 rounded-md border px-2.5 py-2 text-xs leading-snug">
                    {details.subQueries.map((subQuery, qIdx) => (
                      <li
                        key={`${step.step_order}-sq-${qIdx}`}
                        className="text-foreground flex gap-1.5 break-words"
                      >
                        <span className="text-muted-foreground shrink-0 font-mono text-[10px] leading-5 tabular-nums">
                          {qIdx + 1}.
                        </span>
                        <span className="min-w-0 flex-1">{subQuery}</span>
                      </li>
                    ))}
                  </ul>
                ) : null}

                {details.rewriteQuery ? (
                  <div className="border-border bg-surface-subtle/60 space-y-0.5 rounded-md border px-2.5 py-2 text-xs leading-snug">
                    <p className="text-muted-foreground text-[11px] font-medium">Rewritten query</p>
                    <p className="text-foreground break-words">{details.rewriteQuery}</p>
                  </div>
                ) : null}

                {details.note ? (
                  <p className="text-muted-foreground text-xs leading-relaxed break-words">
                    {details.note}
                  </p>
                ) : null}

                {step.referenced_files.length > 0 ? (
                  <div className="flex flex-wrap gap-1.5">
                    {step.referenced_files.map((filename) => (
                      <span
                        key={`${step.step_order}-file-${filename}`}
                        title={filename}
                        translate="no"
                        className="border-border bg-surface-subtle text-foreground inline-flex max-w-full items-center gap-1 rounded-full border px-2 py-0.5 text-[11px]"
                      >
                        <FileText
                          className="text-muted-foreground size-3 shrink-0"
                          aria-hidden="true"
                        />
                        <span className="truncate">{filename}</span>
                      </span>
                    ))}
                  </div>
                ) : null}
              </div>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
