"use client";

import { useQuery } from "@tanstack/react-query";
import { GitCompareArrows, Loader2, Lock, Play, Plus } from "lucide-react";
import Link from "next/link";
import { useRef, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import type {
  EvalDatasetSummary,
  EvalRunCreateRequest,
  EvalRunSummary,
} from "@/lib/api/endpoints/evals";
import { getProviderCatalog } from "@/lib/api/endpoints/providers";
import { createWorkspace } from "@/lib/api/endpoints/workspaces";
import { ApiError } from "@/lib/api/errors";
import { queryKeys } from "@/lib/state/query-keys";
import { cn } from "@/lib/utils";
import { formatDurationMs } from "@/lib/utils/format";

import {
  DEFAULT_JUDGE_SENTINEL,
  DEFAULT_PACING_DELAY_MS,
  MAX_PACING_DELAY_MS,
  PACING_DELAY_PRESETS,
  decodeJudgeOption,
  encodeJudgeOption,
  formatRunOptionLabel,
  formatShortTimestamp,
  getPipelineModeLabel,
} from "./eval-utils";

export interface EvalControlBarProps {
  datasets: readonly EvalDatasetSummary[];
  activeDataset: EvalDatasetSummary | null;
  runs: readonly EvalRunSummary[];
  activeRunId: string | null;
  compareEnabled: boolean;
  baselineRunId: string | null;
  candidateRunId: string | null;
  isDemoActive: boolean;
  isReadOnly: boolean;
  isStartingRun: boolean;
  runError: unknown;
  onSelectDataset: (datasetId: string) => void;
  onSelectRun: (runId: string) => void;
  onToggleCompare: (enabled: boolean) => void;
  onSelectBaselineRun: (runId: string) => void;
  onSelectCandidateRun: (runId: string) => void;
  onOpenImportModal: () => void;
  onStartRun: (payload: EvalRunCreateRequest) => Promise<void>;
  onClearRunError: () => void;
  onWorkspaceCreated: (workspaceId: string) => void;
}

export function EvalControlBar({
  datasets,
  activeDataset,
  runs,
  activeRunId,
  compareEnabled,
  baselineRunId,
  candidateRunId,
  isDemoActive,
  isReadOnly,
  isStartingRun,
  runError,
  onSelectDataset,
  onSelectRun,
  onToggleCompare,
  onSelectBaselineRun,
  onSelectCandidateRun,
  onOpenImportModal,
  onStartRun,
  onClearRunError,
  onWorkspaceCreated,
}: EvalControlBarProps) {
  const [runDialogOpen, setRunDialogOpen] = useState(false);
  const [pipelineMode, setPipelineMode] = useState<"provena" | "basic_baseline">("provena");
  const [pacingDelayMs, setPacingDelayMs] = useState<number>(DEFAULT_PACING_DELAY_MS);
  const [selectedJudge, setSelectedJudge] = useState<string>(DEFAULT_JUDGE_SENTINEL);
  const [isCreatingWorkspace, setIsCreatingWorkspace] = useState(false);
  const [workspaceCreateError, setWorkspaceCreateError] = useState<string | null>(null);
  const creatingWorkspaceRef = useRef(false);

  const catalogQuery = useQuery({
    queryKey: queryKeys.providers.catalog(),
    queryFn: ({ signal }) => getProviderCatalog(signal),
    enabled: runDialogOpen,
    staleTime: 5 * 60_000,
  });

  const judgeModels = (catalogQuery.data?.models ?? []).filter(
    (model) => model.enabled && model.model_kind === "chat",
  );

  const canCompare = runs.length >= 2;
  const runDisabled =
    isReadOnly || !activeDataset || activeDataset.case_count === 0 || isStartingRun;

  const handleCreatePersonalWorkspace = async () => {
    if (creatingWorkspaceRef.current) {
      return;
    }
    creatingWorkspaceRef.current = true;
    setIsCreatingWorkspace(true);
    setWorkspaceCreateError(null);
    try {
      const ws = await createWorkspace({ name: "My Workspace" });
      onWorkspaceCreated(ws.id);
    } catch (err) {
      setWorkspaceCreateError(
        err instanceof ApiError ? err.message : "Could not create workspace. Please try again.",
      );
    } finally {
      creatingWorkspaceRef.current = false;
      setIsCreatingWorkspace(false);
    }
  };

  const handleOpenRunDialog = () => {
    onClearRunError();
    setRunDialogOpen(true);
  };

  const handleSubmitRun = async () => {
    const safePacing = Number.isFinite(pacingDelayMs)
      ? Math.min(MAX_PACING_DELAY_MS, Math.max(0, Math.round(pacingDelayMs)))
      : DEFAULT_PACING_DELAY_MS;
    const { judgeProviderId, judgeModelId } = decodeJudgeOption(selectedJudge);
    try {
      await onStartRun({
        pipeline_mode: pipelineMode,
        pacing_delay_ms: safePacing,
        judge_provider_id: judgeProviderId,
        judge_model_id: judgeModelId,
      });
      setRunDialogOpen(false);
    } catch {
      // Inline error alert inside dialog displays actionable recovery.
    }
  };

  const runApiError = runError instanceof ApiError ? runError : null;
  const identicalCompareSelection =
    compareEnabled && Boolean(baselineRunId) && baselineRunId === candidateRunId;

  return (
    <div
      data-slot="eval-control-bar"
      className="border-border bg-card flex flex-col gap-3 rounded-xl border p-4"
    >
      <div className="flex flex-col gap-3 lg:flex-row lg:flex-wrap lg:items-center lg:justify-between">
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2.5">
          {datasets.length > 0 ? (
            <div className="flex min-w-0 flex-col gap-1">
              <span className="text-muted-foreground text-[11px] font-medium">Test Set</span>
              <Select value={activeDataset?.id ?? ""} onValueChange={onSelectDataset}>
                <SelectTrigger
                  aria-label="Select evaluation dataset"
                  className="max-w-full min-w-[200px] sm:min-w-[240px]"
                >
                  <SelectValue placeholder="Choose a test set" />
                </SelectTrigger>
                <SelectContent>
                  {datasets.map((ds) => (
                    <SelectItem key={ds.id} value={ds.id}>
                      <span className="truncate">{ds.name}</span>
                      <span className="text-muted-foreground ml-1 font-mono text-xs tabular-nums">
                        ({ds.case_count} cases)
                      </span>
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          ) : null}

          {runs.length > 0 ? (
            <div className="flex min-w-0 flex-col gap-1">
              <span className="text-muted-foreground text-[11px] font-medium">Results Run</span>
              <Select value={activeRunId ?? ""} onValueChange={onSelectRun}>
                <SelectTrigger
                  aria-label="Select evaluation run"
                  className="max-w-full min-w-[200px] sm:min-w-[260px]"
                >
                  <SelectValue placeholder="Select a run" />
                </SelectTrigger>
                <SelectContent>
                  {runs.map((run) => {
                    const ts = formatShortTimestamp(run.completed_at ?? run.created_at);
                    return (
                      <SelectItem key={run.id} value={run.id}>
                        <span className="truncate">{formatRunOptionLabel(run)}</span>
                        {ts ? (
                          <span className="text-muted-foreground ml-1 text-[11px]">{ts}</span>
                        ) : null}
                      </SelectItem>
                    );
                  })}
                </SelectContent>
              </Select>
            </div>
          ) : null}

          {activeDataset?.is_seeded_demo ? (
            <Badge variant="outline" className="self-end py-1">
              <Lock className="size-3" aria-hidden="true" />
              <span>Read-Only Sample</span>
            </Badge>
          ) : null}
        </div>

        <div className="flex flex-wrap items-center gap-2 lg:self-end">
          <Button type="button" variant="outline" size="sm" onClick={onOpenImportModal}>
            <Plus className="size-3.5" aria-hidden="true" />
            <span>Import / Create Test Set</span>
          </Button>

          <Tooltip>
            <TooltipTrigger asChild>
              <span tabIndex={!canCompare ? 0 : -1} className="inline-flex">
                <Button
                  type="button"
                  variant={compareEnabled ? "secondary" : "outline"}
                  size="sm"
                  aria-pressed={compareEnabled}
                  disabled={!canCompare}
                  onClick={() => onToggleCompare(!compareEnabled)}
                  className={cn(
                    compareEnabled && "border-primary/40 bg-accent text-accent-foreground border",
                  )}
                >
                  <GitCompareArrows className="size-3.5" aria-hidden="true" />
                  <span>Compare Runs (A/B)</span>
                </Button>
              </span>
            </TooltipTrigger>
            {!canCompare ? (
              <TooltipContent>
                Run at least two evaluations (for example Basic Vector RAG and Provena) on this test
                set to compare them.
              </TooltipContent>
            ) : null}
          </Tooltip>

          <Tooltip>
            <TooltipTrigger asChild>
              <span tabIndex={isReadOnly ? 0 : -1} className="inline-flex">
                <Button
                  type="button"
                  size="sm"
                  disabled={runDisabled}
                  onClick={handleOpenRunDialog}
                >
                  {isStartingRun ? (
                    <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
                  ) : (
                    <Play className="size-3.5" aria-hidden="true" />
                  )}
                  <span>Run Evaluation</span>
                </Button>
              </span>
            </TooltipTrigger>
            {isReadOnly ? (
              <TooltipContent>
                Demo Workspace is read-only. Create your own workspace to run live evaluations.
              </TooltipContent>
            ) : activeDataset && activeDataset.case_count === 0 ? (
              <TooltipContent>
                Import or add at least one test case before running evaluation.
              </TooltipContent>
            ) : null}
          </Tooltip>
        </div>
      </div>

      {isReadOnly ? (
        <div className="border-border bg-surface-subtle flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2 text-xs">
          <div className="text-muted-foreground flex items-center gap-2">
            <Lock className="size-3.5 shrink-0" aria-hidden="true" />
            <span>
              {isDemoActive
                ? "The shared Demo Workspace is read-only. You can inspect benchmarks and export cases, or create your own workspace to run live evaluations."
                : "This seeded sample dataset is read-only. Create a new test set to edit cases or run evaluations."}
            </span>
          </div>
          {isDemoActive ? (
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={isCreatingWorkspace}
              onClick={() => void handleCreatePersonalWorkspace()}
            >
              {isCreatingWorkspace ? (
                <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <Plus className="size-3.5" aria-hidden="true" />
              )}
              <span>Create Your Own Workspace</span>
            </Button>
          ) : null}
          {workspaceCreateError ? (
            <p role="alert" className="text-status-unresolved-fg w-full text-xs">
              {workspaceCreateError}
            </p>
          ) : null}
        </div>
      ) : null}

      {compareEnabled && canCompare ? (
        <div className="border-border flex flex-wrap items-end gap-3 border-t pt-3">
          <div className="flex min-w-0 flex-col gap-1">
            <span className="text-muted-foreground text-[11px] font-medium">Baseline Run (A)</span>
            <Select value={baselineRunId ?? ""} onValueChange={onSelectBaselineRun}>
              <SelectTrigger
                aria-label="Select baseline run"
                size="sm"
                className="min-w-[200px] sm:min-w-[240px]"
              >
                <SelectValue placeholder="Choose baseline" />
              </SelectTrigger>
              <SelectContent>
                {runs.map((run) => (
                  <SelectItem key={run.id} value={run.id} disabled={run.id === candidateRunId}>
                    {formatRunOptionLabel(run)}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          <span className="text-muted-foreground pb-1.5 text-xs font-medium">vs</span>

          <div className="flex min-w-0 flex-col gap-1">
            <span className="text-muted-foreground text-[11px] font-medium">Candidate Run (B)</span>
            <Select value={candidateRunId ?? ""} onValueChange={onSelectCandidateRun}>
              <SelectTrigger
                aria-label="Select candidate run"
                size="sm"
                className="min-w-[200px] sm:min-w-[240px]"
              >
                <SelectValue placeholder="Choose candidate" />
              </SelectTrigger>
              <SelectContent>
                {runs.map((run) => (
                  <SelectItem key={run.id} value={run.id} disabled={run.id === baselineRunId}>
                    {formatRunOptionLabel(run)}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          {identicalCompareSelection ? (
            <p className="text-status-medium-fg pb-1.5 text-xs">
              Select two distinct runs to compute A/B deltas.
            </p>
          ) : null}
        </div>
      ) : null}

      <Dialog open={runDialogOpen} onOpenChange={setRunDialogOpen}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Run Evaluation</DialogTitle>
            <DialogDescription>
              Runs {activeDataset?.case_count ?? 0} test cases sequentially on{" "}
              <span className="text-foreground font-medium">
                {activeDataset?.name ?? "selected dataset"}
              </span>{" "}
              with per-row checkpointing so paused runs can resume safely.
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-4">
            <div className="space-y-1.5">
              <label
                htmlFor="eval-pipeline-mode"
                className="text-foreground block text-xs font-medium"
              >
                Pipeline Mode
              </label>
              <Select
                value={pipelineMode}
                onValueChange={(val) =>
                  setPipelineMode(val === "basic_baseline" ? "basic_baseline" : "provena")
                }
              >
                <SelectTrigger
                  id="eval-pipeline-mode"
                  aria-label="Pipeline mode"
                  className="w-full"
                >
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="provena">{getPipelineModeLabel("provena")}</SelectItem>
                  <SelectItem value="basic_baseline">
                    {getPipelineModeLabel("basic_baseline")} (Baseline)
                  </SelectItem>
                </SelectContent>
              </Select>
            </div>

            <div className="space-y-2">
              <label
                htmlFor="eval-pacing-delay"
                className="text-foreground block text-xs font-medium"
              >
                Inter-Case Pacing Delay (ms)
              </label>
              <div className="flex flex-wrap gap-1.5">
                {PACING_DELAY_PRESETS.map((preset) => (
                  <Button
                    key={preset.value}
                    type="button"
                    size="sm"
                    variant={pacingDelayMs === preset.value ? "secondary" : "outline"}
                    onClick={() => setPacingDelayMs(preset.value)}
                  >
                    {preset.label}
                  </Button>
                ))}
              </div>
              <Input
                id="eval-pacing-delay"
                type="number"
                min={0}
                max={MAX_PACING_DELAY_MS}
                step={250}
                value={pacingDelayMs}
                onChange={(e) => {
                  const next = Number.parseInt(e.target.value, 10);
                  setPacingDelayMs(Number.isNaN(next) ? 0 : next);
                }}
                className="font-mono tabular-nums"
              />
              <p className="text-muted-foreground text-xs leading-relaxed">
                Currently {formatDurationMs(pacingDelayMs)} sleep between cases. Pacing protects
                free-tier quotas and is tracked separately from query inference latency.
              </p>
            </div>

            <div className="space-y-1.5">
              <label
                htmlFor="eval-judge-model"
                className="text-foreground block text-xs font-medium"
              >
                Judge Model (Optional)
              </label>
              <Select value={selectedJudge} onValueChange={setSelectedJudge}>
                <SelectTrigger id="eval-judge-model" aria-label="Judge model" className="w-full">
                  <SelectValue placeholder="Workspace default judge" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={DEFAULT_JUDGE_SENTINEL}>Workspace default judge</SelectItem>
                  {judgeModels.map((model) => (
                    <SelectItem
                      key={encodeJudgeOption(model.provider_id, model.model_id)}
                      value={encodeJudgeOption(model.provider_id, model.model_id)}
                    >
                      <span translate="no">{model.model_id}</span>
                      <span className="text-muted-foreground ml-1 text-xs">
                        ({model.provider_id})
                      </span>
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              {catalogQuery.isError ? (
                <p className="text-muted-foreground text-xs">
                  Could not load model catalog — continuing with workspace default judge.
                </p>
              ) : null}
            </div>

            {runApiError ? (
              <div
                role="alert"
                className="border-status-unresolved-border bg-status-unresolved-bg text-status-unresolved-fg space-y-1.5 rounded-lg border px-3 py-2 text-xs leading-relaxed"
              >
                <p className="font-medium">{runApiError.message}</p>
                <p>{runApiError.actionHint}</p>
                {runApiError.code === "WORKSPACE_EMPTY" ? (
                  <Link href="/documents" className="font-medium underline">
                    Go to Document Library
                  </Link>
                ) : runApiError.code === "REINDEX_REQUIRED" ? (
                  <Link href="/settings" className="font-medium underline">
                    Go to Provider Settings
                  </Link>
                ) : null}
              </div>
            ) : runError ? (
              <div
                role="alert"
                className="border-status-unresolved-border bg-status-unresolved-bg text-status-unresolved-fg rounded-lg border px-3 py-2 text-xs"
              >
                Could not start evaluation run. Please try again.
              </div>
            ) : null}
          </div>

          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={isStartingRun}
              onClick={() => setRunDialogOpen(false)}
            >
              Cancel
            </Button>
            <Button
              type="button"
              disabled={isStartingRun || isReadOnly}
              onClick={() => void handleSubmitRun()}
            >
              {isStartingRun ? (
                <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <Play className="size-3.5" aria-hidden="true" />
              )}
              <span>Start Evaluation</span>
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
