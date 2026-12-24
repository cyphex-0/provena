import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ChatWorkbench } from "@/components/chat/chat-workbench";
import { DecisionTraceTab } from "@/components/inspector/decision-trace-tab";
import { RightInspectorPane } from "@/components/inspector/right-inspector-pane";
import { TooltipProvider } from "@/components/ui/tooltip";
import type { DocumentItem } from "@/lib/api/endpoints/documents";
import { ApiError } from "@/lib/api/errors";
import type { CitationPayload, TraceStepPayload } from "@/lib/schemas/sse";
import { useUiStore } from "@/lib/state/ui-store";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/chat",
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock("next-themes", () => ({
  useTheme: () => ({ resolvedTheme: "light", setTheme: vi.fn() }),
}));

vi.mock("@marsidev/react-turnstile", () => ({
  Turnstile: () => <div data-testid="lazy-turnstile">Turnstile</div>,
}));

vi.mock("sonner", () => ({
  toast: { info: vi.fn(), error: vi.fn(), success: vi.fn() },
}));

const mockGetDocumentPageDetail = vi.fn();
vi.mock("@/lib/api/endpoints/inspector", () => ({
  getDocumentPageDetail: (...args: unknown[]) => mockGetDocumentPageDetail(...args),
  getDocumentOriginalUrl: vi.fn(),
  getAssetUrl: vi.fn(),
  listDocumentPages: vi.fn(),
}));

const mockGetMessageTrace = vi.fn();
const mockListConversationMessages = vi.fn();
vi.mock("@/lib/api/endpoints/chat", () => ({
  listConversations: vi.fn().mockResolvedValue({
    items: [],
    total: 0,
    page: 1,
    page_size: 20,
    has_more: false,
  }),
  createConversation: vi.fn(),
  updateConversation: vi.fn(),
  listConversationMessages: (...args: unknown[]) => mockListConversationMessages(...args),
  streamChatQuery: vi.fn(),
  stopMessage: vi.fn(),
  getMessageTrace: (...args: unknown[]) => mockGetMessageTrace(...args),
  exportMessage: vi.fn(),
  exportConversation: vi.fn(),
}));

const mockListDocuments = vi.fn();
vi.mock("@/lib/api/endpoints/documents", () => ({
  listDocuments: (...args: unknown[]) => mockListDocuments(...args),
}));

vi.mock("@/lib/api/endpoints/demo", () => ({
  getDemoOverview: vi.fn(),
}));

const WS_ID = "11111111-1111-4111-8111-111111111111";
const CONV_ID = "22222222-2222-4222-8222-222222222222";
const MSG_A = "33333333-3333-4333-8333-333333333331";
const MSG_B = "33333333-3333-4333-8333-333333333332";
const DOC_ID = "44444444-4444-4444-8444-444444444444";

const mockWorkspace = {
  id: WS_ID,
  name: "Banking Demo",
  description: null as string | null,
  is_demo: true,
  embedding_profile_id: "emb-1",
  reindex_required: false,
  document_count: 1,
  ready_document_count: 1,
  created_at: "2026-12-25T00:00:00Z",
  updated_at: "2026-12-25T00:00:00Z",
};

vi.mock("@/components/layout/workbench-context", () => ({
  useWorkbenchShell: () => ({
    state: {
      activeWorkspace: mockWorkspace,
      activeWorkspaceId: WS_ID,
      activeConversationId: CONV_ID,
      workspaces: [mockWorkspace],
      isWorkspacesLoading: false,
      isWorkspacesError: false,
      workspacesError: null,
      me: {
        session_id: "sess-1",
        is_anonymous: true,
        auth_transport: "cookie",
        turnstile_mode: "off",
        upload_strategy: "direct_backend",
        privacy_notices: [],
      },
      authStatus: "authenticated",
      isAnonymous: true,
      requiresReLogin: false,
      sidebarCollapsed: false,
      mobileNavOpen: false,
      authModalOpen: false,
      authModalTab: "register",
      isOffline: false,
      isColdStarting: false,
      coldStartElapsedSec: 0,
      bootstrapError: null,
      isResettingSession: false,
    },
    actions: {
      selectWorkspace: vi.fn(),
      handleWorkspaceDeleted: vi.fn(),
      selectConversation: vi.fn(),
      toggleSidebar: vi.fn(),
      setSidebarCollapsed: vi.fn(),
      setMobileNavOpen: vi.fn(),
      openAuthModal: vi.fn(),
      closeAuthModal: vi.fn(),
      retryConnection: vi.fn(),
      resetSession: vi.fn(),
      refetchWorkspaces: vi.fn(),
    },
    meta: {
      privacyNotices: [],
      demoWorkspace: mockWorkspace,
      isDemoActive: true,
    },
  }),
}));

const sampleCitation: CitationPayload = {
  citation_key: "c1",
  document_id: DOC_ID,
  document_filename: "SME_Policy_2023.pdf",
  primary_page: 4,
  page_numbers: [4],
  section_heading: "Collateral Rules",
  excerpt: "Collateral threshold is 40 lakh BDT.",
  low_ocr_confidence: false,
};

const sampleLiveStep: TraceStepPayload = {
  step_order: 1,
  step_type: "search_hop",
  label: "Live message A hop",
  referenced_files: ["SME_Policy_2023.pdf"],
  retrieved_count: 6,
  kept_count: 3,
  duration_ms: 140,
  status: "ok",
  summary: { note: "From live stream A." },
};

const originalMatchMedia = window.matchMedia;

function setDesktopMatchMedia(matches: boolean | "unset") {
  if (matches === "unset") {
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      configurable: true,
      value: undefined,
    });
    return;
  }

  Object.defineProperty(window, "matchMedia", {
    writable: true,
    configurable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches,
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  });
}

function makeReadyDoc(): DocumentItem {
  return {
    id: DOC_ID,
    workspace_id: WS_ID,
    filename: "SME_Policy_2023.pdf",
    sanitized_filename: "SME_Policy_2023.pdf",
    mime_type: "application/pdf",
    doc_type: "digital",
    page_count: 10,
    size_bytes: 2048,
    content_sha256: "sha-doc",
    status: "ready",
    tags: [],
    document_date: "2023-05-01",
    document_year: 2023,
    date_source: "auto",
    version_group_id: null,
    version_label: null,
    supersedes_document_ids: [],
    has_low_ocr_pages: false,
    ready_pages: 10,
    failed_pages: 0,
    pending_vision_pages: 0,
    created_at: "2026-12-25T00:00:00Z",
    updated_at: "2026-12-25T00:00:00Z",
  };
}

function renderWithQuery(ui: React.ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <TooltipProvider>{ui}</TooltipProvider>
    </QueryClientProvider>,
  );
}

describe("RightInspectorPane & DecisionTraceTab", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useUiStore.getState().resetUi();
    setDesktopMatchMedia(true);

    mockListDocuments.mockResolvedValue({
      items: [makeReadyDoc()],
      total: 1,
      page: 1,
      page_size: 100,
      has_more: false,
      facets: { status: { ready: 1 }, doc_type: { digital: 1 }, tags: {} },
    });
    mockGetDocumentPageDetail.mockResolvedValue({
      document_id: DOC_ID,
      page_number: 4,
      extraction_mode: "digital",
      triage_reason: "clean_digital",
      status: "ready",
      markdown_content: "Collateral rules",
      ocr_confidence: null,
      low_ocr_confidence: false,
      has_tables: false,
      has_charts: false,
      page_render: null,
      assets: [],
    });
    mockListConversationMessages.mockResolvedValue({
      items: [
        {
          id: MSG_B,
          role: "assistant",
          content_markdown: "Threshold is 40 lakh BDT [[c1]].",
          status: "complete",
          confidence: "high",
          cross_checked_doc_count: 1,
          conflict_status: "none",
          conflict_summary: null,
          abstained: false,
          is_cached_demo: false,
          pipeline_mode: "provena",
          provider_id: "openrouter",
          model_id: "mock-model",
          latency_ms: 920,
          input_tokens: 200,
          output_tokens: 80,
          estimated_cost_usd: 0,
          failover_events: [],
          citations: [sampleCitation],
          trace_step_count: 2,
          error_code: null,
          created_at: "2026-12-25T00:00:00Z",
        },
      ],
      total: 1,
      page: 1,
      page_size: 50,
      has_more: false,
    });
    mockGetMessageTrace.mockResolvedValue({
      message_id: MSG_B,
      steps: [
        {
          step_order: 1,
          step_type: "classify",
          label: "Historical message B classify",
          referenced_files: [],
          retrieved_count: 0,
          kept_count: 0,
          duration_ms: 40,
          status: "ok",
          summary: { note: "From REST history B." },
        },
      ],
    });
  });

  afterEach(() => {
    cleanup();
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      configurable: true,
      value: originalMatchMedia,
    });
  });

  it("mounts safely when window.matchMedia is undefined (jsdom guard)", () => {
    setDesktopMatchMedia("unset");
    const onClose = vi.fn();
    renderWithQuery(
      <RightInspectorPane
        open={false}
        tab="source"
        activeCitation={null}
        activeTraceMessageId={null}
        streamingTraceMessageId={null}
        streamingTraceSteps={[]}
        isTraceStreaming={false}
        workspaceId={WS_ID}
        onClose={onClose}
        onTabChange={vi.fn()}
      />,
    );

    expect(screen.getByRole("button", { name: /Open Source Inspector/i })).toHaveAttribute(
      "aria-expanded",
      "false",
    );
  });

  it("expands collapsed desktop Inspector on citation click (Tab 1) and View Trace click (Tab 2), and closes on Esc when focused", async () => {
    renderWithQuery(
      <ChatWorkbench renderInspector={(props) => <RightInspectorPane {...props} />} />,
    );

    // Initially collapsed desktop rail strip is visible.
    expect(screen.getByRole("button", { name: /Open Source Inspector/i })).toHaveAttribute(
      "aria-expanded",
      "false",
    );

    // Clicking a citation expands Inspector and focuses Tab 1 (`Source Inspector`).
    const citePill = await screen.findByRole("button", { name: /SME_Policy_2023\.pdf, page 4/i });
    fireEvent.click(citePill);

    const aside = await screen.findByLabelText("Evidence inspector");
    expect(aside).toHaveAttribute("data-open", "true");
    expect(aside).toHaveAttribute("data-mode", "desktop");
    expect(screen.getByRole("tab", { name: /Source Inspector/i })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(screen.getByText("Collateral threshold is 40 lakh BDT.")).toBeInTheDocument();

    // Clicking `View Trace` switches to Tab 2 (`Decision Trace`) and fetches historical trace.
    fireEvent.click(screen.getByRole("button", { name: /View Trace/i }));
    expect(screen.getByRole("tab", { name: /Decision Trace/i })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(await screen.findByText("Historical message B classify")).toBeInTheDocument();

    // Esc closes desktop Inspector when focused inside it.
    aside.focus();
    fireEvent.keyDown(aside, { key: "Escape" });

    await waitFor(() => {
      expect(screen.queryByLabelText("Evidence inspector")).toBeNull();
      expect(screen.getByRole("button", { name: /Open Source Inspector/i })).toHaveAttribute(
        "aria-expanded",
        "false",
      );
    });
  });

  it("renders nothing when closed below 1280px and opens an accessible Sheet drawer closing on Esc", async () => {
    setDesktopMatchMedia(false);
    const onClose = vi.fn();
    const { rerender } = renderWithQuery(
      <RightInspectorPane
        open={false}
        tab="source"
        activeCitation={sampleCitation}
        activeTraceMessageId={null}
        streamingTraceMessageId={null}
        streamingTraceSteps={[]}
        isTraceStreaming={false}
        workspaceId={WS_ID}
        onClose={onClose}
        onTabChange={vi.fn()}
      />,
    );

    expect(screen.queryByRole("button", { name: /Open Source Inspector/i })).toBeNull();
    expect(screen.queryByRole("dialog")).toBeNull();

    rerender(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <TooltipProvider>
          <RightInspectorPane
            open
            tab="source"
            activeCitation={sampleCitation}
            activeTraceMessageId={null}
            streamingTraceMessageId={null}
            streamingTraceSteps={[]}
            isTraceStreaming={false}
            workspaceId={WS_ID}
            onClose={onClose}
            onTabChange={vi.fn()}
          />
        </TooltipProvider>
      </QueryClientProvider>,
    );

    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveAttribute("data-mode", "drawer");
    fireEvent.keyDown(dialog, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("prevents cross-message trace leakage, skips REST fetch for non-UUID IDs, and renders Empty/Loading/Error/active-empty states", async () => {
    // 1. Live streaming steps render without hitting REST.
    const { rerender } = renderWithQuery(
      <DecisionTraceTab
        activeTraceMessageId={MSG_A}
        streamingTraceMessageId={MSG_A}
        streamingTraceSteps={[sampleLiveStep]}
        isTraceStreaming
        enabled
      />,
    );
    expect(screen.getByText("Live message A hop")).toBeInTheDocument();
    expect(mockGetMessageTrace).not.toHaveBeenCalled();

    // 2. Historical message B fetches REST even though streamingTraceSteps still contains A!
    rerender(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <DecisionTraceTab
          activeTraceMessageId={MSG_B}
          streamingTraceMessageId={MSG_A}
          streamingTraceSteps={[sampleLiveStep]}
          isTraceStreaming={false}
          enabled
        />
      </QueryClientProvider>,
    );
    expect(await screen.findByText("Historical message B classify")).toBeInTheDocument();
    expect(screen.queryByText("Live message A hop")).toBeNull();
    expect(mockGetMessageTrace).toHaveBeenCalledTimes(1);
    expect(mockGetMessageTrace).toHaveBeenCalledWith(MSG_B, expect.any(Object));

    // 3. Non-UUID local ID must NOT trigger REST call (Refinement #2).
    mockGetMessageTrace.mockClear();
    rerender(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <DecisionTraceTab
          activeTraceMessageId="assistant-local-1"
          streamingTraceMessageId={null}
          streamingTraceSteps={[]}
          isTraceStreaming={false}
          enabled
        />
      </QueryClientProvider>,
    );
    expect(screen.getByText("No trace selected")).toBeInTheDocument();
    expect(mockGetMessageTrace).not.toHaveBeenCalled();

    // 4. Error state with Retry -> recovers into active-empty state.
    const MSG_C = "33333333-3333-4333-8333-333333333333";
    mockGetMessageTrace
      .mockRejectedValueOnce(new ApiError({ code: "INTERNAL_ERROR", status: 500 }))
      .mockResolvedValueOnce({ message_id: MSG_C, steps: [] });
    rerender(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <DecisionTraceTab
          activeTraceMessageId={MSG_C}
          streamingTraceMessageId={null}
          streamingTraceSteps={[]}
          isTraceStreaming={false}
          enabled
        />
      </QueryClientProvider>,
    );

    const retry = await screen.findByRole("button", { name: /Retry/i });
    fireEvent.click(retry);
    expect(
      await screen.findByText("No trace steps were recorded for this message."),
    ).toBeInTheDocument();
  });
});
