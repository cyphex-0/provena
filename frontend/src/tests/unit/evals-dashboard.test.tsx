import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";

import { EvalsDashboard } from "@/components/evals/evals-dashboard";
import { ResumeRunBanner } from "@/components/evals/resume-run-banner";
import { TooltipProvider } from "@/components/ui/tooltip";
import type {
  EvalCompareResponse,
  EvalDatasetSummary,
  EvalResultItem,
  EvalRunDetailResponse,
  EvalRunSummary,
} from "@/lib/api/endpoints/evals";

vi.mock("recharts", async () => {
  const actual = await vi.importActual<typeof import("recharts")>("recharts");
  return {
    ...actual,
    ResponsiveContainer: ({ children }: { children: ReactNode }) => (
      <div style={{ width: 640, height: 280 }}>{children}</div>
    ),
  };
});

const mockToastSuccess = vi.fn();
const mockToastError = vi.fn();
vi.mock("sonner", () => ({
  toast: {
    success: (...args: unknown[]) => mockToastSuccess(...args),
    error: (...args: unknown[]) => mockToastError(...args),
  },
}));

const mockListEvalDatasets = vi.fn();
const mockListEvalRuns = vi.fn();
const mockGetEvalRunDetail = vi.fn();
const mockCompareEvalRuns = vi.fn();
const mockCreateEvalRun = vi.fn();
const mockResumeEvalRun = vi.fn();
const mockCancelEvalRun = vi.fn();
const mockPatchEvalResult = vi.fn();
const mockExportEvalDataset = vi.fn();
const mockCreateEvalDataset = vi.fn();
const mockImportEvalDataset = vi.fn();
const mockCreateEvalCase = vi.fn();
const mockUpdateEvalCase = vi.fn();
const mockDeleteEvalCase = vi.fn();

vi.mock("@/lib/api/endpoints/evals", () => ({
  listEvalDatasets: (...args: unknown[]) => mockListEvalDatasets(...args),
  listEvalRuns: (...args: unknown[]) => mockListEvalRuns(...args),
  getEvalRunDetail: (...args: unknown[]) => mockGetEvalRunDetail(...args),
  compareEvalRuns: (...args: unknown[]) => mockCompareEvalRuns(...args),
  createEvalRun: (...args: unknown[]) => mockCreateEvalRun(...args),
  resumeEvalRun: (...args: unknown[]) => mockResumeEvalRun(...args),
  cancelEvalRun: (...args: unknown[]) => mockCancelEvalRun(...args),
  patchEvalResult: (...args: unknown[]) => mockPatchEvalResult(...args),
  exportEvalDataset: (...args: unknown[]) => mockExportEvalDataset(...args),
  createEvalDataset: (...args: unknown[]) => mockCreateEvalDataset(...args),
  importEvalDataset: (...args: unknown[]) => mockImportEvalDataset(...args),
  createEvalCase: (...args: unknown[]) => mockCreateEvalCase(...args),
  updateEvalCase: (...args: unknown[]) => mockUpdateEvalCase(...args),
  deleteEvalCase: (...args: unknown[]) => mockDeleteEvalCase(...args),
}));

const mockGetProviderCatalog = vi.fn();
vi.mock("@/lib/api/endpoints/providers", () => ({
  getProviderCatalog: (...args: unknown[]) => mockGetProviderCatalog(...args),
}));

const mockCreateWorkspace = vi.fn();
vi.mock("@/lib/api/endpoints/workspaces", () => ({
  createWorkspace: (...args: unknown[]) => mockCreateWorkspace(...args),
}));

const WS_ID = "11111111-1111-4111-8111-111111111111";
const DS_ID = "22222222-2222-4222-8222-222222222222";
const RUN_BASE_ID = "33333333-3333-4333-8333-333333333333";
const RUN_PROVENA_ID = "44444444-4444-4444-8444-444444444444";

let mockIsDemoActive = false;
const mockSelectWorkspace = vi.fn();

vi.mock("@/components/layout/workbench-context", () => ({
  useWorkbenchShell: () => ({
    state: {
      activeWorkspace: {
        id: WS_ID,
        name: mockIsDemoActive ? "Banking Demo" : "Personal Eval WS",
        description: null,
        is_demo: mockIsDemoActive,
        embedding_profile_id: "emb-1",
        reindex_required: false,
        document_count: 4,
        ready_document_count: 4,
        created_at: "2026-12-25T00:00:00Z",
        updated_at: "2026-12-25T00:00:00Z",
      },
      activeWorkspaceId: WS_ID,
      isWorkspacesLoading: false,
      isWorkspacesError: false,
      workspacesError: null,
    },
    actions: {
      selectWorkspace: mockSelectWorkspace,
      retryConnection: vi.fn(),
    },
    meta: {
      isDemoActive: mockIsDemoActive,
    },
  }),
}));

const DATASET: EvalDatasetSummary = {
  id: DS_ID,
  workspace_id: WS_ID,
  name: "Golden Banking Set",
  description: "36 categorized test cases",
  is_seeded_demo: false,
  case_count: 36,
  run_count: 2,
  created_at: "2026-12-20T00:00:00Z",
  updated_at: "2026-12-20T00:00:00Z",
};

function makeRun(overrides: Partial<EvalRunSummary> = {}): EvalRunSummary {
  return {
    id: RUN_PROVENA_ID,
    dataset_id: DS_ID,
    workspace_id: WS_ID,
    pipeline_mode: "provena",
    status: "completed",
    pacing_delay_ms: 1500,
    judge_provider_id: null,
    judge_model_id: null,
    total_cases: 36,
    completed_cases: 36,
    avg_retrieval_recall: 0.91,
    avg_faithfulness: 0.97,
    avg_answer_correctness: 0.89,
    abstain_accuracy: 1.0,
    avg_inference_latency_ms: 2300,
    avg_pacing_delay_ms: 1500,
    avg_judge_latency_ms: 800,
    total_cost_usd: 0,
    started_at: "2026-12-25T00:00:00Z",
    completed_at: "2026-12-25T00:05:00Z",
    error_summary: null,
    created_at: "2026-12-25T00:05:00Z",
    ...overrides,
  };
}

const SAMPLE_RESULT: EvalResultItem = {
  id: "55555555-5555-4555-8555-555555555555",
  run_id: RUN_PROVENA_ID,
  case_id: "66666666-6666-4666-8666-666666666666",
  case_code: "T-01",
  category: "single_doc",
  question: "What is the standard fee?",
  expected_answer: "1.0%",
  expected_sources: [{ filename: "Policy.pdf", pages: [8] }],
  should_abstain: false,
  status: "passed",
  actual_answer: "1.0%",
  abstained: false,
  confidence: "high",
  retrieved_sources: [{ filename: "Policy.pdf", pages: [8] }],
  trace_snapshot: [],
  retrieval_recall: 1.0,
  document_recall: 1.0,
  page_recall: 1.0,
  citation_hit_rate: 1.0,
  faithfulness: 1.0,
  answer_correctness: 1.0,
  abstain_correct: null,
  inference_latency_ms: 1950,
  pacing_delay_ms: 1500,
  judge_latency_ms: 600,
  estimated_cost_usd: 0,
  judge_rationale: "Exact match.",
  root_cause_tag: "none",
  root_cause_note: null,
  attempt_count: 1,
  updated_at: "2026-12-25T00:05:00Z",
};

const COMPARE_RESPONSE: EvalCompareResponse = {
  baseline: {
    id: RUN_BASE_ID,
    dataset_id: DS_ID,
    pipeline_mode: "basic_baseline",
    status: "completed",
    total_cases: 36,
    completed_cases: 36,
    retrieval_recall: 0.65,
    document_recall: 0.72,
    page_recall: 0.58,
    citation_hit_rate: 0.7,
    faithfulness: 0.8,
    answer_correctness: 0.64,
    abstain_accuracy: 0.5,
    abstain_precision: 0.5,
    abstain_recall: 0.5,
    avg_retrieval_recall: 0.65,
    avg_faithfulness: 0.8,
    avg_answer_correctness: 0.64,
    avg_inference_latency_ms: 1500,
    avg_pacing_delay_ms: 1500,
    avg_judge_latency_ms: 600,
    total_cost_usd: 0,
    started_at: "2026-12-25T00:00:00Z",
    completed_at: "2026-12-25T00:03:00Z",
  },
  candidate: {
    id: RUN_PROVENA_ID,
    dataset_id: DS_ID,
    pipeline_mode: "provena",
    status: "completed",
    total_cases: 36,
    completed_cases: 36,
    retrieval_recall: 0.91,
    document_recall: 0.94,
    page_recall: 0.88,
    citation_hit_rate: 0.96,
    faithfulness: 0.97,
    answer_correctness: 0.89,
    abstain_accuracy: 1.0,
    abstain_precision: 1.0,
    abstain_recall: 1.0,
    avg_retrieval_recall: 0.91,
    avg_faithfulness: 0.97,
    avg_answer_correctness: 0.89,
    avg_inference_latency_ms: 2300,
    avg_pacing_delay_ms: 1500,
    avg_judge_latency_ms: 800,
    total_cost_usd: 0,
    started_at: "2026-12-25T00:00:00Z",
    completed_at: "2026-12-25T00:05:00Z",
  },
  deltas: {
    retrieval_recall: 0.26,
    faithfulness: 0.17,
    answer_correctness: 0.25,
    abstain_accuracy: 0.5,
    avg_inference_latency_ms: 800,
    total_cost_usd: 0,
  },
  by_category: {
    single_doc: {
      case_count: 10,
      baseline: {
        total_cases: 10,
        completed_cases: 10,
        retrieval_recall: 0.75,
        document_recall: 0.8,
        page_recall: 0.7,
        citation_hit_rate: 0.75,
        faithfulness: 0.85,
        answer_correctness: 0.72,
        abstain_accuracy: null,
        abstain_precision: null,
        abstain_recall: null,
        avg_inference_latency_ms: 1200,
        avg_pacing_delay_ms: 1500,
        avg_judge_latency_ms: 500,
        total_cost_usd: 0,
      },
      candidate: {
        total_cases: 10,
        completed_cases: 10,
        retrieval_recall: 0.95,
        document_recall: 0.95,
        page_recall: 0.92,
        citation_hit_rate: 0.96,
        faithfulness: 0.98,
        answer_correctness: 0.9,
        abstain_accuracy: null,
        abstain_precision: null,
        abstain_recall: null,
        avg_inference_latency_ms: 1900,
        avg_pacing_delay_ms: 1500,
        avg_judge_latency_ms: 600,
        total_cost_usd: 0,
      },
      deltas: {
        retrieval_recall: 0.2,
        faithfulness: 0.13,
        answer_correctness: 0.18,
        abstain_accuracy: null,
        avg_inference_latency_ms: 700,
        total_cost_usd: 0,
      },
    },
  },
};

function renderDashboard() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <EvalsDashboard />
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  mockIsDemoActive = false;
  HTMLElement.prototype.scrollIntoView = vi.fn();
  mockListEvalDatasets.mockResolvedValue({ items: [DATASET] });
  mockListEvalRuns.mockResolvedValue({
    items: [
      makeRun({ id: RUN_PROVENA_ID, pipeline_mode: "provena" }),
      makeRun({
        id: RUN_BASE_ID,
        pipeline_mode: "basic_baseline",
        created_at: "2026-12-25T00:01:00Z",
      }),
    ],
  });
  mockGetEvalRunDetail.mockResolvedValue({
    run: makeRun(),
    items: [SAMPLE_RESULT],
    total: 1,
    page: 1,
    page_size: 20,
    has_more: false,
  } satisfies EvalRunDetailResponse);
  mockCompareEvalRuns.mockResolvedValue(COMPARE_RESPONSE);
  mockGetProviderCatalog.mockResolvedValue({
    providers: [],
    embedding_profiles: [],
    supported_indexed_embedding_dims: [768, 1024, 1536],
    pricing_summary: { models: {} },
    models: [
      {
        provider_id: "google",
        model_id: "model-alpha",
        model_kind: "chat",
        enabled: true,
        is_free_tier: true,
        is_preview: false,
        max_request_tokens: 100000,
        supports_structured_output: true,
        supports_thought_signature: false,
        supports_tools: true,
        supports_vision: true,
        thinking_param_mode: "none",
        tpm_limit: null,
        privacy_tier: "free_tier_logs_prompts",
        privacy_notice: "Free tier notice",
        verification_status: "public_listed",
        verified_at: null,
      },
    ],
  });
});

afterEach(() => {
  cleanup();
});

describe("ResumeRunBanner", () => {
  it("shows progress and Resume Run on paused_rate_limit / failed and triggers handlers", () => {
    const onResume = vi.fn();
    const onCancel = vi.fn();

    const { rerender } = render(
      <TooltipProvider>
        <ResumeRunBanner
          run={makeRun({
            status: "paused_rate_limit",
            completed_cases: 12,
            total_cases: 36,
            error_summary: "Provider rate limit reached.",
          })}
          isReadOnly={false}
          isResuming={false}
          isCancelling={false}
          onResume={onResume}
          onCancel={onCancel}
        />
      </TooltipProvider>,
    );

    expect(screen.getByText(/12 \/ 36 cases/i)).toBeInTheDocument();
    expect(screen.getByText(/provider rate limit reached/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /resume run/i }));
    expect(onResume).toHaveBeenCalledWith(RUN_PROVENA_ID);

    rerender(
      <TooltipProvider>
        <ResumeRunBanner
          run={makeRun({ status: "failed", completed_cases: 5, total_cases: 36 })}
          isReadOnly={false}
          isResuming={false}
          isCancelling={false}
          onResume={onResume}
          onCancel={onCancel}
        />
      </TooltipProvider>,
    );
    expect(screen.getByRole("button", { name: /resume run/i })).toBeInTheDocument();

    rerender(
      <TooltipProvider>
        <ResumeRunBanner
          run={makeRun({ status: "completed" })}
          isReadOnly={false}
          isResuming={false}
          isCancelling={false}
          onResume={onResume}
          onCancel={onCancel}
        />
      </TooltipProvider>,
    );
    expect(screen.queryByRole("button", { name: /resume run/i })).not.toBeInTheDocument();
  });
});

describe("EvalsDashboard", () => {
  it("toggles Compare Runs (A/B) preventing self-comparison and renders deltas", async () => {
    renderDashboard();
    await screen.findByText("91.0%");

    const toggle = screen.getByRole("button", { name: /compare runs \(a\/b\)/i });
    expect(toggle).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-pressed", "true");

    await waitFor(() => {
      expect(mockCompareEvalRuns).toHaveBeenCalledWith(
        { baseline_run_id: RUN_BASE_ID, candidate_run_id: RUN_PROVENA_ID },
        expect.any(AbortSignal),
      );
      expect(screen.getAllByText("+26.0 pp").length).toBeGreaterThanOrEqual(1);
    });
  });

  it("filters results by category and status via getEvalRunDetail", async () => {
    renderDashboard();
    await screen.findByText("T-01");

    fireEvent.click(screen.getByRole("combobox", { name: /filter by category/i }));
    fireEvent.click(await screen.findByRole("option", { name: /scanned\/table/i }));

    await waitFor(() => {
      expect(mockGetEvalRunDetail).toHaveBeenCalledWith(
        RUN_PROVENA_ID,
        expect.objectContaining({ category: "scanned_table", page: 1 }),
        expect.any(AbortSignal),
      );
    });
  });

  it("locks Run Evaluation and Resume on Demo with CTA to create personal workspace", async () => {
    mockIsDemoActive = true;
    mockListEvalDatasets.mockResolvedValueOnce({
      items: [{ ...DATASET, is_seeded_demo: true }],
    });
    mockGetEvalRunDetail.mockResolvedValueOnce({
      run: makeRun({ status: "paused_rate_limit", completed_cases: 10, total_cases: 36 }),
      items: [SAMPLE_RESULT],
      total: 1,
      page: 1,
      page_size: 20,
      has_more: false,
    });
    mockCreateWorkspace.mockResolvedValueOnce({ id: "99999999-9999-4999-8999-999999999999" });

    renderDashboard();
    await screen.findByText("T-01");

    expect(screen.getByRole("button", { name: /run evaluation/i })).toBeDisabled();
    expect(screen.getByRole("button", { name: /resume run/i })).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: /create your own workspace/i }));
    await waitFor(() => {
      expect(mockCreateWorkspace).toHaveBeenCalledWith({ name: "My Workspace" });
      expect(mockSelectWorkspace).toHaveBeenCalledWith("99999999-9999-4999-8999-999999999999");
    });
  });

  it("opens Run Evaluation dialog and submits pipeline mode, pacing delay, and judge model pair", async () => {
    mockCreateEvalRun.mockResolvedValueOnce({
      run_id: "77777777-7777-4777-8777-777777777777",
      job_id: "88888888-8888-4888-8888-888888888888",
      status: "queued",
      total_cases: 36,
    });

    renderDashboard();
    await screen.findByText("T-01");

    fireEvent.click(screen.getByRole("button", { name: /run evaluation/i }));
    const dialog = await screen.findByRole("dialog");

    fireEvent.click(within(dialog).getByRole("button", { name: /3 s/i }));
    fireEvent.click(within(dialog).getByRole("combobox", { name: /judge model/i }));
    fireEvent.click(await screen.findByRole("option", { name: /model-alpha/i }));

    fireEvent.click(within(dialog).getByRole("button", { name: /start evaluation/i }));
    await waitFor(() => {
      expect(mockCreateEvalRun).toHaveBeenCalledWith(DS_ID, {
        pipeline_mode: "provena",
        pacing_delay_ms: 3000,
        judge_provider_id: "google",
        judge_model_id: "model-alpha",
      });
    });
  });

  it("renders empty workspace state when no datasets exist", async () => {
    mockListEvalDatasets.mockResolvedValueOnce({ items: [] });
    renderDashboard();
    expect(await screen.findByText(/no evaluation test sets yet/i)).toBeInTheDocument();
  });

  it("renders error state with Retry recovery when dataset query fails", async () => {
    mockListEvalDatasets.mockRejectedValueOnce(new Error("boom"));
    mockListEvalDatasets.mockResolvedValueOnce({ items: [DATASET] });

    renderDashboard();
    expect(await screen.findByRole("button", { name: /retry/i })).toBeInTheDocument();
    expect(
      screen.getAllByText(/could not load evaluation datasets/i).length,
    ).toBeGreaterThanOrEqual(1);
    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(await screen.findByText("T-01")).toBeInTheDocument();
  });

  it("disables self-comparison counterpart options in A/B selectors", async () => {
    renderDashboard();
    await screen.findByText("91.0%");

    fireEvent.click(screen.getByRole("button", { name: /compare runs \(a\/b\)/i }));
    await waitFor(() => {
      expect(mockCompareEvalRuns).toHaveBeenCalledTimes(1);
    });

    fireEvent.click(screen.getByRole("combobox", { name: /select baseline run/i }));
    const provenaOption = await screen.findByRole("option", {
      name: /provena \(hybrid \+ agentic\)/i,
    });
    expect(provenaOption).toHaveAttribute("aria-disabled", "true");
  });

  it("invalidates run list once when a polled active run settles into completed", async () => {
    const runningRun = makeRun({
      status: "running",
      completed_cases: 12,
      total_cases: 36,
    });
    const completedRun = makeRun({
      status: "completed",
      completed_cases: 36,
      total_cases: 36,
    });

    mockListEvalRuns.mockResolvedValue({
      items: [runningRun],
    });
    mockGetEvalRunDetail
      .mockResolvedValueOnce({
        run: runningRun,
        items: [SAMPLE_RESULT],
        total: 1,
        page: 1,
        page_size: 20,
        has_more: false,
      })
      .mockResolvedValue({
        run: completedRun,
        items: [SAMPLE_RESULT],
        total: 1,
        page: 1,
        page_size: 20,
        has_more: false,
      });

    renderDashboard();
    expect(await screen.findByText(/evaluation running:/i)).toBeInTheDocument();

    // Wait for the real 2.5s poll cycle to pick up completed status and settle.
    await waitFor(
      () => {
        expect(screen.queryByText(/evaluation running:/i)).not.toBeInTheDocument();
        expect(mockListEvalRuns.mock.calls.length).toBeGreaterThanOrEqual(2);
      },
      { timeout: 5000 },
    );
  });
});
