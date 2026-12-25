import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ImportDatasetModal } from "@/components/evals/import-dataset-modal";
import { TooltipProvider } from "@/components/ui/tooltip";
import type { EvalCaseItem, EvalDatasetSummary } from "@/lib/api/endpoints/evals";
import { ApiError } from "@/lib/api/errors";

const mockToastSuccess = vi.fn();
const mockToastError = vi.fn();
vi.mock("sonner", () => ({
  toast: {
    success: (...args: unknown[]) => mockToastSuccess(...args),
    error: (...args: unknown[]) => mockToastError(...args),
  },
}));

const mockCreateEvalDataset = vi.fn();
const mockImportEvalDataset = vi.fn();
const mockExportEvalDataset = vi.fn();
const mockCreateEvalCase = vi.fn();
const mockUpdateEvalCase = vi.fn();
const mockDeleteEvalCase = vi.fn();

vi.mock("@/lib/api/endpoints/evals", () => ({
  createEvalDataset: (...args: unknown[]) => mockCreateEvalDataset(...args),
  importEvalDataset: (...args: unknown[]) => mockImportEvalDataset(...args),
  exportEvalDataset: (...args: unknown[]) => mockExportEvalDataset(...args),
  createEvalCase: (...args: unknown[]) => mockCreateEvalCase(...args),
  updateEvalCase: (...args: unknown[]) => mockUpdateEvalCase(...args),
  deleteEvalCase: (...args: unknown[]) => mockDeleteEvalCase(...args),
}));

const mockTriggerBlobDownload = vi.fn();
vi.mock("@/lib/utils/download", () => ({
  triggerBlobDownload: (...args: unknown[]) => mockTriggerBlobDownload(...args),
}));

const WS_ID = "11111111-1111-4111-8111-111111111111";
const DS_ID = "22222222-2222-4222-8222-222222222222";
const CASE_1_ID = "33333333-3333-4333-8333-333333333333";

const DATASET: EvalDatasetSummary = {
  id: DS_ID,
  workspace_id: WS_ID,
  name: "SME Compliance Suite",
  description: "Banking multi-doc benchmark",
  is_seeded_demo: false,
  case_count: 2,
  run_count: 1,
  created_at: "2026-12-20T00:00:00Z",
  updated_at: "2026-12-20T00:00:00Z",
};

function makeCaseItem(overrides: Partial<EvalCaseItem> = {}): EvalCaseItem {
  return {
    id: CASE_1_ID,
    dataset_id: DS_ID,
    case_code: "T-01",
    category: "single_doc",
    question: "What is the processing fee?",
    expected_answer: "1.0% of loan amount.",
    expected_sources: [{ filename: "Policy.pdf", pages: [4] }],
    should_abstain: false,
    created_at: "2026-12-20T00:00:00Z",
    updated_at: "2026-12-20T00:00:00Z",
    ...overrides,
  };
}

function makeExportBlob(cases: Array<Record<string, unknown>>) {
  const text = JSON.stringify({
    dataset: { id: DS_ID, name: DATASET.name, description: DATASET.description },
    cases,
  });
  return {
    blob: { text: async () => text, size: text.length, type: "application/json" } as Blob,
    filename: "sme-compliance.json",
    contentType: "application/json",
  };
}

function renderModal(props: Partial<Parameters<typeof ImportDatasetModal>[0]> = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const onOpenChange = props.onOpenChange ?? vi.fn();
  const onDatasetCreated = props.onDatasetCreated ?? vi.fn();
  const onImported = props.onImported ?? vi.fn();
  const onCaseCreatedOrUpdated = props.onCaseCreatedOrUpdated ?? vi.fn();
  const onCaseDeleted = props.onCaseDeleted ?? vi.fn();

  const view = render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <ImportDatasetModal
          open={props.open ?? true}
          onOpenChange={onOpenChange}
          workspaceId={WS_ID}
          activeDataset={props.activeDataset ?? DATASET}
          isReadOnly={props.isReadOnly ?? false}
          knownCaseIds={props.knownCaseIds ?? new Map()}
          onDatasetCreated={onDatasetCreated}
          onImported={onImported}
          onCaseCreatedOrUpdated={onCaseCreatedOrUpdated}
          onCaseDeleted={onCaseDeleted}
        />
      </TooltipProvider>
    </QueryClientProvider>,
  );
  return {
    ...view,
    onOpenChange,
    onDatasetCreated,
    onImported,
    onCaseCreatedOrUpdated,
    onCaseDeleted,
  };
}

function switchTab(name: RegExp) {
  const tab = screen.getByRole("tab", { name });
  fireEvent.mouseDown(tab, { button: 0, ctrlKey: false });
  fireEvent.click(tab);
}

beforeEach(() => {
  vi.clearAllMocks();
  HTMLElement.prototype.scrollIntoView = vi.fn();
});

afterEach(() => {
  cleanup();
});

describe("ImportDatasetModal", () => {
  it("shows Zod row-level errors for malformed CSV including unexpected headers and blocks import", async () => {
    renderModal();

    fireEvent.change(screen.getByLabelText(/new test set name/i), {
      target: { value: "Bad CSV Set" },
    });

    const badCsv = [
      "case_code,category,question,expected_answer,expected_sources,should_abstain,extra_col",
      'T-01,invalid_cat,Q1,A1,"not-json",maybe,foo',
      'T-01,single_doc,Q2,A2,"[]",true,bar',
    ].join("\n");

    fireEvent.change(screen.getByLabelText(/csv or json payload/i), {
      target: { value: badCsv },
    });

    const errorTable = await screen.findByRole("table", { name: /import validation errors/i });
    expect(within(errorTable).getAllByText(/extra_col/i).length).toBeGreaterThanOrEqual(1);
    expect(within(errorTable).getAllByText(/category/i).length).toBeGreaterThanOrEqual(1);
    expect(within(errorTable).getAllByText(/expected_sources/i).length).toBeGreaterThanOrEqual(1);
    expect(within(errorTable).getAllByText(/should_abstain/i).length).toBeGreaterThanOrEqual(1);
    expect(within(errorTable).getByText(/Duplicate case_code/i)).toBeInTheDocument();

    expect(screen.getByRole("button", { name: /import cases/i })).toBeDisabled();
    expect(mockImportEvalDataset).not.toHaveBeenCalled();
  });

  it("shows row-level errors for malformed JSON and submits valid CSV import", async () => {
    const importedCase = makeCaseItem({ case_code: "T-09" });
    mockImportEvalDataset.mockResolvedValueOnce({
      dataset_id: "44444444-4444-4444-8444-444444444444",
      imported_count: 1,
      cases: [importedCase],
    });

    const { onImported } = renderModal();

    fireEvent.click(screen.getByRole("radio", { name: /^json$/i }));
    fireEvent.change(screen.getByLabelText(/csv or json payload/i), {
      target: {
        value: JSON.stringify([
          {
            case_code: "J-01",
            category: "unanswerable",
            question: "Unknown?",
            expected_answer: "Not found.",
            expected_sources: [{ filename: "", pages: [0] }],
            should_abstain: "yes",
          },
        ]),
      },
    });

    const errorTable = await screen.findByRole("table", { name: /import validation errors/i });
    expect(within(errorTable).getAllByText(/expected_sources/i).length).toBeGreaterThanOrEqual(1);
    expect(within(errorTable).getAllByText(/should_abstain/i).length).toBeGreaterThanOrEqual(1);

    fireEvent.click(screen.getByRole("radio", { name: /^csv$/i }));
    fireEvent.change(screen.getByLabelText(/new test set name/i), {
      target: { value: "Valid Set" },
    });
    const goodCsv = [
      "case_code,category,question,expected_answer,expected_sources,should_abstain",
      'T-09,single_doc,"বাংলাদেশ ব্যাংক সীমা কত?","৫ কোটি টাকা","[{""filename"":""BRPD.pdf"",""pages"":[2]}]",false',
    ].join("\n");
    fireEvent.change(screen.getByLabelText(/csv or json payload/i), {
      target: { value: goodCsv },
    });

    await waitFor(() => {
      expect(screen.getByText(/1 valid case ready to import/i)).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /import cases/i }));
    await waitFor(() => {
      expect(mockImportEvalDataset).toHaveBeenCalledWith(
        expect.objectContaining({
          workspace_id: WS_ID,
          format: "csv",
          name: "Valid Set",
          payload: goodCsv,
        }),
      );
      expect(onImported).toHaveBeenCalledWith("44444444-4444-4444-8444-444444444444", [
        importedCase,
      ]);
    });
  });

  it("renders server-returned row errors from ApiError.details", async () => {
    mockImportEvalDataset.mockRejectedValueOnce(
      new ApiError({
        code: "VALIDATION_ERROR",
        status: 422,
        details: [{ row: 2, field: "case_code", message: "Already exists in dataset." }],
      }),
    );

    renderModal();
    fireEvent.change(screen.getByLabelText(/new test set name/i), {
      target: { value: "Server Fail Set" },
    });
    fireEvent.change(screen.getByLabelText(/csv or json payload/i), {
      target: {
        value: [
          "case_code,category,question,expected_answer,expected_sources,should_abstain",
          'T-01,single_doc,"Q","A","[]",false',
        ].join("\n"),
      },
    });

    fireEvent.click(screen.getByRole("button", { name: /import cases/i }));
    const errorTable = await screen.findByRole("table", { name: /import validation errors/i });
    expect(within(errorTable).getByText(/Already exists in dataset/i)).toBeInTheDocument();
  });

  it("fetches Manage Cases lazily only when tab is opened, handles missing UUIDs gracefully, and supports CRUD", async () => {
    mockExportEvalDataset.mockResolvedValue(
      makeExportBlob([
        {
          case_code: "T-01",
          category: "single_doc",
          question: "What is the processing fee?",
          expected_answer: "1.0% of loan amount.",
          expected_sources: [{ filename: "Policy.pdf", pages: [4] }],
          should_abstain: false,
        },
        {
          case_code: "T-02",
          category: "unanswerable",
          question: "Crypto rate in 2029?",
          expected_answer: "Not found.",
          expected_sources: [],
          should_abstain: true,
        },
      ]),
    );
    mockUpdateEvalCase.mockResolvedValueOnce(
      makeCaseItem({ expected_answer: "1.25% of loan amount." }),
    );
    mockDeleteEvalCase.mockResolvedValueOnce({ deleted: true, case_id: CASE_1_ID });
    mockCreateEvalCase.mockResolvedValueOnce(
      makeCaseItem({
        id: "55555555-5555-4555-8555-555555555555",
        case_code: "T-03",
      }),
    );

    const known = new Map<string, string>([["T-01", CASE_1_ID]]);
    const { onCaseCreatedOrUpdated, onCaseDeleted } = renderModal({ knownCaseIds: known });

    // Must NOT eagerly export on Import tab mount
    expect(mockExportEvalDataset).not.toHaveBeenCalled();

    switchTab(/manage cases/i);
    await waitFor(() => {
      expect(mockExportEvalDataset).toHaveBeenCalledWith(DS_ID, "json", expect.any(AbortSignal));
      expect(screen.getByText("T-01")).toBeInTheDocument();
      expect(screen.getByText("T-02")).toBeInTheDocument();
    });

    // T-01 has known UUID -> Edit/Delete enabled; T-02 lacks UUID -> disabled
    expect(screen.getByRole("button", { name: /edit t-01/i })).toBeEnabled();
    expect(screen.getByRole("button", { name: /delete t-01/i })).toBeEnabled();
    expect(screen.getByRole("button", { name: /edit t-02/i })).toBeDisabled();
    expect(screen.getByRole("button", { name: /delete t-02/i })).toBeDisabled();

    // Edit T-01
    fireEvent.click(screen.getByRole("button", { name: /edit t-01/i }));
    fireEvent.change(screen.getByLabelText(/expected answer/i), {
      target: { value: "1.25% of loan amount." },
    });
    fireEvent.click(screen.getByRole("button", { name: /save case/i }));
    await waitFor(() => {
      expect(mockUpdateEvalCase).toHaveBeenCalledWith(
        CASE_1_ID,
        expect.objectContaining({
          case_code: "T-01",
          expected_answer: "1.25% of loan amount.",
        }),
      );
      expect(onCaseCreatedOrUpdated).toHaveBeenCalled();
    });

    // Delete T-01 with confirmation dialog
    fireEvent.click(screen.getByRole("button", { name: /delete t-01/i }));
    const confirmDialog = await screen.findByRole("alertdialog");
    fireEvent.click(within(confirmDialog).getByRole("button", { name: /^delete$/i }));
    await waitFor(() => {
      expect(mockDeleteEvalCase).toHaveBeenCalledWith(CASE_1_ID);
      expect(onCaseDeleted).toHaveBeenCalledWith(DS_ID, "T-01", CASE_1_ID);
    });

    // Add T-03
    fireEvent.click(screen.getByRole("button", { name: /add case/i }));
    fireEvent.change(screen.getByLabelText(/case code/i), { target: { value: "T-03" } });
    fireEvent.change(screen.getByLabelText(/^question/i), {
      target: { value: "What is max tenure?" },
    });
    fireEvent.change(screen.getByLabelText(/expected answer/i), {
      target: { value: "5 years." },
    });
    fireEvent.click(screen.getByRole("button", { name: /save case/i }));
    await waitFor(() => {
      expect(mockCreateEvalCase).toHaveBeenCalledWith(
        DS_ID,
        expect.objectContaining({ case_code: "T-03" }),
      );
    });
  });

  it("allows CSV/JSON export on Demo while locking mutation actions", async () => {
    mockExportEvalDataset.mockResolvedValueOnce(makeExportBlob([]));

    renderModal({
      isReadOnly: true,
      activeDataset: { ...DATASET, is_seeded_demo: true },
    });

    expect(screen.getByText(/read-only/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /import cases/i })).toBeDisabled();

    switchTab(/manage cases/i);
    expect(screen.getByRole("button", { name: /add case/i })).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: /export csv/i }));
    await waitFor(() => {
      expect(mockExportEvalDataset).toHaveBeenCalledWith(DS_ID, "csv");
      expect(mockTriggerBlobDownload).toHaveBeenCalled();
    });
  });

  it("creates an empty test set on Create Test Set tab", async () => {
    const created: EvalDatasetSummary = {
      ...DATASET,
      id: "66666666-6666-4666-8666-666666666666",
      name: "Q4 Legal Audit",
      case_count: 0,
      run_count: 0,
    };
    mockCreateEvalDataset.mockResolvedValueOnce(created);

    const { onDatasetCreated } = renderModal();
    switchTab(/create test set/i);
    fireEvent.change(screen.getByLabelText(/dataset name/i), {
      target: { value: "Q4 Legal Audit" },
    });
    fireEvent.click(screen.getByRole("button", { name: /create dataset/i }));

    await waitFor(() => {
      expect(mockCreateEvalDataset).toHaveBeenCalledWith(WS_ID, {
        name: "Q4 Legal Audit",
        description: null,
      });
      expect(onDatasetCreated).toHaveBeenCalledWith(created);
    });
  });
});
