import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { TraceTimeline, type TraceStepView } from "@/components/inspector/trace-timeline";

const ALL_11_STEPS: TraceStepView[] = [
  {
    step_order: 1,
    step_type: "classify",
    label: "Classified as multi-doc cross-check",
    referenced_files: [],
    retrieved_count: 0,
    kept_count: 0,
    duration_ms: 45,
    status: "ok",
    summary: { note: "Detected policy comparison across multiple documents." },
  },
  {
    step_order: 2,
    step_type: "followup_resolve",
    label: "Resolved follow-up pronoun",
    referenced_files: [],
    retrieved_count: 0,
    kept_count: 0,
    duration_ms: 30,
    status: "skipped",
    summary: { note: "Standalone question — no rewrite required." },
  },
  {
    step_order: 3,
    step_type: "decompose",
    label: "Decomposed into 2 sub-queries",
    referenced_files: [],
    retrieved_count: 0,
    kept_count: 0,
    duration_ms: 110,
    status: "ok",
    summary: {
      sub_queries: [
        "Maximum interest rate for women-owned SME loans",
        "BRPD-14 (2025) changes to 2023 SME policy",
      ],
    },
  },
  {
    step_order: 4,
    step_type: "search_hop",
    label: "Hop-1 hybrid search",
    referenced_files: ["SME_Policy_2023.pdf", "BRPD_14_2025.pdf"],
    retrieved_count: 18,
    kept_count: 6,
    duration_ms: 240,
    status: "ok",
    summary: { note: "Matched exact token BRPD-14." },
  },
  {
    step_order: 5,
    step_type: "rerank",
    label: "Reranked candidate passages",
    referenced_files: ["SME_Policy_2023.pdf", "BRPD_14_2025.pdf"],
    retrieved_count: 12,
    kept_count: 5,
    duration_ms: 165,
    status: "ok",
    summary: { note: "reranked" },
  },
  {
    step_order: 6,
    step_type: "conflict_check",
    label: "Conflict check: update_detected",
    referenced_files: ["SME_Policy_2023.pdf", "BRPD_14_2025.pdf"],
    retrieved_count: 5,
    kept_count: 5,
    duration_ms: 210,
    status: "warning",
    summary: { note: "2025 amendment updated cap from 9% to 10.5%." },
  },
  {
    step_order: 7,
    step_type: "self_grade",
    label: "Evidence grade: partial",
    referenced_files: ["SME_Policy_2023.pdf"],
    retrieved_count: 5,
    kept_count: 5,
    duration_ms: 95,
    status: "warning",
    summary: { note: "Missing annexure rate table." },
  },
  {
    step_order: 8,
    step_type: "rewrite",
    label: "Rewrote query (retry 1/2)",
    referenced_files: [],
    retrieved_count: 0,
    kept_count: 0,
    duration_ms: 85,
    status: "ok",
    summary: {
      rewrite_query: "Annexure-B women SME collateral threshold 40 lakh",
      note: "Broadened search to locate scanned table.",
    },
  },
  {
    step_order: 9,
    step_type: "failover",
    label: "Provider failover triggered",
    referenced_files: [],
    retrieved_count: 0,
    kept_count: 0,
    duration_ms: 12,
    status: "warning",
    summary: {
      from_provider: "gemini",
      to_provider: "openrouter",
      reason_code: "rate_limited",
      note: "Primary quota exhausted; switched cleanly.",
    },
  },
  {
    step_order: 10,
    step_type: "synthesize",
    label: "Synthesized grounded answer",
    referenced_files: ["SME_Policy_2023.pdf", "BRPD_14_2025.pdf", "Annexure_B.pdf"],
    retrieved_count: 8,
    kept_count: 8,
    duration_ms: 520,
    status: "ok",
    summary: { note: "model=openrouter/fallback-model" },
  },
  {
    step_order: 11,
    step_type: "verify_citations",
    label: "Verified 3 citation(s)",
    referenced_files: ["SME_Policy_2023.pdf", "BRPD_14_2025.pdf", "Annexure_B.pdf"],
    retrieved_count: 8,
    kept_count: 3,
    duration_ms: 18,
    status: "ok",
    summary: { note: "stripped=[] rejected=[]" },
  },
];

describe("TraceTimeline", () => {
  afterEach(() => {
    cleanup();
  });

  it("renders all 11 canonical step types with sub-queries, rewrite query, failover metadata, files, counts, and ms timings", () => {
    // Pass out of order to confirm internal sorting by `step_order`.
    const reversed = [...ALL_11_STEPS].reverse();
    const { container } = render(<TraceTimeline steps={reversed} />);

    const list = screen.getByRole("list", { name: /Execution trace steps/i });
    const items = Array.from(list.querySelectorAll(":scope > li")) as HTMLElement[];
    expect(items).toHaveLength(11);

    // Order respected: classify first, verify_citations last.
    expect(items[0]).toHaveTextContent("Classified as multi-doc cross-check");
    expect(items[10]).toHaveTextContent("Verified 3 citation(s)");

    // Exact total timing (sum = 1530 ms = 1.53 s) and step count header.
    expect(screen.getByText("11 steps")).toBeInTheDocument();
    expect(screen.getByText("1.53 s")).toBeInTheDocument();

    // Multi-hop counts & files.
    expect(items[3]).toHaveTextContent("18 retrieved");
    expect(items[3]).toHaveTextContent("6 kept");
    expect(items[3]).toHaveTextContent("SME_Policy_2023.pdf");
    expect(items[3]).toHaveTextContent("BRPD_14_2025.pdf");
    expect(items[3]).toHaveTextContent("240 ms");

    // Decompose sub-queries.
    expect(items[2]).toHaveTextContent("Maximum interest rate for women-owned SME loans");
    expect(items[2]).toHaveTextContent("BRPD-14 (2025) changes to 2023 SME policy");

    // Rewrite query.
    expect(items[7]).toHaveTextContent("Annexure-B women SME collateral threshold 40 lakh");

    // Failover metadata.
    expect(items[8]).toHaveTextContent("Provider Failover");
    expect(items[8]).toHaveTextContent("gemini");
    expect(items[8]).toHaveTextContent("openrouter");
    expect(items[8]).toHaveTextContent("rate_limited");

    // Proportional timing bar: synthesize (520 ms) is max (100%), search_hop (240 ms) is ~46%.
    const synthBar = items[9]?.querySelector('[data-slot="trace-timing-bar"]') as HTMLElement;
    const hopBar = items[3]?.querySelector('[data-slot="trace-timing-bar"]') as HTMLElement;
    expect(synthBar.style.width).toBe("100%");
    expect(hopBar.style.width).toBe("46%");

    // Craft-floor strict ban: zero `border-l` / `border-l-*` classes anywhere in TraceTimeline.
    const allElements = [container, ...Array.from(container.querySelectorAll("*"))];
    for (const el of allElements) {
      const cls = el.getAttribute("class") ?? "";
      expect(cls).not.toMatch(/(?:^|\s)border-l(?:-\S+)?(?:\s|$)/);
    }
  });

  it("handles zero-ms timings without NaN/Infinity, supports compact density, unknown step types, and streaming indicator", () => {
    const { container } = render(
      <TraceTimeline
        density="compact"
        isStreaming
        steps={[
          {
            step_order: 1,
            step_type: "custom_future_step",
            label: "Custom step",
            referenced_files: [],
            retrieved_count: 0,
            kept_count: 0,
            duration_ms: 0,
            status: "running",
            summary: {},
          },
        ]}
      />,
    );

    expect(screen.getByText(/Tracing live/i)).toBeInTheDocument();
    expect(screen.getByText("Custom Future Step")).toBeInTheDocument();
    const bar = container.querySelector('[data-slot="trace-timing-bar"]') as HTMLElement;
    expect(bar.style.width).toBe("0%");
    expect(container.querySelector('[data-slot="trace-timeline"]')).toHaveAttribute(
      "data-density",
      "compact",
    );
  });

  it("renders empty state cleanly when steps array is empty", () => {
    render(<TraceTimeline steps={[]} emptyMessage="Nothing traced yet." />);
    expect(screen.getByText("Nothing traced yet.")).toBeInTheDocument();
  });
});
