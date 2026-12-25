"use client";

import { AlertTriangle, Loader2, PauseCircle, Play, StopCircle, XCircle } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import type { EvalRunSummary } from "@/lib/api/endpoints/evals";
import { cn } from "@/lib/utils";
import { formatDurationMs } from "@/lib/utils/format";

import { getPipelineModeLabel, isActiveRunStatus, isResumableRunStatus } from "./eval-utils";

export interface ResumeRunBannerProps {
  run: EvalRunSummary | null;
  isReadOnly: boolean;
  isResuming: boolean;
  isCancelling: boolean;
  onResume: (runId: string) => void;
  onCancel: (runId: string) => void;
}

export function ResumeRunBanner({
  run,
  isReadOnly,
  isResuming,
  isCancelling,
  onResume,
  onCancel,
}: ResumeRunBannerProps) {
  if (!run || run.status === "completed") {
    return null;
  }

  const isActive = isActiveRunStatus(run.status);
  const isResumable = isResumableRunStatus(run.status);
  const isPausedRateLimit = run.status === "paused_rate_limit";
  const isFailed = run.status === "failed";
  const isCancelled = run.status === "cancelled";

  const safeTotal = Math.max(0, run.total_cases);
  const safeCompleted = Math.min(safeTotal, Math.max(0, run.completed_cases));
  const remaining = Math.max(0, safeTotal - safeCompleted);
  const progressPercent = safeTotal > 0 ? Math.round((safeCompleted / safeTotal) * 100) : 0;
  const modeLabel = getPipelineModeLabel(run.pipeline_mode);

  const surfaceClass = isActive
    ? "border-status-crosscheck-border bg-status-crosscheck-bg text-status-crosscheck-fg"
    : isPausedRateLimit
      ? "border-status-conflict-border bg-status-conflict-bg text-status-conflict-fg"
      : isFailed
        ? "border-status-unresolved-border bg-status-unresolved-bg text-status-unresolved-fg"
        : "border-status-not-found-border bg-status-not-found-bg text-status-not-found-fg";

  const heading = isActive
    ? run.status === "queued"
      ? `Queued: ${modeLabel}`
      : `Evaluation running: ${modeLabel}`
    : isPausedRateLimit
      ? `Paused on provider rate limit: ${modeLabel}`
      : isFailed
        ? `Evaluation failed: ${modeLabel}`
        : `Evaluation cancelled: ${modeLabel}`;

  const disableResume = isReadOnly || isResuming || isCancelling || remaining === 0;
  const disableCancel = isReadOnly || isCancelling || isResuming || isCancelled;

  return (
    <section
      aria-label="Evaluation run status"
      role={isFailed ? "alert" : "status"}
      data-slot="resume-run-banner"
      data-run-status={run.status}
      className={cn(
        "flex flex-col gap-3 rounded-xl border px-4 py-3.5 sm:flex-row sm:items-center sm:justify-between",
        surfaceClass,
      )}
    >
      <div className="min-w-0 flex-1 space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          {isActive ? (
            <Loader2 className="size-4 shrink-0 animate-spin" aria-hidden="true" />
          ) : isPausedRateLimit ? (
            <PauseCircle className="size-4 shrink-0" aria-hidden="true" />
          ) : isFailed ? (
            <AlertTriangle className="size-4 shrink-0" aria-hidden="true" />
          ) : (
            <XCircle className="size-4 shrink-0" aria-hidden="true" />
          )}
          <span className="text-sm font-semibold">{heading}</span>
          <span className="font-mono text-xs tabular-nums">
            {safeCompleted} / {safeTotal} cases
          </span>
          {remaining > 0 && (isResumable || isActive) ? (
            <span className="text-xs opacity-85 tabular-nums">({remaining} remaining)</span>
          ) : null}
        </div>

        <Progress
          value={progressPercent}
          aria-label={`Evaluation progress: ${safeCompleted} of ${safeTotal} cases`}
          className="bg-background/50 h-1.5"
        />

        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs leading-relaxed opacity-90">
          {isActive && run.pacing_delay_ms > 0 ? (
            <span className="tabular-nums">
              Quota pacing: {formatDurationMs(run.pacing_delay_ms)} between cases (excluded from
              query latency)
            </span>
          ) : null}
          {run.error_summary ? <span className="break-words">{run.error_summary}</span> : null}
          {isResumable && !run.error_summary ? (
            <span>
              Completed rows are checkpointed. Resume continues from the next pending case.
            </span>
          ) : null}
          {isReadOnly && (isActive || isResumable) ? (
            <span>Read-only Demo Workspace — create your own workspace to resume or cancel.</span>
          ) : null}
        </div>
      </div>

      {!isCancelled ? (
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          {isResumable ? (
            <Tooltip>
              <TooltipTrigger asChild>
                <span tabIndex={isReadOnly ? 0 : -1} className="inline-flex">
                  <Button
                    type="button"
                    size="sm"
                    disabled={disableResume}
                    onClick={() => onResume(run.id)}
                  >
                    {isResuming ? (
                      <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
                    ) : (
                      <Play className="size-3.5" aria-hidden="true" />
                    )}
                    <span>Resume Run</span>
                  </Button>
                </span>
              </TooltipTrigger>
              {isReadOnly ? (
                <TooltipContent>
                  Demo Workspace is read-only. Create your own workspace to resume evaluation runs.
                </TooltipContent>
              ) : remaining === 0 ? (
                <TooltipContent>No pending cases remain to resume.</TooltipContent>
              ) : null}
            </Tooltip>
          ) : null}

          <Tooltip>
            <TooltipTrigger asChild>
              <span tabIndex={isReadOnly ? 0 : -1} className="inline-flex">
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={disableCancel}
                  onClick={() => onCancel(run.id)}
                  className="bg-background/85 text-foreground"
                >
                  {isCancelling ? (
                    <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
                  ) : (
                    <StopCircle className="size-3.5" aria-hidden="true" />
                  )}
                  <span>Cancel</span>
                </Button>
              </span>
            </TooltipTrigger>
            {isReadOnly ? (
              <TooltipContent>
                Demo Workspace is read-only. Create your own workspace to manage evaluation runs.
              </TooltipContent>
            ) : null}
          </Tooltip>
        </div>
      ) : null}
    </section>
  );
}
