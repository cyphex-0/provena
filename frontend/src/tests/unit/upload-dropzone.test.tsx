import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { UploadDropzone } from "@/components/documents/upload-dropzone";
import { ApiError } from "@/lib/api/errors";
import type { UploadProgress } from "@/lib/api/upload";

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

const mockPreflightDocuments = vi.fn();
vi.mock("@/lib/api/endpoints/documents", () => ({
  preflightDocuments: (...args: unknown[]) => mockPreflightDocuments(...args),
}));

const mockUploadDocument = vi.fn();
const mockComputeFileSha256 = vi.fn();
vi.mock("@/lib/api/upload", () => ({
  uploadDocument: (...args: unknown[]) => mockUploadDocument(...args),
  computeFileSha256: (...args: unknown[]) => mockComputeFileSha256(...args),
}));

const mockCreateWorkspace = vi.fn();
vi.mock("@/lib/api/endpoints/workspaces", () => ({
  createWorkspace: (...args: unknown[]) => mockCreateWorkspace(...args),
}));

const WS_ID = "11111111-1111-4111-8111-111111111111";
const MATCHED_DOC_ID = "22222222-2222-4222-8222-222222222222";
const MATCHED_DOC_ID_2 = "33333333-3333-4333-8333-333333333333";
const NEW_WS_ID = "44444444-4444-4444-8444-444444444444";
const SHA_A = "a".repeat(64);
const SHA_B = "b".repeat(64);

function makeFile(name: string, sizeBytes = 1024, type = "application/pdf"): File {
  const file = new File(["%PDF-1.7"], name, { type });
  Object.defineProperty(file, "size", { value: sizeBytes, configurable: true });
  return file;
}

function makeUploadResponse(filename: string) {
  return {
    job_id: "55555555-5555-4555-8555-555555555555",
    document: {
      id: "66666666-6666-4666-8666-666666666666",
      workspace_id: WS_ID,
      filename,
      sanitized_filename: filename,
      content_sha256: SHA_A,
      mime_type: "application/pdf",
      doc_type: "digital",
      size_bytes: 1024,
      page_count: 2,
      status: "queued",
      tags: [],
      document_date: null,
      document_year: null,
      date_source: "auto",
      version_label: null,
      version_group_id: null,
      supersedes_document_ids: [],
      has_low_ocr_pages: false,
      ready_pages: 0,
      failed_pages: 0,
      pending_vision_pages: 0,
      created_at: "2026-12-25T00:00:00Z",
      updated_at: "2026-12-25T00:00:00Z",
    },
  };
}

function selectFiles(input: HTMLInputElement, files: File[]) {
  Object.defineProperty(input, "files", { value: files, configurable: true });
  fireEvent.change(input);
}

describe("UploadDropzone & VersionConflictModal", () => {
  beforeEach(() => {
    mockToastInfo.mockReset();
    mockToastError.mockReset();
    mockToastSuccess.mockReset();
    mockPreflightDocuments.mockReset();
    mockUploadDocument.mockReset();
    mockComputeFileSha256.mockReset();
    mockCreateWorkspace.mockReset();
    mockComputeFileSha256.mockResolvedValue(SHA_A);
    mockUploadDocument.mockImplementation(
      async (params: { file: File; onProgress?: (p: UploadProgress) => void }) => {
        params.onProgress?.({ loaded: 512, total: 1024, percent: 50 });
        return makeUploadResponse(params.file.name);
      },
    );
  });

  afterEach(() => {
    cleanup();
  });

  it("rejects a 51 MB file client-side before preflight or upload and supports Remove", async () => {
    render(<UploadDropzone workspaceId={WS_ID} isDemoActive={false} />);

    const input = screen.getByTestId("upload-file-input") as HTMLInputElement;
    selectFiles(input, [makeFile("oversized.pdf", 51 * 1024 * 1024)]);

    const rejectedList = await screen.findByRole("list", { name: /Rejected files/i });
    expect(within(rejectedList).getByText("oversized.pdf")).toBeInTheDocument();
    expect(within(rejectedList).getByText(/50\s*MB/i)).toBeInTheDocument();
    expect(mockComputeFileSha256).not.toHaveBeenCalled();
    expect(mockPreflightDocuments).not.toHaveBeenCalled();
    expect(mockUploadDocument).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /Remove oversized\.pdf/i }));
    expect(screen.queryByText("oversized.pdf")).not.toBeInTheDocument();
  });

  it("rejects an 11-file batch client-side before preflight or upload", async () => {
    render(<UploadDropzone workspaceId={WS_ID} isDemoActive={false} />);

    const files = Array.from({ length: 11 }, (_, idx) => makeFile(`doc-${idx + 1}.pdf`));
    const input = screen.getByTestId("upload-file-input") as HTMLInputElement;
    selectFiles(input, files);

    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText(/10 max per batch/i)).toBeInTheDocument();
    expect(mockPreflightDocuments).not.toHaveBeenCalled();
    expect(mockUploadDocument).not.toHaveBeenCalled();
  });

  it("resets the file input value after selection so re-selecting the same file fires onChange", async () => {
    mockPreflightDocuments.mockResolvedValue({
      max_upload_size_mb: 50,
      max_files_per_batch: 10,
      results: [
        {
          filename: "policy.pdf",
          sanitized_filename: "policy.pdf",
          status: "ok",
        },
      ],
    });

    render(<UploadDropzone workspaceId={WS_ID} isDemoActive={false} />);
    const input = screen.getByTestId("upload-file-input") as HTMLInputElement;

    const valueSetter = vi.spyOn(input, "value", "set");
    selectFiles(input, [makeFile("policy.pdf")]);

    await waitFor(() => {
      expect(valueSetter).toHaveBeenCalledWith("");
    });
  });

  it("rejects unsupported extensions client-side while allowing valid siblings to upload", async () => {
    mockPreflightDocuments.mockResolvedValue({
      max_upload_size_mb: 50,
      max_files_per_batch: 10,
      results: [
        {
          filename: "valid.md",
          sanitized_filename: "valid.md",
          status: "ok",
        },
      ],
    });

    render(<UploadDropzone workspaceId={WS_ID} isDemoActive={false} />);
    const input = screen.getByTestId("upload-file-input") as HTMLInputElement;
    selectFiles(input, [
      makeFile("malware.exe", 512, "application/octet-stream"),
      makeFile("valid.md", 256, "text/markdown"),
    ]);

    expect(await screen.findByText("malware.exe")).toBeInTheDocument();
    await waitFor(() => {
      expect(mockPreflightDocuments).toHaveBeenCalledTimes(1);
      expect(mockUploadDocument).toHaveBeenCalledTimes(1);
    });
    expect(mockUploadDocument).toHaveBeenCalledWith(
      expect.objectContaining({
        workspaceId: WS_ID,
        file: expect.objectContaining({ name: "valid.md" }),
      }),
    );
  });

  it("renders inline reject card with Remove for ENCRYPTED_OR_CORRUPTED_FILE from both preflight and upload", async () => {
    mockPreflightDocuments
      .mockResolvedValueOnce({
        max_upload_size_mb: 50,
        max_files_per_batch: 10,
        results: [
          {
            filename: "locked-preflight.pdf",
            sanitized_filename: "locked-preflight.pdf",
            status: "rejected",
            error_code: "ENCRYPTED_OR_CORRUPTED_FILE",
            error_message: "Password protected PDF",
          },
        ],
      })
      .mockResolvedValueOnce({
        max_upload_size_mb: 50,
        max_files_per_batch: 10,
        results: [
          {
            filename: "locked-upload.pdf",
            sanitized_filename: "locked-upload.pdf",
            status: "ok",
          },
        ],
      });

    mockUploadDocument.mockRejectedValueOnce(
      new ApiError({ code: "ENCRYPTED_OR_CORRUPTED_FILE", status: 422 }),
    );

    render(<UploadDropzone workspaceId={WS_ID} isDemoActive={false} />);
    const input = screen.getByTestId("upload-file-input") as HTMLInputElement;

    selectFiles(input, [makeFile("locked-preflight.pdf")]);
    const firstRejectList = await screen.findByRole("list", { name: /Rejected files/i });
    expect(within(firstRejectList).getByText("locked-preflight.pdf")).toBeInTheDocument();
    expect(
      within(firstRejectList).getByText("Cannot read encrypted/corrupted file."),
    ).toBeInTheDocument();
    expect(mockUploadDocument).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /Remove locked-preflight\.pdf/i }));
    expect(screen.queryByText("locked-preflight.pdf")).not.toBeInTheDocument();

    selectFiles(input, [makeFile("locked-upload.pdf")]);
    const secondRejectList = await screen.findByRole("list", { name: /Rejected files/i });
    expect(within(secondRejectList).getByText("locked-upload.pdf")).toBeInTheDocument();
    expect(
      within(secondRejectList).getByText("Cannot read encrypted/corrupted file."),
    ).toBeInTheDocument();
  });

  it("shows quota-save toast on DUPLICATE_SKIPPED without uploading", async () => {
    mockPreflightDocuments.mockResolvedValue({
      max_upload_size_mb: 50,
      max_files_per_batch: 10,
      results: [
        {
          filename: "duplicate.pdf",
          sanitized_filename: "duplicate.pdf",
          status: "duplicate_skip",
          matched_document_id: MATCHED_DOC_ID,
          matched_filename: "duplicate.pdf",
        },
      ],
    });

    render(<UploadDropzone workspaceId={WS_ID} isDemoActive={false} />);
    const input = screen.getByTestId("upload-file-input") as HTMLInputElement;
    selectFiles(input, [makeFile("duplicate.pdf")]);

    await waitFor(() => {
      expect(mockToastInfo).toHaveBeenCalledWith(
        "Already indexed — skipped to save quota.",
        expect.anything(),
      );
    });
    expect(mockUploadDocument).not.toHaveBeenCalled();
  });

  it("queues VERSION_CONFLICT files, forwards matchedDocumentId for both keep_separate and supersede, and disables modal buttons while dispatching", async () => {
    let resolveFirstUpload!: (val: unknown) => void;
    const firstUploadPromise = new Promise((resolve) => {
      resolveFirstUpload = resolve;
    });

    mockComputeFileSha256.mockResolvedValueOnce(SHA_A).mockResolvedValueOnce(SHA_B);
    mockPreflightDocuments.mockResolvedValue({
      max_upload_size_mb: 50,
      max_files_per_batch: 10,
      results: [
        {
          filename: "Policy_2025.pdf",
          sanitized_filename: "Policy_2025.pdf",
          status: "version_conflict",
          matched_document_id: MATCHED_DOC_ID,
          matched_filename: "Policy_2025.pdf",
        },
        {
          filename: "Rates_2025.pdf",
          sanitized_filename: "Rates_2025.pdf",
          status: "version_conflict",
          matched_document_id: MATCHED_DOC_ID_2,
          matched_filename: "Rates_2025.pdf",
        },
      ],
    });
    mockUploadDocument
      .mockImplementationOnce(() => firstUploadPromise)
      .mockImplementationOnce(async (p: { file: File }) => makeUploadResponse(p.file.name));

    render(<UploadDropzone workspaceId={WS_ID} isDemoActive={false} />);
    const input = screen.getByTestId("upload-file-input") as HTMLInputElement;
    selectFiles(input, [makeFile("Policy_2025.pdf"), makeFile("Rates_2025.pdf")]);

    const dialog1 = await screen.findByRole("dialog");
    expect(within(dialog1).getAllByText("Policy_2025.pdf")).toHaveLength(2);
    expect(within(dialog1).getByText(/1 of 2/i)).toBeInTheDocument();

    const keepBtn = within(dialog1).getByRole("button", { name: /Keep as Separate Version/i });
    const supersedeBtn = within(dialog1).getByRole("button", {
      name: /Mark as Superseding Update/i,
    });

    fireEvent.click(keepBtn);

    await waitFor(() => {
      expect(keepBtn).toBeDisabled();
      expect(supersedeBtn).toBeDisabled();
    });

    expect(mockUploadDocument).toHaveBeenNthCalledWith(
      1,
      expect.objectContaining({
        workspaceId: WS_ID,
        file: expect.objectContaining({ name: "Policy_2025.pdf" }),
        contentSha256: SHA_A,
        resolution: "keep_separate",
        matchedDocumentId: MATCHED_DOC_ID,
      }),
    );

    await act(async () => {
      resolveFirstUpload(makeUploadResponse("Policy_2025.pdf"));
    });

    const dialog2 = await screen.findByRole("dialog");
    expect(within(dialog2).getAllByText("Rates_2025.pdf")).toHaveLength(2);
    fireEvent.click(within(dialog2).getByRole("button", { name: /Mark as Superseding Update/i }));

    await waitFor(() => {
      expect(mockUploadDocument).toHaveBeenNthCalledWith(
        2,
        expect.objectContaining({
          workspaceId: WS_ID,
          file: expect.objectContaining({ name: "Rates_2025.pdf" }),
          contentSha256: SHA_B,
          resolution: "supersede",
          matchedDocumentId: MATCHED_DOC_ID_2,
        }),
      );
    });
  });

  it("displays byte progress and supports aborting an active upload", async () => {
    let capturedSignal: AbortSignal | undefined;
    let triggerProgress!: (progress: UploadProgress) => void;

    mockPreflightDocuments.mockResolvedValue({
      max_upload_size_mb: 50,
      max_files_per_batch: 10,
      results: [{ filename: "large.pdf", sanitized_filename: "large.pdf", status: "ok" }],
    });

    mockUploadDocument.mockImplementationOnce(
      (params: { onProgress?: (p: UploadProgress) => void; signal?: AbortSignal }) => {
        capturedSignal = params.signal;
        triggerProgress = params.onProgress!;
        return new Promise((_resolve, reject) => {
          params.signal?.addEventListener("abort", () => {
            reject(new DOMException("Upload aborted", "AbortError"));
          });
        });
      },
    );

    render(<UploadDropzone workspaceId={WS_ID} isDemoActive={false} />);
    const input = screen.getByTestId("upload-file-input") as HTMLInputElement;
    selectFiles(input, [makeFile("large.pdf", 2048)]);

    await waitFor(() => {
      expect(mockUploadDocument).toHaveBeenCalledTimes(1);
    });

    act(() => {
      triggerProgress({ loaded: 1024, total: 2048, percent: 50 });
    });

    expect(await screen.findByText(/50%/)).toBeInTheDocument();
    expect(screen.getByText(/1\.00 KB\s*\/\s*2\.00 KB/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Cancel upload large\.pdf/i }));
    await waitFor(() => {
      expect(capturedSignal?.aborted).toBe(true);
    });
  });

  it("locks dropzone in Demo workspace and creates a personal workspace on CTA click", async () => {
    const onWorkspaceCreated = vi.fn();
    mockCreateWorkspace.mockResolvedValue({
      id: NEW_WS_ID,
      name: "My Workspace",
      description: null,
      is_demo: false,
      embedding_profile_id: "emb-1",
      reindex_required: false,
      document_count: 0,
      ready_document_count: 0,
      created_at: "2026-12-25T00:00:00Z",
      updated_at: "2026-12-25T00:00:00Z",
    });

    render(
      <UploadDropzone
        workspaceId={WS_ID}
        isDemoActive={true}
        onWorkspaceCreated={onWorkspaceCreated}
      />,
    );

    expect(screen.getByText("Read-Only")).toBeInTheDocument();
    expect(screen.queryByTestId("upload-file-input")).not.toBeInTheDocument();

    const cta = screen.getByRole("button", { name: /Create Your Own Workspace/i });
    fireEvent.click(cta);
    fireEvent.click(cta);

    await waitFor(() => {
      expect(mockCreateWorkspace).toHaveBeenCalledTimes(1);
      expect(onWorkspaceCreated).toHaveBeenCalledWith(NEW_WS_ID);
    });
  });
});
