import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { DocumentsLibrary } from "@/components/documents/documents-library";
import { TooltipProvider } from "@/components/ui/tooltip";
import type { DocumentItem, DocumentListResponse } from "@/lib/api/endpoints/documents";

const mockReplace = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: mockReplace }),
  usePathname: () => "/documents",
  useSearchParams: () => new URLSearchParams(),
}));

const mockToastSuccess = vi.fn();
const mockToastError = vi.fn();
const mockToastInfo = vi.fn();
vi.mock("sonner", () => ({
  toast: {
    success: (...args: unknown[]) => mockToastSuccess(...args),
    error: (...args: unknown[]) => mockToastError(...args),
    info: (...args: unknown[]) => mockToastInfo(...args),
  },
}));

const mockListDocuments = vi.fn();
const mockBulkDocuments = vi.fn();
const mockPatchDocument = vi.fn();
const mockDeleteDocument = vi.fn();
const mockReindexDocument = vi.fn();
const mockPreflightDocuments = vi.fn();
const mockStreamIngestionEvents = vi.fn();

vi.mock("@/lib/api/endpoints/documents", () => ({
  listDocuments: (...args: unknown[]) => mockListDocuments(...args),
  bulkDocuments: (...args: unknown[]) => mockBulkDocuments(...args),
  patchDocument: (...args: unknown[]) => mockPatchDocument(...args),
  deleteDocument: (...args: unknown[]) => mockDeleteDocument(...args),
  reindexDocument: (...args: unknown[]) => mockReindexDocument(...args),
  preflightDocuments: (...args: unknown[]) => mockPreflightDocuments(...args),
  streamIngestionEvents: (...args: unknown[]) => mockStreamIngestionEvents(...args),
  cancelDocument: vi.fn(),
  retryFailedPages: vi.fn(),
  continueVision: vi.fn(),
}));

const mockLoadSampleDocuments = vi.fn();
const mockCreateWorkspace = vi.fn();
vi.mock("@/lib/api/endpoints/workspaces", () => ({
  loadSampleDocuments: (...args: unknown[]) => mockLoadSampleDocuments(...args),
  createWorkspace: (...args: unknown[]) => mockCreateWorkspace(...args),
}));

vi.mock("@/lib/api/upload", () => ({
  uploadDocument: vi.fn(),
  computeFileSha256: vi.fn(async () => "a".repeat(64)),
}));

const WS_ID = "11111111-1111-4111-8111-111111111111";
const DOC_1_ID = "22222222-2222-4222-8222-222222222222";
const DOC_2_ID = "33333333-3333-4333-8333-333333333333";

let mockIsDemoActive = false;
const mockSelectWorkspace = vi.fn();

vi.mock("@/components/layout/workbench-context", () => ({
  useWorkbenchShell: () => ({
    state: {
      activeWorkspace: {
        id: WS_ID,
        name: mockIsDemoActive ? "Banking Demo" : "My Research",
        description: null,
        is_demo: mockIsDemoActive,
        embedding_profile_id: "emb-1",
        reindex_required: false,
        document_count: 2,
        ready_document_count: 2,
        created_at: "2026-12-25T00:00:00Z",
        updated_at: "2026-12-25T00:00:00Z",
      },
      activeWorkspaceId: WS_ID,
      isWorkspacesLoading: false,
    },
    actions: {
      selectWorkspace: mockSelectWorkspace,
    },
    meta: {
      isDemoActive: mockIsDemoActive,
    },
  }),
}));

function makeDoc(overrides: Partial<DocumentItem> = {}): DocumentItem {
  return {
    id: DOC_1_ID,
    workspace_id: WS_ID,
    filename: "SME_Policy_2023.pdf",
    sanitized_filename: "SME_Policy_2023.pdf",
    content_sha256: "a".repeat(64),
    mime_type: "application/pdf",
    doc_type: "digital",
    size_bytes: 204800,
    page_count: 45,
    status: "ready",
    tags: ["policy", "2023"],
    document_date: "2023-05-10",
    document_year: 2023,
    date_source: "auto",
    version_label: null,
    version_group_id: null,
    supersedes_document_ids: [],
    has_low_ocr_pages: false,
    ready_pages: 45,
    failed_pages: 0,
    pending_vision_pages: 0,
    created_at: "2026-12-20T00:00:00Z",
    updated_at: "2026-12-20T00:00:00Z",
    ...overrides,
  };
}

function makeListResponse(
  items: DocumentItem[],
  overrides: Partial<DocumentListResponse> = {},
): DocumentListResponse {
  return {
    items,
    total: items.length,
    page: 1,
    page_size: 20,
    has_more: false,
    facets: {
      status: { ready: items.length },
      doc_type: { digital: 1, scanned: 1 },
      tags: { policy: 1, amendment: 1 },
    },
    ...overrides,
  };
}

function renderLibrary() {
  const client = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  return render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <DocumentsLibrary />
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

const originalResizeObserver = globalThis.ResizeObserver;
class MockResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}

describe("DocumentsLibrary", () => {
  beforeEach(() => {
    globalThis.ResizeObserver = MockResizeObserver as unknown as typeof ResizeObserver;
  });

  afterEach(() => {
    globalThis.ResizeObserver = originalResizeObserver;
  });
  const doc1 = makeDoc();
  const doc2 = makeDoc({
    id: DOC_2_ID,
    filename: "BRPD_14_2025.pdf",
    sanitized_filename: "BRPD_14_2025.pdf",
    doc_type: "scanned",
    page_count: 2,
    size_bytes: 51200,
    document_date: "2025-02-01",
    document_year: 2025,
    date_source: "user",
    tags: ["amendment"],
    supersedes_document_ids: [DOC_1_ID],
    has_low_ocr_pages: true,
    ready_pages: 2,
  });

  beforeEach(() => {
    vi.clearAllMocks();
    mockIsDemoActive = false;
    mockListDocuments.mockResolvedValue(makeListResponse([doc1, doc2]));
    mockBulkDocuments.mockResolvedValue({
      action: "add_tag",
      affected_count: 2,
      document_ids: [DOC_1_ID, DOC_2_ID],
    });
    mockPatchDocument.mockResolvedValue(doc2);
    mockDeleteDocument.mockResolvedValue({ deleted: true, document_id: DOC_1_ID });
    mockReindexDocument.mockResolvedValue({
      document_id: DOC_1_ID,
      job_id: "77777777-7777-4777-8777-777777777777",
      status: "queued",
    });
    mockLoadSampleDocuments.mockResolvedValue({
      cloned_documents: 4,
      cloned_document_count: 4,
      cloned_pages: 12,
      cloned_assets: 2,
      cloned_chunks: 40,
      cloned_embeddings: 40,
      cloned_relations: 1,
      cloned_eval_datasets: 1,
      cloned_eval_cases: 36,
      documents: [],
    });
  });

  afterEach(() => {
    vi.useRealTimers();
    cleanup();
  });

  it("renders table metadata including auto/user year pill, Supersedes pill, Low-OCR icon, and Inspect link", async () => {
    renderLibrary();

    expect(await screen.findByText("SME_Policy_2023.pdf")).toBeInTheDocument();
    expect(screen.getByText("BRPD_14_2025.pdf")).toBeInTheDocument();
    expect(screen.getByText("auto")).toBeInTheDocument();
    expect(screen.getByText("user")).toBeInTheDocument();
    const row2 = screen.getByText("BRPD_14_2025.pdf").closest("tr")!;
    expect(within(row2).getByText(/^Supersedes$/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/Low OCR confidence/i)).toBeInTheDocument();

    const inspectLinks = screen.getAllByRole("link", { name: "Inspect" });
    expect(inspectLinks[0]).toHaveAttribute("href", `/documents/${DOC_1_ID}?workspace=${WS_ID}`);
  });

  it("debounces filename search and resets pagination to page 1 on filter changes", async () => {
    renderLibrary();
    expect(await screen.findByText("SME_Policy_2023.pdf")).toBeInTheDocument();

    const searchInput = screen.getByPlaceholderText(/Search filename/i);
    fireEvent.change(searchInput, { target: { value: "BRPD" } });

    await waitFor(
      () => {
        expect(mockListDocuments).toHaveBeenLastCalledWith(
          WS_ID,
          expect.objectContaining({ q: "BRPD", page: 1 }),
          expect.anything(),
        );
      },
      { timeout: 1500 },
    );
  });

  it("executes bulk Add Tag and Delete Selected with AlertDialog confirmation", async () => {
    renderLibrary();
    expect(await screen.findByText("SME_Policy_2023.pdf")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("checkbox", { name: /Select all documents/i }));
    expect(await screen.findByText("2 selected")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Add Tag/i }));
    const tagInput = await screen.findByPlaceholderText(/e\.g\. 2025/i);
    fireEvent.change(tagInput, { target: { value: "reviewed" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply Tag" }));

    await waitFor(() => {
      expect(mockBulkDocuments).toHaveBeenCalledWith(WS_ID, {
        action: "add_tag",
        document_ids: [DOC_1_ID, DOC_2_ID],
        tag: "reviewed",
      });
    });

    mockBulkDocuments.mockResolvedValueOnce({
      action: "delete_selected",
      affected_count: 2,
      document_ids: [DOC_1_ID, DOC_2_ID],
    });

    fireEvent.click(screen.getByRole("button", { name: /Delete Selected/i }));
    const alert = await screen.findByRole("alertdialog");
    expect(within(alert).getByText(/2 selected documents/i)).toBeInTheDocument();
    expect(mockBulkDocuments).toHaveBeenCalledTimes(1);

    fireEvent.click(within(alert).getByRole("button", { name: /Delete/i }));

    await waitFor(() => {
      expect(mockBulkDocuments).toHaveBeenLastCalledWith(WS_ID, {
        action: "delete_selected",
        document_ids: [DOC_1_ID, DOC_2_ID],
      });
    });
  });

  it("opens EditMetadataModal, auto-populates year from date, sends null for cleared fields, and excludes self from supersedes", async () => {
    renderLibrary();
    expect(await screen.findByText("SME_Policy_2023.pdf")).toBeInTheDocument();

    const rowActionBtn = screen.getByRole("button", { name: "Actions for SME_Policy_2023.pdf" });
    fireEvent.pointerDown(rowActionBtn, { button: 0, ctrlKey: false });
    fireEvent.click(
      await screen.findByRole("menuitem", { name: /Edit Tags \/ Date \/ Supersedes/i }),
    );

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByLabelText("Document Date")).toHaveValue("2023-05-10");
    expect(within(dialog).getByLabelText("Document Year")).toHaveValue(2023);

    // Self must not appear in supersedes list.
    expect(within(dialog).queryByRole("checkbox", { name: "SME_Policy_2023.pdf" })).toBeNull();
    fireEvent.click(await within(dialog).findByRole("checkbox", { name: "BRPD_14_2025.pdf" }));

    // Clear year then set a new date -> year auto-populates to 2024.
    const yearInput = within(dialog).getByLabelText("Document Year");
    fireEvent.change(yearInput, { target: { value: "" } });
    const dateInput = within(dialog).getByLabelText("Document Date");
    fireEvent.change(dateInput, { target: { value: "2024-08-15" } });
    expect(yearInput).toHaveValue(2024);

    // Now clear BOTH date and year -> payload must pass `null`, never `""`.
    fireEvent.change(dateInput, { target: { value: "" } });
    fireEvent.change(yearInput, { target: { value: "" } });

    fireEvent.click(within(dialog).getByRole("button", { name: /Save Changes/i }));

    await waitFor(() => {
      expect(mockPatchDocument).toHaveBeenCalledWith(DOC_1_ID, {
        tags: ["policy", "2023"],
        document_date: null,
        document_year: null,
        supersedes_document_ids: [DOC_2_ID],
      });
    });
  });

  it("disables mutating controls in Demo workspace while keeping Inspect enabled", async () => {
    mockIsDemoActive = true;
    renderLibrary();

    expect(await screen.findByText("SME_Policy_2023.pdf")).toBeInTheDocument();
    expect(screen.getByText("Read-Only")).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: /Select all documents/i })).toBeDisabled();

    const inspectLinks = screen.getAllByRole("link", { name: "Inspect" });
    expect(inspectLinks[0]).toHaveAttribute("href", `/documents/${DOC_1_ID}?workspace=${WS_ID}`);

    const rowActionBtn = screen.getByRole("button", { name: "Actions for SME_Policy_2023.pdf" });
    fireEvent.pointerDown(rowActionBtn, { button: 0, ctrlKey: false });
    expect(
      await screen.findByRole("menuitem", { name: /Edit Tags \/ Date \/ Supersedes/i }),
    ).toHaveAttribute("data-disabled");
    expect(screen.getByRole("menuitem", { name: /Re-Index/i })).toHaveAttribute("data-disabled");
    expect(screen.getByRole("menuitem", { name: /^Delete$/i })).toHaveAttribute("data-disabled");
  });

  it("renders EmptyLibraryState with Load Sample Documents when workspace has zero docs", async () => {
    mockListDocuments.mockResolvedValue(
      makeListResponse([], {
        total: 0,
        facets: { status: {}, doc_type: {}, tags: {} },
      }),
    );

    renderLibrary();

    const loadBtn = await screen.findByRole("button", { name: /Load Sample Documents/i });
    fireEvent.click(loadBtn);

    await waitFor(() => {
      expect(mockLoadSampleDocuments).toHaveBeenCalledWith(WS_ID);
      expect(mockToastSuccess).toHaveBeenCalled();
    });
  });

  it("shows filtered-empty copy instead of EmptyLibraryState when filters match zero rows", async () => {
    mockListDocuments.mockResolvedValueOnce(makeListResponse([doc1, doc2])).mockResolvedValueOnce(
      makeListResponse([], {
        total: 0,
        facets: { status: { ready: 2 }, doc_type: { digital: 1, scanned: 1 }, tags: {} },
      }),
    );

    renderLibrary();
    expect(await screen.findByText("SME_Policy_2023.pdf")).toBeInTheDocument();

    fireEvent.change(screen.getByPlaceholderText(/Search filename/i), {
      target: { value: "nonexistent" },
    });

    expect(await screen.findByText(/No documents match your filters/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Load Sample Documents/i })).toBeNull();
  });

  it("steps back from page 2 to page 1 after deleting the sole document on page 2", async () => {
    mockListDocuments
      .mockResolvedValueOnce(
        makeListResponse([doc1], { total: 21, page: 1, page_size: 20, has_more: true }),
      )
      .mockResolvedValueOnce(
        makeListResponse([doc2], { total: 21, page: 2, page_size: 20, has_more: false }),
      )
      .mockResolvedValue(
        makeListResponse([doc1], { total: 20, page: 1, page_size: 20, has_more: false }),
      );

    mockBulkDocuments.mockResolvedValueOnce({
      action: "delete_selected",
      affected_count: 1,
      document_ids: [DOC_2_ID],
    });

    renderLibrary();
    expect(await screen.findByText("SME_Policy_2023.pdf")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Next/i }));
    expect(await screen.findByText("BRPD_14_2025.pdf")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("checkbox", { name: /Select BRPD_14_2025\.pdf/i }));
    fireEvent.click(await screen.findByRole("button", { name: /Delete Selected/i }));
    const alert = await screen.findByRole("alertdialog");
    fireEvent.click(within(alert).getByRole("button", { name: /Delete/i }));

    await waitFor(() => {
      expect(mockListDocuments).toHaveBeenLastCalledWith(
        WS_ID,
        expect.objectContaining({ page: 1 }),
        expect.anything(),
      );
    });
  });
});
