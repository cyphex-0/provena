import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { WorkbenchShell } from "@/components/layout/workbench-shell";
import { TooltipProvider } from "@/components/ui/tooltip";
import { resetFrontendEnvCache } from "@/lib/schemas/env";
import {
  authStore,
  BEARER_SESSION_STORAGE_KEY,
  resetAuthStoreForTests,
  setAuthTransportHooks,
  subscribeSessionReset,
} from "@/lib/state/auth-store";
import { useUiStore } from "@/lib/state/ui-store";

const mockPush = vi.fn();
const mockReplace = vi.fn();
let mockPathname = "/chat";
let mockSearchParams = new URLSearchParams();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mockPush, replace: mockReplace }),
  usePathname: () => mockPathname,
  useSearchParams: () => mockSearchParams,
}));

vi.mock("next-themes", () => ({
  useTheme: () => ({ resolvedTheme: "light", setTheme: vi.fn() }),
}));

const mockBootstrapSession = vi.fn();
const mockGetMe = vi.fn();
const mockLogoutAccount = vi.fn();
const mockListWorkspaces = vi.fn();
const mockListConversations = vi.fn();

vi.mock("@/lib/api/endpoints/auth", () => ({
  bootstrapSession: (...args: unknown[]) => mockBootstrapSession(...args),
  getMe: (...args: unknown[]) => mockGetMe(...args),
  logoutAccount: (...args: unknown[]) => mockLogoutAccount(...args),
  registerAccount: vi.fn(),
  loginAccount: vi.fn(),
}));

vi.mock("@/lib/api/endpoints/workspaces", () => ({
  listWorkspaces: (...args: unknown[]) => mockListWorkspaces(...args),
  createWorkspace: vi.fn(),
  updateWorkspace: vi.fn(),
  deleteWorkspace: vi.fn(),
}));

vi.mock("@/lib/api/endpoints/chat", () => ({
  listConversations: (...args: unknown[]) => mockListConversations(...args),
  createConversation: vi.fn(),
  updateConversation: vi.fn(),
  deleteConversation: vi.fn(),
}));

const demoWorkspace = {
  id: "11111111-1111-4111-8111-111111111111",
  name: "Demo Corpus",
  description: "Read-only sample documents",
  is_demo: true,
  embedding_profile_id: null,
  reindex_required: false,
  document_count: 4,
  ready_document_count: 4,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

function renderShell(ui?: React.ReactNode) {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false, gcTime: 0 },
      mutations: { retry: false },
    },
  });

  return render(
    <QueryClientProvider client={queryClient}>
      <TooltipProvider delayDuration={0}>
        <WorkbenchShell>
          {ui ?? (
            <div className="p-4">
              <input aria-label="Prompt input" />
              <textarea aria-label="Notes area" />
              <select aria-label="Filter select">
                <option value="all">All</option>
              </select>
              <div contentEditable="true" suppressContentEditableWarning aria-label="Rich editor">
                <span data-testid="nested-editable">Editable text</span>
              </div>
            </div>
          )}
        </WorkbenchShell>
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.stubEnv("NEXT_PUBLIC_AUTH_TRANSPORT", "bearer");
  resetFrontendEnvCache();
  window.localStorage.clear();
  resetAuthStoreForTests();
  useUiStore.getState().resetUi();

  mockPathname = "/chat";
  mockSearchParams = new URLSearchParams();
  mockPush.mockReset();
  mockReplace.mockReset();
  mockBootstrapSession.mockReset();
  mockGetMe.mockReset();
  mockLogoutAccount.mockReset();
  mockListWorkspaces.mockReset();
  mockListConversations.mockReset();

  mockBootstrapSession.mockResolvedValue({
    session_id: "sess-1",
    is_anonymous: true,
    user_id: null,
    email: null,
    auth_transport: "bearer",
    session_token: "tok-initial-123",
  });
  mockGetMe.mockResolvedValue({
    session_id: "sess-1",
    is_anonymous: true,
    user_id: null,
    email: null,
    auth_transport: "bearer",
    turnstile_mode: "off",
    upload_strategy: "direct_backend",
    privacy_notices: ["Free-tier providers may retain prompts for monitoring."],
  });
  mockListWorkspaces.mockResolvedValue({ items: [demoWorkspace] });
  mockListConversations.mockResolvedValue({
    items: [],
    total: 0,
    page: 1,
    page_size: 50,
    has_more: false,
  });

  setAuthTransportHooks({
    logout: () => mockLogoutAccount(),
  });

  if (typeof globalThis.ResizeObserver === "undefined") {
    globalThis.ResizeObserver = class {
      observe() {}
      unobserve() {}
      disconnect() {}
    };
  }
});

afterEach(() => {
  cleanup();
  vi.unstubAllEnvs();
  resetFrontendEnvCache();
  Object.defineProperty(window.navigator, "onLine", {
    configurable: true,
    value: true,
  });
});

describe("WorkbenchShell", () => {
  it("toggles desktop sidebar with Cmd/Ctrl + B and ignores editable targets", async () => {
    renderShell();

    const sidebar = await screen.findByLabelText("Workspace sidebar");
    expect(sidebar).toHaveAttribute("data-collapsed", "false");

    fireEvent.keyDown(window, { key: "b", ctrlKey: true });
    expect(sidebar).toHaveAttribute("data-collapsed", "true");

    fireEvent.keyDown(window, { key: "b", metaKey: true });
    expect(sidebar).toHaveAttribute("data-collapsed", "false");

    const input = screen.getByLabelText("Prompt input");
    const textarea = screen.getByLabelText("Notes area");
    const select = screen.getByLabelText("Filter select");
    const nestedEditable = screen.getByTestId("nested-editable");

    for (const target of [input, textarea, select, nestedEditable]) {
      fireEvent.keyDown(target, { key: "b", ctrlKey: true });
      fireEvent.keyDown(target, { key: "B", metaKey: true });
      expect(sidebar).toHaveAttribute("data-collapsed", "false");
    }
  });

  it("marks active primary navigation tab including nested document inspector route", async () => {
    mockPathname = "/documents/doc-abc-123";
    renderShell();

    await waitFor(() => expect(mockListWorkspaces).toHaveBeenCalled());

    expect(screen.getByRole("link", { name: "Document Library" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(screen.getByRole("link", { name: "Chat Workbench" })).not.toHaveAttribute(
      "aria-current",
    );
    expect(screen.getByRole("link", { name: "Eval Dashboard" })).not.toHaveAttribute(
      "aria-current",
    );
    expect(screen.getByRole("link", { name: "Provider Settings" })).not.toHaveAttribute(
      "aria-current",
    );
  });

  it("opens and closes the accessible MobileNav Sheet drawer cleanly", async () => {
    renderShell();

    const openBtn = await screen.findByRole("button", { name: "Open navigation menu" });
    fireEvent.click(openBtn);

    const dialog = await screen.findByRole("dialog");
    expect(dialog).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: "Chat Workbench" }).length).toBeGreaterThanOrEqual(
      1,
    );
    expect(screen.getByRole("button", { name: "Close navigation menu" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Close navigation menu" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
  });

  it("runs Reset / Clear Session and wipes token even when logout rejects", async () => {
    let rejectLogout!: (err: Error) => void;
    mockLogoutAccount.mockImplementationOnce(
      () =>
        new Promise((_resolve, reject) => {
          rejectLogout = reject;
        }),
    );

    const observedResetStorageValues: Array<string | null> = [];
    const unsubscribe = subscribeSessionReset((reason) => {
      if (reason === "clear_session") {
        observedResetStorageValues.push(window.localStorage.getItem(BEARER_SESSION_STORAGE_KEY));
      }
    });

    mockBootstrapSession
      .mockResolvedValueOnce({
        session_id: "sess-1",
        is_anonymous: true,
        user_id: null,
        email: null,
        auth_transport: "bearer",
        session_token: "tok-initial-123",
      })
      .mockResolvedValueOnce({
        session_id: "sess-2",
        is_anonymous: true,
        user_id: null,
        email: null,
        auth_transport: "bearer",
        session_token: "tok-fresh-456",
      });

    renderShell();
    await waitFor(() => {
      expect(authStore.getState().token).toBe("tok-initial-123");
      expect(window.localStorage.getItem(BEARER_SESSION_STORAGE_KEY)).toContain("tok-initial-123");
    });

    const resetBtn = screen.getByRole("button", { name: "Reset / Clear Session" });
    fireEvent.click(resetBtn);
    expect(resetBtn).toBeDisabled();

    await act(async () => {
      rejectLogout(new TypeError("Failed to fetch"));
    });

    await waitFor(() => {
      expect(mockLogoutAccount).toHaveBeenCalledTimes(1);
      expect(observedResetStorageValues).toEqual([null]);
      expect(authStore.getState().token).toBe("tok-fresh-456");
      expect(resetBtn).not.toBeDisabled();
    });

    unsubscribe();
  });

  it("does not loop bootstrap requests after Reset / Clear Session while offline", async () => {
    mockLogoutAccount.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    renderShell();

    await waitFor(() => {
      expect(mockBootstrapSession).toHaveBeenCalledTimes(1);
    });

    Object.defineProperty(window.navigator, "onLine", {
      configurable: true,
      value: false,
    });
    act(() => {
      window.dispatchEvent(new Event("offline"));
    });

    fireEvent.click(screen.getByRole("button", { name: "Reset / Clear Session" }));

    await waitFor(() => {
      expect(window.localStorage.getItem(BEARER_SESSION_STORAGE_KEY)).toBeNull();
      expect(screen.getByText(/you appear to be offline/i)).toBeInTheDocument();
    });

    expect(mockBootstrapSession).toHaveBeenCalledTimes(1);
  });
});
