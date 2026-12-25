import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";

import { AbComparisonChart } from "@/components/evals/ab-comparison-chart";
import { ScorecardRow } from "@/components/evals/scorecard-row";
import type { EvalCompareResponse, EvalRunSummary } from "@/lib/api/endpoints/evals";

vi.mock("recharts", async () => {
  const actual = await vi.importActual<typeof import("recharts")>("recharts");
  return {
    ...actual,
    ResponsiveContainer: ({ children }: { children: ReactNode }) => (
      <div style={{ width: 640, height: 280 }}>{children}</div>
    ),
  };
});

afterEach(() => {
  cleanup();
});

const RUN_PROVENA: EvalRunSummary = {
  id: "11111111-1111-4111-8111-111111111111",
  dataset_id: "22222222-2222-4222-8222-222222222222",
  workspace_id: "33333333-3333-4333-8333-333333333333",
  pipeline_mode: "provena",
  status: "completed",
  pacing_delay_ms: 4500,
  judge_provider_id: "google",
  judge_model_id: "judge-a",
  total_cases: 36,
  completed_cases: 36,
  avg_retrieval_recall: 0.912,
  avg_document_recall: 0.944,
  avg_page_recall: 0.88,
  avg_citation_hit_rate: 0.96,
  avg_faithfulness: 0.972,
  avg_answer_correctness: 0.89,
  abstain_accuracy: 1.0,
  abstain_precision: 1.0,
  abstain_recall: 1.0,
  avg_inference_latency_ms: 2450,
  avg_pacing_delay_ms: 4500,
  avg_judge_latency_ms: 1120,
  total_cost_usd: 0,
  started_at: "2026-12-25T00:00:00Z",
  completed_at: "2026-12-25T00:05:00Z",
  error_summary: null,
  created_at: "2026-12-25T00:00:00Z",
};

const COMPARE_DATA: EvalCompareResponse = {
  baseline: {
    id: "44444444-4444-4444-8444-444444444444",
    dataset_id: RUN_PROVENA.dataset_id,
    pipeline_mode: "basic_baseline",
    status: "completed",
    total_cases: 36,
    completed_cases: 36,
    retrieval_recall: 0.64,
    document_recall: 0.72,
    page_recall: 0.56,
    citation_hit_rate: 0.68,
    faithfulness: 0.78,
    answer_correctness: 0.62,
    abstain_accuracy: 0.5,
    abstain_precision: 0.5,
    abstain_recall: 0.5,
    avg_retrieval_recall: 0.64,
    avg_faithfulness: 0.78,
    avg_answer_correctness: 0.62,
    avg_inference_latency_ms: 1800,
    avg_pacing_delay_ms: 4500,
    avg_judge_latency_ms: 950,
    total_cost_usd: 0.012,
    started_at: "2026-12-25T00:00:00Z",
    completed_at: "2026-12-25T00:04:00Z",
  },
  candidate: {
    id: RUN_PROVENA.id,
    dataset_id: RUN_PROVENA.dataset_id,
    pipeline_mode: "provena",
    status: "completed",
    total_cases: 36,
    completed_cases: 36,
    retrieval_recall: 0.912,
    document_recall: 0.944,
    page_recall: 0.88,
    citation_hit_rate: 0.96,
    faithfulness: 0.972,
    answer_correctness: 0.89,
    abstain_accuracy: 1.0,
    abstain_precision: 1.0,
    abstain_recall: 1.0,
    avg_retrieval_recall: 0.912,
    avg_faithfulness: 0.972,
    avg_answer_correctness: 0.89,
    avg_inference_latency_ms: 2450,
    avg_pacing_delay_ms: 4500,
    avg_judge_latency_ms: 1120,
    total_cost_usd: 0,
    started_at: "2026-12-25T00:00:00Z",
    completed_at: "2026-12-25T00:05:00Z",
  },
  deltas: {
    retrieval_recall: 0.272,
    faithfulness: 0.192,
    answer_correctness: 0.27,
    abstain_accuracy: 0.5,
    avg_inference_latency_ms: 650,
    total_cost_usd: -0.012,
  },
  by_category: {
    single_doc: {
      case_count: 10,
      baseline: {
        total_cases: 10,
        completed_cases: 10,
        retrieval_recall: 0.8,
        document_recall: 0.85,
        page_recall: 0.75,
        citation_hit_rate: 0.8,
        faithfulness: 0.88,
        answer_correctness: 0.75,
        abstain_accuracy: null,
        abstain_precision: null,
        abstain_recall: null,
        avg_inference_latency_ms: 1400,
        avg_pacing_delay_ms: 4500,
        avg_judge_latency_ms: 900,
        total_cost_usd: 0,
      },
      candidate: {
        total_cases: 10,
        completed_cases: 10,
        retrieval_recall: 0.95,
        document_recall: 0.98,
        page_recall: 0.92,
        citation_hit_rate: 0.98,
        faithfulness: 0.98,
        answer_correctness: 0.91,
        abstain_accuracy: null,
        abstain_precision: null,
        abstain_recall: null,
        avg_inference_latency_ms: 1900,
        avg_pacing_delay_ms: 4500,
        avg_judge_latency_ms: 950,
        total_cost_usd: 0,
      },
      deltas: {
        retrieval_recall: 0.15,
        faithfulness: 0.1,
        answer_correctness: 0.16,
        abstain_accuracy: null,
        avg_inference_latency_ms: 500,
        total_cost_usd: 0,
      },
    },
    multi_doc_cross_check: {
      case_count: 10,
      baseline: {
        total_cases: 10,
        completed_cases: 10,
        retrieval_recall: 0.5,
        document_recall: 0.6,
        page_recall: 0.4,
        citation_hit_rate: 0.5,
        faithfulness: 0.7,
        answer_correctness: 0.5,
        abstain_accuracy: null,
        abstain_precision: null,
        abstain_recall: null,
        avg_inference_latency_ms: 2100,
        avg_pacing_delay_ms: 4500,
        avg_judge_latency_ms: 1000,
        total_cost_usd: 0,
      },
      candidate: {
        total_cases: 10,
        completed_cases: 10,
        retrieval_recall: 0.9,
        document_recall: 0.92,
        page_recall: 0.88,
        citation_hit_rate: 0.95,
        faithfulness: 0.96,
        answer_correctness: 0.88,
        abstain_accuracy: null,
        abstain_precision: null,
        abstain_recall: null,
        avg_inference_latency_ms: 3100,
        avg_pacing_delay_ms: 4500,
        avg_judge_latency_ms: 1200,
        total_cost_usd: 0,
      },
      deltas: {
        retrieval_recall: 0.4,
        faithfulness: 0.26,
        answer_correctness: 0.38,
        abstain_accuracy: null,
        avg_inference_latency_ms: 1000,
        total_cost_usd: 0,
      },
    },
    scanned_table: {
      case_count: 8,
      baseline: {
        total_cases: 8,
        completed_cases: 8,
        retrieval_recall: 0.62,
        document_recall: 0.7,
        page_recall: 0.54,
        citation_hit_rate: 0.64,
        faithfulness: 0.76,
        answer_correctness: 0.6,
        abstain_accuracy: null,
        abstain_precision: null,
        abstain_recall: null,
        avg_inference_latency_ms: 1900,
        avg_pacing_delay_ms: 4500,
        avg_judge_latency_ms: 900,
        total_cost_usd: 0,
      },
      candidate: {
        total_cases: 8,
        completed_cases: 8,
        retrieval_recall: 0.88,
        document_recall: 0.9,
        page_recall: 0.86,
        citation_hit_rate: 0.94,
        faithfulness: 0.97,
        answer_correctness: 0.88,
        abstain_accuracy: null,
        abstain_precision: null,
        abstain_recall: null,
        avg_inference_latency_ms: 2500,
        avg_pacing_delay_ms: 4500,
        avg_judge_latency_ms: 1100,
        total_cost_usd: 0,
      },
      deltas: {
        retrieval_recall: 0.26,
        faithfulness: 0.21,
        answer_correctness: 0.28,
        abstain_accuracy: null,
        avg_inference_latency_ms: 600,
        total_cost_usd: 0,
      },
    },
    unanswerable: {
      case_count: 8,
      baseline: {
        total_cases: 8,
        completed_cases: 8,
        retrieval_recall: null,
        document_recall: null,
        page_recall: null,
        citation_hit_rate: null,
        faithfulness: 0.75,
        answer_correctness: 0.6,
        abstain_accuracy: 0.5,
        abstain_precision: 0.5,
        abstain_recall: 0.5,
        avg_inference_latency_ms: 1600,
        avg_pacing_delay_ms: 4500,
        avg_judge_latency_ms: 850,
        total_cost_usd: 0,
      },
      candidate: {
        total_cases: 8,
        completed_cases: 8,
        retrieval_recall: null,
        document_recall: null,
        page_recall: null,
        citation_hit_rate: null,
        faithfulness: 0.99,
        answer_correctness: 0.92,
        abstain_accuracy: 1.0,
        abstain_precision: 1.0,
        abstain_recall: 1.0,
        avg_inference_latency_ms: 2100,
        avg_pacing_delay_ms: 4500,
        avg_judge_latency_ms: 950,
        total_cost_usd: 0,
      },
      deltas: {
        retrieval_recall: null,
        faithfulness: 0.24,
        answer_correctness: 0.32,
        abstain_accuracy: 0.5,
        avg_inference_latency_ms: 500,
        total_cost_usd: 0,
      },
    },
  },
};

describe("ScorecardRow", () => {
  it("renders all 5 KPI cards with separated inference latency label and A/B deltas", () => {
    render(<ScorecardRow run={RUN_PROVENA} compareDeltas={COMPARE_DATA.deltas} />);

    expect(screen.getByText("Retrieval Recall")).toBeInTheDocument();
    expect(screen.getByText("91.2%")).toBeInTheDocument();
    expect(screen.getAllByText(/≥85%/i)).toHaveLength(2);
    expect(screen.getByText("+27.2 pp")).toBeInTheDocument();

    expect(screen.getByText("Faithfulness")).toBeInTheDocument();
    expect(screen.getByText("97.2%")).toBeInTheDocument();
    expect(screen.getByText(/≥95%/i)).toBeInTheDocument();

    expect(screen.getByText("Answer Correctness")).toBeInTheDocument();
    expect(screen.getByText("89.0%")).toBeInTheDocument();

    expect(screen.getByText("Abstain Accuracy")).toBeInTheDocument();
    expect(screen.getByText("100.0%")).toBeInTheDocument();

    expect(screen.getByText(/query latency \(excludes pacing sleep\)/i)).toBeInTheDocument();
    expect(screen.getByText("2.45 s")).toBeInTheDocument();
    expect(screen.getByText("Free")).toBeInTheDocument();
    expect(screen.getByText(/pacing: 4\.50 s/i)).toBeInTheDocument();
    expect(screen.getByText(/judge: 1\.12 s/i)).toBeInTheDocument();
    expect(screen.getByText("+650 ms")).toBeInTheDocument();
  });

  it("renders null metrics safely as dashes without NaN%", () => {
    render(
      <ScorecardRow
        run={{
          ...RUN_PROVENA,
          avg_retrieval_recall: null,
          avg_faithfulness: null,
          avg_answer_correctness: null,
          abstain_accuracy: null,
          avg_inference_latency_ms: null,
          avg_pacing_delay_ms: null,
          avg_judge_latency_ms: null,
        }}
      />,
    );

    expect(screen.queryByText(/\bNaN\b/)).not.toBeInTheDocument();
    expect(screen.getAllByText("—").length).toBeGreaterThanOrEqual(5);
  });
});

describe("AbComparisonChart", () => {
  it("renders accessible sr-only table, separated latency strip, and per-category deltas", () => {
    render(<AbComparisonChart compareData={COMPARE_DATA} />);

    expect(screen.getByRole("heading", { name: /a\/b benchmark comparison/i })).toBeInTheDocument();

    const a11yTable = screen.getByRole("table", { name: /a\/b comparison metrics/i });
    expect(within(a11yTable).getByText("64.0%")).toBeInTheDocument();
    expect(within(a11yTable).getByText("91.2%")).toBeInTheDocument();
    expect(within(a11yTable).getByText("+50.0 pp")).toBeInTheDocument();

    // Per-category deltas across all 4 categories
    expect(screen.getByText("Single-Doc")).toBeInTheDocument();
    expect(screen.getByText("Multi-Doc Cross-Check")).toBeInTheDocument();
    expect(screen.getByText("Scanned/Table")).toBeInTheDocument();
    expect(screen.getByText("Unanswerable")).toBeInTheDocument();
    expect(screen.getByText("+40.0 pp")).toBeInTheDocument();
    expect(screen.queryByText(/\bNaN\b/)).not.toBeInTheDocument();
  });

  it("handles paused/null comparison scores cleanly without NaN", () => {
    const partialCompare: EvalCompareResponse = {
      ...COMPARE_DATA,
      baseline: { ...COMPARE_DATA.baseline, faithfulness: null, abstain_accuracy: null },
      deltas: { ...COMPARE_DATA.deltas, faithfulness: null, abstain_accuracy: null },
      by_category: {
        ...COMPARE_DATA.by_category,
        unanswerable: {
          ...COMPARE_DATA.by_category.unanswerable!,
          deltas: {
            retrieval_recall: null,
            faithfulness: null,
            answer_correctness: null,
            abstain_accuracy: null,
            avg_inference_latency_ms: null,
            total_cost_usd: 0,
          },
        },
      },
    };

    render(<AbComparisonChart compareData={partialCompare} />);
    expect(screen.queryByText(/\bNaN\b/)).not.toBeInTheDocument();
    const a11yTable = screen.getByRole("table", { name: /a\/b comparison metrics/i });
    expect(within(a11yTable).getAllByText("—").length).toBeGreaterThanOrEqual(2);
  });
});
