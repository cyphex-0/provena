import type { CitationItem } from "./types";

export const CITATION_HREF_PREFIX = "#provena-cite-";

const CITATION_HREF_RE = /^#provena-cite-([A-Za-z0-9_-]+)$/;
const CITATION_MARKER_RE = /\[\[(c[A-Za-z0-9_-]*)\]\]/g;
const INCOMPLETE_TRAILING_MARKER_RE = /\[\[c[A-Za-z0-9_-]*$/;
const SPACE_BEFORE_PUNCTUATION_RE = /[ \t]+([.,;:!?)])/g;

function normalizeSortedUniquePages(primaryPage: number, pageNumbers: readonly number[]): number[] {
  const valid = pageNumbers.filter((p) => Number.isInteger(p) && p >= 1);
  if (valid.length === 0) {
    return [Number.isInteger(primaryPage) && primaryPage >= 1 ? primaryPage : 1];
  }
  return Array.from(new Set(valid)).sort((a, b) => a - b);
}

/**
 * Formats verified citation pills per `docs/master-api-contract.md §8.1`:
 * - Single page: `[filename, p.4]`
 * - Contiguous range: `[filename, p.2–4]`
 * - Non-contiguous set: `[filename, p.2, 5]`
 */
export function formatCitationPillLabel(
  citation: Pick<CitationItem, "document_filename" | "primary_page" | "page_numbers">,
): string {
  const pages = normalizeSortedUniquePages(citation.primary_page, citation.page_numbers);
  if (pages.length === 1) {
    return `[${citation.document_filename}, p.${pages[0]}]`;
  }

  let isContiguous = true;
  for (let i = 1; i < pages.length; i += 1) {
    if (pages[i]! !== pages[i - 1]! + 1) {
      isContiguous = false;
      break;
    }
  }

  const pageLabel = isContiguous
    ? `p.${pages[0]}–${pages[pages.length - 1]}`
    : `p.${pages.join(", ")}`;
  return `[${citation.document_filename}, ${pageLabel}]`;
}

export function extractCitationKeyFromHref(href: string | undefined): string | null {
  if (!href) {
    return null;
  }
  const match = CITATION_HREF_RE.exec(href.trim());
  return match?.[1] ?? null;
}

function replaceProseCitationMarkers(
  segment: string,
  validKeys: ReadonlySet<string>,
  isStreaming: boolean,
): string {
  let working = isStreaming ? segment.replace(INCOMPLETE_TRAILING_MARKER_RE, "") : segment;

  working = working.replace(CITATION_MARKER_RE, (_full, key: string) => {
    if (validKeys.has(key)) {
      return `[${key}](${CITATION_HREF_PREFIX}${key})`;
    }
    return "";
  });

  if (!isStreaming) {
    working = working.replace(SPACE_BEFORE_PUNCTUATION_RE, "$1");
  }
  return working;
}

/**
 * Rewrites verified `[[cN]]` markers in prose (leaving fenced code blocks and inline code
 * spans untouched) into safe internal `#provena-cite-<key>` links rendered as clickable
 * pills by `MarkdownWithCitations`.
 *
 * - During streaming: hides unmatched `[[cN]]` and trailing incomplete `[[c...` prefixes.
 * - After `done` (`isStreaming: false`): deterministically strips any remaining unverified markers.
 */
export function prepareMarkdownWithCitations(
  markdown: string,
  citations: readonly CitationItem[],
  options: { isStreaming: boolean },
): string {
  if (!markdown) {
    return "";
  }

  const validKeys = new Set(citations.map((item) => item.citation_key));
  const lines = markdown.split("\n");
  const output: string[] = [];

  let inFence = false;
  let fenceChar = "";
  let fenceLen = 0;

  for (const line of lines) {
    const fenceMatch = /^\s*(`{3,}|~{3,})/.exec(line);
    if (fenceMatch?.[1]) {
      const marker = fenceMatch[1];
      const char = marker[0]!;
      if (!inFence) {
        inFence = true;
        fenceChar = char;
        fenceLen = marker.length;
      } else if (char === fenceChar && marker.length >= fenceLen) {
        inFence = false;
        fenceChar = "";
        fenceLen = 0;
      }
      output.push(line);
      continue;
    }

    if (inFence) {
      output.push(line);
      continue;
    }

    // Split around inline code spans so literal examples like `[[c1]]` stay untouched.
    const parts = line.split(/(`+[^`]*`+)/g);
    const transformed = parts
      .map((part, idx) =>
        idx % 2 === 1 ? part : replaceProseCitationMarkers(part, validKeys, options.isStreaming),
      )
      .join("");
    output.push(transformed);
  }

  return output.join("\n");
}
