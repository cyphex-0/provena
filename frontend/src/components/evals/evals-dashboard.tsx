"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BarChart3, Lock, Play, Plus } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";

import { useWorkbenchShell } from "@/components/layout/workbench-context";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import {
  cancelEvalRun,
  compareEvalRuns,
  createEvalRun,
  getEvalRunDetail,
  listEvalDatasets,
  listEvalRuns,
  resumeEvalRun,
  type EvalCaseItem,
  type EvalDatasetSummary,
  type EvalResultItem,
  type EvalRunCreateRequest,
  type EvalRunDetailResponse,
} from "@/lib/api/endpoints/evals";
import { ApiError } from "@/lib/api/errors";
import { queryKeys } from "@/lib/state/query-keys";

import { AbComparisonChart } from "./ab-comparison-chart";
import { EvalCaseDrawer } from "./eval-case-drawer";
import { EvalControlBar } from "./eval-control-bar";
import { EvalResultsTable } from "./eval-results-table";
import { isActiveRunStatus, pickDefaultComparisonPair } from "./eval-utils";
import { ImportDatasetModal } from "./import-dataset-modal";
import { ResumeRunBanner } from "./resume-run-banner";
import { ScorecardRow } from "./scorecard-row";

const RESULTS_PAGE_SIZE = 20;
const ACTIVE_RUN_POLL_INTERVAL_MS = 2500;

function EvalsWorkspaceBody({
  workspaceId,
  isDemoActive,
  onWorkspaceCreated,
}: {
  workspaceId: string;
  isDemoActive: boolean;
  onWorkspaceCreated: (nextWorkspaceId: string) => void;
}) {
  const queryClient = useQueryClient();

  const [selectedDatasetId, setSelectedDatasetId] = useState<string | null>(null);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [compareEnabled, setCompareEnabled] = useState(false);
  const [selectedBaselineRunId, setSelectedBaselineRunId] = useState<string | null>(null);
  const [selectedCandidateRunId, setSelectedCandidateRunId] = useState<string | null>(null);
  const [categoryFilter, setCategoryFilter] = useState("all");
  const [statusFilter, setStatusFilter] = useState("all");
  const [page, setPage] = useState(1);
  const [importModalOpen, setImportModalOpen] = useState(false);
  const [selectedResult, setSelectedResult] = useState<EvalResultItem | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [sessionCaseIdsByDataset, setSessionCaseIdsByDataset] = useState<
    Map<string, Map<string, string>>
  >(() => new Map());

  const datasetsQuery = useQuery({
    queryKey: queryKeys.evals.datasets(workspaceId),
    queryFn: ({ signal }) => listEvalDatasets(workspaceId, signal),
    staleTime: 30_000,
  });

  const datasets = useMemo(() => datasetsQuery.data?.items ?? [], [datasetsQuery.data?.items]);

  const activeDataset = useMemo<EvalDatasetSummary | null>(() => {
    if (datasets.length === 0) {
      return null;
    }
    if (selectedDatasetId) {
      const found = datasets.find((ds) => ds.id === selectedDatasetId);
      if (found) {
        return found;
      }
    }
    return datasets[0] ?? null;
  }, [datasets, selectedDatasetId]);

  const activeDatasetId = activeDataset?.id ?? null;
  const isReadOnly = isDemoActive || Boolean(activeDataset?.is_seeded_demo);

  const runsQuery = useQuery({
    queryKey: queryKeys.evals.runs(activeDatasetId ?? "none"),
    queryFn: ({ signal }) => listEvalRuns(activeDatasetId as string, signal),
    enabled: Boolean(activeDatasetId),
    staleTime: 15_000,
  });

  const runs = useMemo(() => runsQuery.data?.items ?? [], [runsQuery.data?.items]);

  const activeRunId = useMemo<string | null>(() => {
    if (runs.length === 0) {
      return null;
    }
    if (selectedRunId && runs.some((r) => r.id === selectedRunId)) {
      return selectedRunId;
    }
    return runs[0]?.id ?? null;
  }, [runs, selectedRunId]);

  const activeRunSummaryFromList = useMemo(
    () => runs.find((r) => r.id === activeRunId) ?? null,
    [runs, activeRunId],
  );

  const defaultPair = useMemo(() => pickDefaultComparisonPair(runs), [runs]);

  const effectiveBaselineRunId = useMemo<string | null>(() => {
    if (!compareEnabled || runs.length < 2) {
      return null;
    }
    if (selectedBaselineRunId && runs.some((r) => r.id === selectedBaselineRunId)) {
      return selectedBaselineRunId;
    }
    return defaultPair?.baselineId ?? null;
  }, [compareEnabled, defaultPair?.baselineId, runs, selectedBaselineRunId]);

  const effectiveCandidateRunId = useMemo<string | null>(() => {
    if (!compareEnabled || runs.length < 2) {
      return null;
    }
    if (selectedCandidateRunId && runs.some((r) => r.id === selectedCandidateRunId)) {
      return selectedCandidateRunId;
    }
    return defaultPair?.candidateId ?? null;
  }, [compareEnabled, defaultPair?.candidateId, runs, selectedCandidateRunId]);

  const runDetailParams = useMemo(
    () => ({
      category: categoryFilter === "all" ? null : categoryFilter,
      status: statusFilter === "all" ? null : statusFilter,
      page,
      page_size: RESULTS_PAGE_SIZE,
    }),
    [categoryFilter, page, statusFilter],
  );

  const runDetailQuery = useQuery({
    queryKey: queryKeys.evals.runDetail(activeRunId ?? "none", runDetailParams),
    queryFn: ({ signal }) => getEvalRunDetail(activeRunId as string, runDetailParams, signal),
    enabled: Boolean(activeRunId),
    // Poll gently strictly while the selected run is queued or running (zero idle DB pings).
    refetchInterval: (query) => {
      const status = query.state.data?.run.status ?? activeRunSummaryFromList?.status;
      return isActiveRunStatus(status) ? ACTIVE_RUN_POLL_INTERVAL_MS : false;
    },
    staleTime: 5_000,
  });

  const activeRun = runDetailQuery.data?.run ?? activeRunSummaryFromList;

  const canQueryCompare =
    compareEnabled &&
    Boolean(effectiveBaselineRunId) &&
    Boolean(effectiveCandidateRunId) &&
    effectiveBaselineRunId !== effectiveCandidateRunId;

  const compareQuery = useQuery({
    queryKey: queryKeys.evals.compare(
      effectiveBaselineRunId ?? "none",
      effectiveCandidateRunId ?? "none",
    ),
    queryFn: ({ signal }) =>
      compareEvalRuns(
        {
          baseline_run_id: effectiveBaselineRunId as string,
          candidate_run_id: effectiveCandidateRunId as string,
        },
        signal,
      ),
    enabled: canQueryCompare,
    staleTime: 15_000,
  });

  // Sync run list status pills & compare cache once when a polled active run settles.
  const prevPolledRunRef = useRef<{ runId: string; status: string } | null>(null);
  useEffect(() => {
    if (!activeRun || !activeDatasetId) {
      return;
    }
    const prev = prevPolledRunRef.current;
    if (
      prev &&
      prev.runId === activeRun.id &&
      isActiveRunStatus(prev.status) &&
      !isActiveRunStatus(activeRun.status)
    ) {
      void queryClient.invalidateQueries({ queryKey: queryKeys.evals.runs(activeDatasetId) });
      if (canQueryCompare && effectiveBaselineRunId && effectiveCandidateRunId) {
        void queryClient.invalidateQueries({
          queryKey: queryKeys.evals.compare(effectiveBaselineRunId, effectiveCandidateRunId),
        });
      }
    }
    prevPolledRunRef.current = { runId: activeRun.id, status: activeRun.status };
  }, [
    activeDatasetId,
    activeRun,
    canQueryCompare,
    effectiveBaselineRunId,
    effectiveCandidateRunId,
    queryClient,
  ]);

  const knownCaseIds = useMemo<Map<string, string>>(() => {
    const merged = new Map<string, string>();
    if (activeDatasetId) {
      const fromSession = sessionCaseIdsByDataset.get(activeDatasetId);
      if (fromSession) {
        for (const [code, id] of fromSession.entries()) {
          merged.set(code, id);
        }
      }
    }
    for (const item of runDetailQuery.data?.items ?? []) {
      merged.set(item.case_code, item.case_id);
    }
    return merged;
  }, [activeDatasetId, runDetailQuery.data?.items, sessionCaseIdsByDataset]);

  const recordCaseIds = useCallback((datasetId: string, items: readonly EvalCaseItem[]) => {
    if (items.length === 0) {
      return;
    }
    setSessionCaseIdsByDataset((prev) => {
      const next = new Map(prev);
      const bucket = new Map(next.get(datasetId) ?? []);
      for (const item of items) {
        bucket.set(item.case_code, item.id);
      }
      next.set(datasetId, bucket);
      return next;
    });
  }, []);

  const startRunMutation = useMutation({
    mutationFn: async (payload: EvalRunCreateRequest) => {
      if (!activeDatasetId) {
        throw new Error("Select a dataset before starting an evaluation run.");
      }
      return createEvalRun(activeDatasetId, payload);
    },
    onSuccess: (queued) => {
      toast.success(`Evaluation queued (${queued.total_cases} cases).`);
      setSelectedRunId(queued.run_id);
      setPage(1);
      if (activeDatasetId) {
        void queryClient.invalidateQueries({ queryKey: queryKeys.evals.runs(activeDatasetId) });
        void queryClient.invalidateQueries({ queryKey: queryKeys.evals.datasets(workspaceId) });
      }
    },
  });

  const resumeRunMutation = useMutation({
    mutationFn: (runId: string) => resumeEvalRun(runId),
    onSuccess: (res) => {
      toast.success(`Resuming run (${res.remaining_cases} remaining cases).`);
      setSelectedRunId(res.run_id);
      if (activeDatasetId) {
        void queryClient.invalidateQueries({ queryKey: queryKeys.evals.runs(activeDatasetId) });
      }
      void queryClient.invalidateQueries({ queryKey: ["evals", "run", res.run_id] });
    },
    onError: (err) => {
      toast.error(err instanceof ApiError ? err.message : "Could not resume evaluation run.");
    },
  });

  const cancelRunMutation = useMutation({
    mutationFn: (runId: string) => cancelEvalRun(runId),
    onSuccess: (res) => {
      toast.success("Evaluation run cancelled.");
      if (activeDatasetId) {
        void queryClient.invalidateQueries({ queryKey: queryKeys.evals.runs(activeDatasetId) });
      }
      void queryClient.invalidateQueries({ queryKey: ["evals", "run", res.run_id] });
    },
    onError: (err) => {
      toast.error(err instanceof ApiError ? err.message : "Could not cancel evaluation run.");
    },
  });

  const handleSelectDataset = useCallback((datasetId: string) => {
    setSelectedDatasetId(datasetId);
    setSelectedRunId(null);
    setCompareEnabled(false);
    setSelectedBaselineRunId(null);
    setSelectedCandidateRunId(null);
    setCategoryFilter("all");
    setStatusFilter("all");
    setPage(1);
    setSelectedResult(null);
    setDrawerOpen(false);
  }, []);

  const handleSelectRun = useCallback((runId: string) => {
    setSelectedRunId(runId);
    setPage(1);
    setSelectedResult(null);
    setDrawerOpen(false);
  }, []);

  const handleToggleCompare = useCallback(
    (enabled: boolean) => {
      setCompareEnabled(enabled);
      if (enabled && defaultPair) {
        setSelectedBaselineRunId((prev) =>
          prev && runs.some((r) => r.id === prev) ? prev : defaultPair.baselineId,
        );
        setSelectedCandidateRunId((prev) =>
          prev && runs.some((r) => r.id === prev) ? prev : defaultPair.candidateId,
        );
      }
    },
    [defaultPair, runs],
  );

  const handleSelectBaselineRun = useCallback(
    (runId: string) => {
      if (runId === effectiveCandidateRunId) {
        return;
      }
      setSelectedBaselineRunId(runId);
    },
    [effectiveCandidateRunId],
  );

  const handleSelectCandidateRun = useCallback(
    (runId: string) => {
      if (runId === effectiveBaselineRunId) {
        return;
      }
      setSelectedCandidateRunId(runId);
    },
    [effectiveBaselineRunId],
  );

  const handleDatasetCreated = useCallback(
    (dataset: EvalDatasetSummary) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.evals.datasets(workspaceId) });
      handleSelectDataset(dataset.id);
    },
    [handleSelectDataset, queryClient, workspaceId],
  );

  const handleImported = useCallback(
    (datasetId: string, cases: EvalCaseItem[]) => {
      recordCaseIds(datasetId, cases);
      void queryClient.invalidateQueries({ queryKey: queryKeys.evals.datasets(workspaceId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.evals.runs(datasetId) });
      if (datasetId !== activeDatasetId) {
        handleSelectDataset(datasetId);
      }
    },
    [activeDatasetId, handleSelectDataset, queryClient, recordCaseIds, workspaceId],
  );

  const handleCaseCreatedOrUpdated = useCallback(
    (datasetId: string, item: EvalCaseItem) => {
      recordCaseIds(datasetId, [item]);
      void queryClient.invalidateQueries({ queryKey: queryKeys.evals.datasets(workspaceId) });
    },
    [queryClient, recordCaseIds, workspaceId],
  );

  const handleCaseDeleted = useCallback(
    (datasetId: string, caseCode: string) => {
      setSessionCaseIdsByDataset((prev) => {
        const existing = prev.get(datasetId);
        if (!existing || !existing.has(caseCode)) {
          return prev;
        }
        const next = new Map(prev);
        const bucket = new Map(existing);
        bucket.delete(caseCode);
        next.set(datasetId, bucket);
        return next;
      });
      void queryClient.invalidateQueries({ queryKey: queryKeys.evals.datasets(workspaceId) });
    },
    [queryClient, workspaceId],
  );

  const handleResultUpdated = useCallback(
    (updated: EvalResultItem) => {
      setSelectedResult(updated);
      queryClient.setQueryData<EvalRunDetailResponse>(
        queryKeys.evals.runDetail(updated.run_id, runDetailParams),
        (prev) => {
          if (!prev) {
            return prev;
          }
          return {
            ...prev,
            items: prev.items.map((item) => (item.id === updated.id ? updated : item)),
          };
        },
      );
      void queryClient.invalidateQueries({ queryKey: ["evals", "run", updated.run_id] });
    },
    [queryClient, runDetailParams],
  );

  const handleStartRun = useCallback(
    async (payload: EvalRunCreateRequest) => {
      await startRunMutation.mutateAsync(payload);
    },
    [startRunMutation],
  );

  if (datasetsQuery.isPending) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-20 w-full rounded-xl" />
        <ScorecardRow run={null} isLoading={true} />
        <Skeleton className="h-64 w-full rounded-xl" />
      </div>
    );
  }

  if (datasetsQuery.isError) {
    const msg =
      datasetsQuery.error instanceof ApiError
        ? datasetsQuery.error.message
        : "Could not load evaluation datasets.";
    return (
      <Card className="items-center px-6 py-12 text-center">
        <p className="text-status-unresolved-fg text-sm font-medium">
          Could not load evaluation datasets.
        </p>
        <p className="text-muted-foreground max-w-md text-xs leading-relaxed">{msg}</p>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => void datasetsQuery.refetch()}
        >
          Retry
        </Button>
      </Card>
    );
  }

  return (
    <div className="space-y-5">
      <EvalControlBar
        datasets={datasets}
        activeDataset={activeDataset}
        runs={runs}
        activeRunId={activeRunId}
        compareEnabled={compareEnabled}
        baselineRunId={effectiveBaselineRunId}
        candidateRunId={effectiveCandidateRunId}
        isDemoActive={isDemoActive}
        isReadOnly={isReadOnly}
        isStartingRun={startRunMutation.isPending}
        runError={startRunMutation.error}
        onSelectDataset={handleSelectDataset}
        onSelectRun={handleSelectRun}
        onToggleCompare={handleToggleCompare}
        onSelectBaselineRun={handleSelectBaselineRun}
        onSelectCandidateRun={handleSelectCandidateRun}
        onOpenImportModal={() => setImportModalOpen(true)}
        onStartRun={handleStartRun}
        onClearRunError={() => startRunMutation.reset()}
        onWorkspaceCreated={onWorkspaceCreated}
      />

      {datasets.length === 0 ? (
        <Card className="items-center gap-3 px-6 py-14 text-center">
          <div className="border-border bg-surface-subtle inline-flex size-11 items-center justify-center rounded-xl border">
            <BarChart3 className="text-muted-foreground size-5" aria-hidden="true" />
          </div>
          <div className="space-y-1">
            <h2 className="text-foreground text-base font-semibold">No evaluation test sets yet</h2>
            <p className="text-muted-foreground max-w-md text-sm leading-relaxed">
              {isDemoActive
                ? "The Demo Workspace has no test sets available yet. Create your own workspace to build golden benchmarks."
                : "Import a CSV or JSON golden test set, or create an empty suite to add categorized questions manually."}
            </p>
          </div>
          <Button type="button" size="sm" onClick={() => setImportModalOpen(true)}>
            <Plus className="size-3.5" aria-hidden="true" />
            <span>Import / Create Test Set</span>
          </Button>
        </Card>
      ) : runsQuery.isPending ? (
        <div className="space-y-4">
          <ScorecardRow run={null} isLoading={true} />
          <Skeleton className="h-64 w-full rounded-xl" />
        </div>
      ) : runsQuery.isError ? (
        <Card className="items-center gap-3 px-6 py-10 text-center">
          <p className="text-status-unresolved-fg text-sm font-medium">
            Could not load evaluation runs.
          </p>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => void runsQuery.refetch()}
          >
            Retry
          </Button>
        </Card>
      ) : runs.length === 0 ? (
        <Card className="items-center gap-3 px-6 py-12 text-center">
          <div className="border-border bg-surface-subtle inline-flex size-11 items-center justify-center rounded-xl border">
            <Play className="text-muted-foreground size-5" aria-hidden="true" />
          </div>
          <div className="space-y-1">
            <h2 className="text-foreground text-base font-semibold">
              {activeDataset?.name} has {activeDataset?.case_count ?? 0} cases — no runs yet
            </h2>
            <p className="text-muted-foreground max-w-md text-sm leading-relaxed">
              {isReadOnly
                ? "Create your own workspace to execute Basic Vector RAG vs Provena benchmarks on this suite."
                : "Start an evaluation run using Provena or Basic Vector RAG to populate the 5-KPI Scorecard and A/B benchmark chart."}
            </p>
          </div>
          {isReadOnly ? (
            <span className="text-muted-foreground inline-flex items-center gap-1.5 text-xs">
              <Lock className="size-3.5" aria-hidden="true" />
              <span>Read-only dataset</span>
            </span>
          ) : null}
        </Card>
      ) : (
        <>
          <ResumeRunBanner
            run={activeRun}
            isReadOnly={isReadOnly}
            isResuming={resumeRunMutation.isPending}
            isCancelling={cancelRunMutation.isPending}
            onResume={(runId) => resumeRunMutation.mutate(runId)}
            onCancel={(runId) => cancelRunMutation.mutate(runId)}
          />

          <ScorecardRow
            run={activeRun}
            compareDeltas={canQueryCompare ? (compareQuery.data?.deltas ?? null) : null}
            isLoading={!activeRun && runDetailQuery.isPending}
          />

          {compareEnabled ? (
            <AbComparisonChart
              compareData={compareQuery.data ?? null}
              isLoading={canQueryCompare && compareQuery.isPending}
              isError={compareQuery.isError}
              onRetry={() => void compareQuery.refetch()}
            />
          ) : null}

          <EvalResultsTable
            items={runDetailQuery.data?.items ?? []}
            total={runDetailQuery.data?.total ?? 0}
            page={page}
            pageSize={RESULTS_PAGE_SIZE}
            hasMore={runDetailQuery.data?.has_more ?? false}
            categoryFilter={categoryFilter}
            statusFilter={statusFilter}
            selectedResultId={drawerOpen ? (selectedResult?.id ?? null) : null}
            isLoading={runDetailQuery.isPending}
            isError={runDetailQuery.isError}
            onCategoryChange={(next) => {
              setCategoryFilter(next);
              setPage(1);
            }}
            onStatusChange={(next) => {
              setStatusFilter(next);
              setPage(1);
            }}
            onClearFilters={() => {
              setCategoryFilter("all");
              setStatusFilter("all");
              setPage(1);
            }}
            onSelectResult={(item) => {
              setSelectedResult(item);
              setDrawerOpen(true);
            }}
            onPageChange={setPage}
            onRetry={() => void runDetailQuery.refetch()}
          />
        </>
      )}

      <ImportDatasetModal
        open={importModalOpen}
        onOpenChange={setImportModalOpen}
        workspaceId={workspaceId}
        activeDataset={activeDataset}
        isReadOnly={isDemoActive}
        knownCaseIds={knownCaseIds}
        onDatasetCreated={handleDatasetCreated}
        onImported={handleImported}
        onCaseCreatedOrUpdated={handleCaseCreatedOrUpdated}
        onCaseDeleted={handleCaseDeleted}
      />

      <EvalCaseDrawer
        result={selectedResult}
        open={drawerOpen}
        isReadOnly={isReadOnly}
        onOpenChange={setDrawerOpen}
        onResultUpdated={handleResultUpdated}
      />
    </div>
  );
}

export function EvalsDashboard() {
  const { state, actions, meta } = useWorkbenchShell();

  return (
    <div className="mx-auto w-full max-w-[1440px] space-y-5 px-4 py-6 sm:px-6">
      <header className="space-y-1">
        <h1 className="text-foreground text-xl font-semibold tracking-tight">Eval Dashboard</h1>
        <p className="text-muted-foreground max-w-2xl text-sm leading-relaxed">
          Run categorized golden test suites, compare Basic Vector RAG against Provena, and inspect
          per-case traces to tag root causes.
        </p>
      </header>

      {state.isWorkspacesLoading ? (
        <div className="space-y-4">
          <Skeleton className="h-20 w-full rounded-xl" />
          <ScorecardRow run={null} isLoading={true} />
          <Skeleton className="h-64 w-full rounded-xl" />
        </div>
      ) : state.isWorkspacesError || !state.activeWorkspaceId ? (
        <Card className="items-center gap-3 px-6 py-12 text-center">
          <p className="text-status-unresolved-fg text-sm font-medium">
            Could not load active workspace for evaluations.
          </p>
          <Button type="button" variant="outline" size="sm" onClick={actions.retryConnection}>
            Retry
          </Button>
        </Card>
      ) : (
        <EvalsWorkspaceBody
          key={state.activeWorkspaceId}
          workspaceId={state.activeWorkspaceId}
          isDemoActive={meta.isDemoActive}
          onWorkspaceCreated={actions.selectWorkspace}
        />
      )}
    </div>
  );
}
