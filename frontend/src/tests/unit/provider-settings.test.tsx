import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { ProviderSettings } from "@/components/settings/provider-settings";
import {
  getProviderCatalog,
  getProviderSettings,
  getProviderUsage,
  putRoutingMatrix,
} from "@/lib/api/endpoints/providers";
import { reindexWorkspace } from "@/lib/api/endpoints/workspaces";

import { createMockSettings, mockCatalog, mockUsage } from "./settings-fixtures";

vi.mock("recharts", async () => {
  const actual = await vi.importActual<typeof import("recharts")>("recharts");
  return {
    ...actual,
    ResponsiveContainer: ({ children }: { children: ReactNode }) => (
      <div style={{ width: 640, height: 240 }}>{children}</div>
    ),
  };
});

vi.mock("@/lib/api/endpoints/providers", () => ({
  getProviderCatalog: vi.fn(),
  getProviderSettings: vi.fn(),
  getProviderUsage: vi.fn(),
  putProviderCredential: vi.fn(),
  deleteProviderCredential: vi.fn(),
  testProviderConnection: vi.fn(),
  putRoutingMatrix: vi.fn(),
  putFallbackOrder: vi.fn(),
}));

vi.mock("@/lib/api/endpoints/workspaces", () => ({
  reindexWorkspace: vi.fn(),
}));

vi.mock("@/components/layout/workbench-context", () => ({
  useWorkbenchShell: () => ({
    state: {
      workspaces: [
        {
          id: "ws-personal-1",
          name: "SME Audit",
          description: null,
          is_demo: false,
          document_count: 3,
          ready_document_count: 3,
          embedding_profile_id: "prof-1",
          reindex_required: false,
          created_at: "2026-12-20T00:00:00Z",
          updated_at: "2026-12-20T00:00:00Z",
        },
      ],
      activeWorkspace: null,
      activeWorkspaceId: "ws-personal-1",
    },
    actions: {},
    meta: { isDemoActive: false, privacyNotices: [], demoWorkspace: null },
  }),
}));

function renderWithQuery(ui: ReactNode) {
  const client = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

beforeAll(() => {
  if (typeof Element.prototype.scrollIntoView !== "function") {
    Element.prototype.scrollIntoView = () => {};
  }
});

afterEach(() => {
  cleanup();
});

describe("ProviderSettings", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.localStorage.clear();
  });

  it("renders loading skeleton before catalog and settings resolve", () => {
    vi.mocked(getProviderCatalog).mockReturnValue(new Promise(() => {}));
    vi.mocked(getProviderSettings).mockReturnValue(new Promise(() => {}));
    vi.mocked(getProviderUsage).mockReturnValue(new Promise(() => {}));

    renderWithQuery(<ProviderSettings />);
    expect(screen.getByLabelText("Loading provider settings")).toBeInTheDocument();
  });

  it("renders error state with retry action when catalog fetch fails", async () => {
    vi.mocked(getProviderCatalog)
      .mockRejectedValueOnce(new Error("Network down"))
      .mockResolvedValueOnce(mockCatalog);
    vi.mocked(getProviderSettings).mockResolvedValue(createMockSettings());
    vi.mocked(getProviderUsage).mockResolvedValue(mockUsage);

    renderWithQuery(<ProviderSettings />);
    expect(await screen.findByText("Unable to load provider settings")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("heading", { name: "API Keys & Providers" })).toBeVisible();
  });

  it("renders active state across all 4 sections and triggers ReindexWarningBanner on embedding change", async () => {
    vi.mocked(getProviderCatalog).mockResolvedValue(mockCatalog);
    vi.mocked(getProviderSettings).mockResolvedValue(createMockSettings());
    vi.mocked(getProviderUsage).mockResolvedValue(mockUsage);
    vi.mocked(putRoutingMatrix).mockResolvedValue({
      routing_matrix: createMockSettings().routing_matrix,
      reindex_required: true,
      affected_workspace_ids: ["ws-personal-1"],
    });
    vi.mocked(reindexWorkspace).mockResolvedValue({
      job_id: "job-1",
      status: "queued",
      target_embedding_profile_id: "prof-2",
    });

    renderWithQuery(<ProviderSettings />);
    expect(
      await screen.findByRole("heading", { name: "Provider Settings", level: 1 }),
    ).toBeVisible();
    expect(screen.getByRole("heading", { name: "API Keys & Providers", level: 2 })).toBeVisible();
    expect(
      screen.getByRole("heading", { name: "Task-Based Routing Matrix", level: 2 }),
    ).toBeVisible();
    expect(screen.getByRole("heading", { name: "Fallback Priority List", level: 2 })).toBeVisible();
    expect(screen.getByRole("heading", { name: "Usage & Quota", level: 2 })).toBeVisible();

    fireEvent.click(screen.getByRole("combobox", { name: "Embedding Model" }));
    fireEvent.click(
      await screen.findByRole("option", { name: /Google Studio · test-embed\/mrl-768/i }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Save Routing" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Re-index Workspace Required");
    fireEvent.click(screen.getByRole("button", { name: "Re-index Workspace" }));

    await waitFor(() => {
      expect(reindexWorkspace).toHaveBeenCalledWith("ws-personal-1");
    });
    expect(window.localStorage.length).toBe(0);
  });
});
