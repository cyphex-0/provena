"use client";

import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import type { EvalCompareDeltasResponse, EvalRunSummary } from "@/lib/api/endpoints/evals";
import { cn } from "@/lib/utils";
import { formatCostUsd, formatDurationMs, formatPercent } from "@/lib/utils/format";

import {
  EVAL_KPI_TARGETS,
  formatDeltaCostUsd,
  formatDeltaMs,
  formatDeltaPercentPoints,
  getDeltaTone,
} from "./eval-utils";

export interface ScorecardRowProps {
  run: EvalRunSummary | null;
  compareDeltas?: EvalCompareDeltasResponse | null;
  isLoading?: boolean;
}

function DeltaChip({
  label,
  tone,
}: {
  label: string | null;
  tone: "positive" | "negative" | "neutral";
}) {
  if (!label) {
    return null;
  }
  return (
    <span
      className={cn(
        "inline-flex items-center rounded-full border px-2 py-0.5 font-mono text-[11px] font-medium tabular-nums",
        tone === "positive"
          ? "border-status-high-border bg-status-high-bg text-status-high-fg"
          : tone === "negative"
            ? "border-status-unresolved-border bg-status-unresolved-bg text-status-unresolved-fg"
            : "border-status-not-found-border bg-status-not-found-bg text-status-not-found-fg",
      )}
    >
      {label}
    </span>
  );
}

function PercentTargetBadge({
  value,
  target,
}: {
  value: number | null | undefined;
  target: number;
}) {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return <Badge variant="notFound">Pending</Badge>;
  }
  const meets = value + 1e-9 >= target;
  return meets ? (
    <Badge variant="high">On Target</Badge>
  ) : (
    <Badge variant="medium">Below Target</Badge>
  );
}

export function ScorecardRow({ run, compareDeltas = null, isLoading = false }: ScorecardRowProps) {
  if (isLoading) {
    return (
      <div
        aria-label="Loading evaluation scorecard"
        className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5"
      >
        {Array.from({ length: 5 }).map((_, idx) => (
          <Card key={idx} className="gap-3 p-4">
            <Skeleton className="h-4 w-28" />
            <Skeleton className="h-7 w-20" />
            <Skeleton className="h-4 w-32" />
          </Card>
        ))}
      </div>
    );
  }

  const recall = run?.avg_retrieval_recall ?? null;
  const faithfulness = run?.avg_faithfulness ?? null;
  const correctness = run?.avg_answer_correctness ?? null;
  const abstainAcc = run?.abstain_accuracy ?? null;
  const inferenceLatency = run?.avg_inference_latency_ms ?? null;
  const pacingLatency = run?.avg_pacing_delay_ms ?? null;
  const judgeLatency = run?.avg_judge_latency_ms ?? null;
  const totalCost = run?.total_cost_usd ?? null;

  const docRecall = run?.avg_document_recall ?? null;
  const pageRecall = run?.avg_page_recall ?? null;
  const abstainPrecision = run?.abstain_precision ?? null;
  const abstainRecall = run?.abstain_recall ?? null;

  return (
    <section
      aria-label="Evaluation scorecard KPIs"
      data-slot="scorecard-row"
      className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5"
    >
      <Card className="gap-2.5 p-4">
        <div className="flex items-start justify-between gap-2">
          <h2 className="text-muted-foreground text-xs font-medium">Retrieval Recall</h2>
          <PercentTargetBadge value={recall} target={EVAL_KPI_TARGETS.retrievalRecall} />
        </div>
        <div className="flex flex-wrap items-baseline gap-2">
          <span className="text-foreground font-mono text-2xl font-semibold tracking-tight tabular-nums">
            {formatPercent(recall)}
          </span>
          <DeltaChip
            label={formatDeltaPercentPoints(compareDeltas?.retrieval_recall)}
            tone={getDeltaTone(compareDeltas?.retrieval_recall, true)}
          />
        </div>
        <div className="text-muted-foreground flex flex-wrap items-center justify-between gap-1 text-[11px] tabular-nums">
          <span>Target ≥85%</span>
          {docRecall !== null || pageRecall !== null ? (
            <span>
              Doc {formatPercent(docRecall)} · Page {formatPercent(pageRecall)}
            </span>
          ) : null}
        </div>
      </Card>

      <Card className="gap-2.5 p-4">
        <div className="flex items-start justify-between gap-2">
          <h2 className="text-muted-foreground text-xs font-medium">Faithfulness</h2>
          <PercentTargetBadge value={faithfulness} target={EVAL_KPI_TARGETS.faithfulness} />
        </div>
        <div className="flex flex-wrap items-baseline gap-2">
          <span className="text-foreground font-mono text-2xl font-semibold tracking-tight tabular-nums">
            {formatPercent(faithfulness)}
          </span>
          <DeltaChip
            label={formatDeltaPercentPoints(compareDeltas?.faithfulness)}
            tone={getDeltaTone(compareDeltas?.faithfulness, true)}
          />
        </div>
        <div className="text-muted-foreground flex items-center justify-between gap-1 text-[11px] tabular-nums">
          <span>Target ≥95%</span>
          <span>Claim grounded</span>
        </div>
      </Card>

      <Card className="gap-2.5 p-4">
        <div className="flex items-start justify-between gap-2">
          <h2 className="text-muted-foreground text-xs font-medium">Answer Correctness</h2>
          <PercentTargetBadge value={correctness} target={EVAL_KPI_TARGETS.answerCorrectness} />
        </div>
        <div className="flex flex-wrap items-baseline gap-2">
          <span className="text-foreground font-mono text-2xl font-semibold tracking-tight tabular-nums">
            {formatPercent(correctness)}
          </span>
          <DeltaChip
            label={formatDeltaPercentPoints(compareDeltas?.answer_correctness)}
            tone={getDeltaTone(compareDeltas?.answer_correctness, true)}
          />
        </div>
        <div className="text-muted-foreground flex items-center justify-between gap-1 text-[11px] tabular-nums">
          <span>Target ≥85%</span>
          <span>Rubric scored</span>
        </div>
      </Card>

      <Card className="gap-2.5 p-4">
        <div className="flex items-start justify-between gap-2">
          <h2 className="text-muted-foreground text-xs font-medium">Abstain Accuracy</h2>
          <PercentTargetBadge value={abstainAcc} target={EVAL_KPI_TARGETS.abstainAccuracy} />
        </div>
        <div className="flex flex-wrap items-baseline gap-2">
          <span className="text-foreground font-mono text-2xl font-semibold tracking-tight tabular-nums">
            {formatPercent(abstainAcc)}
          </span>
          <DeltaChip
            label={formatDeltaPercentPoints(compareDeltas?.abstain_accuracy)}
            tone={getDeltaTone(compareDeltas?.abstain_accuracy, true)}
          />
        </div>
        <div className="text-muted-foreground flex flex-wrap items-center justify-between gap-1 text-[11px] tabular-nums">
          <span>Target 100%</span>
          {abstainPrecision !== null || abstainRecall !== null ? (
            <span>
              P {formatPercent(abstainPrecision)} · R {formatPercent(abstainRecall)}
            </span>
          ) : null}
        </div>
      </Card>

      <Card className="gap-2.5 p-4">
        <div className="flex items-start justify-between gap-2">
          <h2 className="text-muted-foreground text-xs font-medium">
            Avg Inference Latency &amp; Cost
          </h2>
          <Badge variant="outline" className="font-mono text-[11px] tabular-nums">
            {formatCostUsd(totalCost)}
          </Badge>
        </div>
        <div className="flex flex-wrap items-baseline gap-2">
          <span className="text-foreground font-mono text-2xl font-semibold tracking-tight tabular-nums">
            {inferenceLatency !== null && Number.isFinite(inferenceLatency)
              ? formatDurationMs(inferenceLatency)
              : "—"}
          </span>
          <DeltaChip
            label={formatDeltaMs(compareDeltas?.avg_inference_latency_ms)}
            tone={getDeltaTone(compareDeltas?.avg_inference_latency_ms, false)}
          />
          {compareDeltas ? (
            <DeltaChip
              label={formatDeltaCostUsd(compareDeltas.total_cost_usd)}
              tone={getDeltaTone(compareDeltas.total_cost_usd, false)}
            />
          ) : null}
        </div>
        <div className="text-muted-foreground space-y-0.5 text-[11px] leading-snug tabular-nums">
          <p>Query latency (excludes pacing sleep) · Target &lt;3.0s / &lt;6.0s</p>
          {pacingLatency !== null || judgeLatency !== null ? (
            <p className="font-mono">
              {pacingLatency !== null ? `Pacing: ${formatDurationMs(pacingLatency)}` : null}
              {pacingLatency !== null && judgeLatency !== null ? " · " : null}
              {judgeLatency !== null ? `Judge: ${formatDurationMs(judgeLatency)}` : null}
            </p>
          ) : null}
        </div>
      </Card>
    </section>
  );
}
