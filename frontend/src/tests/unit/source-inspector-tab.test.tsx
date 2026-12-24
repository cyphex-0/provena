import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { buildDocumentInspectorHref } from "@/components/inspector/inspector-utils";
import { SourceInspectorTab } from "@/components/inspector/source-inspector-tab";
import type { PageDetailResponse } from "@/lib/api/endpoints/inspector";
import { ApiError } from "@/lib/api/errors";
import type { CitationPayload } from "@/lib/schemas/sse";
import { queryKeys } from "@/lib/state/query-keys";

const mockGetDocumentPageDetail = vi.fn();
vi.mock("@/lib/api/endpoints/inspector", () => ({
  getDocumentPageDetail: (...args: unknown[]) => mockGetDocumentPageDetail(...args),
  getDocumentOriginalUrl: vi.fn(),
  getAssetUrl: vi.fn(),
  listDocumentPages: vi.fn(),
}));

const WS_ID = "11111111-1111-4111-8111-111111111111";
const DOC_ID = "44444444-4444-4444-8444-444444444444";
const ASSET_1 = "55555555-5555-4555-8555-555555555551";
const ASSET_2 = "55555555-5555-4555-8555-555555555552";

function makeCitation(overrides: Partial<CitationPayload> = {}): CitationPayload {
  return {
    citation_key: "c1",
    document_id: DOC_ID,
    document_filename: "Annexure_B_Rates.pdf",
    primary_page: 2,
    page_numbers: [2, 3, 4],
    section_heading: "SME Interest Rate Table",
    excerpt: "Women-owned manufacturing loans carry a capped rate of 10.5% per annum.",
    low_ocr_confidence: false,
    ...overrides,
  };
}

function makePageDetail(overrides: Partial<PageDetailResponse> = {}): PageDetailResponse {
  return {
    document_id: DOC_ID,
    page_number: 2,
    extraction_mode: "vision",
    triage_reason: "chart_layout",
    status: "ready",
    markdown_content: "Extracted markdown",
    ocr_confidence: 0.94,
    low_ocr_confidence: false,
    has_tables: true,
    has_charts: true,
    page_render: null,
    assets: [
      {
        id: ASSET_1,
        asset_type: "chart_crop",
        caption: "Q3 SME Rate Trend Chart",
        url: "https://storage.test/crop-1-expired.webp",
        expires_in: 600,
        content_type: "image/webp",
      },
    ],
    ...overrides,
  };
}

function renderWithQueryClient(ui: React.ReactElement, queryClient?: QueryClient) {
  const client =
    queryClient ??
    new QueryClient({
      defaultOptions: {
        queries: { retry: false, gcTime: 5 * 60_000 },
        mutations: { retry: false },
      },
    });
  return {
    queryClient: client,
    ...render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>),
  };
}

function assertNoBorderLeftClasses(container: HTMLElement) {
  const allElements = [container, ...Array.from(container.querySelectorAll("*"))];
  for (const el of allElements) {
    const cls = el.getAttribute("class") ?? "";
    expect(cls).not.toMatch(/(?:^|\s)border-l(?:-\S+)?(?:\s|$)/);
  }
}

describe("buildDocumentInspectorHref", () => {
  it("builds URL with page, highlight, and optional workspace; omits blank highlight; clamps page >= 1 and caps highlight at 500 chars", () => {
    expect(
      buildDocumentInspectorHref(
        {
          document_id: DOC_ID,
          primary_page: 4,
          excerpt: "Exact clause 12B",
        },
        WS_ID,
      ),
    ).toBe(`/documents/${DOC_ID}?page=4&highlight=Exact+clause+12B&workspace=${WS_ID}`);

    // Blank highlight omitted, null workspace omitted, page clamped to 1.
    expect(
      buildDocumentInspectorHref(
        {
          document_id: DOC_ID,
          primary_page: 0,
          excerpt: "   ",
        },
        null,
      ),
    ).toBe(`/documents/${DOC_ID}?page=1`);

    // Highlight capped at 500 characters.
    const longExcerpt = "A".repeat(700);
    const built = buildDocumentInspectorHref({
      document_id: DOC_ID,
      primary_page: 2,
      excerpt: longExcerpt,
    });
    const parsed = new URL(built, "http://localhost");
    expect(parsed.searchParams.get("highlight")).toHaveLength(500);
  });
});

describe("SourceInspectorTab", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockGetDocumentPageDetail.mockResolvedValue(makePageDetail());
  });

  afterEach(() => {
    cleanup();
  });

  it("renders empty state when no citation is selected", () => {
    renderWithQueryClient(<SourceInspectorTab citation={null} workspaceId={WS_ID} />);
    expect(screen.getByText("No source selected")).toBeInTheDocument();
    expect(mockGetDocumentPageDetail).not.toHaveBeenCalled();
  });

  it("displays filename, multi-page range, non-contiguous pages, section heading, excerpt, Low OCR warning without border-l-, and full inspector link", async () => {
    const citation = makeCitation({ low_ocr_confidence: true });
    const { container } = renderWithQueryClient(
      <SourceInspectorTab citation={citation} workspaceId={WS_ID} />,
    );

    expect(screen.getByText("Annexure_B_Rates.pdf")).toBeInTheDocument();
    expect(screen.getByText("Pages 2–4")).toBeInTheDocument();
    expect(screen.getByText("SME Interest Rate Table")).toBeInTheDocument();
    expect(screen.getByText(/Women-owned manufacturing loans/i)).toBeInTheDocument();
    expect(screen.getByText("Low OCR Confidence")).toBeInTheDocument();

    const fullLink = screen.getByRole("link", { name: /Open Full Side-by-Side Inspector/i });
    expect(fullLink).toHaveAttribute("href", buildDocumentInspectorHref(citation, WS_ID));

    await waitFor(() => {
      expect(screen.getByAltText("Q3 SME Rate Trend Chart")).toBeInTheDocument();
    });

    assertNoBorderLeftClasses(container);
  });

  it("surfaces Low OCR Confidence warning when fetched page metadata flags low_ocr_confidence even if citation did not", async () => {
    mockGetDocumentPageDetail.mockResolvedValueOnce(makePageDetail({ low_ocr_confidence: true }));
    renderWithQueryClient(
      <SourceInspectorTab
        citation={makeCitation({
          primary_page: 2,
          page_numbers: [2, 5],
          low_ocr_confidence: false,
        })}
        workspaceId={WS_ID}
      />,
    );

    expect(screen.getByText("Pages 2, 5")).toBeInTheDocument();
    expect(await screen.findByText("Low OCR Confidence")).toBeInTheDocument();
  });

  it("caches page detail with staleTime < expires_in and performs strictly one-shot refresh on expired crop URL error", async () => {
    mockGetDocumentPageDetail
      .mockResolvedValueOnce(
        makePageDetail({
          assets: [
            {
              id: ASSET_1,
              asset_type: "chart_crop",
              caption: "Q3 SME Rate Trend Chart",
              url: "https://storage.test/crop-1-expired.webp",
              expires_in: 300,
              content_type: "image/webp",
            },
          ],
        }),
      )
      .mockResolvedValueOnce(
        makePageDetail({
          assets: [
            {
              id: ASSET_1,
              asset_type: "chart_crop",
              caption: "Q3 SME Rate Trend Chart",
              url: "https://storage.test/crop-1-fresh.webp",
              expires_in: 300,
              content_type: "image/webp",
            },
          ],
        }),
      );

    const { queryClient } = renderWithQueryClient(
      <SourceInspectorTab citation={makeCitation()} workspaceId={WS_ID} />,
    );

    const img = (await screen.findByAltText("Q3 SME Rate Trend Chart")) as HTMLImageElement;
    expect(img).toHaveAttribute("src", "https://storage.test/crop-1-expired.webp");
    expect(mockGetDocumentPageDetail).toHaveBeenCalledTimes(1);
    expect(mockGetDocumentPageDetail).toHaveBeenCalledWith(DOC_ID, 2, expect.any(Object));

    // Verify TanStack Query computed staleTime strictly < expires_in * 1000.
    const query = queryClient
      .getQueryCache()
      .find({ queryKey: queryKeys.documents.pageDetail(DOC_ID, 2) });
    expect(query).toBeDefined();
    const staleTimeOpt = (query?.options as { staleTime?: unknown })?.staleTime;
    const computedStaleTime =
      typeof staleTimeOpt === "function" ? staleTimeOpt(query) : staleTimeOpt;
    expect(typeof computedStaleTime).toBe("number");
    expect(computedStaleTime as number).toBeGreaterThan(0);
    expect(computedStaleTime as number).toBeLessThan(300 * 1000);

    // First image load error -> triggers single refresh and swaps URL.
    fireEvent.error(img);
    await waitFor(() => {
      expect(mockGetDocumentPageDetail).toHaveBeenCalledTimes(2);
      expect(screen.getByAltText("Q3 SME Rate Trend Chart")).toHaveAttribute(
        "src",
        "https://storage.test/crop-1-fresh.webp",
      );
    });

    // Second image load error on same asset -> NO automatic retry loop, clean fallback shown.
    fireEvent.error(screen.getByAltText("Q3 SME Rate Trend Chart"));
    expect(await screen.findByText(/Preview expired or unavailable/i)).toBeInTheDocument();
    expect(mockGetDocumentPageDetail).toHaveBeenCalledTimes(2);
  });

  it("shares one in-flight refresh across simultaneous crop errors, clears on rejection, and supports manual Reload preview", async () => {
    let rejectRefresh: ((err: unknown) => void) | null = null;
    mockGetDocumentPageDetail
      .mockResolvedValueOnce(
        makePageDetail({
          assets: [
            {
              id: ASSET_1,
              asset_type: "chart_crop",
              caption: "Crop One",
              url: "https://storage.test/crop-1-old.webp",
              expires_in: 600,
              content_type: "image/webp",
            },
            {
              id: ASSET_2,
              asset_type: "diagram_crop",
              caption: "Crop Two",
              url: "https://storage.test/crop-2-old.webp",
              expires_in: 600,
              content_type: "image/webp",
            },
          ],
        }),
      )
      .mockImplementationOnce(
        () =>
          new Promise<PageDetailResponse>((_resolve, reject) => {
            rejectRefresh = reject;
          }),
      )
      .mockResolvedValueOnce(
        makePageDetail({
          assets: [
            {
              id: ASSET_1,
              asset_type: "chart_crop",
              caption: "Crop One",
              url: "https://storage.test/crop-1-reloaded.webp",
              expires_in: 600,
              content_type: "image/webp",
            },
            {
              id: ASSET_2,
              asset_type: "diagram_crop",
              caption: "Crop Two",
              url: "https://storage.test/crop-2-reloaded.webp",
              expires_in: 600,
              content_type: "image/webp",
            },
          ],
        }),
      );

    renderWithQueryClient(<SourceInspectorTab citation={makeCitation()} workspaceId={WS_ID} />);

    const crop1 = await screen.findByAltText("Crop One");
    const crop2 = await screen.findByAltText("Crop Two");

    // Simultaneous failures share ONE refresh request.
    fireEvent.error(crop1);
    fireEvent.error(crop2);
    await waitFor(() => {
      expect(mockGetDocumentPageDetail).toHaveBeenCalledTimes(2);
    });

    // Reject the shared refresh -> clears inFlightRefreshRef cleanly and shows fallback.
    await act(async () => {
      rejectRefresh?.(new ApiError({ code: "PROVIDER_TIMEOUT", status: 504 }));
    });
    expect(await screen.findAllByText(/Preview expired or unavailable/i)).toHaveLength(2);
    expect(mockGetDocumentPageDetail).toHaveBeenCalledTimes(2);

    // Manual Reload preview clears failed state and fetches fresh URLs cleanly.
    const reloadButtons = screen.getAllByRole("button", { name: /Reload preview/i });
    fireEvent.click(reloadButtons[0]!);

    await waitFor(() => {
      expect(mockGetDocumentPageDetail).toHaveBeenCalledTimes(3);
      expect(screen.getByAltText("Crop One")).toHaveAttribute(
        "src",
        "https://storage.test/crop-1-reloaded.webp",
      );
    });
  });

  it("renders loading skeleton and error retry state while keeping citation excerpt and Full Inspector link usable", async () => {
    let rejectFirst: ((err: unknown) => void) | null = null;
    mockGetDocumentPageDetail
      .mockImplementationOnce(
        () =>
          new Promise<PageDetailResponse>((_resolve, reject) => {
            rejectFirst = reject;
          }),
      )
      .mockResolvedValueOnce(makePageDetail({ assets: [] }));

    renderWithQueryClient(<SourceInspectorTab citation={makeCitation()} workspaceId={WS_ID} />);

    expect(screen.getByText(/Loading linked visuals/i)).toBeInTheDocument();
    expect(screen.getByText(/Women-owned manufacturing loans/i)).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Open Full Side-by-Side Inspector/i }),
    ).toBeInTheDocument();

    await act(async () => {
      rejectFirst?.(new ApiError({ code: "INTERNAL_ERROR", status: 500 }));
    });

    const retryBtn = await screen.findByRole("button", { name: /Retry/i });
    fireEvent.click(retryBtn);

    expect(await screen.findByText(/No chart or diagram crops linked/i)).toBeInTheDocument();
  });
});
