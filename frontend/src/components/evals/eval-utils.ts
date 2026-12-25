import type { TraceStepView } from "@/components/inspector/trace-timeline";
import type { EvalRunSummary } from "@/lib/api/endpoints/evals";
import { ApiError } from "@/lib/api/errors";
import {
  EVAL_CSV_COLUMNS,
  EvalCategorySchema,
  ExpectedSourceSchema,
  RootCauseTagSchema,
  parseCsvRows,
  parseEvalDatasetCsv,
  parseEvalDatasetJson,
  type EvalCategory,
  type EvalImportParseResult,
  type ExpectedSource,
  type RootCauseTag,
  type RowValidationError,
} from "@/lib/schemas/evals";

export const ALL_FILTER_SENTINEL = "__all__" as const;
export const DEFAULT_JUDGE_SENTINEL = "__workspace_default__" as const;

export const DEFAULT_PACING_DELAY_MS = 1500;
export const MAX_PACING_DELAY_MS = 60_000;
export const PACING_DELAY_PRESETS = [
  { label: "0 ms", value: 0 },
  { label: "1.5 s", value: 1500 },
  { label: "3 s", value: 3000 },
  { label: "4.5 s", value: 4500 },
] as const;

export const EVAL_KPI_TARGETS = {
  retrievalRecall: 0.85,
  faithfulness: 0.95,
  answerCorrectness: 0.85,
  abstainAccuracy: 1.0,
  singleHopLatencyMs: 3000,
  multiHopLatencyMs: 6000,
} as const;

export interface CategoryMeta {
  value: EvalCategory;
  label: string;
  shortLabel: string;
}

export const EVAL_CATEGORY_ORDER: readonly EvalCategory[] = [
  "single_doc",
  "multi_doc_cross_check",
  "scanned_table",
  "unanswerable",
] as const;

export const EVAL_CATEGORY_META: Readonly<Record<EvalCategory, CategoryMeta>> = {
  single_doc: { value: "single_doc", label: "Single-Doc", shortLabel: "Single-Doc" },
  multi_doc_cross_check: {
    value: "multi_doc_cross_check",
    label: "Multi-Doc Cross-Check",
    shortLabel: "Multi-Doc",
  },
  scanned_table: { value: "scanned_table", label: "Scanned/Table", shortLabel: "Scanned/Table" },
  unanswerable: { value: "unanswerable", label: "Unanswerable", shortLabel: "Unanswerable" },
};

export interface BadgeMeta {
  label: string;
  variant: "high" | "medium" | "unresolved" | "notFound" | "crossChecked" | "conflict" | "outline";
}

export const EVAL_RESULT_STATUS_ORDER = [
  "passed",
  "needs_review",
  "failed",
  "error",
  "pending",
] as const;

export type EvalResultStatus = (typeof EVAL_RESULT_STATUS_ORDER)[number];

export const EVAL_RESULT_STATUS_META: Readonly<Record<string, BadgeMeta>> = {
  passed: { label: "Passed", variant: "high" },
  needs_review: { label: "Needs Review", variant: "medium" },
  failed: { label: "Failed", variant: "unresolved" },
  error: { label: "Error", variant: "unresolved" },
  pending: { label: "Pending", variant: "notFound" },
};

export const EVAL_RUN_STATUS_META: Readonly<Record<string, BadgeMeta>> = {
  queued: { label: "Queued", variant: "crossChecked" },
  running: { label: "Running", variant: "crossChecked" },
  paused_rate_limit: { label: "Paused (Rate Limit)", variant: "conflict" },
  completed: { label: "Completed", variant: "high" },
  failed: { label: "Failed", variant: "unresolved" },
  cancelled: { label: "Cancelled", variant: "notFound" },
};

export const ROOT_CAUSE_META: Readonly<
  Record<RootCauseTag, { value: RootCauseTag; label: string }>
> = {
  none: { value: "none", label: "None" },
  ingestion: { value: "ingestion", label: "Ingestion" },
  retrieval: { value: "retrieval", label: "Retrieval" },
  reasoning: { value: "reasoning", label: "Reasoning" },
  hallucination: { value: "hallucination", label: "Hallucination" },
};

export const ROOT_CAUSE_OPTIONS = RootCauseTagSchema.options.map((tag) => ROOT_CAUSE_META[tag]);

export function getCategoryLabel(category: string): string {
  const parsed = EvalCategorySchema.safeParse(category);
  return parsed.success ? EVAL_CATEGORY_META[parsed.data].label : category;
}

export function getResultStatusMeta(status: string): BadgeMeta {
  return EVAL_RESULT_STATUS_META[status] ?? { label: status, variant: "notFound" };
}

export function getRunStatusMeta(status: string): BadgeMeta {
  return EVAL_RUN_STATUS_META[status] ?? { label: status, variant: "notFound" };
}

export function getRootCauseLabel(tag: string): string {
  const parsed = RootCauseTagSchema.safeParse(tag);
  return parsed.success ? ROOT_CAUSE_META[parsed.data].label : tag;
}

export function getPipelineModeLabel(mode: string): string {
  if (mode === "basic_baseline") {
    return "Basic Vector RAG";
  }
  if (mode === "provena") {
    return "Provena (Hybrid + Agentic)";
  }
  return mode;
}

export function isActiveRunStatus(status: string | null | undefined): boolean {
  return status === "queued" || status === "running";
}

export function isResumableRunStatus(status: string | null | undefined): boolean {
  return status === "paused_rate_limit" || status === "failed";
}

/**
 * Checks unexpected and duplicate CSV columns (matching `dataset_service.py`) on top of
 * `parseEvalDatasetCsv` without altering the shared schema parser used by existing tests.
 */
export function validateImportText(
  format: "csv" | "json",
  rawText: string,
  existingCodes?: Iterable<string>,
): EvalImportParseResult {
  if (format === "json") {
    return parseEvalDatasetJson(rawText, existingCodes);
  }

  const headerErrors: RowValidationError[] = [];
  const cleaned = rawText.startsWith("\uFEFF") ? rawText.slice(1) : rawText;
  if (cleaned.trim()) {
    try {
      const rows = parseCsvRows(cleaned);
      const rawHeaders = (rows[0] ?? []).map((h) => h.normalize("NFC").trim());
      const expectedSet = new Set<string>(EVAL_CSV_COLUMNS);
      const seenHeaders = new Set<string>();
      for (const col of rawHeaders) {
        if (!expectedSet.has(col)) {
          headerErrors.push({
            row: 0,
            field: col || "header",
            message: `Unexpected CSV column '${col}'.`,
          });
        }
        if (seenHeaders.has(col)) {
          headerErrors.push({
            row: 0,
            field: "header",
            message: `Duplicate CSV column '${col}'.`,
          });
        }
        seenHeaders.add(col);
      }
    } catch {
      // Let parseEvalDatasetCsv report malformed CSV quoting cleanly.
    }
  }

  const result = parseEvalDatasetCsv(rawText, existingCodes);
  if (headerErrors.length === 0) {
    return result;
  }
  if (result.ok) {
    return { ok: false, errors: headerErrors };
  }
  return { ok: false, errors: [...headerErrors, ...result.errors] };
}

export function extractServerRowErrors(error: unknown): RowValidationError[] {
  if (!(error instanceof ApiError) || !Array.isArray(error.details)) {
    return [];
  }
  const out: RowValidationError[] = [];
  for (const item of error.details) {
    if (item && typeof item === "object" && !Array.isArray(item)) {
      const rec = item as Record<string, unknown>;
      const row = typeof rec.row === "number" && Number.isFinite(rec.row) ? rec.row : 0;
      const field = typeof rec.field === "string" && rec.field.trim() ? rec.field : "validation";
      const message =
        typeof rec.message === "string" && rec.message.trim()
          ? rec.message
          : typeof rec.msg === "string" && rec.msg.trim()
            ? rec.msg
            : "Invalid value.";
      out.push({ row, field, message });
    }
  }
  return out;
}

export function formatExpectedSourcesInput(sources: readonly Record<string, unknown>[]): string {
  if (!sources || sources.length === 0) {
    return "[]";
  }
  return JSON.stringify(sources, null, 2);
}

export function parseExpectedSourcesInput(
  rawText: string,
): { ok: true; sources: ExpectedSource[] } | { ok: false; error: string } {
  const trimmed = rawText.trim();
  if (!trimmed) {
    return { ok: true, sources: [] };
  }
  let parsedJson: unknown;
  try {
    parsedJson = JSON.parse(trimmed);
  } catch {
    return {
      ok: false,
      error: 'Expected sources must be valid JSON (e.g. [{"filename":"Policy.pdf","pages":[1]}]).',
    };
  }
  if (!Array.isArray(parsedJson)) {
    return { ok: false, error: "Expected sources must be a JSON array." };
  }
  const normalized: ExpectedSource[] = [];
  for (let i = 0; i < parsedJson.length; i += 1) {
    const check = ExpectedSourceSchema.safeParse(parsedJson[i]);
    if (!check.success) {
      return {
        ok: false,
        error: `Source #${i + 1}: ${check.error.issues[0]?.message ?? "invalid entry."}`,
      };
    }
    normalized.push(check.data);
  }
  return { ok: true, sources: normalized };
}

export interface FormattedSourceChip {
  filename: string;
  pagesLabel: string | null;
}

export function formatSourceList(
  rawSources: readonly Record<string, unknown>[],
): FormattedSourceChip[] {
  const chips: FormattedSourceChip[] = [];
  for (const item of rawSources) {
    const filename =
      typeof item.filename === "string" && item.filename.trim()
        ? item.filename.trim()
        : typeof item.document_filename === "string" && item.document_filename.trim()
          ? item.document_filename.trim()
          : "";
    if (!filename) {
      continue;
    }

    const pagesRaw = Array.isArray(item.pages)
      ? item.pages
      : Array.isArray(item.page_numbers)
        ? item.page_numbers
        : typeof item.primary_page === "number"
          ? [item.primary_page]
          : [];

    const pages = Array.from(
      new Set(
        pagesRaw.filter((p): p is number => typeof p === "number" && Number.isInteger(p) && p >= 1),
      ),
    ).sort((a, b) => a - b);

    chips.push({
      filename,
      pagesLabel: pages.length > 0 ? `p.${pages.join(", ")}` : null,
    });
  }
  return chips;
}

export function formatDeltaPercentPoints(deltaRatio: number | null | undefined): string | null {
  if (deltaRatio === null || deltaRatio === undefined || !Number.isFinite(deltaRatio)) {
    return null;
  }
  const pp = deltaRatio * 100;
  const rounded = Math.abs(pp) < 0.05 ? 0 : pp;
  const prefix = rounded > 0 ? "+" : "";
  return `${prefix}${rounded.toFixed(1)} pp`;
}

export function formatDeltaMs(deltaMs: number | null | undefined): string | null {
  if (deltaMs === null || deltaMs === undefined || !Number.isFinite(deltaMs)) {
    return null;
  }
  const abs = Math.abs(deltaMs);
  const sign = deltaMs > 0 ? "+" : deltaMs < 0 ? "-" : "";
  if (abs < 1000) {
    return `${sign}${Math.round(abs)} ms`;
  }
  return `${sign}${(abs / 1000).toFixed(abs < 10_000 ? 2 : 1)} s`;
}

export function formatDeltaCostUsd(deltaUsd: number | null | undefined): string | null {
  if (deltaUsd === null || deltaUsd === undefined || !Number.isFinite(deltaUsd)) {
    return null;
  }
  if (Math.abs(deltaUsd) < 0.000001) {
    return "$0.00";
  }
  const sign = deltaUsd > 0 ? "+" : "-";
  const abs = Math.abs(deltaUsd);
  return abs < 0.01 ? `${sign}$${abs.toFixed(4)}` : `${sign}$${abs.toFixed(2)}`;
}

export function getDeltaTone(
  delta: number | null | undefined,
  higherIsBetter: boolean,
): "positive" | "negative" | "neutral" {
  if (delta === null || delta === undefined || !Number.isFinite(delta) || Math.abs(delta) < 1e-6) {
    return "neutral";
  }
  const improved = higherIsBetter ? delta > 0 : delta < 0;
  return improved ? "positive" : "negative";
}

export function normalizeTraceSnapshot(
  rawSteps: readonly Record<string, unknown>[],
): TraceStepView[] {
  const out: TraceStepView[] = [];
  for (let i = 0; i < rawSteps.length; i += 1) {
    const step = rawSteps[i];
    if (!step || typeof step !== "object") {
      continue;
    }
    const stepOrder =
      typeof step.step_order === "number" && Number.isFinite(step.step_order)
        ? step.step_order
        : i + 1;
    const stepType =
      typeof step.step_type === "string" && step.step_type.trim() ? step.step_type : "step";
    const label = typeof step.label === "string" && step.label.trim() ? step.label : stepType;
    const referencedFiles = Array.isArray(step.referenced_files)
      ? step.referenced_files.filter((f): f is string => typeof f === "string" && f.length > 0)
      : [];
    const retrievedCount =
      typeof step.retrieved_count === "number" && Number.isFinite(step.retrieved_count)
        ? step.retrieved_count
        : 0;
    const keptCount =
      typeof step.kept_count === "number" && Number.isFinite(step.kept_count) ? step.kept_count : 0;
    const durationMs =
      typeof step.duration_ms === "number" && Number.isFinite(step.duration_ms)
        ? step.duration_ms
        : 0;
    const status = typeof step.status === "string" && step.status.trim() ? step.status : "ok";
    const summaryCandidate =
      step.summary && typeof step.summary === "object" && !Array.isArray(step.summary)
        ? (step.summary as Record<string, unknown>)
        : step.output_summary_json &&
            typeof step.output_summary_json === "object" &&
            !Array.isArray(step.output_summary_json)
          ? (step.output_summary_json as Record<string, unknown>)
          : null;

    out.push({
      step_order: stepOrder,
      step_type: stepType,
      label,
      referenced_files: referencedFiles,
      retrieved_count: retrievedCount,
      kept_count: keptCount,
      duration_ms: durationMs,
      status,
      summary: summaryCandidate,
    });
  }
  return out;
}

export function pickDefaultComparisonPair(
  runs: readonly EvalRunSummary[],
): { baselineId: string; candidateId: string } | null {
  if (runs.length < 2) {
    return null;
  }
  const latestBaseline = runs.find((r) => r.pipeline_mode === "basic_baseline");
  const latestProvena = runs.find((r) => r.pipeline_mode === "provena");
  if (latestBaseline && latestProvena && latestBaseline.id !== latestProvena.id) {
    return { baselineId: latestBaseline.id, candidateId: latestProvena.id };
  }
  const first = runs[0];
  const second = runs[1];
  if (!first || !second) {
    return null;
  }
  return { baselineId: second.id, candidateId: first.id };
}

export function encodeJudgeOption(providerId: string, modelId: string): string {
  return `${providerId}::${modelId}`;
}

export function decodeJudgeOption(encoded: string): {
  judgeProviderId: string | null;
  judgeModelId: string | null;
} {
  if (!encoded || encoded === DEFAULT_JUDGE_SENTINEL) {
    return { judgeProviderId: null, judgeModelId: null };
  }
  const sep = encoded.indexOf("::");
  if (sep <= 0 || sep >= encoded.length - 2) {
    return { judgeProviderId: null, judgeModelId: null };
  }
  return {
    judgeProviderId: encoded.slice(0, sep),
    judgeModelId: encoded.slice(sep + 2),
  };
}

export function formatRunOptionLabel(run: EvalRunSummary): string {
  const mode = getPipelineModeLabel(run.pipeline_mode);
  const status = getRunStatusMeta(run.status).label;
  return `${mode} · ${status} (${run.completed_cases}/${run.total_cases})`;
}

export function formatShortTimestamp(iso: string | null | undefined): string {
  if (!iso) {
    return "";
  }
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return "";
  }
  try {
    return new Intl.DateTimeFormat("en", {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    }).format(date);
  } catch {
    return iso.slice(0, 16);
  }
}

export interface ExportedCaseDraft {
  case_code: string;
  category: EvalCategory;
  question: string;
  expected_answer: string;
  expected_sources: Record<string, unknown>[];
  should_abstain: boolean;
}

export function parseExportedCasesJson(rawText: string): ExportedCaseDraft[] {
  const parsed: unknown = JSON.parse(rawText);
  const list = Array.isArray(parsed)
    ? parsed
    : parsed && typeof parsed === "object" && "cases" in parsed && Array.isArray(parsed.cases)
      ? parsed.cases
      : [];

  const out: ExportedCaseDraft[] = [];
  for (const item of list) {
    if (!item || typeof item !== "object" || Array.isArray(item)) {
      continue;
    }
    const rec = item as Record<string, unknown>;
    const caseCode = typeof rec.case_code === "string" ? rec.case_code : "";
    if (!caseCode) {
      continue;
    }
    const catCheck = EvalCategorySchema.safeParse(rec.category);
    out.push({
      case_code: caseCode,
      category: catCheck.success ? catCheck.data : "single_doc",
      question: typeof rec.question === "string" ? rec.question : "",
      expected_answer: typeof rec.expected_answer === "string" ? rec.expected_answer : "",
      expected_sources: Array.isArray(rec.expected_sources)
        ? rec.expected_sources.filter(
            (s): s is Record<string, unknown> =>
              Boolean(s) && typeof s === "object" && !Array.isArray(s),
          )
        : [],
      should_abstain: rec.should_abstain === true,
    });
  }
  return out;
}
