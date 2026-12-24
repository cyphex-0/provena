import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { BadgeStrip } from "@/components/chat/badge-strip";
import { ConflictBanner } from "@/components/chat/conflict-banner";
import { ExportModal } from "@/components/chat/export-modal";
import { TransparencyFooter } from "@/components/chat/transparency-footer";
import type { CitationItem, NormalizedConflictSummary } from "@/components/chat/types";
import { ApiError } from "@/lib/api/errors";
import { useUiStore } from "@/lib/state/ui-store";

const mockExportMessage = vi.fn();
const mockExportConversation = vi.fn();
const mockTriggerBlobDownload = vi.fn();

vi.mock("@/lib/api/endpoints/chat", () => ({
  exportMessage: (...args: unknown[]) => mockExportMessage(...args),
  exportConversation: (...args: unknown[]) => mockExportConversation(...args),
}));

vi.mock("@/lib/utils/download", async () => {
  const actual =
    await vi.importActual<typeof import("@/lib/utils/download")>("@/lib/utils/download");
  return {
    ...actual,
    triggerBlobDownload: (...args: unknown[]) => mockTriggerBlobDownload(...args),
  };
});

const DOC_1_ID = "11111111-1111-4111-8111-111111111111";
const DOC_2_ID = "22222222-2222-4222-8222-222222222222";
const MSG_ID = "33333333-3333-4333-8333-333333333333";
const CONV_ID = "44444444-4444-4444-8444-444444444444";

const CITATIONS: CitationItem[] = [
  {
    citation_key: "c1",
    document_id: DOC_1_ID,
    document_filename: "SME_Loan_Policy_2023.pdf",
    primary_page: 4,
    page_numbers: [4],
    section_heading: "Rate Cap",
    excerpt: "Standard rate cap 9%.",
    low_ocr_confidence: false,
  },
  {
    citation_key: "c2",
    document_id: DOC_2_ID,
    document_filename: "BRPD_14_2025.pdf",
    primary_page: 1,
    page_numbers: [1],
    section_heading: "Revised Cap",
    excerpt: "Revised rate cap 10.5%.",
    low_ocr_confidence: false,
  },
];

const UPDATE_SUMMARY: NormalizedConflictSummary = {
  summary: "Interest rate cap revised from 9% to 10.5%.",
  items: [
    {
      document_id: DOC_1_ID,
      document_filename: "SME_Loan_Policy_2023.pdf",
      primary_page: 4,
      claim: "Maximum rate 9%.",
      effective_date: "2023-03-01",
      relation: "dated_override",
    },
    {
      document_id: DOC_2_ID,
      document_filename: "BRPD_14_2025.pdf",
      primary_page: 1,
      claim: "Maximum rate 10.5%.",
      effective_date: "2025-02-15",
      relation: "amends",
    },
  ],
};

describe("BadgeStrip", () => {
  afterEach(() => cleanup());

  it("renders confidence variants, cross-check count, and cached snapshot badge", () => {
    const { rerender } = render(
      <BadgeStrip confidence="high" crossCheckedDocCount={3} isCachedDemo={true} />,
    );
    expect(screen.getByText("High Confidence")).toBeInTheDocument();
    expect(screen.getByText("Cross-Checked across 3 Docs")).toBeInTheDocument();
    expect(screen.getByText("Cached Snapshot")).toBeInTheDocument();

    rerender(<BadgeStrip confidence="medium" crossCheckedDocCount={1} isCachedDemo={false} />);
    expect(screen.getByText("Medium Confidence")).toBeInTheDocument();
    expect(screen.queryByText(/Cross-Checked across/i)).toBeNull();
    expect(screen.queryByText("Cached Snapshot")).toBeNull();

    rerender(<BadgeStrip confidence="not_found" crossCheckedDocCount={0} isCachedDemo={false} />);
    expect(screen.getByText("Not Found")).toBeInTheDocument();
  });
});

describe("ConflictBanner", () => {
  beforeEach(() => {
    useUiStore.getState().resetUi();
  });

  afterEach(() => cleanup());

  it("renders update_detected old→new timeline with zero border-l- stripe classes", () => {
    const { container } = render(
      <ConflictBanner status="update_detected" summary={UPDATE_SUMMARY} citations={CITATIONS} />,
    );

    expect(screen.getByText("Update Detected")).toBeInTheDocument();
    expect(screen.getByText(/Interest rate cap revised/i)).toBeInTheDocument();
    expect(screen.getByText("Maximum rate 9%.")).toBeInTheDocument();
    expect(screen.getByText("Maximum rate 10.5%.")).toBeInTheDocument();
    expect(container.innerHTML).not.toMatch(/\bborder-l-/);
    expect(container.innerHTML).not.toMatch(/\bborder-l\b/);

    fireEvent.click(screen.getByRole("button", { name: /BRPD_14_2025\.pdf, p\.1/i }));
    expect(useUiStore.getState().inspectorOpen).toBe(true);
    expect(useUiStore.getState().inspectorTab).toBe("source");
    expect(useUiStore.getState().activeCitation?.document_filename).toBe("BRPD_14_2025.pdf");
  });

  it("renders unresolved_conflict side-by-side sources with zero border-l- stripe classes", () => {
    const { container } = render(
      <ConflictBanner
        status="unresolved_conflict"
        summary={{
          summary: "Undated clauses disagree on collateral ratio.",
          items: [
            {
              document_id: DOC_1_ID,
              document_filename: "Doc_A.pdf",
              primary_page: 3,
              claim: "Requires 150% collateral.",
              effective_date: null,
              relation: "contradicts",
            },
            {
              document_id: DOC_2_ID,
              document_filename: "Doc_B.pdf",
              primary_page: 7,
              claim: "Requires 100% collateral.",
              effective_date: null,
              relation: "contradicts",
            },
          ],
        }}
        citations={[]}
      />,
    );

    expect(screen.getByText("Unresolved Conflict")).toBeInTheDocument();
    expect(screen.getByText("Requires 150% collateral.")).toBeInTheDocument();
    expect(screen.getByText("Requires 100% collateral.")).toBeInTheDocument();
    expect(container.innerHTML).not.toMatch(/\bborder-l-/);
    expect(container.innerHTML).not.toMatch(/\bborder-l\b/);
  });
});

describe("TransparencyFooter", () => {
  beforeEach(() => {
    useUiStore.getState().resetUi();
  });

  afterEach(() => {
    vi.useRealTimers();
    cleanup();
  });

  it("displays tabular latency/tokens/cost ($0.000 and N/A), copies Markdown, opens export, and switches Inspector to trace", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });

    const onExport = vi.fn();
    const { rerender } = render(
      <TransparencyFooter
        messageId={MSG_ID}
        contentMarkdown="Answer body"
        latencyMs={2100}
        modelId="demo-model"
        providerId="openrouter"
        inputTokens={1200}
        outputTokens={300}
        estimatedCostUsd={0}
        onExport={onExport}
      />,
    );

    expect(screen.getByText("2.10 s")).toHaveClass("tabular-nums");
    expect(screen.getByText("demo-model")).toBeInTheDocument();
    expect(screen.getByText(/1,500 tokens/i)).toBeInTheDocument();
    expect(screen.getByText("$0.000")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Copy Markdown/i }));
    await waitFor(() => {
      expect(writeText).toHaveBeenCalledWith("Answer body");
      expect(screen.getByRole("button", { name: /Copied/i })).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /Export Report/i }));
    expect(onExport).toHaveBeenCalledWith(MSG_ID);

    fireEvent.click(screen.getByRole("button", { name: /View Trace/i }));
    expect(useUiStore.getState().inspectorOpen).toBe(true);
    expect(useUiStore.getState().inspectorTab).toBe("trace");
    expect(useUiStore.getState().activeTraceMessageId).toBe(MSG_ID);

    rerender(
      <TransparencyFooter
        messageId={MSG_ID}
        contentMarkdown="Answer body"
        latencyMs={450}
        modelId={null}
        providerId={null}
        inputTokens={0}
        outputTokens={0}
        estimatedCostUsd={null}
        onExport={onExport}
      />,
    );
    expect(screen.getByText("N/A")).toBeInTheDocument();
  });
});

describe("ExportModal", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => cleanup());

  it("exports single answer or full conversation and handles EXPORT_PDF_FALLBACK_REQUIRED cleanly", async () => {
    const mdBlob = new Blob(["# Report"], { type: "text/markdown" });
    mockExportMessage
      .mockRejectedValueOnce(
        new ApiError({
          code: "EXPORT_PDF_FALLBACK_REQUIRED",
          status: 503,
          details: { fallback_format: "markdown", reason: "timeout" },
        }),
      )
      .mockResolvedValueOnce({
        blob: mdBlob,
        filename: "answer-report.md",
        contentType: "text/markdown; charset=utf-8",
      });

    mockExportConversation.mockResolvedValueOnce({
      blob: mdBlob,
      filename: "thread-report.md",
      contentType: "text/markdown; charset=utf-8",
    });

    const onOpenChange = vi.fn();
    render(
      <ExportModal
        open={true}
        onOpenChange={onOpenChange}
        conversationId={CONV_ID}
        messageId={MSG_ID}
      />,
    );

    // Choose PDF format on single answer -> hits EXPORT_PDF_FALLBACK_REQUIRED.
    fireEvent.click(screen.getByRole("radio", { name: /PDF/i }));
    fireEvent.click(screen.getByRole("button", { name: /^Export PDF$/i }));

    await waitFor(() => {
      expect(mockExportMessage).toHaveBeenCalledWith(MSG_ID, { format: "pdf" });
      expect(screen.getByRole("alert")).toHaveTextContent(/PDF export/i);
    });

    // One-click fallback immediately exports the same scope as Markdown.
    fireEvent.click(screen.getByRole("button", { name: /Download Markdown Instead/i }));
    await waitFor(() => {
      expect(mockExportMessage).toHaveBeenNthCalledWith(2, MSG_ID, { format: "markdown" });
      expect(mockTriggerBlobDownload).toHaveBeenCalledWith(mdBlob, "answer-report.md");
    });

    // Switch to full conversation Markdown export.
    await act(async () => {
      fireEvent.click(screen.getByRole("radio", { name: /Full conversation/i }));
      fireEvent.click(screen.getByRole("radio", { name: /Markdown/i }));
    });
    fireEvent.click(screen.getByRole("button", { name: /^Export Markdown$/i }));
    await waitFor(() => {
      expect(mockExportConversation).toHaveBeenCalledWith(CONV_ID, { format: "markdown" });
      expect(mockTriggerBlobDownload).toHaveBeenCalledWith(mdBlob, "thread-report.md");
    });
  });
});
