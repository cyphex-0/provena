import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ChatHistoryList } from "@/components/layout/chat-history-list";
import { WorkbenchShellProvider } from "@/components/layout/workbench-context";
import { TooltipProvider } from "@/components/ui/tooltip";
import type { ConversationResponse } from "@/lib/api/endpoints/chat";
import { ApiError } from "@/lib/api/errors";
import { resetFrontendEnvCache } from "@/lib/schemas/env";
import { resetAuthStoreForTests } from "@/lib/state/auth-store";
import { useUiStore } from "@/lib/state/ui-store";

const mockPush = vi.fn();
const mockReplace = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mockPush, replace: mockReplace }),
  usePathname: () => "/chat",
  useSearchParams: () => new URLSearchParams(),
}));

const mockBootstrapSession = vi.fn();
const mockGetMe = vi.fn();
const mockListWorkspaces = vi.fn();
const mockListConversations = vi.fn();
const mockUpdateConversation = vi.fn();
const mockDeleteConversation = vi.fn();
const mockCreateConversation = vi.fn();

vi.mock("@/lib/api/endpoints/auth", () => ({
  bootstrapSession: (...args: unknown[]) => mockBootstrapSession(...args),
  getMe: (...args: unknown[]) => mockGetMe(...args),
  logoutAccount: vi.fn(),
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
  createConversation: (...args: unknown[]) => mockCreateConversation(...args),
  updateConversation: (...args: unknown[]) => mockUpdateConversation(...args),
  deleteConversation: (...args: unknown[]) => mockDeleteConversation(...args),
}));

const sampleConv: ConversationResponse = {
  id: "conv-1",
  workspace_id: "ws-1",
  title: "BRPD-14 rate comparison",
  title_source: "auto",
  scope_mode: "all",
  scope_document_ids: [],
  scope_tags: [],
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

function renderHistory() {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false, gcTime: 0 },
      mutations: { retry: false },
    },
  });

  return render(
    <QueryClientProvider client={queryClient}>
      <TooltipProvider delayDuration={0}>
        <WorkbenchShellProvider>
          <ChatHistoryList />
        </WorkbenchShellProvider>
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.stubEnv("NEXT_PUBLIC_AUTH_TRANSPORT", "cookie");
  resetFrontendEnvCache();
  resetAuthStoreForTests();
  useUiStore.getState().resetUi();

  mockPush.mockReset();
  mockReplace.mockReset();
  mockBootstrapSession.mockReset();
  mockGetMe.mockReset();
  mockListWorkspaces.mockReset();
  mockListConversations.mockReset();
  mockUpdateConversation.mockReset();
  mockDeleteConversation.mockReset();
  mockCreateConversation.mockReset();

  mockBootstrapSession.mockResolvedValue({
    session_id: "sess-chat",
    is_anonymous: true,
    user_id: null,
    email: null,
    auth_transport: "cookie",
    session_token: null,
  });
  mockGetMe.mockResolvedValue({
    session_id: "sess-chat",
    is_anonymous: true,
    user_id: null,
    email: null,
    auth_transport: "cookie",
    turnstile_mode: "off",
    upload_strategy: "direct_backend",
    privacy_notices: [],
  });
  mockListWorkspaces.mockResolvedValue({
    items: [
      {
        id: "ws-1",
        name: "Demo Workspace",
        description: null,
        is_demo: true,
        embedding_profile_id: null,
        reindex_required: false,
        document_count: 4,
        ready_document_count: 4,
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      },
    ],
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
});

describe("ChatHistoryList", () => {
  it("renders loading skeleton while conversations fetch is pending", async () => {
    mockListConversations.mockImplementationOnce(() => new Promise(() => {}));
    renderHistory();

    expect(
      await screen.findByRole("status", { name: "Loading conversations" }),
    ).toBeInTheDocument();
  });

  it("renders explicit empty state when workspace has no threads", async () => {
    mockListConversations.mockResolvedValueOnce({
      items: [],
      total: 0,
      page: 1,
      page_size: 50,
      has_more: false,
    });
    renderHistory();

    expect(await screen.findByText("No conversations yet")).toBeInTheDocument();
  });

  it("renders error state and retries cleanly when Retry is clicked", async () => {
    mockListConversations
      .mockRejectedValueOnce(new ApiError({ code: "INTERNAL_ERROR", status: 500 }))
      .mockResolvedValueOnce({
        items: [sampleConv],
        total: 1,
        page: 1,
        page_size: 50,
        has_more: false,
      });

    renderHistory();

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("unexpected server error");

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("BRPD-14 rate comparison")).toBeInTheDocument();
    expect(mockListConversations).toHaveBeenCalledTimes(2);
  });

  it("supports inline rename via Enter save and Esc cancel, plus DEMO_READ_ONLY error handling", async () => {
    mockListConversations.mockResolvedValue({
      items: [sampleConv],
      total: 1,
      page: 1,
      page_size: 50,
      has_more: false,
    });
    mockUpdateConversation
      .mockRejectedValueOnce(new ApiError({ code: "DEMO_READ_ONLY", status: 403 }))
      .mockResolvedValueOnce({ ...sampleConv, title: "Updated Title" });

    renderHistory();
    expect(await screen.findByText("BRPD-14 rate comparison")).toBeInTheDocument();

    fireEvent.click(
      screen.getByRole("button", { name: "Rename conversation BRPD-14 rate comparison" }),
    );
    const cancelInput = screen.getByRole("textbox", {
      name: "Rename conversation BRPD-14 rate comparison",
    });
    fireEvent.change(cancelInput, { target: { value: "Canceled" } });
    fireEvent.keyDown(cancelInput, { key: "Escape" });
    expect(mockUpdateConversation).not.toHaveBeenCalled();

    fireEvent.click(
      screen.getByRole("button", { name: "Rename conversation BRPD-14 rate comparison" }),
    );
    const input = screen.getByRole("textbox", {
      name: "Rename conversation BRPD-14 rate comparison",
    });
    fireEvent.change(input, { target: { value: "Attempted" } });
    fireEvent.keyDown(input, { key: "Enter" });

    expect(await screen.findByRole("alert")).toHaveTextContent("Demo Workspace is read-only");

    fireEvent.change(input, { target: { value: "Updated Title" } });
    fireEvent.keyDown(input, { key: "Enter" });

    await waitFor(() => {
      expect(mockUpdateConversation).toHaveBeenLastCalledWith("conv-1", { title: "Updated Title" });
    });
  });

  it("opens delete AlertDialog and deletes conversation after confirmation", async () => {
    mockListConversations.mockResolvedValue({
      items: [sampleConv],
      total: 1,
      page: 1,
      page_size: 50,
      has_more: false,
    });
    mockDeleteConversation.mockResolvedValueOnce({
      deleted: true,
      conversation_id: "conv-1",
    });
    useUiStore.getState().setActiveConversationId("conv-1");

    renderHistory();
    expect(await screen.findByText("BRPD-14 rate comparison")).toBeInTheDocument();

    fireEvent.click(
      screen.getByRole("button", { name: "Delete conversation BRPD-14 rate comparison" }),
    );
    expect(await screen.findByRole("alertdialog")).toHaveTextContent("BRPD-14 rate comparison");

    fireEvent.click(screen.getByRole("button", { name: "Delete Conversation" }));

    await waitFor(() => {
      expect(mockDeleteConversation).toHaveBeenCalledWith("conv-1");
      expect(useUiStore.getState().activeConversationId).toBeNull();
    });
  });
});
