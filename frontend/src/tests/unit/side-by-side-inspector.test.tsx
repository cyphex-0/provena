import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { DocumentInspectorClient } from "@/components/inspector/document-inspector-client";
import { SideBySideInspector, SideBySideModal } from "@/components/inspector/side-by-side-modal";
import { TooltipProvider } from "@/components/ui/tooltip";
import type { PageDetailResponse, PageIndexResponse } from "@/lib/api/endpoints/inspector";
import { ApiError } from "@/lib/api/errors";

const mockReplace = vi.fn();
let currentSearchParams = new URLSearchParams();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: mockReplace, push: vi.fn() }),
  usePathname: () => `/documents/${DOC_ID}`,
  useSearchParams: () => currentSearchParams,
}));

vi.mock("@/components/layout/workbench-context", () => ({
  useWorkbenchShell: () => ({
    state: {
      authStatus: "authenticated",
      requiresReLogin: false,
      isOffline: false,
      activeWorkspaceId: WS_ID,
    },
  }),
}));

const mockListDocumentPages = vi.fn();
const mockGetDocumentPageDetail = vi.fn();
const mockGetDocumentOriginalUrl = vi.fn();
const mockListDocuments = vi.fn();

vi.mock("@/lib/api/endpoints/inspector", () => ({
  listDocumentPages: (...args: unknown[]) => mockListDocumentPages(...args),
  getDocumentPageDetail: (...args: unknown[]) => mockGetDocumentPageDetail(...args),
  getDocumentOriginalUrl: (...args: unknown[]) => mockGetDocumentOriginalUrl(...args),
  getAssetUrl: vi.fn(),
}));

vi.mock("@/lib/api/endpoints/documents", () => ({
  listDocuments: (...args: unknown[]) => mockListDocuments(...args),
}));

vi.mock("next/dynamic", () => ({
  default: () => {
    return function MockPdfReactViewer(props: {
      url: string;
      pageNumber: number;
      onLoadError?: (error: Error) => void;
    }) {
      return (
        <div
          data-testid="inspector-pdf-viewer"
          data-url={props.url}
          data-page={String(props.pageNumber)}
        >
          <span>{`Canvas page ${props.pageNumber}`}</span>
          <button
            type="button"
            onClick={() => props.onLoadError?.(new Error("Unexpected server response (403)"))}
          >
            Expire PDF
          </button>
        </div>
      );
    };
  },
}));

const WS_ID = "11111111-1111-4111-8111-111111111111";
const DOC_ID = "44444444-4444-4444-8444-444444444444";

function makePageIndex(pageCount = 5): PageIndexResponse {
  return {
    document_id: DOC_ID,
    page_count: pageCount,
    items: Array.from({ length: pageCount }, (_, i) => ({
      page_number: i + 1,
      extraction_mode: i + 1 === 4 ? "vision" : "digital",
      triage_reason: i + 1 === 4 ? "bijoy_broken_cmap" : "clean_digital",
      status: "ready",
      low_ocr_confidence: i + 1 === 4,
      has_tables: i + 1 === 4,
      has_charts: false,
      last_error: null,
    })),
  };
}

function makePageDetail(pageNumber: number): PageDetailResponse {
  return {
    document_id: DOC_ID,
    page_number: pageNumber,
    extraction_mode: pageNumber === 4 ? "vision" : "digital",
    triage_reason: pageNumber === 4 ? "bijoy_broken_cmap" : "clean_digital",
    status: "ready",
    markdown_content: `Extracted content for page ${pageNumber}. Women-owned SME rate is 10.5%.`,
    ocr_confidence: pageNumber === 4 ? 0.61 : null,
    low_ocr_confidence: pageNumber === 4,
    has_tables: pageNumber === 4,
    has_charts: false,
    page_render: null,
    assets: [],
  };
}

function setMatchMedia(matchesDesktop: boolean) {
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: query.includes("min-width") ? matchesDesktop : false,
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  });
}

function renderWithProviders(ui: React.ReactElement) {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false, gcTime: 5 * 60_000 },
      mutations: { retry: false },
    },
  });
  return {
    queryClient,
    ...render(
      <QueryClientProvider client={queryClient}>
        <TooltipProvider>{ui}</TooltipProvider>
      </QueryClientProvider>,
    ),
  };
}

function assertNoBorderLeftClasses(container: HTMLElement) {
  const allElements = [container, ...Array.from(container.querySelectorAll("*"))];
  for (const el of allElements) {
    const cls = el.getAttribute("class") ?? "";
    expect(cls).not.toMatch(/(?:^|\s)border-l(?:-\S+)?(?:\s|$)/);
  }
}

describe("SideBySideInspector & DocumentInspectorClient", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockListDocumentPages.mockReset();
    mockGetDocumentPageDetail.mockReset();
    mockGetDocumentOriginalUrl.mockReset();
    mockListDocuments.mockReset();
    setMatchMedia(true);
    currentSearchParams = new URLSearchParams(`page=4&highlight=10.5%25&workspace=${WS_ID}`);
    mockListDocumentPages.mockResolvedValue(makePageIndex(5));
    mockGetDocumentPageDetail.mockImplementation((_id: string, pageNum: number) =>
      Promise.resolve(makePageDetail(pageNum)),
    );
    mockGetDocumentOriginalUrl.mockResolvedValue({
      url: "https://s3.test/sme.pdf?sig=1",
      expires_in: 900,
      content_type: "application/pdf",
    });
    mockListDocuments.mockResolvedValue({
      items: [
        {
          id: DOC_ID,
          filename: "SME_Loan_Policy_2023.pdf",
          sanitized_filename: "SME_Loan_Policy_2023.pdf",
          doc_type: "mixed",
          mime_type: "application/pdf",
          status: "ready",
        },
      ],
      total: 1,
      page: 1,
      page_size: 100,
      has_more: false,
      facets: { status: {}, doc_type: {}, tags: {} },
    });
  });

  afterEach(() => {
    cleanup();
  });

  it("syncs ?page=4 and ?highlight across both panels, removes highlight on Clear, and updates page param preserving workspace", async () => {
    const { container, rerender, queryClient } = renderWithProviders(
      <DocumentInspectorClient documentId={DOC_ID} />,
    );

    mockReplace.mockImplementation((nextUrl: string) => {
      const query = nextUrl.split("?")[1] ?? "";
      currentSearchParams = new URLSearchParams(query);
      rerender(
        <QueryClientProvider client={queryClient}>
          <TooltipProvider>
            <DocumentInspectorClient documentId={DOC_ID} />
          </TooltipProvider>
        </QueryClientProvider>,
      );
    });

    await waitFor(() => {
      expect(screen.getByTestId("inspector-pdf-viewer")).toHaveAttribute("data-page", "4");
    });

    expect(screen.getByText("SME_Loan_Policy_2023.pdf")).toBeInTheDocument();
    expect(screen.getByText("Low OCR Confidence on p.4")).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByText("10.5%", { selector: "mark" })).toBeInTheDocument();
    });
    assertNoBorderLeftClasses(container);

    // Clicking Clear removes highlight from URL via router.replace preserving page & workspace.
    fireEvent.click(screen.getByRole("button", { name: /Clear highlight/i }));
    expect(mockReplace).toHaveBeenCalledWith(`/documents/${DOC_ID}?page=4&workspace=${WS_ID}`, {
      scroll: false,
    });
    await waitFor(() => {
      expect(screen.queryByText("10.5%", { selector: "mark" })).not.toBeInTheDocument();
    });

    // Navigating to Next page updates ?page=5 while preserving workspace.
    fireEvent.click(screen.getByRole("button", { name: "Next page" }));
    await waitFor(() => {
      expect(screen.getByTestId("inspector-pdf-viewer")).toHaveAttribute("data-page", "5");
    });
    expect(mockReplace).toHaveBeenLastCalledWith(`/documents/${DOC_ID}?page=5&workspace=${WS_ID}`, {
      scroll: false,
    });
  });

  it("issues strictly one extra HTTP request when refreshing an expired original URL", async () => {
    mockGetDocumentOriginalUrl
      .mockResolvedValueOnce({
        url: "https://s3.test/sme.pdf?sig=expired",
        expires_in: 900,
        content_type: "application/pdf",
      })
      .mockResolvedValueOnce({
        url: "https://s3.test/sme.pdf?sig=fresh",
        expires_in: 900,
        content_type: "application/pdf",
      });

    renderWithProviders(<DocumentInspectorClient documentId={DOC_ID} />);

    await waitFor(() => {
      expect(screen.getByTestId("inspector-pdf-viewer")).toHaveAttribute(
        "data-url",
        "https://s3.test/sme.pdf?sig=expired",
      );
    });
    expect(mockGetDocumentOriginalUrl).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Expire PDF" }));

    await waitFor(() => {
      expect(screen.getByTestId("inspector-pdf-viewer")).toHaveAttribute(
        "data-url",
        "https://s3.test/sme.pdf?sig=fresh",
      );
    });
    // Strictly 2 total calls (initial + single refresh, zero duplicate observer refetch).
    expect(mockGetDocumentOriginalUrl).toHaveBeenCalledTimes(2);
  });

  it("switches Original and Markdown tabs on mobile < 768px while keeping PageMetadataBar visible", async () => {
    setMatchMedia(false);

    renderWithProviders(
      <SideBySideInspector documentId={DOC_ID} workspaceId={WS_ID} initialPage={4} />,
    );

    await waitFor(() => {
      expect(screen.getByRole("tab", { name: "Original" })).toBeInTheDocument();
      expect(screen.getByRole("tab", { name: "Markdown" })).toBeInTheDocument();
    });

    await waitFor(() => {
      expect(screen.getByText("Low OCR Confidence on p.4")).toBeInTheDocument();
      expect(screen.getByTestId("inspector-pdf-viewer")).toBeInTheDocument();
    });

    fireEvent.mouseDown(screen.getByRole("tab", { name: "Markdown" }));
    fireEvent.click(screen.getByRole("tab", { name: "Markdown" }));

    await waitFor(() => {
      expect(screen.getByText(/Extracted content for page 4/i)).toBeInTheDocument();
    });
    expect(screen.getByText("Low OCR Confidence on p.4")).toBeInTheDocument();
  });

  it("renders invalid UUID, empty 0-page, and 404 error states cleanly", async () => {
    const { rerender, queryClient } = renderWithProviders(
      <SideBySideInspector documentId="not-a-uuid" workspaceId={WS_ID} />,
    );
    expect(screen.getByRole("alert")).toHaveTextContent(/invalid document identifier/i);
    expect(mockListDocumentPages).not.toHaveBeenCalled();

    mockListDocumentPages.mockResolvedValueOnce(makePageIndex(0));
    rerender(
      <QueryClientProvider client={queryClient}>
        <TooltipProvider>
          <SideBySideInspector documentId={DOC_ID} workspaceId={WS_ID} />
        </TooltipProvider>
      </QueryClientProvider>,
    );
    await waitFor(() => {
      expect(screen.getByText(/No extracted pages yet/i)).toBeInTheDocument();
    });

    mockListDocumentPages.mockRejectedValueOnce(
      new ApiError({ code: "NOT_FOUND", status: 404, message: "Document not found." }),
    );
    const otherDocId = "99999999-9999-4999-8999-999999999999";
    rerender(
      <QueryClientProvider client={queryClient}>
        <TooltipProvider>
          <SideBySideInspector documentId={otherDocId} workspaceId={WS_ID} />
        </TooltipProvider>
      </QueryClientProvider>,
    );
    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(/Document not found/i);
    });
  });

  it("renders reusable SideBySideModal without mutating browser URL", async () => {
    const onOpenChange = vi.fn();

    renderWithProviders(
      <SideBySideModal
        open
        onOpenChange={onOpenChange}
        documentId={DOC_ID}
        workspaceId={WS_ID}
        filename="SME_Loan_Policy_2023.pdf"
        initialPage={2}
      />,
    );

    await waitFor(() => {
      expect(screen.getByRole("dialog")).toBeInTheDocument();
      expect(screen.getByTestId("inspector-pdf-viewer")).toHaveAttribute("data-page", "2");
    });

    expect(mockReplace).not.toHaveBeenCalled();
  });
});
