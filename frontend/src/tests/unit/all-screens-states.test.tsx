import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { DocumentTable } from "@/components/documents/document-table";
import { EvalsDashboard } from "@/components/evals/evals-dashboard";
import { SideBySideInspector } from "@/components/inspector/side-by-side-modal";
import { TooltipProvider } from "@/components/ui/tooltip";
import { listDocuments } from "@/lib/api/endpoints/documents";
import { listEvalDatasets } from "@/lib/api/endpoints/evals";
import { listDocumentPages } from "@/lib/api/endpoints/inspector";

vi.mock("recharts", async () => {
  const actual = await vi.importActual<typeof import("recharts")>("recharts");
  return {
    ...actual,
    ResponsiveContainer: ({ children }: { children: ReactNode }) => (
      <div style={{ width: 640, height: 240 }}>{children}</div>
    ),
  };
});

vi.mock("@/lib/api/endpoints/documents", () => ({
  listDocuments: vi.fn(),
  preflightDocuments: vi.fn(),
  bulkDocuments: vi.fn(),
  deleteDocument: vi.fn(),
  patchDocument: vi.fn(),
  reindexDocument: vi.fn(),
  retryFailedPages: vi.fn(),
  continueVision: vi.fn(),
  cancelDocument: vi.fn(),
}));

vi.mock("@/lib/api/endpoints/inspector", () => ({
  listDocumentPages: vi.fn(),
  getDocumentPage: vi.fn(),
  getOriginalUrl: vi.fn(),
}));

vi.mock("@/lib/api/endpoints/evals", () => ({
  listEvalDatasets: vi.fn(),
  listEvalRuns: vi.fn(),
  getEvalRunDetail: vi.fn(),
  compareEvalRuns: vi.fn(),
  createEvalRun: vi.fn(),
  resumeEvalRun: vi.fn(),
  cancelEvalRun: vi.fn(),
  patchEvalResult: vi.fn(),
  exportEvalDataset: vi.fn(),
  createEvalDataset: vi.fn(),
  importEvalDataset: vi.fn(),
  createEvalCase: vi.fn(),
  updateEvalCase: vi.fn(),
  deleteEvalCase: vi.fn(),
}));

vi.mock("@/lib/api/endpoints/providers", () => ({
  getProviderCatalog: vi.fn().mockResolvedValue({
    providers: [],
    models: [],
    embedding_profiles: [],
    supported_indexed_embedding_dims: [768, 1024, 1536],
    pricing_summary: {
      currency: "USD",
      snapshot_date: "2026-12-20",
      model_rates: {},
      vision_page_rates: {},
    },
  }),
}));

vi.mock("@/components/layout/workbench-context", () => ({
  useWorkbenchShell: () => ({
    state: {
      workspaces: [],
      activeWorkspace: {
        id: "11111111-1111-4111-8111-111111111111",
        name: "State Matrix WS",
        description: null,
        is_demo: false,
        document_count: 2,
        ready_document_count: 2,
        embedding_profile_id: "emb-1",
        reindex_required: false,
        created_at: "2026-12-20T00:00:00Z",
        updated_at: "2026-12-20T00:00:00Z",
      },
      activeWorkspaceId: "11111111-1111-4111-8111-111111111111",
      isWorkspacesLoading: false,
      isWorkspacesError: false,
      workspacesError: null,
    },
    actions: {
      selectWorkspace: vi.fn(),
      retryConnection: vi.fn(),
    },
    meta: { isDemoActive: false },
  }),
}));

function renderWithProviders(ui: ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <TooltipProvider>{ui}</TooltipProvider>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("Cross-screen Loading & Error state coverage (Screens 3–5)", () => {
  it("renders Screen 3 DocumentTable loading and error states explicitly", () => {
    const onRetry = vi.fn();
    const { rerender } = renderWithProviders(
      <DocumentTable
        workspaceId="11111111-1111-4111-8111-111111111111"
        items={[]}
        total={0}
        page={1}
        pageSize={20}
        hasMore={false}
        selectedIds={new Set()}
        isDemoActive={false}
        hasActiveFilters={false}
        isLoading
        isError={false}
        onRetryLoad={onRetry}
        onPageChange={vi.fn()}
        onToggleSelect={vi.fn()}
        onToggleSelectAll={vi.fn()}
        onClearFilters={vi.fn()}
        onEditMetadata={vi.fn()}
        onReindex={vi.fn().mockResolvedValue(undefined)}
        onDelete={vi.fn().mockResolvedValue(undefined)}
      />,
    );
    expect(document.querySelector('[data-slot="skeleton"]')).toBeInTheDocument();

    rerender(
      <QueryClientProvider client={new QueryClient()}>
        <TooltipProvider>
          <DocumentTable
            workspaceId="11111111-1111-4111-8111-111111111111"
            items={[]}
            total={0}
            page={1}
            pageSize={20}
            hasMore={false}
            selectedIds={new Set()}
            isDemoActive={false}
            hasActiveFilters={false}
            isLoading={false}
            isError
            onRetryLoad={onRetry}
            onPageChange={vi.fn()}
            onToggleSelect={vi.fn()}
            onToggleSelectAll={vi.fn()}
            onClearFilters={vi.fn()}
            onEditMetadata={vi.fn()}
            onReindex={vi.fn().mockResolvedValue(undefined)}
            onDelete={vi.fn().mockResolvedValue(undefined)}
          />
        </TooltipProvider>
      </QueryClientProvider>,
    );
    expect(screen.getByRole("button", { name: "Retry" })).toBeVisible();
  });

  it("renders Screen 4 SideBySideInspector loading state while page index is pending", () => {
    vi.mocked(listDocuments).mockReturnValue(new Promise(() => {}));
    vi.mocked(listDocumentPages).mockReturnValue(new Promise(() => {}));

    renderWithProviders(
      <SideBySideInspector
        documentId="22222222-2222-4222-8222-222222222222"
        workspaceId="11111111-1111-4111-8111-111111111111"
        page={1}
        highlight={null}
        onPageChange={vi.fn()}
        onClearHighlight={vi.fn()}
      />,
    );

    expect(document.querySelector('[aria-busy="true"]')).toBeInTheDocument();
  });

  it("renders Screen 5 EvalsDashboard loading skeleton while datasets are pending", () => {
    vi.mocked(listEvalDatasets).mockReturnValue(new Promise(() => {}));

    renderWithProviders(<EvalsDashboard />);
    expect(document.querySelector('[data-slot="skeleton"]')).toBeInTheDocument();
  });
});
