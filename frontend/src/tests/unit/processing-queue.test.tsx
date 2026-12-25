import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ProcessingQueue } from "@/components/documents/processing-queue";
import type { DocumentItem } from "@/lib/api/endpoints/documents";
import type { IngestionStreamEvent } from "@/lib/schemas/sse";

const mockToastSuccess = vi.fn();
const mockToastError = vi.fn();

vi.mock("sonner", () => ({
  toast: {
    success: (...args: unknown[]) => mockToastSuccess(...args),
    error: (...args: unknown[]) => mockToastError(...args),
  },
}));

const mockStreamIngestionEvents = vi.fn();
const mockCancelDocument = vi.fn();
const mockRetryFailedPages = vi.fn();
const mockContinueVision = vi.fn();

vi.mock("@/lib/api/endpoints/documents", () => ({
  streamIngestionEvents: (...args: unknown[]) => mockStreamIngestionEvents(...args),
  cancelDocument: (...args: unknown[]) => mockCancelDocument(...args),
  retryFailedPages: (...args: unknown[]) => mockRetryFailedPages(...args),
  continueVision: (...args: unknown[]) => mockContinueVision(...args),
}));

const WS_ID = "11111111-1111-4111-8111-111111111111";
const DOC_ACTIVE = "22222222-2222-4222-8222-222222222222";
const DOC_PARTIAL = "33333333-3333-4333-8333-333333333333";
const DOC_VISION = "44444444-4444-4444-8444-444444444444";

function makeDoc(overrides: Partial<DocumentItem> = {}): DocumentItem {
  return {
    id: DOC_ACTIVE,
    workspace_id: WS_ID,
    filename: "Annual_Report_2025.pdf",
    sanitized_filename: "Annual_Report_2025.pdf",
    content_sha256: "a".repeat(64),
    mime_type: "application/pdf",
    doc_type: "mixed",
    size_bytes: 2048,
    page_count: 30,
    status: "processing",
    tags: [],
    document_date: null,
    document_year: 2025,
    date_source: "auto",
    version_label: null,
    version_group_id: null,
    supersedes_document_ids: [],
    has_low_ocr_pages: false,
    ready_pages: 10,
    failed_pages: 0,
    pending_vision_pages: 0,
    created_at: "2026-12-25T00:00:00Z",
    updated_at: "2026-12-25T00:00:00Z",
    ...overrides,
  };
}

describe("ProcessingQueue", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockCancelDocument.mockResolvedValue({
      document_id: DOC_ACTIVE,
      status: "cancelled",
      job_id: "99999999-9999-4999-8999-999999999999",
    });
    mockRetryFailedPages.mockResolvedValue({
      document_id: DOC_PARTIAL,
      job_id: "99999999-9999-4999-8999-999999999998",
      queued_pages: 1,
    });
    mockContinueVision.mockResolvedValue({
      document_id: DOC_VISION,
      job_id: "99999999-9999-4999-8999-999999999997",
      queued_pages: 8,
    });
  });

  afterEach(() => {
    cleanup();
  });

  it("streams live SSE updates, preserves accumulated page_progress across doc_status events, and closes cleanly at terminal state without reconnecting", async () => {
    let emitEvent!: (event: IngestionStreamEvent) => void;
    let resolveStream!: () => void;
    const onTerminalSync = vi.fn();

    mockStreamIngestionEvents.mockImplementationOnce(
      (_wsId: string, opts: { onEvent: (e: IngestionStreamEvent) => void }) => {
        emitEvent = opts.onEvent;
        return new Promise<void>((resolve) => {
          resolveStream = resolve;
        });
      },
    );

    render(
      <ProcessingQueue
        workspaceId={WS_ID}
        isDemoActive={false}
        initialDocuments={[makeDoc({ id: DOC_ACTIVE, status: "queued", ready_pages: 0 })]}
        streamTrigger={0}
        onTerminalSync={onTerminalSync}
      />,
    );

    await waitFor(() => {
      expect(mockStreamIngestionEvents).toHaveBeenCalledTimes(1);
    });

    act(() => {
      emitEvent({
        event: "page_progress",
        data: {
          document_id: DOC_ACTIVE,
          page_number: 4,
          status: "ready",
          extraction_mode: "vision",
          low_ocr_confidence: true,
        },
      });
      emitEvent({
        event: "doc_status",
        data: {
          document_id: DOC_ACTIVE,
          status: "processing",
          page_count: 30,
          ready_pages: 4,
          failed_pages: 0,
          pending_vision_pages: 0,
          current_stage: "processing",
          message: "Vision parsing page 4.",
        },
      });
    });

    expect(screen.getByText("Vision parsing page 4.")).toBeInTheDocument();
    expect(screen.getByText(/p\.4/i)).toBeInTheDocument();
    expect(screen.getByText(/Vision-Parsing/i)).toBeInTheDocument();

    act(() => {
      emitEvent({
        event: "doc_status",
        data: {
          document_id: DOC_ACTIVE,
          status: "ready",
          page_count: 30,
          ready_pages: 30,
          failed_pages: 0,
          pending_vision_pages: 0,
          current_stage: "ready",
          message: "Ready (30/30 pages).",
        },
      });
      resolveStream();
    });

    await waitFor(() => {
      expect(onTerminalSync).toHaveBeenCalledTimes(1);
    });
    expect(screen.getByText("Ready (30/30 pages).")).toBeInTheDocument();
    expect(screen.getByText(/p\.4/i)).toBeInTheDocument();
    expect(mockStreamIngestionEvents).toHaveBeenCalledTimes(1);
  });

  it("renders Partial (29/30) with Retry Failed Pages (1) and guards against double-click", async () => {
    let resolveRetry!: (v: unknown) => void;
    mockRetryFailedPages.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveRetry = resolve;
        }),
    );

    render(
      <ProcessingQueue
        workspaceId={WS_ID}
        isDemoActive={false}
        initialDocuments={[
          makeDoc({
            id: DOC_PARTIAL,
            filename: "SME_Scanned.pdf",
            status: "partial",
            page_count: 30,
            ready_pages: 29,
            failed_pages: 1,
          }),
        ]}
        streamTrigger={0}
        onTerminalSync={vi.fn()}
      />,
    );

    // Lazy SSE: no active job on initial load -> zero SSE connections opened.
    expect(mockStreamIngestionEvents).not.toHaveBeenCalled();
    expect(screen.getByText(/Partial \(29\/30\)/)).toBeInTheDocument();

    const retryBtn = screen.getByRole("button", { name: "Retry Failed Pages (1)" });
    fireEvent.click(retryBtn);
    fireEvent.click(retryBtn);

    expect(mockRetryFailedPages).toHaveBeenCalledTimes(1);
    expect(mockRetryFailedPages).toHaveBeenCalledWith(DOC_PARTIAL);
    expect(retryBtn).toBeDisabled();

    await act(async () => {
      resolveRetry({
        document_id: DOC_PARTIAL,
        job_id: "99999999-9999-4999-8999-999999999998",
        queued_pages: 1,
      });
    });
  });

  it("omits '(0)' on Retry Failed Pages fallback when failed_pages is 0", () => {
    render(
      <ProcessingQueue
        workspaceId={WS_ID}
        isDemoActive={false}
        initialDocuments={[
          makeDoc({
            id: DOC_PARTIAL,
            filename: "Partial_Zero.pdf",
            status: "partial",
            page_count: 10,
            ready_pages: 9,
            failed_pages: 0,
          }),
        ]}
        streamTrigger={0}
        onTerminalSync={vi.fn()}
      />,
    );

    expect(screen.getByRole("button", { name: "Retry Failed Pages" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Retry Failed Pages \(0\)/ })).toBeNull();
  });

  it("renders Pending Vision Limit with Continue Vision Parsing and Cancel for active jobs", async () => {
    mockStreamIngestionEvents.mockImplementationOnce(() => new Promise<void>(() => {}));

    render(
      <ProcessingQueue
        workspaceId={WS_ID}
        isDemoActive={false}
        initialDocuments={[
          makeDoc({
            id: DOC_ACTIVE,
            filename: "Running_Job.pdf",
            status: "processing",
            page_count: 20,
            ready_pages: 5,
          }),
          makeDoc({
            id: DOC_VISION,
            filename: "Vision_Paused.pdf",
            status: "pending_vision_limit",
            page_count: 40,
            ready_pages: 32,
            pending_vision_pages: 8,
          }),
        ]}
        streamTrigger={0}
        onTerminalSync={vi.fn()}
      />,
    );

    expect(screen.getByText("Pending Vision Limit")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Continue Vision Parsing" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

    await waitFor(() => {
      expect(mockContinueVision).toHaveBeenCalledTimes(1);
      expect(mockContinueVision).toHaveBeenCalledWith(DOC_VISION);
      expect(mockCancelDocument).toHaveBeenCalledTimes(1);
      expect(mockCancelDocument).toHaveBeenCalledWith(DOC_ACTIVE);
    });
  });

  it("disables Cancel, Retry Failed Pages, and Continue Vision Parsing when Demo workspace is active", () => {
    render(
      <ProcessingQueue
        workspaceId={WS_ID}
        isDemoActive={true}
        initialDocuments={[
          makeDoc({ id: DOC_ACTIVE, status: "processing" }),
          makeDoc({ id: DOC_PARTIAL, status: "partial", failed_pages: 2, ready_pages: 28 }),
          makeDoc({
            id: DOC_VISION,
            status: "pending_vision_limit",
            pending_vision_pages: 5,
            ready_pages: 25,
          }),
        ]}
        streamTrigger={0}
        onTerminalSync={vi.fn()}
      />,
    );

    expect(screen.getByRole("button", { name: "Cancel" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Retry Failed Pages (2)" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Continue Vision Parsing" })).toBeDisabled();
    expect(mockStreamIngestionEvents).not.toHaveBeenCalled();
  });

  it("shows a Reconnect button when the SSE stream errors while active jobs remain", async () => {
    mockStreamIngestionEvents
      .mockRejectedValueOnce(new Error("Network dropped"))
      .mockImplementationOnce(() => new Promise<void>(() => {}));

    render(
      <ProcessingQueue
        workspaceId={WS_ID}
        isDemoActive={false}
        initialDocuments={[makeDoc({ id: DOC_ACTIVE, status: "processing" })]}
        streamTrigger={0}
        onTerminalSync={vi.fn()}
      />,
    );

    const reconnectBtn = await screen.findByRole("button", { name: /Reconnect/i });
    fireEvent.click(reconnectBtn);

    await waitFor(() => {
      expect(mockStreamIngestionEvents).toHaveBeenCalledTimes(2);
    });
  });
});
