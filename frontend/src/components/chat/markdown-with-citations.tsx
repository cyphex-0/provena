"use client";

import { AlertTriangle } from "lucide-react";
import { useMemo } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import rehypeSanitize, { defaultSchema } from "rehype-sanitize";
import remarkGfm from "remark-gfm";

import { useUiStore } from "@/lib/state/ui-store";
import { cn } from "@/lib/utils";

import {
  CITATION_HREF_PREFIX,
  extractCitationKeyFromHref,
  formatCitationPillLabel,
  prepareMarkdownWithCitations,
} from "./citation-utils";
import { toCitationPayload, type CitationItem } from "./types";

/**
 * Strict chat sanitization schema per `implementation.md §1.2 B` & `docs/master-api-contract.md §6.3`:
 * - Omits `img` from `tagNames` and clears `protocols.src = []` so assistant replies cannot
 *   load untrusted external `http`/`https`/`data` images or dangling `provena-asset:` refs.
 * - Restricts link protocols to `http`, `https`, and `mailto` (internal `#provena-cite-*`
 *   fragments remain allowed and are validated strictly against verified citations).
 * - Paired with `react-markdown` without `rehype-raw` so raw `<script>` / `<img>` HTML stays inert.
 */
export const CHAT_SANITIZE_SCHEMA = {
  ...defaultSchema,
  tagNames: (defaultSchema.tagNames ?? []).filter((tag) => tag !== "img"),
  protocols: {
    ...defaultSchema.protocols,
    src: [],
    href: ["http", "https", "mailto"],
  },
  attributes: {
    ...defaultSchema.attributes,
    a: ["href", "title"],
  },
};

export interface MarkdownWithCitationsProps {
  content: string;
  citations: readonly CitationItem[];
  isStreaming: boolean;
  className?: string;
}

export function MarkdownWithCitations({
  content,
  citations,
  isStreaming,
  className,
}: MarkdownWithCitationsProps) {
  const selectCitation = useUiStore((s) => s.selectCitation);
  const activeCitation = useUiStore((s) => s.activeCitation);

  const citationsByKey = useMemo(() => {
    const map = new Map<string, CitationItem>();
    for (const item of citations) {
      map.set(item.citation_key, item);
    }
    return map;
  }, [citations]);

  const prepared = useMemo(
    () => prepareMarkdownWithCitations(content, citations, { isStreaming }),
    [content, citations, isStreaming],
  );

  const components = useMemo<Components>(
    () => ({
      a: ({ href, children }) => {
        if (typeof href === "string" && href.startsWith(CITATION_HREF_PREFIX)) {
          const key = extractCitationKeyFromHref(href);
          const matched = key ? citationsByKey.get(key) : undefined;
          if (!matched) {
            // Suppress spoofed/unmatched `#provena-cite-*` fragments completely.
            return null;
          }

          const pillLabel = formatCitationPillLabel(matched);
          const payload = toCitationPayload(matched);
          const isActive =
            activeCitation !== null &&
            activeCitation.citation_key === matched.citation_key &&
            activeCitation.document_filename === matched.document_filename &&
            activeCitation.primary_page === matched.primary_page;

          if (!payload) {
            return (
              <span
                data-citation-key={matched.citation_key}
                data-low-ocr={matched.low_ocr_confidence ? "true" : "false"}
                className="bg-surface-subtle border-border text-muted-foreground mx-0.5 inline-flex items-center gap-1 rounded-full border px-2 py-0.5 align-baseline text-[11px] font-medium"
                translate="no"
              >
                <span>{pillLabel}</span>
              </span>
            );
          }

          const pageDescription =
            matched.page_numbers.length > 1
              ? pillLabel.slice(matched.document_filename.length + 3, -1).replace(/^p\./, "pages ")
              : `page ${matched.primary_page}`;

          return (
            <button
              type="button"
              data-citation-key={matched.citation_key}
              data-low-ocr={matched.low_ocr_confidence ? "true" : "false"}
              aria-label={`Inspect citation ${matched.document_filename}, ${pageDescription}${matched.low_ocr_confidence ? " (low OCR confidence)" : ""}`}
              onClick={() => selectCitation(payload)}
              translate="no"
              className={cn(
                "focus-visible:ring-ring/35 mx-0.5 inline-flex max-w-full cursor-pointer items-center gap-1 rounded-full border px-2 py-0.5 align-baseline text-[11px] leading-tight font-medium transition-colors outline-none focus-visible:ring-2",
                isActive
                  ? "bg-primary text-primary-foreground border-primary"
                  : matched.low_ocr_confidence
                    ? "bg-status-medium-bg border-status-medium-border text-status-medium-fg hover:bg-status-medium-border/35"
                    : "bg-status-crosscheck-bg border-status-crosscheck-border text-status-crosscheck-fg hover:bg-status-crosscheck-border/35",
              )}
            >
              {matched.low_ocr_confidence ? (
                <AlertTriangle className="size-3 shrink-0" aria-hidden="true" />
              ) : null}
              <span className="max-w-56 truncate">{pillLabel}</span>
            </button>
          );
        }

        if (!href) {
          return <span>{children}</span>;
        }

        return (
          <a
            href={href}
            target="_blank"
            rel="noopener noreferrer"
            className="text-primary hover:text-primary/80 font-medium underline underline-offset-2"
          >
            {children}
          </a>
        );
      },
      // Defense in depth: never render an `<img>` element in chat messages even if passed.
      img: () => null,
      table: ({ children }) => (
        <div className="border-border my-3 overflow-x-auto rounded-lg border">
          <table className="w-full border-collapse text-left text-xs sm:text-sm">{children}</table>
        </div>
      ),
      thead: ({ children }) => (
        <thead className="bg-surface-subtle text-foreground">{children}</thead>
      ),
      th: ({ children }) => (
        <th className="border-border border-b px-3 py-2 font-semibold whitespace-nowrap">
          {children}
        </th>
      ),
      td: ({ children }) => (
        <td className="border-border border-b px-3 py-2 align-top last:border-b-0">{children}</td>
      ),
      p: ({ children }) => (
        <p className="text-foreground my-2 max-w-[75ch] leading-relaxed break-words first:mt-0 last:mb-0">
          {children}
        </p>
      ),
      h1: ({ children }) => (
        <h2 className="text-foreground mt-4 mb-2 text-base font-semibold tracking-tight first:mt-0">
          {children}
        </h2>
      ),
      h2: ({ children }) => (
        <h3 className="text-foreground mt-4 mb-1.5 text-sm font-semibold tracking-tight first:mt-0">
          {children}
        </h3>
      ),
      h3: ({ children }) => (
        <h4 className="text-foreground mt-3 mb-1 text-sm font-medium first:mt-0">{children}</h4>
      ),
      ul: ({ children }) => (
        <ul className="my-2 list-disc space-y-1 pl-5 leading-relaxed">{children}</ul>
      ),
      ol: ({ children }) => (
        <ol className="my-2 list-decimal space-y-1 pl-5 leading-relaxed">{children}</ol>
      ),
      li: ({ children }) => (
        <li className="text-foreground max-w-[72ch] break-words">{children}</li>
      ),
      blockquote: ({ children }) => (
        <blockquote className="border-border bg-surface-subtle/60 text-muted-foreground my-2.5 rounded-lg border px-3.5 py-2 text-sm italic">
          {children}
        </blockquote>
      ),
      pre: ({ children }) => (
        <pre className="border-border bg-surface-subtle my-2.5 overflow-x-auto rounded-lg border p-3 font-mono text-xs leading-relaxed">
          {children}
        </pre>
      ),
      code: ({ children, className: codeClassName }) => {
        const isBlock = Boolean(codeClassName);
        if (isBlock) {
          return <code className={cn("font-mono text-xs", codeClassName)}>{children}</code>;
        }
        return (
          <code className="bg-surface-subtle text-foreground rounded px-1 py-0.5 font-mono text-[0.85em]">
            {children}
          </code>
        );
      },
      hr: () => <hr className="border-border my-4" />,
    }),
    [activeCitation, citationsByKey, selectCitation],
  );

  return (
    <div
      data-slot="markdown-with-citations"
      className={cn("text-foreground min-w-0 text-sm leading-relaxed", className)}
    >
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[[rehypeSanitize, CHAT_SANITIZE_SCHEMA]]}
        components={components}
      >
        {prepared}
      </ReactMarkdown>
    </div>
  );
}
