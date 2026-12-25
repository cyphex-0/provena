"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  CheckCircle2,
  Download,
  Loader2,
  Lock,
  Pencil,
  Plus,
  Trash2,
  Upload,
} from "lucide-react";
import { useMemo, useRef, useState, type ChangeEvent } from "react";
import { toast } from "sonner";

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import {
  createEvalCase,
  createEvalDataset,
  deleteEvalCase,
  exportEvalDataset,
  importEvalDataset,
  updateEvalCase,
  type EvalCaseItem,
  type EvalDatasetSummary,
} from "@/lib/api/endpoints/evals";
import { ApiError } from "@/lib/api/errors";
import {
  EVAL_CSV_COLUMNS,
  EvalCaseFormSchema,
  EvalDatasetCreateSchema,
  type EvalCategory,
  type RowValidationError,
} from "@/lib/schemas/evals";
import { triggerBlobDownload } from "@/lib/utils/download";
import { cn } from "@/lib/utils";

import {
  EVAL_CATEGORY_META,
  EVAL_CATEGORY_ORDER,
  extractServerRowErrors,
  formatExpectedSourcesInput,
  getCategoryLabel,
  parseExpectedSourcesInput,
  parseExportedCasesJson,
  validateImportText,
  type ExportedCaseDraft,
} from "./eval-utils";

export interface ImportDatasetModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  workspaceId: string;
  activeDataset: EvalDatasetSummary | null;
  isReadOnly: boolean;
  knownCaseIds: ReadonlyMap<string, string>;
  onDatasetCreated: (dataset: EvalDatasetSummary) => void;
  onImported: (datasetId: string, cases: EvalCaseItem[]) => void;
  onCaseCreatedOrUpdated: (datasetId: string, item: EvalCaseItem) => void;
  onCaseDeleted: (datasetId: string, caseCode: string, caseId: string) => void;
}

type ModalTab = "import" | "create" | "cases";
type ImportFormat = "csv" | "json";
type ImportTarget = "new" | "append";

interface CaseFormDraft {
  editingCaseId: string | null;
  case_code: string;
  category: EvalCategory;
  question: string;
  expected_answer: string;
  expected_sources_text: string;
  should_abstain: boolean;
}

const EMPTY_CASE_FORM: CaseFormDraft = {
  editingCaseId: null,
  case_code: "",
  category: "single_doc",
  question: "",
  expected_answer: "",
  expected_sources_text: "[]",
  should_abstain: false,
};

export function ImportDatasetModal({
  open,
  onOpenChange,
  workspaceId,
  activeDataset,
  isReadOnly,
  knownCaseIds,
  onDatasetCreated,
  onImported,
  onCaseCreatedOrUpdated,
  onCaseDeleted,
}: ImportDatasetModalProps) {
  const queryClient = useQueryClient();
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const [activeTab, setActiveTab] = useState<ModalTab>("import");

  // Import tab state
  const [importTarget, setImportTarget] = useState<ImportTarget>("new");
  const [importFormat, setImportFormat] = useState<ImportFormat>("csv");
  const [importName, setImportName] = useState("");
  const [importDescription, setImportDescription] = useState("");
  const [importPayload, setImportPayload] = useState("");
  const [serverImportErrors, setServerImportErrors] = useState<RowValidationError[]>([]);
  const [importGenericError, setImportGenericError] = useState<string | null>(null);

  // Create tab state
  const [newDatasetName, setNewDatasetName] = useState("");
  const [newDatasetDesc, setNewDatasetDesc] = useState("");
  const [createError, setCreateError] = useState<string | null>(null);

  // Manage cases tab state
  const [caseFormOpen, setCaseFormOpen] = useState(false);
  const [caseForm, setCaseForm] = useState<CaseFormDraft>(EMPTY_CASE_FORM);
  const [caseFormError, setCaseFormError] = useState<string | null>(null);
  const [pendingDelete, setPendingDelete] = useState<{ caseId: string; caseCode: string } | null>(
    null,
  );
  const [exportingFormat, setExportingFormat] = useState<"csv" | "json" | null>(null);

  const datasetReadOnly = isReadOnly || Boolean(activeDataset?.is_seeded_demo);
  const canAppendToActive = Boolean(activeDataset && !datasetReadOnly);

  // Fetch cases lazily strictly when Manage Cases tab is active inside an open modal.
  const casesExportQuery = useQuery({
    queryKey: ["evals", "dataset-cases-export", activeDataset?.id ?? "none"] as const,
    queryFn: async ({ signal }) => {
      if (!activeDataset) {
        return [] as ExportedCaseDraft[];
      }
      const res = await exportEvalDataset(activeDataset.id, "json", signal);
      const rawText = await res.blob.text();
      return parseExportedCasesJson(rawText);
    },
    enabled: open && activeTab === "cases" && Boolean(activeDataset),
    staleTime: 15_000,
  });

  const clientValidation = useMemo(() => {
    if (!importPayload.trim()) {
      return null;
    }
    return validateImportText(importFormat, importPayload);
  }, [importFormat, importPayload]);

  const displayedImportErrors: RowValidationError[] = useMemo(() => {
    if (serverImportErrors.length > 0) {
      return serverImportErrors;
    }
    if (clientValidation && !clientValidation.ok) {
      return clientValidation.errors;
    }
    return [];
  }, [clientValidation, serverImportErrors]);

  const importMutation = useMutation({
    mutationFn: async () => {
      const targetIsAppend = importTarget === "append" && canAppendToActive && activeDataset;
      return importEvalDataset({
        workspace_id: workspaceId,
        dataset_id: targetIsAppend ? activeDataset.id : null,
        name: targetIsAppend ? null : importName.trim(),
        description: targetIsAppend ? null : importDescription.trim() || null,
        format: importFormat,
        payload: importPayload,
      });
    },
    onSuccess: (res) => {
      setServerImportErrors([]);
      setImportGenericError(null);
      setImportPayload("");
      setImportName("");
      setImportDescription("");
      toast.success(`Imported ${res.imported_count} test cases.`);
      void queryClient.invalidateQueries({
        queryKey: ["evals", "dataset-cases-export", res.dataset_id],
      });
      onImported(res.dataset_id, res.cases);
    },
    onError: (err) => {
      const rowErrs = extractServerRowErrors(err);
      if (rowErrs.length > 0) {
        setServerImportErrors(rowErrs);
        setImportGenericError(null);
        return;
      }
      setImportGenericError(
        err instanceof ApiError ? err.message : "Could not import test set. Please try again.",
      );
    },
  });

  const createDatasetMutation = useMutation({
    mutationFn: async (input: { name: string; description: string | null }) =>
      createEvalDataset(workspaceId, input),
    onSuccess: (created) => {
      setNewDatasetName("");
      setNewDatasetDesc("");
      setCreateError(null);
      toast.success(`Created "${created.name}".`);
      onDatasetCreated(created);
      onOpenChange(false);
    },
    onError: (err) => {
      setCreateError(
        err instanceof ApiError ? err.message : "Could not create dataset. Please try again.",
      );
    },
  });

  const saveCaseMutation = useMutation({
    mutationFn: async (draft: CaseFormDraft) => {
      const sourcesParsed = parseExpectedSourcesInput(draft.expected_sources_text);
      if (!sourcesParsed.ok) {
        throw new Error(sourcesParsed.error);
      }
      const validated = EvalCaseFormSchema.safeParse({
        case_code: draft.case_code,
        category: draft.category,
        question: draft.question,
        expected_answer: draft.expected_answer,
        expected_sources: sourcesParsed.sources,
        should_abstain: draft.should_abstain,
      });
      if (!validated.success) {
        throw new Error(validated.error.issues[0]?.message ?? "Please check the case fields.");
      }
      if (draft.editingCaseId) {
        return updateEvalCase(draft.editingCaseId, validated.data);
      }
      if (!activeDataset) {
        throw new Error("Select a dataset before adding test cases.");
      }
      return createEvalCase(activeDataset.id, validated.data);
    },
    onSuccess: (saved, draft) => {
      setCaseFormOpen(false);
      setCaseForm(EMPTY_CASE_FORM);
      setCaseFormError(null);
      toast.success(
        draft.editingCaseId ? `Updated ${saved.case_code}.` : `Added ${saved.case_code}.`,
      );
      if (activeDataset) {
        void queryClient.invalidateQueries({
          queryKey: ["evals", "dataset-cases-export", activeDataset.id],
        });
        onCaseCreatedOrUpdated(activeDataset.id, saved);
      }
    },
    onError: (err) => {
      setCaseFormError(
        err instanceof ApiError
          ? err.message
          : err instanceof Error
            ? err.message
            : "Could not save case.",
      );
    },
  });

  const deleteCaseMutation = useMutation({
    mutationFn: async (target: { caseId: string; caseCode: string }) => {
      await deleteEvalCase(target.caseId);
      return target;
    },
    onSuccess: ({ caseId, caseCode }) => {
      setPendingDelete(null);
      toast.success(`Deleted ${caseCode}.`);
      if (activeDataset) {
        void queryClient.invalidateQueries({
          queryKey: ["evals", "dataset-cases-export", activeDataset.id],
        });
        onCaseDeleted(activeDataset.id, caseCode, caseId);
      }
    },
    onError: (err) => {
      setPendingDelete(null);
      toast.error(err instanceof ApiError ? err.message : "Could not delete evaluation case.");
    },
  });

  const handleFileChange = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.currentTarget.files?.[0];
    event.currentTarget.value = "";
    if (!file) {
      return;
    }
    const lowerName = file.name.toLowerCase();
    if (lowerName.endsWith(".json")) {
      setImportFormat("json");
    } else if (lowerName.endsWith(".csv")) {
      setImportFormat("csv");
    }
    const text = await file.text();
    setImportPayload(text);
    setServerImportErrors([]);
    setImportGenericError(null);
  };

  const handleExport = async (format: "csv" | "json") => {
    if (!activeDataset || exportingFormat !== null) {
      return;
    }
    setExportingFormat(format);
    try {
      const result = await exportEvalDataset(activeDataset.id, format);
      const fallback = `${activeDataset.name.replace(/\s+/g, "_").toLowerCase()}.${format}`;
      triggerBlobDownload(result.blob, result.filename ?? fallback);
      toast.success(`Exported ${format.toUpperCase()} test set.`);
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Could not export dataset.");
    } finally {
      setExportingFormat(null);
    }
  };

  const handleCreateDatasetSubmit = () => {
    const parsed = EvalDatasetCreateSchema.safeParse({
      name: newDatasetName,
      description: newDatasetDesc.trim() ? newDatasetDesc : null,
    });
    if (!parsed.success) {
      setCreateError(parsed.error.issues[0]?.message ?? "Please provide a valid dataset name.");
      return;
    }
    setCreateError(null);
    createDatasetMutation.mutate({
      name: parsed.data.name,
      description: parsed.data.description ?? null,
    });
  };

  const handleOpenAddCase = () => {
    setCaseForm(EMPTY_CASE_FORM);
    setCaseFormError(null);
    setCaseFormOpen(true);
  };

  const handleOpenEditCase = (item: ExportedCaseDraft, caseId: string) => {
    setCaseForm({
      editingCaseId: caseId,
      case_code: item.case_code,
      category: item.category,
      question: item.question,
      expected_answer: item.expected_answer,
      expected_sources_text: formatExpectedSourcesInput(item.expected_sources),
      should_abstain: item.should_abstain,
    });
    setCaseFormError(null);
    setCaseFormOpen(true);
  };

  const isTargetAppend = importTarget === "append" && canAppendToActive;
  const importBlocked =
    isReadOnly ||
    importMutation.isPending ||
    !importPayload.trim() ||
    !clientValidation?.ok ||
    (!isTargetAppend && !importName.trim());

  const anyCaseMutationPending = saveCaseMutation.isPending || deleteCaseMutation.isPending;

  return (
    <>
      <Dialog open={open} onOpenChange={onOpenChange}>
        <DialogContent className="flex max-h-[88vh] flex-col gap-4 overflow-hidden sm:max-w-3xl">
          <DialogHeader>
            <DialogTitle>Import / Manage Evaluation Test Sets</DialogTitle>
            <DialogDescription>
              Validate CSV or JSON golden test sets client-side before importing, create empty
              suites, manage individual cases, or export benchmarks.
            </DialogDescription>
          </DialogHeader>

          {isReadOnly ? (
            <div className="border-border bg-surface-subtle text-muted-foreground flex items-center gap-2 rounded-lg border px-3 py-2 text-xs">
              <Lock className="size-3.5 shrink-0" aria-hidden="true" />
              <span>
                Read-only Demo Workspace — create/import/edit actions are locked, while CSV/JSON
                export remains available.
              </span>
            </div>
          ) : null}

          <Tabs
            value={activeTab}
            onValueChange={(val) => setActiveTab(val as ModalTab)}
            className="flex min-h-0 flex-1 flex-col gap-3"
          >
            <TabsList className="w-full justify-start sm:w-fit">
              <TabsTrigger value="import">Import CSV / JSON</TabsTrigger>
              <TabsTrigger value="create">Create Test Set</TabsTrigger>
              <TabsTrigger value="cases" disabled={!activeDataset}>
                Manage Cases
              </TabsTrigger>
            </TabsList>

            <div className="min-h-0 flex-1 overflow-y-auto pr-1">
              <TabsContent value="import" className="space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <fieldset className="flex items-center gap-2" disabled={importMutation.isPending}>
                    <legend className="sr-only">Import format</legend>
                    {(["csv", "json"] as const).map((fmt) => (
                      <button
                        key={fmt}
                        type="button"
                        role="radio"
                        aria-checked={importFormat === fmt}
                        onClick={() => {
                          setImportFormat(fmt);
                          setServerImportErrors([]);
                          setImportGenericError(null);
                        }}
                        className={cn(
                          "cursor-pointer rounded-md border px-3 py-1 text-xs font-medium uppercase transition-colors",
                          importFormat === fmt
                            ? "border-primary/40 bg-accent text-accent-foreground"
                            : "border-border bg-card text-muted-foreground hover:text-foreground",
                        )}
                      >
                        {fmt}
                      </button>
                    ))}
                  </fieldset>

                  {canAppendToActive && activeDataset ? (
                    <div className="flex items-center gap-2 text-xs">
                      <button
                        type="button"
                        onClick={() => setImportTarget("new")}
                        className={cn(
                          "cursor-pointer rounded-md border px-2.5 py-1 transition-colors",
                          importTarget === "new"
                            ? "border-primary/40 bg-accent text-accent-foreground font-medium"
                            : "border-border text-muted-foreground hover:text-foreground",
                        )}
                      >
                        New test set
                      </button>
                      <button
                        type="button"
                        onClick={() => setImportTarget("append")}
                        className={cn(
                          "cursor-pointer rounded-md border px-2.5 py-1 transition-colors",
                          importTarget === "append"
                            ? "border-primary/40 bg-accent text-accent-foreground font-medium"
                            : "border-border text-muted-foreground hover:text-foreground",
                        )}
                      >
                        Append to {activeDataset.name}
                      </button>
                    </div>
                  ) : null}
                </div>

                {!isTargetAppend ? (
                  <div className="grid gap-3 sm:grid-cols-2">
                    <div className="space-y-1">
                      <label
                        htmlFor="eval-import-name"
                        className="text-foreground block text-xs font-medium"
                      >
                        New test set name
                      </label>
                      <Input
                        id="eval-import-name"
                        value={importName}
                        disabled={isReadOnly || importMutation.isPending}
                        onChange={(e) => setImportName(e.target.value)}
                        placeholder="e.g., SME Policy Golden Set"
                      />
                    </div>
                    <div className="space-y-1">
                      <label
                        htmlFor="eval-import-desc"
                        className="text-foreground block text-xs font-medium"
                      >
                        Description (optional)
                      </label>
                      <Input
                        id="eval-import-desc"
                        value={importDescription}
                        disabled={isReadOnly || importMutation.isPending}
                        onChange={(e) => setImportDescription(e.target.value)}
                        placeholder="Multi-doc compliance benchmark"
                      />
                    </div>
                  </div>
                ) : null}

                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="text-muted-foreground text-xs">
                    CSV columns:{" "}
                    <code className="font-mono text-[11px]">{EVAL_CSV_COLUMNS.join(", ")}</code>
                  </p>
                  <div>
                    <input
                      ref={fileInputRef}
                      type="file"
                      accept=".csv,.json,text/csv,application/json"
                      className="sr-only"
                      aria-label="Upload CSV or JSON file"
                      disabled={isReadOnly || importMutation.isPending}
                      onChange={(e) => void handleFileChange(e)}
                    />
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={isReadOnly || importMutation.isPending}
                      onClick={() => fileInputRef.current?.click()}
                    >
                      <Upload className="size-3.5" aria-hidden="true" />
                      <span>Choose File</span>
                    </Button>
                  </div>
                </div>

                <div className="space-y-1">
                  <label
                    htmlFor="eval-import-payload"
                    className="text-foreground block text-xs font-medium"
                  >
                    CSV or JSON payload
                  </label>
                  <Textarea
                    id="eval-import-payload"
                    value={importPayload}
                    disabled={isReadOnly || importMutation.isPending}
                    onChange={(e) => {
                      setImportPayload(e.target.value);
                      setServerImportErrors([]);
                      setImportGenericError(null);
                    }}
                    placeholder={
                      importFormat === "csv"
                        ? 'case_code,category,question,expected_answer,expected_sources,should_abstain\nT-01,single_doc,"Question?","Answer.","[{""filename"":""Policy.pdf"",""pages"":[1]}]",false'
                        : '[{"case_code":"T-01","category":"single_doc","question":"Question?","expected_answer":"Answer.","expected_sources":[{"filename":"Policy.pdf","pages":[1]}],"should_abstain":false}]'
                    }
                    className="min-h-36 font-mono text-xs"
                  />
                </div>

                {displayedImportErrors.length > 0 ? (
                  <div className="border-status-unresolved-border bg-status-unresolved-bg space-y-2 rounded-lg border p-3">
                    <div className="text-status-unresolved-fg flex items-center gap-2 text-xs font-semibold">
                      <AlertCircle className="size-4 shrink-0" aria-hidden="true" />
                      <span className="tabular-nums">
                        {displayedImportErrors.length}{" "}
                        {displayedImportErrors.length === 1
                          ? "validation error"
                          : "validation errors"}{" "}
                        found — fix before importing
                      </span>
                    </div>
                    <div className="max-h-44 overflow-auto rounded-md border border-status-unresolved-border/60 bg-background">
                      <Table aria-label="Import validation errors">
                        <TableHeader>
                          <TableRow>
                            <TableHead className="w-20">Row</TableHead>
                            <TableHead className="w-36">Field</TableHead>
                            <TableHead>Message</TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {displayedImportErrors.slice(0, 50).map((err, idx) => (
                            <TableRow key={`${err.row}-${err.field}-${idx}`}>
                              <TableCell className="font-mono text-xs">
                                {err.row === 0 ? "Header" : `Row ${err.row}`}
                              </TableCell>
                              <TableCell className="font-mono text-xs">{err.field}</TableCell>
                              <TableCell className="text-xs break-words">{err.message}</TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                    </div>
                  </div>
                ) : clientValidation?.ok ? (
                  <div className="border-status-high-border bg-status-high-bg space-y-2 rounded-lg border p-3">
                    <div className="text-status-high-fg flex items-center gap-2 text-xs font-semibold">
                      <CheckCircle2 className="size-4 shrink-0" aria-hidden="true" />
                      <span className="tabular-nums">
                        {clientValidation.cases.length} valid{" "}
                        {clientValidation.cases.length === 1 ? "case" : "cases"} ready to import
                      </span>
                    </div>
                    <div className="bg-background border-border overflow-auto rounded-md border">
                      <Table aria-label="Import preview">
                        <TableHeader>
                          <TableRow>
                            <TableHead className="w-24">Code</TableHead>
                            <TableHead className="w-36">Category</TableHead>
                            <TableHead>Question</TableHead>
                            <TableHead className="w-24">Abstain</TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {clientValidation.cases.slice(0, 5).map((item) => (
                            <TableRow key={item.case_code}>
                              <TableCell className="font-mono text-xs">{item.case_code}</TableCell>
                              <TableCell className="text-xs">
                                {getCategoryLabel(item.category)}
                              </TableCell>
                              <TableCell
                                className="max-w-xs truncate text-xs"
                                title={item.question}
                              >
                                {item.question}
                              </TableCell>
                              <TableCell className="text-xs">
                                {item.should_abstain ? "Yes" : "No"}
                              </TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                    </div>
                  </div>
                ) : null}

                {importGenericError ? (
                  <p role="alert" className="text-status-unresolved-fg text-xs">
                    {importGenericError}
                  </p>
                ) : null}

                <div className="flex justify-end gap-2 pt-1">
                  <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
                    Close
                  </Button>
                  <Button
                    type="button"
                    disabled={importBlocked}
                    onClick={() => importMutation.mutate()}
                  >
                    {importMutation.isPending ? (
                      <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
                    ) : (
                      <Upload className="size-3.5" aria-hidden="true" />
                    )}
                    <span>Import Cases</span>
                  </Button>
                </div>
              </TabsContent>

              <TabsContent value="create" className="space-y-4">
                <div className="space-y-1">
                  <label
                    htmlFor="eval-create-name"
                    className="text-foreground block text-xs font-medium"
                  >
                    Dataset name
                  </label>
                  <Input
                    id="eval-create-name"
                    value={newDatasetName}
                    disabled={isReadOnly || createDatasetMutation.isPending}
                    onChange={(e) => setNewDatasetName(e.target.value)}
                    placeholder="e.g., Q1 Audit Regression Suite"
                  />
                </div>
                <div className="space-y-1">
                  <label
                    htmlFor="eval-create-desc"
                    className="text-foreground block text-xs font-medium"
                  >
                    Description (optional)
                  </label>
                  <Textarea
                    id="eval-create-desc"
                    value={newDatasetDesc}
                    disabled={isReadOnly || createDatasetMutation.isPending}
                    onChange={(e) => setNewDatasetDesc(e.target.value)}
                    placeholder="Describe documents and question categories covered."
                    className="min-h-20"
                  />
                </div>
                {createError ? (
                  <p role="alert" className="text-status-unresolved-fg text-xs">
                    {createError}
                  </p>
                ) : null}
                <div className="flex justify-end gap-2 pt-1">
                  <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
                    Cancel
                  </Button>
                  <Button
                    type="button"
                    disabled={
                      isReadOnly || createDatasetMutation.isPending || !newDatasetName.trim()
                    }
                    onClick={handleCreateDatasetSubmit}
                  >
                    {createDatasetMutation.isPending ? (
                      <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
                    ) : (
                      <Plus className="size-3.5" aria-hidden="true" />
                    )}
                    <span>Create Dataset</span>
                  </Button>
                </div>
              </TabsContent>

              <TabsContent value="cases" className="space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={!activeDataset || exportingFormat !== null}
                      onClick={() => void handleExport("csv")}
                    >
                      {exportingFormat === "csv" ? (
                        <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
                      ) : (
                        <Download className="size-3.5" aria-hidden="true" />
                      )}
                      <span>Export CSV</span>
                    </Button>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={!activeDataset || exportingFormat !== null}
                      onClick={() => void handleExport("json")}
                    >
                      {exportingFormat === "json" ? (
                        <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
                      ) : (
                        <Download className="size-3.5" aria-hidden="true" />
                      )}
                      <span>Export JSON</span>
                    </Button>
                  </div>

                  <Button
                    type="button"
                    size="sm"
                    disabled={datasetReadOnly || anyCaseMutationPending}
                    onClick={handleOpenAddCase}
                  >
                    <Plus className="size-3.5" aria-hidden="true" />
                    <span>Add Case</span>
                  </Button>
                </div>

                {caseFormOpen ? (
                  <div className="border-border bg-surface-subtle space-y-3 rounded-lg border p-3.5">
                    <div className="flex items-center justify-between">
                      <h4 className="text-foreground text-xs font-semibold">
                        {caseForm.editingCaseId ? "Edit Test Case" : "New Test Case"}
                      </h4>
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        disabled={saveCaseMutation.isPending}
                        onClick={() => {
                          setCaseFormOpen(false);
                          setCaseFormError(null);
                        }}
                      >
                        Cancel
                      </Button>
                    </div>
                    <div className="grid gap-3 sm:grid-cols-2">
                      <div className="space-y-1">
                        <label
                          htmlFor="case-form-code"
                          className="text-foreground block text-xs font-medium"
                        >
                          Case Code
                        </label>
                        <Input
                          id="case-form-code"
                          value={caseForm.case_code}
                          onChange={(e) =>
                            setCaseForm((prev) => ({ ...prev, case_code: e.target.value }))
                          }
                          placeholder="T-37"
                          className="font-mono"
                        />
                      </div>
                      <div className="space-y-1">
                        <label
                          htmlFor="case-form-category"
                          className="text-foreground block text-xs font-medium"
                        >
                          Category
                        </label>
                        <Select
                          value={caseForm.category}
                          onValueChange={(val) =>
                            setCaseForm((prev) => ({ ...prev, category: val as EvalCategory }))
                          }
                        >
                          <SelectTrigger id="case-form-category" className="w-full">
                            <SelectValue />
                          </SelectTrigger>
                          <SelectContent>
                            {EVAL_CATEGORY_ORDER.map((cat) => (
                              <SelectItem key={cat} value={cat}>
                                {EVAL_CATEGORY_META[cat].label}
                              </SelectItem>
                            ))}
                          </SelectContent>
                        </Select>
                      </div>
                    </div>

                    <div className="space-y-1">
                      <label
                        htmlFor="case-form-question"
                        className="text-foreground block text-xs font-medium"
                      >
                        Question
                      </label>
                      <Textarea
                        id="case-form-question"
                        value={caseForm.question}
                        onChange={(e) =>
                          setCaseForm((prev) => ({ ...prev, question: e.target.value }))
                        }
                        className="min-h-16"
                      />
                    </div>

                    <div className="space-y-1">
                      <label
                        htmlFor="case-form-expected-answer"
                        className="text-foreground block text-xs font-medium"
                      >
                        Expected Answer
                      </label>
                      <Textarea
                        id="case-form-expected-answer"
                        value={caseForm.expected_answer}
                        onChange={(e) =>
                          setCaseForm((prev) => ({ ...prev, expected_answer: e.target.value }))
                        }
                        className="min-h-16"
                      />
                    </div>

                    <div className="space-y-1">
                      <label
                        htmlFor="case-form-sources"
                        className="text-foreground block text-xs font-medium"
                      >
                        Expected Sources (JSON array)
                      </label>
                      <Textarea
                        id="case-form-sources"
                        value={caseForm.expected_sources_text}
                        onChange={(e) =>
                          setCaseForm((prev) => ({
                            ...prev,
                            expected_sources_text: e.target.value,
                          }))
                        }
                        className="min-h-16 font-mono text-xs"
                      />
                    </div>

                    <div className="flex items-center justify-between gap-3">
                      <label className="text-foreground inline-flex items-center gap-2 text-xs">
                        <Checkbox
                          checked={caseForm.should_abstain}
                          onCheckedChange={(checked) =>
                            setCaseForm((prev) => ({
                              ...prev,
                              should_abstain: checked === true,
                            }))
                          }
                        />
                        <span>Should abstain (unanswerable trap)</span>
                      </label>

                      <Button
                        type="button"
                        size="sm"
                        disabled={saveCaseMutation.isPending || datasetReadOnly}
                        onClick={() => saveCaseMutation.mutate(caseForm)}
                      >
                        {saveCaseMutation.isPending ? (
                          <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
                        ) : null}
                        <span>Save Case</span>
                      </Button>
                    </div>

                    {caseFormError ? (
                      <p role="alert" className="text-status-unresolved-fg text-xs">
                        {caseFormError}
                      </p>
                    ) : null}
                  </div>
                ) : null}

                {casesExportQuery.isPending ? (
                  <div className="space-y-2">
                    <Skeleton className="h-9 w-full" />
                    <Skeleton className="h-9 w-full" />
                    <Skeleton className="h-9 w-full" />
                  </div>
                ) : casesExportQuery.isError ? (
                  <div className="border-border bg-surface-subtle flex items-center justify-between gap-3 rounded-lg border px-3 py-3 text-xs">
                    <span className="text-status-unresolved-fg">Could not load dataset cases.</span>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      onClick={() => void casesExportQuery.refetch()}
                    >
                      Retry
                    </Button>
                  </div>
                ) : (casesExportQuery.data ?? []).length === 0 ? (
                  <p className="text-muted-foreground py-6 text-center text-xs">
                    This dataset has no test cases yet. Add one above or import a CSV/JSON file.
                  </p>
                ) : (
                  <div className="border-border overflow-auto rounded-lg border">
                    <Table aria-label="Dataset test cases">
                      <TableHeader>
                        <TableRow>
                          <TableHead className="w-20">Code</TableHead>
                          <TableHead className="w-36">Category</TableHead>
                          <TableHead>Question</TableHead>
                          <TableHead className="w-24 text-right">Actions</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {(casesExportQuery.data ?? []).map((item) => {
                          const knownId = knownCaseIds.get(item.case_code) ?? null;
                          const canMutateRow =
                            !datasetReadOnly && Boolean(knownId) && !anyCaseMutationPending;
                          const tooltipText = datasetReadOnly
                            ? "Read-only dataset — create a personal dataset to edit cases."
                            : !knownId
                              ? "Run or re-import this dataset to enable editing/deleting this case."
                              : null;

                          return (
                            <TableRow key={item.case_code}>
                              <TableCell className="font-mono text-xs">
                                <div className="flex items-center gap-1.5">
                                  <span>{item.case_code}</span>
                                  {item.should_abstain ? (
                                    <Badge variant="notFound" className="px-1.5 py-0 text-[10px]">
                                      Abstain
                                    </Badge>
                                  ) : null}
                                </div>
                              </TableCell>
                              <TableCell className="text-xs">
                                {getCategoryLabel(item.category)}
                              </TableCell>
                              <TableCell
                                className="max-w-xs truncate text-xs"
                                title={item.question}
                              >
                                {item.question}
                              </TableCell>
                              <TableCell className="text-right">
                                <div className="inline-flex items-center justify-end gap-1">
                                  <Tooltip>
                                    <TooltipTrigger asChild>
                                      <span tabIndex={tooltipText ? 0 : -1} className="inline-flex">
                                        <Button
                                          type="button"
                                          variant="ghost"
                                          size="icon-sm"
                                          aria-label={`Edit ${item.case_code}`}
                                          disabled={!canMutateRow}
                                          onClick={() =>
                                            knownId && handleOpenEditCase(item, knownId)
                                          }
                                        >
                                          <Pencil className="size-3.5" aria-hidden="true" />
                                        </Button>
                                      </span>
                                    </TooltipTrigger>
                                    {tooltipText ? (
                                      <TooltipContent>{tooltipText}</TooltipContent>
                                    ) : null}
                                  </Tooltip>

                                  <Tooltip>
                                    <TooltipTrigger asChild>
                                      <span tabIndex={tooltipText ? 0 : -1} className="inline-flex">
                                        <Button
                                          type="button"
                                          variant="ghost"
                                          size="icon-sm"
                                          aria-label={`Delete ${item.case_code}`}
                                          disabled={!canMutateRow}
                                          onClick={() =>
                                            knownId &&
                                            setPendingDelete({
                                              caseId: knownId,
                                              caseCode: item.case_code,
                                            })
                                          }
                                        >
                                          <Trash2 className="size-3.5" aria-hidden="true" />
                                        </Button>
                                      </span>
                                    </TooltipTrigger>
                                    {tooltipText ? (
                                      <TooltipContent>{tooltipText}</TooltipContent>
                                    ) : null}
                                  </Tooltip>
                                </div>
                              </TableCell>
                            </TableRow>
                          );
                        })}
                      </TableBody>
                    </Table>
                  </div>
                )}
              </TabsContent>
            </div>
          </Tabs>
        </DialogContent>
      </Dialog>

      <AlertDialog
        open={pendingDelete !== null}
        onOpenChange={(nextOpen) => {
          if (!nextOpen && !deleteCaseMutation.isPending) {
            setPendingDelete(null);
          }
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete {pendingDelete?.caseCode}?</AlertDialogTitle>
            <AlertDialogDescription>
              This removes the test case from the dataset and deletes its past results on future
              runs.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={deleteCaseMutation.isPending}>Cancel</AlertDialogCancel>
            <AlertDialogAction
              disabled={deleteCaseMutation.isPending}
              onClick={() => pendingDelete && deleteCaseMutation.mutate(pendingDelete)}
            >
              Delete
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}
