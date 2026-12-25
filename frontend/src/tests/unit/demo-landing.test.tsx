import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { DemoLanding } from "@/components/demo/demo-landing";
import { TurnstileGate, TurnstileNotice } from "@/components/demo/turnstile-gate";
import type { DemoOverviewResponse } from "@/lib/api/endpoints/demo";
import { ApiError } from "@/lib/api/errors";
import { resetFrontendEnvCache } from "@/lib/schemas/env";
import { authStore, resetAuthStoreForTests } from "@/lib/state/auth-store";
import { useUiStore } from "@/lib/state/ui-store";

const mockPush = vi.fn();
const mockReplace = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mockPush, replace: mockReplace }),
  usePathname: () => "/",
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock("next-themes", () => ({
  useTheme: () => ({ resolvedTheme: "light", setTheme: vi.fn() }),
}));

const mockGetDemoOverview = vi.fn();
const mockBootstrapSession = vi.fn();
const mockCreateWorkspace = vi.fn();

vi.mock("@/lib/api/endpoints/demo", () => ({
  getDemoOverview: (...args: unknown[]) => mockGetDemoOverview(...args),
}));

vi.mock("@/lib/api/endpoints/auth", () => ({
  bootstrapSession: (...args: unknown[]) => mockBootstrapSession(...args),
}));

vi.mock("@/lib/api/endpoints/workspaces", () => ({
  createWorkspace: (...args: unknown[]) => mockCreateWorkspace(...args),
}));

const DEMO_WORKSPACE_ID = "11111111-1111-4111-8111-111111111111";
const NEW_WORKSPACE_ID = "22222222-2222-4222-8222-222222222222";

const BASE_STARTERS: DemoOverviewResponse["starter_prompts"] = [
  {
    id: "exact_lookup_table",
    badge_type: "Exact Lookup & Table",
    title: "Micro, Small & Medium Rates (Annexure-B)",
    prompt: "What are the SME rates and late penalty under Annexure-B?",
    is_cached: true,
  },
  {
    id: "multi_doc_conflict",
    badge_type: "Multi-Doc Cross-Check & Conflict",
    title: "2023 Policy vs BRPD-14 (2025) Override",
    prompt: "How did BRPD-14 (2025) change the 2023 SME policy rules?",
    is_cached: true,
  },
  {
    id: "unanswerable_trap",
    badge_type: "Unanswerable Hallucination Trap",
    title: "Off-Corpus Offshore Crypto Loan Policy",
    prompt: "What is the LTV ratio for crypto mortgages under BRPD-99?",
    is_cached: false,
  },
];

function makeDocs(count: number): DemoOverviewResponse["documents"] {
  const pool: DemoOverviewResponse["documents"] = [
    {
      filename: "SME_Loan_Policy_2023.pdf",
      doc_type: "digital",
      document_year: 2023,
      page_count: 2,
    },
    {
      filename: "Annexure_B_Interest_Rates_2024.pdf",
      doc_type: "scanned",
      document_year: 2024,
      page_count: 2,
    },
    {
      filename: "BRPD_Circular_14_2025.pdf",
      doc_type: "digital",
      document_year: 2025,
      page_count: 1,
    },
    {
      filename: "BRPD_Notice_Bangla_2025_অতি_দীর্ঘ_ফাইলের_নাম_পরীক্ষা.pdf",
      doc_type: "mixed",
      document_year: 2025,
      page_count: 1,
    },
    {
      filename: "API_Postmortem_Undated.md",
      doc_type: "markdown",
      document_year: null,
      page_count: 4,
    },
  ];
  return pool.slice(0, count);
}

function makeDemoOverview(overrides?: Partial<DemoOverviewResponse>): DemoOverviewResponse {
  const documents = overrides?.documents ?? makeDocs(4);
  return {
    workspace_id: DEMO_WORKSPACE_ID,
    workspace_name: "Banking Compliance Demo",
    demo_corpus_hash: "abc123",
    document_count: documents.length,
    documents,
    starter_prompts: BASE_STARTERS,
    rate_limit_snapshot: {
      remaining_session: 12,
      remaining_global_daily: 240,
      resets_at: "2026-12-26T00:00:00Z",
    },
    turnstile_mode: "optional",
    privacy_notice: "Free-tier providers may log prompts for monitoring.",
    ...overrides,
  };
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function renderDemoLanding(props?: { slowRequestThresholdMs?: number }) {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false, retryDelay: 0, gcTime: 0 },
      mutations: { retry: false },
    },
  });

  return render(
    <QueryClientProvider client={queryClient}>
      <DemoLanding {...props} />
    </QueryClientProvider>,
  );
}

describe("DemoLanding (Screen 1)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.unstubAllEnvs();
    resetFrontendEnvCache();
    window.localStorage.clear();
    resetAuthStoreForTests();
    useUiStore.getState().resetUi();
  });

  afterEach(() => {
    vi.useRealTimers();
    cleanup();
  });

  it.each([3, 4, 5])(
    "renders dynamic document count and metadata accurately for %i docs",
    async (count) => {
      const docs = makeDocs(count);
      mockGetDemoOverview.mockResolvedValueOnce(makeDemoOverview({ documents: docs }));

      renderDemoLanding();

      const expectedLabel = `${count} docs`;
      await waitFor(() => {
        expect(screen.getByText(expectedLabel)).toBeInTheDocument();
      });

      const docList = screen.getByRole("list", { name: "Pre-loaded Demo documents" });
      const items = within(docList).getAllByRole("listitem");
      expect(items).toHaveLength(count);

      for (const doc of docs) {
        const nameEl = within(docList).getByText(doc.filename);
        expect(nameEl).toHaveAttribute("title", doc.filename);
        expect(nameEl).toHaveClass("truncate");
        expect(nameEl).toHaveClass("min-w-0");
      }

      expect(within(docList).getAllByText("1 page")).toHaveLength(count === 3 ? 1 : 2);
      expect(within(docList).getAllByText("2 pages")).toHaveLength(2);
      if (count === 5) {
        expect(within(docList).getByText("—")).toBeInTheDocument();
        expect(within(docList).getByText("Markdown")).toBeInTheDocument();
      }
    },
  );

  it("links starter prompts to /chat with ?workspace and ?starter and stores one-shot handoff state", async () => {
    mockGetDemoOverview.mockResolvedValueOnce(makeDemoOverview());

    renderDemoLanding();

    await waitFor(() => {
      expect(screen.getByText(BASE_STARTERS[0]!.title)).toBeInTheDocument();
    });

    for (const starter of BASE_STARTERS) {
      const link = screen.getByRole("link", { name: new RegExp(escapeRegExp(starter.title)) });
      expect(link).toHaveAttribute(
        "href",
        `/chat?workspace=${DEMO_WORKSPACE_ID}&starter=${starter.id}`,
      );

      fireEvent.click(link);
      expect(useUiStore.getState().activeWorkspaceId).toBe(DEMO_WORKSPACE_ID);
      expect(useUiStore.getState().activeConversationId).toBeNull();
      expect(useUiStore.getState().pendingStarterPrompt).toEqual({
        workspaceId: DEMO_WORKSPACE_ID,
        starterId: starter.id,
        promptText: starter.prompt,
        badgeType: starter.badge_type,
        isCached: starter.is_cached,
      });

      const consumed = useUiStore.getState().consumePendingStarterPrompt();
      expect(consumed?.starterId).toBe(starter.id);
      expect(consumed?.promptText).toBe(starter.prompt);
      expect(useUiStore.getState().consumePendingStarterPrompt()).toBeNull();
    }

    // Hero has no eyebrow/kicker preceding <h1>.
    const heading = screen.getByRole("heading", { level: 1 });
    expect(heading.parentElement?.firstElementChild).toBe(heading);
  });

  it("toggles Cached Snapshot vs Live Run badges accurately per starter prompt", async () => {
    mockGetDemoOverview.mockResolvedValueOnce(
      makeDemoOverview({
        starter_prompts: [
          { ...BASE_STARTERS[0]!, is_cached: true },
          { ...BASE_STARTERS[1]!, is_cached: false },
          { ...BASE_STARTERS[2]!, is_cached: false },
        ],
      }),
    );

    renderDemoLanding();

    await waitFor(() => {
      expect(screen.getAllByText("Cached Snapshot")).toHaveLength(1);
    });
    expect(screen.getAllByText("Live Run")).toHaveLength(2);
  });

  it("bootstraps session and syncs authStore BEFORE calling POST /workspaces in bearer mode", async () => {
    vi.stubEnv("NEXT_PUBLIC_AUTH_TRANSPORT", "bearer");
    resetFrontendEnvCache();
    resetAuthStoreForTests();

    mockGetDemoOverview.mockResolvedValueOnce(makeDemoOverview());

    const callOrder: string[] = [];
    let tokenDuringCreate: string | null = null;
    let resolveCreate: ((value: unknown) => void) | null = null;

    mockBootstrapSession.mockImplementationOnce(async () => {
      callOrder.push("bootstrapSession");
      return {
        session_id: "sess-1",
        is_anonymous: true,
        user_id: null,
        email: null,
        auth_transport: "bearer",
        session_token: "tok-bearer-xyz",
      };
    });

    mockCreateWorkspace.mockImplementationOnce((payload: unknown) => {
      callOrder.push(`createWorkspace:${JSON.stringify(payload)}`);
      tokenDuringCreate = authStore.getState().token;
      return new Promise((resolve) => {
        resolveCreate = resolve;
      });
    });

    renderDemoLanding();

    const cta = await screen.findByRole("button", { name: /Create Your Own Workspace/i });
    fireEvent.click(cta);
    fireEvent.click(cta); // Double-click guard

    await waitFor(() => {
      expect(mockCreateWorkspace).toHaveBeenCalledTimes(1);
    });
    expect(callOrder[0]).toBe("bootstrapSession");
    expect(callOrder[1]).toBe('createWorkspace:{"name":"My Workspace"}');
    expect(tokenDuringCreate).toBe("tok-bearer-xyz");
    expect(authStore.getState().user?.sessionId).toBe("sess-1");
    expect(screen.getByRole("button", { name: /Creating…/i })).toBeDisabled();

    await act(async () => {
      resolveCreate?.({
        id: NEW_WORKSPACE_ID,
        name: "My Workspace",
        description: null,
        is_demo: false,
        embedding_profile_id: null,
        reindex_required: false,
        document_count: 0,
        ready_document_count: 0,
        created_at: "2026-12-25T00:00:00Z",
        updated_at: "2026-12-25T00:00:00Z",
      });
    });

    await waitFor(() => {
      expect(mockPush).toHaveBeenCalledWith(`/documents?workspace=${NEW_WORKSPACE_ID}`);
    });
    expect(useUiStore.getState().activeWorkspaceId).toBe(NEW_WORKSPACE_ID);
  });

  it("shows an accessible error when workspace creation fails without crashing", async () => {
    mockGetDemoOverview.mockResolvedValueOnce(makeDemoOverview());
    mockBootstrapSession.mockResolvedValueOnce({
      session_id: "sess-2",
      is_anonymous: true,
      user_id: null,
      email: null,
      auth_transport: "cookie",
      session_token: null,
    });
    mockCreateWorkspace.mockRejectedValueOnce(
      new ApiError({ code: "INTERNAL_ERROR", status: 500 }),
    );

    renderDemoLanding();

    const cta = await screen.findByRole("button", { name: /Create Your Own Workspace/i });
    fireEvent.click(cta);

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(/An unexpected server error occurred/i);
    });
    expect(mockPush).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: /Create Your Own Workspace/i })).toBeEnabled();
  });

  it("renders Loading skeleton with cold-start wake-up hint and upgrades Open Workbench link once loaded", async () => {
    vi.useFakeTimers();
    let resolveDemo: ((value: DemoOverviewResponse) => void) | null = null;
    mockGetDemoOverview.mockImplementationOnce(
      () =>
        new Promise<DemoOverviewResponse>((resolve) => {
          resolveDemo = resolve;
        }),
    );

    renderDemoLanding({ slowRequestThresholdMs: 2000 });

    expect(screen.getByLabelText("Loading Demo Workspace")).toHaveAttribute("aria-busy", "true");
    expect(screen.getByRole("link", { name: "Open Workbench" })).toHaveAttribute("href", "/chat");

    await act(async () => {
      vi.advanceTimersByTime(2500);
    });

    expect(screen.getByRole("status")).toHaveTextContent(/Waking the Provena server/i);
    expect(screen.getByRole("status")).toHaveTextContent(/2s elapsed/i);

    vi.useRealTimers();
    await act(async () => {
      resolveDemo?.(makeDemoOverview());
    });

    await waitFor(() => {
      expect(screen.getByText("4 docs")).toBeInTheDocument();
    });
    expect(screen.getByRole("link", { name: "Open Workbench" })).toHaveAttribute(
      "href",
      `/chat?workspace=${DEMO_WORKSPACE_ID}`,
    );
  });

  it("renders Error state with Retry button that recovers to Active state and ignores invalid reset dates", async () => {
    mockGetDemoOverview
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockResolvedValueOnce(
        makeDemoOverview({
          rate_limit_snapshot: {
            remaining_session: null,
            remaining_global_daily: 180,
            resets_at: "not-a-valid-date",
          },
        }),
      );

    renderDemoLanding();

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(/Unable to load the Demo Workspace/i);
    });
    expect(screen.getByRole("link", { name: "Open Workbench" })).toHaveAttribute("href", "/chat");

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));

    await waitFor(() => {
      expect(screen.getByText("4 docs")).toBeInTheDocument();
    });
    expect(screen.getByText(/180 daily demo queries left/i)).toBeInTheDocument();
    expect(screen.queryByText(/Invalid Date/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Resets /i)).not.toBeInTheDocument();
  });

  it("never mounts Turnstile scripts on / and gates TurnstileGate strictly to optional + required", () => {
    const { rerender, container } = render(
      <>
        <TurnstileNotice mode="optional" />
        <TurnstileGate mode="off" required={true} />
        <TurnstileGate mode="optional" required={false} />
      </>,
    );

    expect(screen.getByText(/loads lazily only inside Chat/i)).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Bot verification" })).not.toBeInTheDocument();
    expect(container.querySelector("script")).toBeNull();

    rerender(<TurnstileGate mode="optional" siteKey="" required={true} />);
    expect(screen.getByRole("region", { name: "Bot verification" })).toHaveAttribute(
      "data-turnstile-state",
      "awaiting-widget",
    );
  });
});
