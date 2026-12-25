import { defaultSchema } from "rehype-sanitize";
import type { Options as ReactMarkdownOptions } from "react-markdown";

import { parseCsvRows } from "@/lib/schemas/evals";
import { defaultIsUrlAuthError } from "@/lib/state/query-client";

export const MAX_HIGHLIGHT_EXCERPT_CHARS = 500;
export const CSV_PREVIEW_MAX_ROWS = 200;
export const MIN_ZOOM = 0.5;
export const MAX_ZOOM = 2.5;
export const ZOOM_STEP = 0.25;
export const DEFAULT_PDF_WIDTH_PX = 640;
export const MIN_PDF_WIDTH_PX = 240;

export const PROVENA_ASSET_SCHEME = "provena-asset:";
const PROVENA_ASSET_ID_RE = /^[0-9a-zA-Z_-]+$/;
const SAFE_LINK_PROTOCOL_RE = /^(?:https?:|mailto:)/i;
const AUTH_STATUS_MESSAGE_RE = /\b(?:401|403)\b/;
const MARKDOWN_IMAGE_ASSET_RE = /!\[[^\]]*]\(\s*provena-asset:([0-9a-zA-Z_-]+)(?:\s+[^)]*)?\)/g;

export type ViewerKind = "pdf" | "image" | "csv" | "markdown" | "text";

/**
 * Mandatory Screen 4 Markdown sanitization schema (`implementation.md §1.2 B`):
 * - Retains `img` strictly with `protocols.src = ["provena-asset"]`, stripping external
 *   `http`, `https`, `data`, and `javascript` image URLs without stripping `provena-asset:`.
 * - Restricts link `href` protocols to `http`, `https`, and `mailto`.
 * - Used with `react-markdown` without `rehype-raw` so raw HTML tags remain inert text.
 */
export const INSPECTOR_SANITIZE_SCHEMA = {
  ...defaultSchema,
  protocols: {
    ...defaultSchema.protocols,
    src: ["provena-asset"],
    href: ["http", "https", "mailto"],
  },
  attributes: {
    ...defaultSchema.attributes,
    img: ["src", "alt", "title"],
    a: ["href", "title"],
  },
};

export function extractProvenaAssetId(rawSrc: string | null | undefined): string | null {
  if (typeof rawSrc !== "string") {
    return null;
  }
  const trimmed = rawSrc.trim();
  if (!trimmed.toLowerCase().startsWith(PROVENA_ASSET_SCHEME)) {
    return null;
  }
  const id = trimmed.slice(PROVENA_ASSET_SCHEME.length);
  return PROVENA_ASSET_ID_RE.test(id) ? id : null;
}

/**
 * Custom `react-markdown` `urlTransform` executed after `rehype-sanitize`:
 * - Allows `provena-asset:<id>` exclusively on `src` (images).
 * - Allows `http:`, `https:`, and `mailto:` exclusively on `href` (links).
 * - Strips every other URL / scheme to `""`.
 */
export function inspectorUrlTransform(
  url: string,
  key: string,
  node?: Parameters<NonNullable<ReactMarkdownOptions["urlTransform"]>>[2],
): string {
  const trimmed = url.trim();
  if (!trimmed) {
    return "";
  }

  if (key === "src" || node?.tagName === "img") {
    const assetId = extractProvenaAssetId(trimmed);
    return assetId ? `${PROVENA_ASSET_SCHEME}${assetId}` : "";
  }

  if (key === "href" || node?.tagName === "a") {
    if (SAFE_LINK_PROTOCOL_RE.test(trimmed)) {
      return trimmed;
    }
    return "";
  }

  return "";
}

export function extractReferencedAssetIds(markdown: string): Set<string> {
  const ids = new Set<string>();
  MARKDOWN_IMAGE_ASSET_RE.lastIndex = 0;
  let match: RegExpExecArray | null = MARKDOWN_IMAGE_ASSET_RE.exec(markdown);
  while (match !== null) {
    const id = match[1];
    if (id) {
      ids.add(id);
    }
    match = MARKDOWN_IMAGE_ASSET_RE.exec(markdown);
  }
  return ids;
}

export function clampPageNumber(page: number, maxPage: number): number {
  if (!Number.isFinite(page) || page < 1) {
    return 1;
  }
  const floored = Math.floor(page);
  if (Number.isFinite(maxPage) && maxPage >= 1) {
    return Math.min(floored, Math.floor(maxPage));
  }
  return floored;
}

export function parsePageParam(raw: string | null | undefined, maxPage?: number): number {
  if (!raw) {
    return 1;
  }
  const parsed = Number.parseInt(raw, 10);
  if (!Number.isInteger(parsed) || parsed < 1) {
    return 1;
  }
  return typeof maxPage === "number" && maxPage >= 1 ? clampPageNumber(parsed, maxPage) : parsed;
}

export function sanitizeHighlightExcerpt(raw: string | null | undefined): string | null {
  if (!raw) {
    return null;
  }
  const trimmed = raw.trim();
  if (!trimmed) {
    return null;
  }
  return trimmed.slice(0, MAX_HIGHLIGHT_EXCERPT_CHARS);
}

export function computeRenderedPdfWidth(containerWidth: number, zoom: number): number {
  const baseWidth =
    Number.isFinite(containerWidth) && containerWidth > 0 ? containerWidth : DEFAULT_PDF_WIDTH_PX;
  const safeZoom =
    Number.isFinite(zoom) && zoom > 0 ? Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, zoom)) : 1;
  return Math.max(MIN_PDF_WIDTH_PX, Math.floor(baseWidth * safeZoom));
}

function getFileExtensionLower(filename: string | null | undefined): string {
  if (!filename) {
    return "";
  }
  const dotIdx = filename.lastIndexOf(".");
  if (dotIdx <= 0 || dotIdx === filename.length - 1) {
    return "";
  }
  return filename.slice(dotIdx).toLowerCase();
}

export function detectViewerKind(
  contentType: string | null | undefined,
  filename?: string | null,
  docType?: string | null,
): ViewerKind {
  const mime = (contentType ?? "").split(";", 1)[0]?.trim().toLowerCase() ?? "";
  const ext = getFileExtensionLower(filename);
  const normalizedDocType = (docType ?? "").trim().toLowerCase();

  if (mime === "application/pdf" || ext === ".pdf") {
    return "pdf";
  }
  if (
    mime.startsWith("image/") ||
    ext === ".png" ||
    ext === ".jpg" ||
    ext === ".jpeg" ||
    ext === ".webp" ||
    normalizedDocType === "image"
  ) {
    return "image";
  }
  if (mime === "text/csv" || ext === ".csv" || normalizedDocType === "csv") {
    return "csv";
  }
  if (
    mime === "text/markdown" ||
    mime === "text/x-markdown" ||
    ext === ".md" ||
    ext === ".markdown" ||
    normalizedDocType === "markdown"
  ) {
    return "markdown";
  }
  if (mime.startsWith("text/") || ext === ".txt" || normalizedDocType === "text") {
    return "text";
  }
  if (
    normalizedDocType === "digital" ||
    normalizedDocType === "scanned" ||
    normalizedDocType === "mixed"
  ) {
    return "pdf";
  }
  return "pdf";
}

/**
 * Detects expired/unauthorized signed URL errors across `Response`, `ApiError`,
 * plain `{ status }` objects, and `pdfjs-dist` `ResponseException` messages.
 */
export function isExpiredSignedUrlError(error: unknown): boolean {
  if (defaultIsUrlAuthError(error)) {
    return true;
  }
  if (error instanceof Error && AUTH_STATUS_MESSAGE_RE.test(error.message)) {
    return true;
  }
  return false;
}

export interface ExtractionModeBadgeMeta {
  label: string;
  variant: "secondary" | "crossChecked" | "notFound" | "outline";
}

export function describeExtractionMode(mode: string | null | undefined): ExtractionModeBadgeMeta {
  switch (mode) {
    case "digital":
      return { label: "Fast Digital Extraction", variant: "secondary" };
    case "vision":
      return { label: "Vision Parsing", variant: "crossChecked" };
    case "skipped_blank":
      return { label: "Skipped (Blank)", variant: "notFound" };
    case "text_direct":
      return { label: "Direct Text Extraction", variant: "outline" };
    default:
      return { label: "Pending", variant: "outline" };
  }
}

export function describeTriageReason(reason: string | null | undefined): string {
  switch (reason) {
    case "bijoy_broken_cmap":
      return "Legacy Bengali font detected — parsed via Vision";
    case "scanned_image":
      return "Scanned image or minimal selectable text — parsed via Vision";
    case "dense_table":
      return "Dense or complex table layout detected — parsed via Vision";
    case "chart_layout":
      return "Charts or multi-column visual layout detected — parsed via Vision";
    case "clean_digital":
      return "Clean selectable text — fast digital extraction";
    case "blank":
      return "Blank page detected during triage and skipped";
    default: {
      if (!reason || !reason.trim()) {
        return "Extraction path selected automatically during page triage";
      }
      const readable = reason.trim().replace(/[_-]+/g, " ");
      return readable.charAt(0).toUpperCase() + readable.slice(1);
    }
  }
}

export interface HighlightSegment {
  text: string;
  matched: boolean;
}

/**
 * Splits plain text by case-insensitive literal substring matches (no RegExp compilation,
 * zero raw HTML injection) so matching spans can render cleanly inside `<mark>`.
 */
export function splitTextByHighlight(text: string, highlight: string | null): HighlightSegment[] {
  if (!highlight) {
    return [{ text, matched: false }];
  }
  const needle = highlight.trim();
  if (!needle) {
    return [{ text, matched: false }];
  }

  const lowerText = text.toLowerCase();
  const lowerNeedle = needle.toLowerCase();
  const segments: HighlightSegment[] = [];
  let cursor = 0;

  while (cursor < text.length) {
    const matchIndex = lowerText.indexOf(lowerNeedle, cursor);
    if (matchIndex === -1) {
      segments.push({ text: text.slice(cursor), matched: false });
      break;
    }
    if (matchIndex > cursor) {
      segments.push({ text: text.slice(cursor, matchIndex), matched: false });
    }
    segments.push({ text: text.slice(matchIndex, matchIndex + needle.length), matched: true });
    cursor = matchIndex + needle.length;
  }

  return segments.length > 0 ? segments : [{ text, matched: false }];
}

export interface CsvPreviewData {
  headers: string[];
  rows: string[][];
  totalRows: number;
  truncated: boolean;
}

/**
 * Parses CSV bytes safely for Screen 4 preview using the shared RFC-4180 parser.
 * Returns `null` on malformed CSV (e.g., unterminated quote) so callers fall back to Raw view.
 */
export function parseCsvPreview(
  rawText: string,
  maxRows = CSV_PREVIEW_MAX_ROWS,
): CsvPreviewData | null {
  const withoutBom = rawText.startsWith("\uFEFF") ? rawText.slice(1) : rawText;
  if (!withoutBom.trim()) {
    return { headers: [], rows: [], totalRows: 0, truncated: false };
  }

  try {
    const allRows = parseCsvRows(withoutBom);
    if (allRows.length === 0) {
      return { headers: [], rows: [], totalRows: 0, truncated: false };
    }
    const headers = allRows[0] ?? [];
    const dataRows = allRows.slice(1);
    const totalRows = allRows.length;
    const maxDataRows = Math.max(1, maxRows - 1);
    const truncated = totalRows > maxRows;
    const rows = truncated ? dataRows.slice(0, maxDataRows) : dataRows;
    return { headers, rows, totalRows, truncated };
  } catch {
    return null;
  }
}

export function formatShortDocumentLabel(documentId: string): string {
  const cleaned = documentId.trim();
  if (cleaned.length <= 8) {
    return `Document ${cleaned}`;
  }
  return `Document ${cleaned.slice(0, 8)}`;
}

export function buildInspectorPageUrl(
  pathname: string,
  params: {
    page: number;
    workspaceId?: string | null;
    highlight?: string | null;
  },
): string {
  const search = new URLSearchParams();
  search.set("page", String(clampPageNumber(params.page, Number.MAX_SAFE_INTEGER)));
  const cleanHighlight = sanitizeHighlightExcerpt(params.highlight);
  if (cleanHighlight) {
    search.set("highlight", cleanHighlight);
  }
  const cleanWorkspace = params.workspaceId?.trim();
  if (cleanWorkspace) {
    search.set("workspace", cleanWorkspace);
  }
  return `${pathname}?${search.toString()}`;
}
