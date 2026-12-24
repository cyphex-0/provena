import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ChatWorkbench } from "@/components/chat/chat-workbench";
import type { DocumentItem } from "@/lib/api/endpoints/documents";
import { ApiError } from "@/lib/api/errors";
import type { ChatStreamEvent } from "@/lib/schemas/sse";
import { useUiStore } from "@/lib/state/ui-store";

const mockPush = vi.fn();
const mockReplace = vi.fn();
let mockSearchParams = new URLSearchParams();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mockPush, replace: mockReplace }),
  usePathname: () => "/chat",
  useSearchParams: () => mockSearchParams,
}));

vi.mock("next-themes", () => ({
  useTheme: () => ({ resolvedTheme: "light", setTheme: vi.fn() }),
}));

vi.mock("@marsidev/react-turnstile", () => ({
  Turnstile: () => <div data-testid="lazy-turnstile">Turnstile</div>,
}));

const mockToastInfo = vi.fn();
const mockToastError = vi.fn();
const mockToastSuccess = vi.fn();
vi.mock("sonner", () => ({
  toast: {
    info: (...args: unknown[]) => mockToastInfo(...args),
    error: (...args: unknown[]) => mockToastError(...args),
    success: (...args: unknown[]) => mockToastSuccess(...args),
  },
}));

const mockListDocuments = vi.fn();
vi.mock("@/lib/api/endpoints/documents", () => ({
  listDocuments: (...args: unknown[]) => mockListDocuments(...args),
}));

const mockListConversations = vi.fn();
const mockCreateConversation = vi.fn();
const mockUpdateConversation = vi.fn();
const mockListConversationMessages = vi.fn();
const mockStreamChatQuery = vi.fn();
const mockStopMessage = vi.fn();

vi.mock("@/lib/api/endpoints/chat", () => ({
  listConversations: (...args: unknown[]) => mockListConversations(...args),
  createConversation: (...args: unknown[]) => mockCreateConversation(...args),
  updateConversation: (...args: unknown[]) => mockUpdateConversation(...args),
  listConversationMessages: (...args: unknown[]) => mockListConversationMessages(...args),
  streamChatQuery: (...args: unknown[]) => mockStreamChatQuery(...args),
  stopMessage: (...args: unknown[]) => mockStopMessage(...args),
  exportMessage: vi.fn(),
  exportConversation: vi.fn(),
}));

const mockGetDemoOverview = vi.fn();
vi.mock("@/lib/api/endpoints/demo", () => ({
  getDemoOverview: (...args: unknown[]) => mockGetDemoOverview(...args),
}));

const WS_ID = "11111111-1111-4111-8111-111111111111";
const CONV_ID = "22222222-2222-4222-8222-222222222222";
const CONV_2_ID = "22222222-2222-4222-8222-999999999999";
const MSG_ID = "33333333-3333-4333-8333-333333333333";
const DOC_ID = "44444444-4444-4444-8444-444444444444";

let mockShellWorkspace = {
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
let mockShellConversationId: string | null = null;
const mockSelectConversation = vi.fn((id: string | null) => {
  mockShellConversationId = id;
});

vi.mock("@/components/layout/workbench-context", () => ({
  useWorkbenchShell: () => ({
    state: {
      activeWorkspace: mockShellWorkspace,
      activeWorkspaceId: mockShellWorkspace.id,
      activeConversationId: mockShellConversationId,
      workspaces: [mockShellWorkspace],
      isWorkspacesLoading: false,
      isWorkspacesError: false,
      workspacesError: null,
      me: {
        session_id: "sess-1",
        is_anonymous: true,
        auth_transport: "cookie",
        turnstile_mode: "optional",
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
      selectConversation: mockSelectConversation,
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
      demoWorkspace: mockShellWorkspace.is_demo ? mockShellWorkspace : null,
      isDemoActive: mockShellWorkspace.is_demo,
    },
  }),
}));

function makeReadyDoc(id = DOC_ID, filename = "SME_Policy_2023.pdf"): DocumentItem {
  return {
    id,
    workspace_id: WS_ID,
    filename,
    sanitized_filename: filename,
    mime_type: "application/pdf",
    doc_type: "digital",
    page_count: 5,
    size_bytes: 2048,
    content_sha256: `sha-${id}`,
    status: "ready",
    tags: ["2025"],
    document_date: "2025-01-01",
    document_year: 2025,
    date_source: "auto",
    version_group_id: null,
    version_label: null,
    supersedes_document_ids: [],
    has_low_ocr_pages: false,
    ready_pages: 5,
    failed_pages: 0,
    pending_vision_pages: 0,
    created_at: "2026-12-25T00:00:00Z",
    updated_at: "2026-12-25T00:00:00Z",
  };
}

function renderWorkbench(props?: {
  renderInspector?: (slot: {
    open: boolean;
    tab: "source" | "trace";
    activeTraceMessageId: string | null;
    isTraceStreaming: boolean;
  }) => React.ReactNode;
}) {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false, gcTime: 0 },
      mutations: { retry: false },
    },
  });

  return render(
    <QueryClientProvider client={queryClient}>
      <ChatWorkbench turnstileSiteKey="site-key-123" renderInspector={props?.renderInspector} />
    </QueryClientProvider>,
  );
}

describe("ChatWorkbench (Screen 2A)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockSearchParams = new URLSearchParams();
    mockShellConversationId = null;
    mockShellWorkspace = {
      id: WS_ID,
      name: "Banking Demo",
      description: null,
      is_demo: true,
      embedding_profile_id: "emb-1",
      reindex_required: false,
      document_count: 1,
      ready_document_count: 1,
      created_at: "2026-12-25T00:00:00Z",
      updated_at: "2026-12-25T00:00:00Z",
    };
    useUiStore.getState().resetUi();

    mockListDocuments.mockResolvedValue({
      items: [makeReadyDoc()],
      total: 1,
      page: 1,
      page_size: 100,
      has_more: false,
      facets: { status: { ready: 1 }, doc_type: { digital: 1 }, tags: { "2025": 1 } },
    });
    mockCreateConversation.mockResolvedValue({
      id: CONV_ID,
      workspace_id: WS_ID,
      title: "New conversation",
      title_source: "auto",
      scope_mode: "all",
      scope_document_ids: [],
      scope_tags: [],
      created_at: "2026-12-25T00:00:00Z",
      updated_at: "2026-12-25T00:00:00Z",
    });
    mockListConversationMessages.mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 50,
      has_more: false,
    });
    mockStopMessage.mockResolvedValue({ message_id: MSG_ID, status: "stopped" });
  });

  afterEach(() => {
    vi.useRealTimers();
    cleanup();
  });

  it("renders empty workspace card with /documents link and fires 0 query requests even if ?starter= is set", async () => {
    mockSearchParams = new URLSearchParams(`workspace=${WS_ID}&starter=multi_doc_conflict`);
    mockShellWorkspace = { ...mockShellWorkspace, document_count: 0, ready_document_count: 0 };
    mockListDocuments.mockResolvedValueOnce({
      items: [],
      total: 0,
      page: 1,
      page_size: 100,
      has_more: false,
      facets: { status: {}, doc_type: {}, tags: {} },
    });

    renderWorkbench();

    await waitFor(() => {
      expect(
        screen.getByText("Upload at least one document to start querying."),
      ).toBeInTheDocument();
    });
    expect(screen.getByRole("link", { name: /Go to Document Library/i })).toHaveAttribute(
      "href",
      `/documents?workspace=${WS_ID}`,
    );
    expect(mockCreateConversation).not.toHaveBeenCalled();
    expect(mockStreamChatQuery).not.toHaveBeenCalled();
  });

  it("auto-triggers starter prompt handoff, streams citation/trace/failover_toast, strips ?starter=, and wires Inspector slot", async () => {
    mockSearchParams = new URLSearchParams(`workspace=${WS_ID}&starter=multi_doc_conflict`);
    useUiStore.getState().setPendingStarterPrompt({
      workspaceId: WS_ID,
      starterId: "multi_doc_conflict",
      promptText: "How did BRPD-14 change the 2023 rule?",
      badgeType: "Multi-Doc Cross-Check & Conflict",
      isCached: true,
    });

    mockStreamChatQuery.mockImplementationOnce(
      async (
        _convId: string,
        _payload: unknown,
        options: { onEvent: (ev: ChatStreamEvent) => void },
      ) => {
        options.onEvent({
          event: "meta",
          data: {
            message_id: MSG_ID,
            conversation_id: CONV_ID,
            pipeline_mode: "provena",
            is_cached_demo: true,
            auto_title: "BRPD-14 rule change",
          },
        });
        options.onEvent({
          event: "trace_step",
          data: {
            step_order: 1,
            step_type: "search_hop",
            label: "Search SME policy",
            referenced_files: ["SME_Policy_2023.pdf"],
            retrieved_count: 5,
            kept_count: 3,
            duration_ms: 120,
            status: "ok",
            summary: { note: "Found rate clause." },
          },
        });
        options.onEvent({
          event: "failover_toast",
          data: {
            from_provider: "gemini",
            to_provider: "openrouter",
            reason_code: "rate_limited",
            message: "Switched to backup provider due to rate limit.",
          },
        });
        options.onEvent({
          event: "citation",
          data: {
            citation_key: "c1",
            document_id: DOC_ID,
            document_filename: "SME_Policy_2023.pdf",
            primary_page: 4,
            page_numbers: [4],
            section_heading: "Rates",
            excerpt: "Rate changed to 10.5%.",
            low_ocr_confidence: false,
          },
        });
        options.onEvent({
          event: "token",
          data: { delta: "Updated cap is 10.5% [[c1]] [[c99]]." },
        });
        options.onEvent({
          event: "done",
          data: {
            message_id: MSG_ID,
            confidence: "high",
            cross_checked_doc_count: 2,
            conflict_status: "update_detected",
            conflict_summary: { summary: "Rate moved from 9% to 10.5%." },
            abstained: false,
            provider_id: "openrouter",
            model_id: "mock-model",
            latency_ms: 1450,
            input_tokens: 400,
            output_tokens: 100,
            estimated_cost_usd: 0,
            citations: [
              {
                citation_key: "c1",
                document_id: DOC_ID,
                document_filename: "SME_Policy_2023.pdf",
                primary_page: 4,
                page_numbers: [4],
                section_heading: "Rates",
                excerpt: "Rate changed to 10.5%.",
                low_ocr_confidence: false,
              },
            ],
            is_cached_demo: true,
          },
        });
      },
    );

    renderWorkbench({
      renderInspector: (slot) => (
        <div
          data-testid="inspector-slot"
          data-open={String(slot.open)}
          data-tab={slot.tab}
          data-trace-msg={slot.activeTraceMessageId ?? ""}
        />
      ),
    });

    await waitFor(() => {
      expect(mockStreamChatQuery).toHaveBeenCalledWith(
        CONV_ID,
        expect.objectContaining({
          prompt: "How did BRPD-14 change the 2023 rule?",
          starter_prompt_id: "multi_doc_conflict",
        }),
        expect.any(Object),
      );
    });

    expect(mockReplace).toHaveBeenCalledWith(`/chat?workspace=${WS_ID}`);
    expect(mockToastInfo).toHaveBeenCalledWith(
      expect.stringContaining("Switched to backup provider"),
      expect.any(Object),
    );
    expect(await screen.findByText(/Updated cap is 10\.5%/)).toBeInTheDocument();
    expect(screen.queryByText("[[c99]]")).toBeNull();
    expect(useUiStore.getState().streamingTraceSteps).toHaveLength(1);

    fireEvent.click(screen.getByRole("button", { name: /SME_Policy_2023\.pdf, page 4/i }));
    expect(screen.getByTestId("inspector-slot")).toHaveAttribute("data-open", "true");
    expect(screen.getByTestId("inspector-slot")).toHaveAttribute("data-tab", "source");

    fireEvent.click(screen.getByRole("button", { name: /View Trace/i }));
    expect(screen.getByTestId("inspector-slot")).toHaveAttribute("data-tab", "trace");
    expect(screen.getByTestId("inspector-slot")).toHaveAttribute("data-trace-msg", MSG_ID);
  });

  it("aborts pre-meta Stop Generation without calling stopMessage, and calls stopMessage post-meta", async () => {
    let capturedSignal: AbortSignal | undefined;
    let triggerMeta: ((ev: ChatStreamEvent) => void) | null = null;

    mockStreamChatQuery.mockImplementationOnce(
      async (
        _convId: string,
        _payload: unknown,
        options: { signal?: AbortSignal; onEvent: (ev: ChatStreamEvent) => void },
      ) => {
        capturedSignal = options.signal;
        triggerMeta = options.onEvent;
        await new Promise<void>((resolve) => {
          options.signal?.addEventListener("abort", () => resolve(), { once: true });
        });
      },
    );

    renderWorkbench();
    await screen.findByRole("button", { name: /All Documents \(1\)/i });
    const input = await screen.findByRole("textbox", { name: /Ask a question/i });
    fireEvent.change(input, { target: { value: "First pre-meta question" } });
    fireEvent.click(screen.getByRole("button", { name: /Send/i }));

    const stopPreMeta = await screen.findByRole("button", { name: /Stop Generation/i });
    fireEvent.click(stopPreMeta);

    expect(capturedSignal?.aborted).toBe(true);
    expect(mockStopMessage).not.toHaveBeenCalled();

    // Second send receives `meta` before stopping -> invokes `stopMessage(MSG_ID)`.
    let secondSignal: AbortSignal | undefined;
    mockStreamChatQuery.mockImplementationOnce(
      async (
        _convId: string,
        _payload: unknown,
        options: { signal?: AbortSignal; onEvent: (ev: ChatStreamEvent) => void },
      ) => {
        secondSignal = options.signal;
        triggerMeta = options.onEvent;
        options.onEvent({
          event: "meta",
          data: {
            message_id: MSG_ID,
            conversation_id: CONV_ID,
            pipeline_mode: "provena",
            is_cached_demo: false,
          },
        });
        await new Promise<void>((resolve) => {
          options.signal?.addEventListener("abort", () => resolve(), { once: true });
        });
      },
    );

    fireEvent.change(input, { target: { value: "Second post-meta question" } });
    fireEvent.click(screen.getByRole("button", { name: /Send/i }));

    const stopPostMeta = await screen.findByRole("button", { name: /Stop Generation/i });
    expect(triggerMeta).not.toBeNull();
    fireEvent.click(stopPostMeta);

    await waitFor(() => {
      expect(secondSignal?.aborted).toBe(true);
      expect(mockStopMessage).toHaveBeenCalledWith(MSG_ID);
    });
  });

  it("aborts active stream and clears stale trace steps when conversation switches externally", async () => {
    let activeSignal: AbortSignal | undefined;
    mockStreamChatQuery.mockImplementationOnce(
      async (
        _convId: string,
        _payload: unknown,
        options: { signal?: AbortSignal; onEvent: (ev: ChatStreamEvent) => void },
      ) => {
        activeSignal = options.signal;
        options.onEvent({
          event: "meta",
          data: {
            message_id: MSG_ID,
            conversation_id: CONV_ID,
            pipeline_mode: "provena",
            is_cached_demo: false,
          },
        });
        options.onEvent({
          event: "trace_step",
          data: {
            step_order: 1,
            step_type: "classify",
            label: "Classify",
            referenced_files: [],
            retrieved_count: 0,
            kept_count: 0,
            duration_ms: 15,
            status: "ok",
            summary: {},
          },
        });
        await new Promise<void>((resolve) => {
          options.signal?.addEventListener("abort", () => resolve(), { once: true });
        });
      },
    );

    const { rerender } = renderWorkbench();
    await screen.findByRole("button", { name: /All Documents \(1\)/i });
    const input = await screen.findByRole("textbox", { name: /Ask a question/i });
    fireEvent.change(input, { target: { value: "Stream question" } });
    fireEvent.click(screen.getByRole("button", { name: /Send/i }));

    await waitFor(() => {
      expect(useUiStore.getState().streamingTraceSteps).toHaveLength(1);
    });
    expect(activeSignal?.aborted).toBe(false);

    // External switch to another thread aborts stream & clears trace steps.
    mockShellConversationId = CONV_2_ID;
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    rerender(
      <QueryClientProvider client={queryClient}>
        <ChatWorkbench turnstileSiteKey="site-key-123" />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(activeSignal?.aborted).toBe(true);
      expect(useUiStore.getState().streamingTraceSteps).toHaveLength(0);
    });
  });

  it("renders Retry-After countdown banner that clears its interval cleanly at 0, plus REINDEX_REQUIRED and TURNSTILE_REQUIRED", async () => {
    vi.useFakeTimers();

    mockStreamChatQuery.mockRejectedValueOnce(
      new ApiError({
        code: "ALL_PROVIDERS_RATE_LIMITED",
        status: 429,
        retryAfterSeconds: 2,
      }),
    );

    mockShellWorkspace = { ...mockShellWorkspace, reindex_required: true };
    renderWorkbench();

    await act(async () => {
      await vi.runOnlyPendingTimersAsync();
    });
    expect(screen.getByRole("link", { name: /Open Provider Settings/i })).toHaveAttribute(
      "href",
      `/settings?workspace=${WS_ID}`,
    );

    const input = screen.getByRole("textbox", { name: /Ask a question/i });
    fireEvent.change(input, { target: { value: "Trigger rate limit" } });
    fireEvent.click(screen.getByRole("button", { name: /Send/i }));

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
    });

    const rateBanner = document.querySelector('[data-slot="rate-limit-banner"]') as HTMLElement;
    expect(rateBanner).toBeTruthy();

    const hasParagraphText = (pattern: RegExp) => (_: string, node: Element | null) =>
      node?.tagName === "P" && pattern.test(node.textContent ?? "");

    expect(within(rateBanner).getByText(hasParagraphText(/Retry in 2s/i))).toBeInTheDocument();

    await act(async () => {
      vi.advanceTimersByTime(1000);
    });
    expect(within(rateBanner).getByText(hasParagraphText(/Retry in 1s/i))).toBeInTheDocument();

    await act(async () => {
      vi.advanceTimersByTime(1000);
    });
    expect(
      within(rateBanner).getByText(hasParagraphText(/You can retry now/i)),
    ).toBeInTheDocument();
    expect(vi.getTimerCount()).toBe(0);

    // TURNSTILE_REQUIRED mounts lazy TurnstileGate inside Composer.
    mockStreamChatQuery.mockRejectedValueOnce(
      new ApiError({
        code: "TURNSTILE_REQUIRED",
        status: 403,
      }),
    );
    fireEvent.change(input, { target: { value: "Uncached custom demo query" } });
    fireEvent.click(screen.getByRole("button", { name: /Send/i }));

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(screen.getByRole("region", { name: "Bot verification" })).toBeInTheDocument();
  });
});
