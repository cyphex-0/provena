import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { EvalCaseDrawer } from "@/components/evals/eval-case-drawer";
import { EvalResultsTable } from "@/components/evals/eval-results-table";
import { TooltipProvider } from "@/components/ui/tooltip";
import type { EvalResultItem } from "@/lib/api/endpoints/evals";

const mockToastSuccess = vi.fn();
const mockToastError = vi.fn();
vi.mock("sonner", () => ({
  toast: {
    success: (...args: unknown[]) => mockToastSuccess(...args),
    error: (...args: unknown[]) => mockToastError(...args),
  },
}));

const mockPatchEvalResult = vi.fn();
vi.mock("@/lib/api/endpoints/evals", () => ({
  patchEvalResult: (...args: unknown[]) => mockPatchEvalResult(...args),
}));

const RESULT_1: EvalResultItem = {
  id: "11111111-1111-4111-8111-111111111111",
  run_id: "22222222-2222-4222-8222-222222222222",
  case_id: "33333333-3333-4333-8333-333333333333",
  case_code: "T-02",
  category: "multi_doc_cross_check",
  question: "What is the updated rate after BRPD-14?",
  expected_answer: "9.5% effective January 2025.",
  expected_sources: [
    { filename: "SME_Policy_2023.pdf", pages: [12] },
    { filename: "BRPD_14_2025.pdf", pages: [1] },
  ],
  should_abstain: false,
  status: "failed",
  actual_answer: "10.5% per SME Policy 2023.",
  abstained: false,
  confidence: "medium",
  retrieved_sources: [{ filename: "SME_Policy_2023.pdf", pages: [12] }],
  trace_snapshot: [
    {
      step_order: 1,
      step_type: "decompose",
      label: "Decomposed into 2 sub-queries",
      referenced_files: [],
      retrieved_count: 0,
      kept_count: 0,
      duration_ms: 140,
      status: "ok",
      summary: { sub_queries: ["Base rate 2023", "BRPD-14 amendment 2025"] },
    },
    {
      step_order: 2,
      step_type: "search_hop",
      label: "Searched SME_Policy_2023.pdf",
      referenced_files: ["SME_Policy_2023.pdf"],
      retrieved_count: 8,
      kept_count: 4,
      duration_ms: 420,
      status: "ok",
    },
  ],
  retrieval_recall: 0.5,
  document_recall: 0.5,
  page_recall: 0.5,
  citation_hit_rate: 1.0,
  faithfulness: 0.9,
  answer_correctness: 0.25,
  abstain_correct: null,
  inference_latency_ms: 2150,
  pacing_delay_ms: 4500,
  judge_latency_ms: 820,
  estimated_cost_usd: 0,
  judge_rationale: "Missed the 2025 amendment override in BRPD_14_2025.pdf.",
  root_cause_tag: "retrieval",
  root_cause_note: "Did not pull circular p.1.",
  attempt_count: 1,
  updated_at: "2026-12-25T00:00:00Z",
};

const RESULT_2: EvalResultItem = {
  ...RESULT_1,
  id: "44444444-4444-4444-8444-444444444444",
  case_code: "T-04",
  category: "unanswerable",
  question: "What is the crypto lending rate?",
  should_abstain: true,
  status: "passed",
  abstained: true,
  confidence: "not_found",
  retrieval_recall: null,
  faithfulness: 1.0,
  answer_correctness: 1.0,
  abstain_correct: true,
  root_cause_tag: "none",
  root_cause_note: null,
};

beforeEach(() => {
  vi.clearAllMocks();
  HTMLElement.prototype.scrollIntoView = vi.fn();
});

afterEach(() => {
  cleanup();
});

describe("EvalResultsTable", () => {
  it("renders rows, handles click selection, and triggers filter callbacks", () => {
    const onCategoryChange = vi.fn();
    const onStatusChange = vi.fn();
    const onClearFilters = vi.fn();
    const onSelectResult = vi.fn();
    const onPageChange = vi.fn();

    render(
      <TooltipProvider>
        <EvalResultsTable
          items={[RESULT_1, RESULT_2]}
          total={2}
          page={1}
          pageSize={20}
          hasMore={false}
          categoryFilter="all"
          statusFilter="all"
          selectedResultId={null}
          isLoading={false}
          isError={false}
          onCategoryChange={onCategoryChange}
          onStatusChange={onStatusChange}
          onClearFilters={onClearFilters}
          onSelectResult={onSelectResult}
          onPageChange={onPageChange}
          onRetry={vi.fn()}
        />
      </TooltipProvider>,
    );

    expect(screen.getByText("T-02")).toBeInTheDocument();
    expect(screen.getByText("T-04")).toBeInTheDocument();
    expect(screen.getByText("Multi-Doc Cross-Check")).toBeInTheDocument();
    expect(screen.getByText("Unanswerable")).toBeInTheDocument();
    expect(screen.getByText("Failed")).toBeInTheDocument();
    expect(screen.getByText("Passed")).toBeInTheDocument();
    expect(screen.getByText("Retrieval")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /open case t-02/i }));
    expect(onSelectResult).toHaveBeenCalledWith(RESULT_1);
  });

  it("shows filtered empty state with Clear filters recovery", () => {
    const onClearFilters = vi.fn();
    render(
      <TooltipProvider>
        <EvalResultsTable
          items={[]}
          total={0}
          page={1}
          pageSize={20}
          hasMore={false}
          categoryFilter="scanned_table"
          statusFilter="failed"
          selectedResultId={null}
          isLoading={false}
          isError={false}
          onCategoryChange={vi.fn()}
          onStatusChange={vi.fn()}
          onClearFilters={onClearFilters}
          onSelectResult={vi.fn()}
          onPageChange={vi.fn()}
          onRetry={vi.fn()}
        />
      </TooltipProvider>,
    );

    expect(screen.getByText(/no results match the active filters/i)).toBeInTheDocument();
    const clearButtons = screen.getAllByRole("button", { name: /clear filters/i });
    expect(clearButtons.length).toBe(2);
    fireEvent.click(clearButtons[1]!);
    expect(onClearFilters).toHaveBeenCalledTimes(1);
  });
});

describe("EvalCaseDrawer", () => {
  it("opens with reused TraceTimeline (compact) and saves root-cause tag + note", async () => {
    const updated: EvalResultItem = {
      ...RESULT_1,
      root_cause_tag: "ingestion",
      root_cause_note: "Blurry scan on circular p.1",
    };
    mockPatchEvalResult.mockResolvedValueOnce(updated);

    const onUpdated = vi.fn();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    render(
      <QueryClientProvider client={client}>
        <TooltipProvider>
          <EvalCaseDrawer
            result={RESULT_1}
            open={true}
            isReadOnly={false}
            onOpenChange={vi.fn()}
            onResultUpdated={onUpdated}
          />
        </TooltipProvider>
      </QueryClientProvider>,
    );

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("9.5% effective January 2025.")).toBeInTheDocument();
    expect(within(dialog).getByText("10.5% per SME Policy 2023.")).toBeInTheDocument();
    expect(
      within(dialog).getByText("Missed the 2025 amendment override in BRPD_14_2025.pdf."),
    ).toBeInTheDocument();

    // Embedded TraceTimeline from P25 with compact density
    const timeline = dialog.querySelector('[data-slot="trace-timeline"]');
    expect(timeline).toHaveAttribute("data-density", "compact");
    expect(within(dialog).getByText("Decomposed into 2 sub-queries")).toBeInTheDocument();
    expect(within(dialog).getByText("Searched SME_Policy_2023.pdf")).toBeInTheDocument();

    // Change tag + note and save
    fireEvent.click(within(dialog).getByRole("combobox", { name: /root cause tag/i }));
    const option = await screen.findByRole("option", { name: /ingestion/i });
    fireEvent.click(option);

    fireEvent.change(within(dialog).getByLabelText(/root cause note/i), {
      target: { value: "Blurry scan on circular p.1" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: /save root cause/i }));

    await waitFor(() => {
      expect(mockPatchEvalResult).toHaveBeenCalledWith(RESULT_1.id, {
        root_cause_tag: "ingestion",
        root_cause_note: "Blurry scan on circular p.1",
      });
      expect(onUpdated).toHaveBeenCalledWith(updated);
    });
  });

  it("locks root-cause mutation controls in Demo read-only mode", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    render(
      <QueryClientProvider client={client}>
        <TooltipProvider>
          <EvalCaseDrawer
            result={RESULT_1}
            open={true}
            isReadOnly={true}
            onOpenChange={vi.fn()}
            onResultUpdated={vi.fn()}
          />
        </TooltipProvider>
      </QueryClientProvider>,
    );

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("combobox", { name: /root cause tag/i })).toBeDisabled();
    expect(within(dialog).getByLabelText(/root cause note/i)).toBeDisabled();
    expect(within(dialog).getByRole("button", { name: /save root cause/i })).toBeDisabled();
  });
});
