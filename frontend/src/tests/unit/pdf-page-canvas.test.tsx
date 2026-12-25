import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PdfPageCanvas } from "@/components/inspector/pdf-page-canvas";

const mockDownloadFromSignedUrl = vi.fn();
vi.mock("@/lib/utils/download", () => ({
  downloadFromSignedUrl: (...args: unknown[]) => mockDownloadFromSignedUrl(...args),
}));

interface MockViewerProps {
  url: string;
  pageNumber: number;
  width: number;
  onLoadSuccess?: (numPages: number) => void;
  onLoadError?: (error: Error) => void;
  onSourceError?: (error: Error) => void;
}

const viewerSpy = vi.fn();
let nextViewerError: Error | null = null;
let nextViewerErrorKind: "load" | "source" | null = null;

vi.mock("next/dynamic", () => ({
  default: () => {
    return function MockPdfReactViewer(props: MockViewerProps) {
      viewerSpy(props);
      return (
        <div
          data-testid="mock-pdf-viewer"
          data-url={props.url}
          data-page={String(props.pageNumber)}
          data-width={String(props.width)}
        >
          <span>{`PDF Page ${props.pageNumber}`}</span>
          <button type="button" onClick={() => props.onLoadSuccess?.(6)}>
            Trigger Load Success
          </button>
          <button
            type="button"
            onClick={() => {
              const err = nextViewerError ?? new Error("Unexpected server response (403)");
              if (nextViewerErrorKind === "source") {
                props.onSourceError?.(err);
              } else {
                props.onLoadError?.(err);
              }
            }}
          >
            Trigger Viewer Error
          </button>
        </div>
      );
    };
  },
}));

describe("PdfPageCanvas", () => {
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    vi.clearAllMocks();
    nextViewerError = null;
    nextViewerErrorKind = null;
    globalThis.fetch = vi.fn();
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
    cleanup();
  });

  it("renders positive fallback width, supports zoom/fit/prev/next/jump, and handles Arrow keys ignoring editable targets", () => {
    const onPageChange = vi.fn();

    render(
      <div>
        <input aria-label="Outside text input" />
        <div role="tablist">
          <button type="button" role="tab" aria-selected="true">
            Tab One
          </button>
        </div>
        <PdfPageCanvas
          viewerKind="pdf"
          filename="SME_Policy_2023.pdf"
          originalUrl="https://s3.test/sme.pdf?sig=1"
          pageNumber={3}
          pageCount={6}
          onPageChange={onPageChange}
          onRefreshUrl={vi.fn().mockResolvedValue(null)}
        />
      </div>,
    );

    const viewer = screen.getByTestId("mock-pdf-viewer");
    const initialWidth = Number(viewer.getAttribute("data-width"));
    expect(initialWidth).toBeGreaterThan(0);
    expect(viewer).toHaveAttribute("data-page", "3");

    // Zoom in / out / Fit Width keep width positive and never re-break URL.
    fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    expect(screen.getByText("125%")).toBeInTheDocument();
    expect(Number(viewer.getAttribute("data-width"))).toBeGreaterThan(initialWidth);

    fireEvent.click(screen.getByRole("button", { name: "Zoom out" }));
    expect(screen.getByText("100%")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Fit Width" }));
    expect(screen.getByText("100%")).toBeInTheDocument();

    // Prev / Next buttons.
    fireEvent.click(screen.getByRole("button", { name: "Previous page" }));
    expect(onPageChange).toHaveBeenLastCalledWith(2);

    fireEvent.click(screen.getByRole("button", { name: "Next page" }));
    expect(onPageChange).toHaveBeenLastCalledWith(4);

    // Jump-to-page clamping on Enter.
    const jumpInput = screen.getByRole("spinbutton", { name: "Jump to page" });
    fireEvent.change(jumpInput, { target: { value: "999" } });
    fireEvent.keyDown(jumpInput, { key: "Enter" });
    expect(onPageChange).toHaveBeenLastCalledWith(6);

    fireEvent.change(jumpInput, { target: { value: "0" } });
    fireEvent.keyDown(jumpInput, { key: "Enter" });
    expect(onPageChange).toHaveBeenLastCalledWith(1);

    // Arrow keys work on document body.
    onPageChange.mockClear();
    fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(onPageChange).toHaveBeenLastCalledWith(4);
    fireEvent.keyDown(window, { key: "ArrowLeft" });
    expect(onPageChange).toHaveBeenLastCalledWith(2);

    // Arrow keys are ignored inside inputs and tablists.
    onPageChange.mockClear();
    fireEvent.keyDown(screen.getByLabelText("Outside text input"), { key: "ArrowRight" });
    fireEvent.keyDown(screen.getByRole("tab", { name: "Tab One" }), { key: "ArrowRight" });
    expect(onPageChange).not.toHaveBeenCalled();
  });

  it("refreshes expired signed PDF URL strictly once on 403 and falls back to page_render image", async () => {
    const onRefreshUrl = vi.fn().mockResolvedValue({
      url: "https://s3.test/sme.pdf?sig=2",
      expires_in: 900,
      content_type: "application/pdf",
    });
    nextViewerError = new Error("Unexpected server response (403)");
    nextViewerErrorKind = "source";

    render(
      <PdfPageCanvas
        viewerKind="pdf"
        filename="SME_Policy_2023.pdf"
        originalUrl="https://s3.test/sme.pdf?sig=1"
        pageRenderUrl="https://s3.test/page-3.webp"
        pageNumber={3}
        pageCount={6}
        onPageChange={vi.fn()}
        onRefreshUrl={onRefreshUrl}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Trigger Viewer Error" }));
    await waitFor(() => {
      expect(onRefreshUrl).toHaveBeenCalledTimes(1);
    });

    // Second 403 must NOT loop; falls back cleanly to rendered page image.
    fireEvent.click(screen.getByRole("button", { name: "Trigger Viewer Error" }));
    await waitFor(() => {
      expect(screen.getByRole("img", { name: /Page 3 rendered preview/i })).toHaveAttribute(
        "src",
        "https://s3.test/page-3.webp",
      );
    });
    expect(onRefreshUrl).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("button", { name: "Download Original" })).toBeInTheDocument();
  });

  it("downloads original file via fetch+Blob fallback and retries once on expired 403", async () => {
    const onRefreshUrl = vi.fn().mockResolvedValue({
      url: "https://s3.test/sme.pdf?sig=fresh",
      expires_in: 900,
      content_type: "application/pdf",
    });
    mockDownloadFromSignedUrl
      .mockRejectedValueOnce(new Response("Forbidden", { status: 403 }))
      .mockResolvedValueOnce(undefined);

    render(
      <PdfPageCanvas
        viewerKind="pdf"
        filename="BRPD_14_2025.pdf"
        originalUrl="https://s3.test/sme.pdf?sig=expired"
        pageNumber={1}
        pageCount={2}
        onPageChange={vi.fn()}
        onRefreshUrl={onRefreshUrl}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Download Original" }));

    await waitFor(() => {
      expect(onRefreshUrl).toHaveBeenCalledTimes(1);
      expect(mockDownloadFromSignedUrl).toHaveBeenCalledTimes(2);
    });
    expect(mockDownloadFromSignedUrl).toHaveBeenNthCalledWith(
      1,
      "https://s3.test/sme.pdf?sig=expired",
      "BRPD_14_2025.pdf",
    );
    expect(mockDownloadFromSignedUrl).toHaveBeenNthCalledWith(
      2,
      "https://s3.test/sme.pdf?sig=fresh",
      "BRPD_14_2025.pdf",
    );
  });

  it("renders native zoomable image viewer for image files with one-shot refresh on error", async () => {
    const onRefreshUrl = vi.fn().mockResolvedValue({
      url: "https://s3.test/scan.png?sig=fresh",
      expires_in: 900,
      content_type: "image/png",
    });

    render(
      <PdfPageCanvas
        viewerKind="image"
        filename="scan.png"
        originalUrl="https://s3.test/scan.png?sig=old"
        pageNumber={1}
        pageCount={1}
        onPageChange={vi.fn()}
        onRefreshUrl={onRefreshUrl}
      />,
    );

    const img = screen.getByRole("img", { name: "scan.png" });
    expect(img).toHaveAttribute("referrerpolicy", "no-referrer");

    fireEvent.error(img);
    await waitFor(() => {
      expect(onRefreshUrl).toHaveBeenCalledTimes(1);
    });
  });

  it("renders formatted CSV table/raw toggle with Bengali UTF-8, quoted commas, and abort-safe fetch", async () => {
    const csvRows = [
      "Code,Label,Note",
      '"BRPD-14","নারী উদ্যোক্তা","Rate, capped at 10.5%"',
      ...Array.from({ length: 205 }, (_, i) => `R-${i},Row ${i},100`),
    ].join("\n");

    const fetchMock = vi.mocked(globalThis.fetch);
    fetchMock.mockResolvedValueOnce(
      new Response(csvRows, { status: 200, headers: { "Content-Type": "text/csv" } }),
    );

    render(
      <PdfPageCanvas
        viewerKind="csv"
        filename="rates.csv"
        originalUrl="https://s3.test/rates.csv?sig=1"
        pageNumber={1}
        pageCount={1}
        onPageChange={vi.fn()}
        onRefreshUrl={vi.fn().mockResolvedValue(null)}
      />,
    );

    await waitFor(() => {
      expect(screen.getByRole("table")).toBeInTheDocument();
    });
    expect(fetchMock).toHaveBeenCalledWith(
      "https://s3.test/rates.csv?sig=1",
      expect.objectContaining({ method: "GET", credentials: "omit" }),
    );
    expect(screen.getByText("Rate, capped at 10.5%")).toBeInTheDocument();
    expect(screen.getByText("নারী উদ্যোক্তা")).toBeInTheDocument();
    expect(screen.getByText(/Showing first 200 of 207 rows/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Raw" }));
    expect(screen.getByText(/BRPD-14/)).toBeInTheDocument();
  });

  it("renders clean MD/TXT raw fallback and handles non-2xx fetch error without refresh loop", async () => {
    const fetchMock = vi.mocked(globalThis.fetch);
    const onRefreshUrl = vi.fn();
    fetchMock
      .mockResolvedValueOnce(new Response("Not Found", { status: 404 }))
      .mockResolvedValueOnce(
        new Response("# Payment API Docs\nERR_409_IDEMPOTENCY", { status: 200 }),
      );

    render(
      <PdfPageCanvas
        viewerKind="markdown"
        filename="Payment_API_Docs.md"
        originalUrl="https://s3.test/api.md?sig=1"
        pageNumber={1}
        pageCount={1}
        onPageChange={vi.fn()}
        onRefreshUrl={onRefreshUrl}
      />,
    );

    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });
    expect(onRefreshUrl).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => {
      expect(screen.getByText(/ERR_409_IDEMPOTENCY/)).toBeInTheDocument();
    });
  });

  it("triggers one-shot refresh on 403 during raw text fetch and aborts cleanly on unmount", async () => {
    const fetchMock = vi.mocked(globalThis.fetch);
    const onRefreshUrl = vi.fn().mockResolvedValue({
      url: "https://s3.test/notes.txt?sig=2",
      expires_in: 900,
      content_type: "text/plain",
    });

    fetchMock
      .mockResolvedValueOnce(new Response("Forbidden", { status: 403 }))
      .mockResolvedValueOnce(new Response("Recovered TXT content", { status: 200 }));

    const { unmount } = render(
      <PdfPageCanvas
        viewerKind="text"
        filename="notes.txt"
        originalUrl="https://s3.test/notes.txt?sig=1"
        pageNumber={1}
        pageCount={1}
        onPageChange={vi.fn()}
        onRefreshUrl={onRefreshUrl}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText("Recovered TXT content")).toBeInTheDocument();
    });
    expect(onRefreshUrl).toHaveBeenCalledTimes(1);

    // Abort-safety check on unmount with pending request.
    let capturedSignal: AbortSignal | undefined;
    fetchMock.mockImplementationOnce((_url, init) => {
      capturedSignal = init?.signal ?? undefined;
      return new Promise(() => {});
    });
    unmount();
    const { unmount: unmountPending } = render(
      <PdfPageCanvas
        viewerKind="text"
        filename="pending.txt"
        originalUrl="https://s3.test/pending.txt"
        pageNumber={1}
        pageCount={1}
        onPageChange={vi.fn()}
        onRefreshUrl={vi.fn()}
      />,
    );
    unmountPending();
    expect(capturedSignal?.aborted).toBe(true);
  });
});
