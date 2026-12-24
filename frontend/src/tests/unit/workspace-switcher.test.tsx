import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { WorkbenchShellProvider } from "@/components/layout/workbench-context";
import { WorkspaceSwitcher } from "@/components/layout/workspace-switcher";
import { TooltipProvider } from "@/components/ui/tooltip";
import type { WorkspaceSummary } from "@/lib/api/endpoints/workspaces";
import { resetFrontendEnvCache } from "@/lib/schemas/env";
import { resetAuthStoreForTests } from "@/lib/state/auth-store";
import { queryKeys } from "@/lib/state/query-keys";
import { useUiStore } from "@/lib/state/ui-store";

const mockPush = vi.fn();
const mockReplace = vi.fn();
let mockPathname = "/documents/doc-999";
let mockSearchParams = new URLSearchParams();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mockPush, replace: mockReplace }),
  usePathname: () => mockPathname,
  useSearchParams: () => mockSearchParams,
}));

const mockBootstrapSession = vi.fn();
const mockGetMe = vi.fn();
const mockListWorkspaces = vi.fn();
const mockCreateWorkspace = vi.fn();
const mockUpdateWorkspace = vi.fn();
const mockDeleteWorkspace = vi.fn();

vi.mock("@/lib/api/endpoints/auth", () => ({
  bootstrapSession: (...args: unknown[]) => mockBootstrapSession(...args),
  getMe: (...args: unknown[]) => mockGetMe(...args),
  logoutAccount: vi.fn(),
  registerAccount: vi.fn(),
  loginAccount: vi.fn(),
}));

vi.mock("@/lib/api/endpoints/workspaces", () => ({
  listWorkspaces: (...args: unknown[]) => mockListWorkspaces(...args),
  createWorkspace: (...args: unknown[]) => mockCreateWorkspace(...args),
  updateWorkspace: (...args: unknown[]) => mockUpdateWorkspace(...args),
  deleteWorkspace: (...args: unknown[]) => mockDeleteWorkspace(...args),
}));

const demoWs: WorkspaceSummary = {
  id: "11111111-1111-4111-8111-111111111111",
  name: "Demo Workspace",
  description: "Canonical read-only sample",
  is_demo: true,
  embedding_profile_id: null,
  reindex_required: false,
  document_count: 5,
  ready_document_count: 5,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

const userWsSingle: WorkspaceSummary = {
  id: "22222222-2222-4222-8222-222222222222",
  name: "Contract Review",
  description: null,
  is_demo: false,
  embedding_profile_id: null,
  reindex_required: false,
  document_count: 1,
  ready_document_count: 1,
  created_at: "2026-01-02T00:00:00Z",
  updated_at: "2026-01-02T00:00:00Z",
};

const userWsEmpty: WorkspaceSummary = {
  id: "33333333-3333-4333-8333-333333333333",
  name: "Scratchpad",
  description: null,
  is_demo: false,
  embedding_profile_id: null,
  reindex_required: false,
  document_count: 0,
  ready_document_count: 0,
  created_at: "2026-01-03T00:00:00Z",
  updated_at: "2026-01-03T00:00:00Z",
};

function renderSwitcher() {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false, gcTime: 0 },
      mutations: { retry: false },
    },
  });

  const view = render(
    <QueryClientProvider client={queryClient}>
      <TooltipProvider delayDuration={0}>
        <WorkbenchShellProvider>
          <WorkspaceSwitcher />
        </WorkbenchShellProvider>
      </TooltipProvider>
    </QueryClientProvider>,
  );

  return { ...view, queryClient };
}

beforeEach(() => {
  vi.stubEnv("NEXT_PUBLIC_AUTH_TRANSPORT", "cookie");
  resetFrontendEnvCache();
  resetAuthStoreForTests();
  useUiStore.getState().resetUi();

  mockPathname = "/documents/doc-999";
  mockSearchParams = new URLSearchParams();
  mockPush.mockReset();
  mockReplace.mockReset();
  mockBootstrapSession.mockReset();
  mockGetMe.mockReset();
  mockListWorkspaces.mockReset();
  mockCreateWorkspace.mockReset();
  mockUpdateWorkspace.mockReset();
  mockDeleteWorkspace.mockReset();

  mockBootstrapSession.mockResolvedValue({
    session_id: "sess-ws",
    is_anonymous: true,
    user_id: null,
    email: null,
    auth_transport: "cookie",
    session_token: null,
  });
  mockGetMe.mockResolvedValue({
    session_id: "sess-ws",
    is_anonymous: true,
    user_id: null,
    email: null,
    auth_transport: "cookie",
    turnstile_mode: "off",
    upload_strategy: "direct_backend",
    privacy_notices: [],
  });
  mockListWorkspaces.mockResolvedValue({ items: [demoWs, userWsSingle, userWsEmpty] });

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

describe("WorkspaceSwitcher", () => {
  it("renders dynamic doc counts and keeps Demo rename/delete controls disabled with tooltip", async () => {
    renderSwitcher();

    const trigger = await screen.findByRole("button", { name: /Demo Workspace/i });
    expect(trigger).toHaveTextContent("5 docs");
    expect(trigger).toHaveTextContent("Read-Only Sample");

    fireEvent.click(trigger);

    expect(await screen.findByText("1 doc")).toBeInTheDocument();
    expect(screen.getByText("0 docs")).toBeInTheDocument();

    const demoRename = screen.getByRole("button", { name: "Rename Demo Workspace (disabled)" });
    const demoDelete = screen.getByRole("button", { name: "Delete Demo Workspace (disabled)" });
    expect(demoRename).toBeDisabled();
    expect(demoDelete).toBeDisabled();

    const tooltipWrapper = demoDelete.parentElement;
    expect(tooltipWrapper).not.toBeNull();
    fireEvent.focus(tooltipWrapper as HTMLElement);
    const tooltips = await screen.findAllByText("The shared Demo Workspace is read-only.");
    expect(tooltips.length).toBeGreaterThanOrEqual(1);
  });

  it("opens + New Workspace dialog, validates empty name, and creates a workspace", async () => {
    const created: WorkspaceSummary = {
      ...userWsEmpty,
      id: "44444444-4444-4444-8444-444444444444",
      name: "BRPD Audit",
      document_count: 0,
    };
    mockCreateWorkspace.mockResolvedValueOnce(created);

    renderSwitcher();
    fireEvent.click(await screen.findByRole("button", { name: /Demo Workspace/i }));
    fireEvent.click(await screen.findByRole("button", { name: /\+ New Workspace/i }));

    fireEvent.click(screen.getByRole("button", { name: "Create Workspace" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("1–120 characters");
    expect(mockCreateWorkspace).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText("Workspace name"), {
      target: { value: "BRPD Audit" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create Workspace" }));

    await waitFor(() => {
      expect(mockCreateWorkspace).toHaveBeenCalledWith({
        name: "BRPD Audit",
        description: null,
      });
      expect(mockReplace).toHaveBeenCalledWith(
        "/documents?workspace=44444444-4444-4444-8444-444444444444",
      );
    });
  });

  it("supports inline rename via Enter save and Esc cancel", async () => {
    mockUpdateWorkspace.mockResolvedValueOnce({
      ...userWsSingle,
      name: "Updated Contracts",
    });

    renderSwitcher();
    fireEvent.click(await screen.findByRole("button", { name: /Demo Workspace/i }));

    fireEvent.click(await screen.findByRole("button", { name: "Rename Contract Review" }));
    const input = screen.getByRole("textbox", { name: "Rename Contract Review" });

    fireEvent.change(input, { target: { value: "Should Not Save" } });
    fireEvent.keyDown(input, { key: "Escape" });
    expect(mockUpdateWorkspace).not.toHaveBeenCalled();
    expect(
      screen.queryByRole("textbox", { name: "Rename Contract Review" }),
    ).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Rename Contract Review" }));
    const input2 = screen.getByRole("textbox", { name: "Rename Contract Review" });
    fireEvent.change(input2, { target: { value: "Updated Contracts" } });
    fireEvent.keyDown(input2, { key: "Enter" });

    await waitFor(() => {
      expect(mockUpdateWorkspace).toHaveBeenCalledWith(userWsSingle.id, {
        name: "Updated Contracts",
      });
    });
  });

  it("falls back to Demo workspace, clears conversation, routes off doc detail, and purges deleted queries", async () => {
    mockSearchParams = new URLSearchParams(`workspace=${userWsSingle.id}`);
    useUiStore.getState().setActiveConversationId("conv-stale-1");
    mockDeleteWorkspace.mockResolvedValueOnce({
      deleted: true,
      workspace_id: userWsSingle.id,
    });
    mockListWorkspaces
      .mockResolvedValueOnce({ items: [demoWs, userWsSingle, userWsEmpty] })
      .mockResolvedValueOnce({ items: [demoWs, userWsEmpty] });

    const { queryClient } = renderSwitcher();
    queryClient.setQueryData(queryKeys.documents.lists(userWsSingle.id), { items: [] });
    queryClient.setQueryData(queryKeys.chat.conversations(userWsSingle.id), { items: [] });

    fireEvent.click(await screen.findByRole("button", { name: /Contract Review/i }));
    fireEvent.click(await screen.findByRole("button", { name: "Delete Contract Review" }));

    const confirmDialog = await screen.findByRole("alertdialog");
    expect(confirmDialog).toHaveTextContent("Contract Review");

    fireEvent.click(screen.getByRole("button", { name: "Delete Workspace" }));

    await waitFor(() => {
      expect(mockDeleteWorkspace).toHaveBeenCalledWith(userWsSingle.id);
      expect(useUiStore.getState().activeWorkspaceId).toBe(demoWs.id);
      expect(useUiStore.getState().activeConversationId).toBeNull();
      expect(mockReplace).toHaveBeenCalledWith(`/documents?workspace=${demoWs.id}`);
      expect(queryClient.getQueryData(queryKeys.documents.lists(userWsSingle.id))).toBeUndefined();
      expect(
        queryClient.getQueryData(queryKeys.chat.conversations(userWsSingle.id)),
      ).toBeUndefined();
    });
  });
});
