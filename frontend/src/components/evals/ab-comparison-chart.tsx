"use client";

import { useSyncExternalStore } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import type { EvalCompareResponse } from "@/lib/api/endpoints/evals";
import { cn } from "@/lib/utils";
import { formatCostUsd, formatDurationMs, formatPercent } from "@/lib/utils/format";

import {
  EVAL_CATEGORY_META,
  EVAL_CATEGORY_ORDER,
  formatDeltaCostUsd,
  formatDeltaMs,
  formatDeltaPercentPoints,
  getDeltaTone,
  getPipelineModeLabel,
} from "./eval-utils";

export interface AbComparisonChartProps {
  compareData: EvalCompareResponse | null;
  isLoading?: boolean;
  isError?: boolean;
  onRetry?: () => void;
}

interface ComparisonBarDatum {
  key: "retrieval_recall" | "faithfulness" | "answer_correctness" | "abstain_accuracy";
  metric: string;
  baselinePct: number | null;
  candidatePct: number | null;
  baselineRatio: number | null;
  candidateRatio: number | null;
  deltaRatio: number | null;
}

interface TooltipPayloadItem {
  name?: string;
  value?: number | string | null;
  color?: string;
  dataKey?: string;
}

interface CustomTooltipProps {
  active?: boolean;
  label?: string | number;
  payload?: readonly TooltipPayloadItem[];
}

function emptySubscribe(): () => void {
  return () => {};
}

function toChartPercent(ratio: number | null | undefined): number | null {
  if (ratio === null || ratio === undefined || !Number.isFinite(ratio)) {
    return null;
  }
  return Number((ratio * 100).toFixed(1));
}

function CustomComparisonTooltip({ active, label, payload }: CustomTooltipProps) {
  if (!active || !payload || payload.length === 0) {
    return null;
  }

  return (
    <div className="border-border bg-popover text-popover-foreground shadow-popover space-y-1.5 rounded-lg border px-3 py-2 text-xs">
      <p className="font-semibold">{label}</p>
      <div className="space-y-1">
        {payload.map((entry, idx) => {
          const numericValue =
            typeof entry.value === "number" && Number.isFinite(entry.value)
              ? `${entry.value.toFixed(1)}%`
              : "—";
          return (
            <div
              key={`${entry.dataKey ?? idx}`}
              className="flex items-center justify-between gap-4 tabular-nums"
            >
              <span className="text-muted-foreground inline-flex items-center gap-1.5">
                <span
                  aria-hidden="true"
                  className="inline-block size-2.5 rounded-xs"
                  style={{ backgroundColor: entry.color ?? "var(--chart-1)" }}
                />
                <span>{entry.name}</span>
              </span>
              <span className="font-mono font-medium">{numericValue}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function CategoryDeltaPill({ label, delta }: { label: string; delta: number | null | undefined }) {
  const formatted = formatDeltaPercentPoints(delta);
  const tone = getDeltaTone(delta, true);

  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] tabular-nums",
        !formatted
          ? "border-border bg-surface-subtle text-muted-foreground"
          : tone === "positive"
            ? "border-status-high-border bg-status-high-bg text-status-high-fg"
            : tone === "negative"
              ? "border-status-unresolved-border bg-status-unresolved-bg text-status-unresolved-fg"
              : "border-status-not-found-border bg-status-not-found-bg text-status-not-found-fg",
      )}
    >
      <span>{label}</span>
      <span className="font-mono font-medium">{formatted ?? "—"}</span>
    </span>
  );
}

export function AbComparisonChart({
  compareData,
  isLoading = false,
  isError = false,
  onRetry,
}: AbComparisonChartProps) {
  // Hydration-safe client mount guard so Recharts ResponsiveContainer never logs SSR size warnings.
  const isMounted = useSyncExternalStore(
    emptySubscribe,
    () => true,
    () => false,
  );

  if (isLoading) {
    return (
      <Card>
        <CardHeader>
          <Skeleton className="h-5 w-56" />
          <Skeleton className="h-4 w-80 max-w-full" />
        </CardHeader>
        <CardContent className="space-y-4">
          <Skeleton className="h-72 w-full" />
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
            <Skeleton className="h-14 w-full" />
            <Skeleton className="h-14 w-full" />
            <Skeleton className="h-14 w-full" />
            <Skeleton className="h-14 w-full" />
          </div>
        </CardContent>
      </Card>
    );
  }

  if (isError) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>A/B Benchmark Comparison</CardTitle>
          <CardDescription className="text-status-unresolved-fg">
            Could not compute comparison deltas for the selected runs.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {onRetry ? (
            <Button type="button" variant="outline" size="sm" onClick={onRetry}>
              Retry Comparison
            </Button>
          ) : null}
        </CardContent>
      </Card>
    );
  }

  if (!compareData) {
    return null;
  }

  const baselineLabel = `${getPipelineModeLabel(compareData.baseline.pipeline_mode)} (Baseline)`;
  const candidateLabel =
    compareData.candidate.pipeline_mode === "provena"
      ? "Provena (Hybrid + Agentic Multi-Doc)"
      : getPipelineModeLabel(compareData.candidate.pipeline_mode);

  const chartData: ComparisonBarDatum[] = [
    {
      key: "retrieval_recall",
      metric: "Retrieval Recall",
      baselinePct: toChartPercent(compareData.baseline.retrieval_recall),
      candidatePct: toChartPercent(compareData.candidate.retrieval_recall),
      baselineRatio: compareData.baseline.retrieval_recall,
      candidateRatio: compareData.candidate.retrieval_recall,
      deltaRatio: compareData.deltas.retrieval_recall,
    },
    {
      key: "faithfulness",
      metric: "Faithfulness",
      baselinePct: toChartPercent(compareData.baseline.faithfulness),
      candidatePct: toChartPercent(compareData.candidate.faithfulness),
      baselineRatio: compareData.baseline.faithfulness,
      candidateRatio: compareData.candidate.faithfulness,
      deltaRatio: compareData.deltas.faithfulness,
    },
    {
      key: "answer_correctness",
      metric: "Answer Correctness",
      baselinePct: toChartPercent(compareData.baseline.answer_correctness),
      candidatePct: toChartPercent(compareData.candidate.answer_correctness),
      baselineRatio: compareData.baseline.answer_correctness,
      candidateRatio: compareData.candidate.answer_correctness,
      deltaRatio: compareData.deltas.answer_correctness,
    },
    {
      key: "abstain_accuracy",
      metric: "Abstain Accuracy",
      baselinePct: toChartPercent(compareData.baseline.abstain_accuracy),
      candidatePct: toChartPercent(compareData.candidate.abstain_accuracy),
      baselineRatio: compareData.baseline.abstain_accuracy,
      candidateRatio: compareData.candidate.abstain_accuracy,
      deltaRatio: compareData.deltas.abstain_accuracy,
    },
  ];

  const baseLatency = compareData.baseline.avg_inference_latency_ms;
  const candLatency = compareData.candidate.avg_inference_latency_ms;
  const latencyDelta = compareData.deltas.avg_inference_latency_ms;
  const costDelta = compareData.deltas.total_cost_usd;

  return (
    <Card data-slot="ab-comparison-chart">
      <CardHeader className="pb-2">
        <CardTitle>A/B Benchmark Comparison</CardTitle>
        <CardDescription>
          Side-by-side accuracy comparison between{" "}
          <span className="text-foreground font-medium">{baselineLabel}</span> and{" "}
          <span className="text-foreground font-medium">{candidateLabel}</span>. Query latency and
          cost appear separately below so units remain unambiguous.
        </CardDescription>
      </CardHeader>

      <CardContent className="space-y-5">
        {isMounted ? (
          <div
            role="img"
            aria-label={`Grouped bar chart comparing ${baselineLabel} and ${candidateLabel} across retrieval recall, faithfulness, answer correctness, and abstain accuracy.`}
            className="h-72 w-full min-w-0"
          >
            <ResponsiveContainer width="100%" height="100%" minWidth={0}>
              <BarChart
                data={chartData}
                margin={{ top: 10, right: 16, left: -8, bottom: 8 }}
                barGap={6}
              >
                <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="var(--border)" />
                <XAxis
                  dataKey="metric"
                  tick={{ fill: "var(--muted-foreground)", fontSize: 12 }}
                  axisLine={{ stroke: "var(--border)" }}
                  tickLine={false}
                />
                <YAxis
                  domain={[0, 100]}
                  unit="%"
                  tick={{ fill: "var(--muted-foreground)", fontSize: 12 }}
                  axisLine={false}
                  tickLine={false}
                />
                <Tooltip
                  cursor={{ fill: "var(--surface-subtle)", opacity: 0.7 }}
                  content={<CustomComparisonTooltip />}
                />
                <Legend wrapperStyle={{ fontSize: 12, paddingTop: 8 }} />
                <Bar
                  dataKey="baselinePct"
                  name={baselineLabel}
                  fill="var(--chart-2)"
                  radius={[4, 4, 0, 0]}
                  maxBarSize={44}
                />
                <Bar
                  dataKey="candidatePct"
                  name={candidateLabel}
                  fill="var(--chart-1)"
                  radius={[4, 4, 0, 0]}
                  maxBarSize={44}
                />
              </BarChart>
            </ResponsiveContainer>
          </div>
        ) : (
          <Skeleton className="h-72 w-full" />
        )}

        <table aria-label="A/B comparison metrics" className="sr-only">
          <thead>
            <tr>
              <th>Metric</th>
              <th>{baselineLabel}</th>
              <th>{candidateLabel}</th>
              <th>Delta</th>
            </tr>
          </thead>
          <tbody>
            {chartData.map((row) => (
              <tr key={row.key}>
                <td>{row.metric}</td>
                <td>{formatPercent(row.baselineRatio)}</td>
                <td>{formatPercent(row.candidateRatio)}</td>
                <td>{formatDeltaPercentPoints(row.deltaRatio) ?? "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>

        <div className="border-border grid grid-cols-1 gap-3 border-t pt-4 sm:grid-cols-2">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <span className="text-muted-foreground">
              Avg Inference Latency (excludes pacing sleep)
            </span>
            <div className="flex items-center gap-2 font-mono tabular-nums">
              <span className="text-muted-foreground">
                {baseLatency !== null && Number.isFinite(baseLatency)
                  ? formatDurationMs(baseLatency)
                  : "—"}
              </span>
              <span className="text-muted-foreground">→</span>
              <span className="text-foreground font-semibold">
                {candLatency !== null && Number.isFinite(candLatency)
                  ? formatDurationMs(candLatency)
                  : "—"}
              </span>
              {formatDeltaMs(latencyDelta) ? (
                <span
                  className={cn(
                    "rounded-full border px-1.5 py-0.5 text-[11px]",
                    getDeltaTone(latencyDelta, false) === "positive"
                      ? "border-status-high-border bg-status-high-bg text-status-high-fg"
                      : getDeltaTone(latencyDelta, false) === "negative"
                        ? "border-status-unresolved-border bg-status-unresolved-bg text-status-unresolved-fg"
                        : "border-status-not-found-border bg-status-not-found-bg text-status-not-found-fg",
                  )}
                >
                  {formatDeltaMs(latencyDelta)}
                </span>
              ) : null}
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <span className="text-muted-foreground">Total Estimated Cost</span>
            <div className="flex items-center gap-2 font-mono tabular-nums">
              <span className="text-muted-foreground">
                {formatCostUsd(compareData.baseline.total_cost_usd)}
              </span>
              <span className="text-muted-foreground">→</span>
              <span className="text-foreground font-semibold">
                {formatCostUsd(compareData.candidate.total_cost_usd)}
              </span>
              {formatDeltaCostUsd(costDelta) ? (
                <span
                  className={cn(
                    "rounded-full border px-1.5 py-0.5 text-[11px]",
                    getDeltaTone(costDelta, false) === "positive"
                      ? "border-status-high-border bg-status-high-bg text-status-high-fg"
                      : getDeltaTone(costDelta, false) === "negative"
                        ? "border-status-unresolved-border bg-status-unresolved-bg text-status-unresolved-fg"
                        : "border-status-not-found-border bg-status-not-found-bg text-status-not-found-fg",
                  )}
                >
                  {formatDeltaCostUsd(costDelta)}
                </span>
              ) : null}
            </div>
          </div>
        </div>

        <div className="border-border space-y-2.5 border-t pt-4">
          <h3 className="text-foreground text-xs font-semibold">Per-Category Deltas</h3>
          <div className="divide-border grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {EVAL_CATEGORY_ORDER.map((categoryKey) => {
              const catData = compareData.by_category[categoryKey];
              const meta = EVAL_CATEGORY_META[categoryKey];
              return (
                <div
                  key={categoryKey}
                  className="bg-surface-subtle/60 border-border space-y-2 rounded-lg border p-3"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-foreground text-xs font-medium">{meta.label}</span>
                    <span className="text-muted-foreground font-mono text-[11px] tabular-nums">
                      {catData ? `${catData.case_count} cases` : "0 cases"}
                    </span>
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {categoryKey === "unanswerable" ? (
                      <>
                        <CategoryDeltaPill
                          label="Abstain"
                          delta={catData?.deltas.abstain_accuracy}
                        />
                        <CategoryDeltaPill label="Faith." delta={catData?.deltas.faithfulness} />
                      </>
                    ) : (
                      <>
                        <CategoryDeltaPill
                          label="Recall"
                          delta={catData?.deltas.retrieval_recall}
                        />
                        <CategoryDeltaPill label="Faith." delta={catData?.deltas.faithfulness} />
                        <CategoryDeltaPill
                          label="Corr."
                          delta={catData?.deltas.answer_correctness}
                        />
                      </>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      </CardContent>
    </Card>
  );
}
