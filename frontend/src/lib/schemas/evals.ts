import { z } from "./zod-config";

/** Exact column order enforced by `backend/src/provena/evaluation/dataset_service.py`. */
export const EVAL_CSV_COLUMNS = [
  "case_code",
  "category",
  "question",
  "expected_answer",
  "expected_sources",
  "should_abstain",
] as const;

export const EvalCategorySchema = z.enum([
  "single_doc",
  "multi_doc_cross_check",
  "scanned_table",
  "unanswerable",
]);
export type EvalCategory = z.infer<typeof EvalCategorySchema>;

export const RootCauseTagSchema = z.enum([
  "none",
  "ingestion",
  "retrieval",
  "reasoning",
  "hallucination",
]);
export type RootCauseTag = z.infer<typeof RootCauseTagSchema>;

export const ExpectedSourceSchema = z.strictObject({
  filename: z
    .string()
    .transform((v) => v.normalize("NFC").trim())
    .refine((v) => v.length > 0, "requires a non-empty string 'filename'."),
  pages: z
    .array(z.number().int().min(1, "pages must be positive integers."))
    .default([])
    .transform((pages) => Array.from(new Set(pages)).sort((a, b) => a - b)),
});
export type ExpectedSource = z.infer<typeof ExpectedSourceSchema>;

export const EvalCaseFormSchema = z.strictObject({
  case_code: z
    .string()
    .transform((v) => v.normalize("NFC").trim())
    .refine((v) => v.length >= 1 && v.length <= 64, "case_code must be 1–64 characters."),
  category: EvalCategorySchema,
  question: z
    .string()
    .transform((v) => v.normalize("NFC").trim())
    .refine((v) => v.length >= 1 && v.length <= 10_000, "question must be 1–10,000 characters."),
  expected_answer: z
    .string()
    .transform((v) => v.normalize("NFC").trim())
    .refine(
      (v) => v.length >= 1 && v.length <= 10_000,
      "expected_answer must be 1–10,000 characters.",
    ),
  expected_sources: z.array(ExpectedSourceSchema).default([]),
  should_abstain: z.boolean().default(false),
});
export type NormalizedEvalCaseInput = z.infer<typeof EvalCaseFormSchema>;

export const EvalDatasetCreateSchema = z.strictObject({
  name: z
    .string()
    .transform((v) => v.normalize("NFC").trim())
    .refine((v) => v.length >= 1 && v.length <= 200, "Dataset name must be 1–200 characters."),
  description: z
    .string()
    .transform((v) => v.normalize("NFC").trim())
    .refine((v) => v.length <= 1000, "Dataset description must be at most 1,000 characters.")
    .nullable()
    .optional(),
});

export const EvalResultPatchSchema = z.strictObject({
  root_cause_tag: RootCauseTagSchema,
  root_cause_note: z
    .string()
    .transform((v) => v.normalize("NFC").trim())
    .refine((v) => v.length <= 2000, "root_cause_note must be at most 2,000 characters.")
    .nullable()
    .optional(),
});

export interface RowValidationError {
  row: number;
  field: string;
  message: string;
}

export type EvalImportParseResult =
  { ok: true; cases: NormalizedEvalCaseInput[] } | { ok: false; errors: RowValidationError[] };

function stripBom(text: string): string {
  return text.startsWith("\uFEFF") ? text.slice(1) : text;
}

/** Minimal RFC-4180 CSV parser preserving UTF-8 Bengali characters, quoted commas, and newlines. */
export function parseCsvRows(input: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let field = "";
  let inQuotes = false;

  for (let i = 0; i < input.length; i += 1) {
    const ch = input[i] as string;
    const next = input[i + 1];

    if (inQuotes) {
      if (ch === '"' && next === '"') {
        field += '"';
        i += 1;
      } else if (ch === '"') {
        inQuotes = false;
      } else {
        field += ch;
      }
      continue;
    }

    if (ch === '"' && field.length === 0) {
      inQuotes = true;
    } else if (ch === ",") {
      row.push(field);
      field = "";
    } else if (ch === "\r" && next === "\n") {
      row.push(field);
      rows.push(row);
      row = [];
      field = "";
      i += 1;
    } else if (ch === "\n" || ch === "\r") {
      row.push(field);
      rows.push(row);
      row = [];
      field = "";
    } else {
      field += ch;
    }
  }

  if (inQuotes) {
    throw new Error("Unterminated quoted field in CSV input.");
  }

  if (field.length > 0 || row.length > 0) {
    row.push(field);
    rows.push(row);
  }

  return rows.filter((cells) => cells.some((cell) => cell.trim().length > 0));
}

function validateExpectedSources(
  raw: unknown,
  row: number,
  errors: RowValidationError[],
): ExpectedSource[] {
  if (!Array.isArray(raw)) {
    errors.push({
      row,
      field: "expected_sources",
      message: "expected_sources must be a JSON array.",
    });
    return [];
  }

  const normalized: ExpectedSource[] = [];
  for (let i = 0; i < raw.length; i += 1) {
    const parsed = ExpectedSourceSchema.safeParse(raw[i]);
    if (!parsed.success) {
      const detail = parsed.error.issues[0]?.message ?? "invalid entry.";
      errors.push({
        row,
        field: "expected_sources",
        message: `Entry #${i + 1}: ${detail}`,
      });
      continue;
    }
    normalized.push(parsed.data);
  }
  return normalized;
}

function validateRawCaseObject(
  raw: Record<string, unknown>,
  options: {
    row: number;
    fromCsv: boolean;
    seenCodes: Set<string>;
    existingCodes: Set<string>;
    errors: RowValidationError[];
  },
): NormalizedEvalCaseInput | null {
  const { row, fromCsv, seenCodes, existingCodes, errors } = options;
  const startErrors = errors.length;

  const requireText = (field: string, maxLen: number): string => {
    const val = raw[field];
    if (typeof val !== "string") {
      errors.push({ row, field, message: `${field} must be a non-empty string.` });
      return "";
    }
    const cleaned = val.normalize("NFC").trim();
    if (!cleaned) {
      errors.push({ row, field, message: `${field} must not be empty.` });
      return "";
    }
    if (cleaned.length > maxLen) {
      errors.push({ row, field, message: `${field} must be at most ${maxLen} characters.` });
      return "";
    }
    return cleaned;
  };

  const caseCode = requireText("case_code", 64);
  if (caseCode) {
    if (existingCodes.has(caseCode)) {
      errors.push({
        row,
        field: "case_code",
        message: `case_code '${caseCode}' already exists in dataset.`,
      });
    } else if (seenCodes.has(caseCode)) {
      errors.push({
        row,
        field: "case_code",
        message: `Duplicate case_code '${caseCode}' in import.`,
      });
    } else {
      seenCodes.add(caseCode);
    }
  }

  const rawCategory = typeof raw.category === "string" ? raw.category.trim() : raw.category;
  const catParsed = EvalCategorySchema.safeParse(rawCategory);
  if (!catParsed.success) {
    errors.push({
      row,
      field: "category",
      message: `category must be one of: ${EvalCategorySchema.options.join(", ")}.`,
    });
  }

  const question = requireText("question", 10_000);
  const expectedAnswer = requireText("expected_answer", 10_000);

  let expectedSources: ExpectedSource[] = [];
  if (fromCsv) {
    const rawSources = raw.expected_sources;
    if (typeof rawSources !== "string" || !rawSources.trim()) {
      errors.push({
        row,
        field: "expected_sources",
        message: "expected_sources must be a non-empty JSON array string.",
      });
    } else {
      try {
        const parsedJson: unknown = JSON.parse(rawSources);
        expectedSources = validateExpectedSources(parsedJson, row, errors);
      } catch {
        errors.push({
          row,
          field: "expected_sources",
          message: "expected_sources is not valid JSON.",
        });
      }
    }
  } else {
    expectedSources = validateExpectedSources(raw.expected_sources ?? [], row, errors);
  }

  let shouldAbstain = false;
  if (fromCsv) {
    const rawBool =
      typeof raw.should_abstain === "string" ? raw.should_abstain.trim().toLowerCase() : "";
    if (rawBool === "true") {
      shouldAbstain = true;
    } else if (rawBool === "false") {
      shouldAbstain = false;
    } else {
      errors.push({
        row,
        field: "should_abstain",
        message: "should_abstain must be 'true' or 'false'.",
      });
    }
  } else if (typeof raw.should_abstain === "boolean") {
    shouldAbstain = raw.should_abstain;
  } else {
    errors.push({
      row,
      field: "should_abstain",
      message: "should_abstain must be a boolean (true/false).",
    });
  }

  if (errors.length > startErrors || !catParsed.success) {
    return null;
  }

  return {
    case_code: caseCode,
    category: catParsed.data,
    question,
    expected_answer: expectedAnswer,
    expected_sources: expectedSources,
    should_abstain: shouldAbstain,
  };
}

export function parseEvalDatasetCsv(
  csvText: string,
  existingCodes?: Iterable<string>,
): EvalImportParseResult {
  const cleaned = stripBom(csvText);
  if (!cleaned.trim()) {
    return {
      ok: false,
      errors: [{ row: 0, field: "file", message: "CSV payload must not be empty." }],
    };
  }

  let rows: string[][];
  try {
    rows = parseCsvRows(cleaned);
  } catch (err) {
    return {
      ok: false,
      errors: [
        {
          row: 0,
          field: "file",
          message: err instanceof Error ? err.message : "Failed to parse CSV.",
        },
      ],
    };
  }

  const headerRow = rows[0]?.map((h) => h.trim()) ?? [];
  const missing = EVAL_CSV_COLUMNS.filter((col) => !headerRow.includes(col));
  if (missing.length > 0) {
    return {
      ok: false,
      errors: [
        {
          row: 0,
          field: "header",
          message: `Missing required CSV column(s): ${missing.join(", ")}.`,
        },
      ],
    };
  }

  const dataRows = rows.slice(1);
  if (dataRows.length === 0) {
    return {
      ok: false,
      errors: [{ row: 0, field: "file", message: "CSV contains no eval case rows." }],
    };
  }

  const errors: RowValidationError[] = [];
  const seenCodes = new Set<string>();
  const existingSet = new Set(existingCodes ?? []);
  const cases: NormalizedEvalCaseInput[] = [];

  for (let i = 0; i < dataRows.length; i += 1) {
    const cells = dataRows[i] ?? [];
    const record: Record<string, unknown> = {};
    for (let c = 0; c < headerRow.length; c += 1) {
      const colName = headerRow[c];
      if (colName) {
        record[colName] = cells[c] ?? "";
      }
    }
    const normalized = validateRawCaseObject(record, {
      row: i + 1,
      fromCsv: true,
      seenCodes,
      existingCodes: existingSet,
      errors,
    });
    if (normalized) {
      cases.push(normalized);
    }
  }

  return errors.length > 0 ? { ok: false, errors } : { ok: true, cases };
}

export function parseEvalDatasetJson(
  input: string | unknown,
  existingCodes?: Iterable<string>,
): EvalImportParseResult {
  let payload: unknown = input;
  if (typeof input === "string") {
    try {
      payload = JSON.parse(stripBom(input));
    } catch {
      return {
        ok: false,
        errors: [{ row: 0, field: "file", message: "JSON payload could not be parsed." }],
      };
    }
  }

  let items: unknown[];
  if (Array.isArray(payload)) {
    items = payload;
  } else if (
    payload !== null &&
    typeof payload === "object" &&
    "cases" in payload &&
    Array.isArray((payload as { cases: unknown }).cases)
  ) {
    items = (payload as { cases: unknown[] }).cases;
  } else {
    return {
      ok: false,
      errors: [
        {
          row: 0,
          field: "file",
          message: "JSON payload must be an array of cases or an object with a 'cases' array.",
        },
      ],
    };
  }

  if (items.length === 0) {
    return {
      ok: false,
      errors: [{ row: 0, field: "file", message: "JSON import must contain at least one case." }],
    };
  }

  const errors: RowValidationError[] = [];
  const seenCodes = new Set<string>();
  const existingSet = new Set(existingCodes ?? []);
  const cases: NormalizedEvalCaseInput[] = [];

  for (let i = 0; i < items.length; i += 1) {
    const entry = items[i];
    if (!entry || typeof entry !== "object" || Array.isArray(entry)) {
      errors.push({
        row: i + 1,
        field: "row",
        message: "Each eval case entry must be a JSON object.",
      });
      continue;
    }
    const normalized = validateRawCaseObject(entry as Record<string, unknown>, {
      row: i + 1,
      fromCsv: false,
      seenCodes,
      existingCodes: existingSet,
      errors,
    });
    if (normalized) {
      cases.push(normalized);
    }
  }

  return errors.length > 0 ? { ok: false, errors } : { ok: true, cases };
}
