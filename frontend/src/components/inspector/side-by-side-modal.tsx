"use client";

import { useQuery } from "@tanstack/react-query";
import { AlertCircle, ArrowLeft, FileText, RefreshCw } from "lucide-react";
import Link from "next/link";
import { useCallback, useMemo, useState, useSyncExternalStore } from "react";

import { DocTypeBadge } from "@/components/demo/demo-badge";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { listDocuments } from "@/lib/api/endpoints/documents";
import { listDocumentPages, type PageIndexResponse } from "@/lib/api/endpoints/inspector";
import { ApiError } from "@/lib/api/errors";
import { useDocumentPageDetail, useOriginalDocumentUrl } from "@/lib/hooks/use-signed-url";
import { UuidSchema } from "@/lib/schemas/common";
import { queryKeys } from "@/lib/state/query-keys";
import { cn } from "@/lib/utils";

import {
  clampPageNumber,
  detectViewerKind,
  formatShortDocumentLabel,
  sanitizeHighlightExcerpt,
} from "./document-inspector-utils";
import { PageMetadataBar } from "./page-metadata-bar";
import { PdfPageCanvas } from "./pdf-page-canvas";
import { SyncedMarkdownPanel } from "./synced-markdown-panel";

const DESKTOP_SPLIT_MEDIA_QUERY = "(min-width: 768px)";

function subscribeDesktopSplit(callback: () => void): () => void {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return () => {};
  }
  const mql = window.matchMedia(DESKTOP_SPLIT_MEDIA_QUERY);
  if (typeof mql.addEventListener === "function") {
    mql.addEventListener("change", callback);
    return () => mql.removeEventListener("change", callback);
  }
  mql.addListener(callback);
  return () => mql.removeListener(callback);
}

function getDesktopSplitSnapshot(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return true;
  }
  return window.matchMedia(DESKTOP_SPLIT_MEDIA_QUERY).matches;
}

function getDesktopSplitServerSnapshot(): boolean {
  return true;
}

export interface SideBySideInspectorProps {
  documentId: string;
  workspaceId?: string | null;
  filename?: string | null;
  docType?: string | null;
  mode?: "page" | "modal";
  initialPage?: number;
  /** Controlled page (route mode). When omitted, internal local state is used. */
  page?: number;
  highlight?: string | null;
  sessionReady?: boolean;
  isActive?: boolean;
  onPageChange?: (nextPage: number) => void;
  onClearHighlight?: () => void;
  className?: string;
}

export function SideBySideInspector({
  documentId,
  workspaceId = null,
  filename: filenameProp = null,
  docType: docTypeProp = null,
  mode = "page",
  initialPage = 1,
  page: controlledPage,
  highlight: highlightProp = null,
  sessionReady = true,
  isActive = true,
  onPageChange,
  onClearHighlight,
  className,
}: SideBySideInspectorProps) {
  const isDesktop = useSyncExternalStore(
    subscribeDesktopSplit,
    getDesktopSplitSnapshot,
    getDesktopSplitServerSnapshot,
  );

  const [localPage, setLocalPage] = useState<number>(() => Math.max(1, Math.floor(initialPage)));
  const [localHighlightDismissed, setLocalHighlightDismissed] = useState(false);
  const [pdfDetectedPages, setPdfDetectedPages] = useState<number | null>(null);
  const [mobileTab, setMobileTab] = useState<"original" | "markdown">("original");

  const validDocumentId = UuidSchema.safeParse(documentId).success;
  const queriesEnabled = sessionReady && validDocumentId;

  const pagesQuery = useQuery<PageIndexResponse>({
    queryKey: queryKeys.documents.pages(documentId),
    queryFn: ({ signal }) => listDocumentPages(documentId, { signal }),
    enabled: queriesEnabled,
    staleTime: 30_000,
  });

  const documentsMetaQuery = useQuery({
    queryKey: queryKeys.documents.list(workspaceId ?? "", { page_size: 100 }),
    queryFn: ({ signal }) => listDocuments(workspaceId as string, { page_size: 100 }, signal),
    enabled: queriesEnabled && Boolean(workspaceId) && !filenameProp,
    staleTime: 60_000,
  });

  const matchedDocMeta = useMemo(() => {
    return documentsMetaQuery.data?.items.find((doc) => doc.id === documentId) ?? null;
  }, [documentsMetaQuery.data?.items, documentId]);

  const totalPages = useMemo(() => {
    const fromIndex = pagesQuery.data?.page_count ?? pagesQuery.data?.items.length ?? 0;
    if (fromIndex > 0) {
      return fromIndex;
    }
    if (pdfDetectedPages && pdfDetectedPages > 0) {
      return pdfDetectedPages;
    }
    return 0;
  }, [pagesQuery.data?.items.length, pagesQuery.data?.page_count, pdfDetectedPages]);

  const rawPage = controlledPage ?? localPage;
  const activePage = totalPages > 0 ? clampPageNumber(rawPage, totalPages) : Math.max(1, rawPage);

  const pageDetailQuery = useDocumentPageDetail(
    documentId,
    activePage,
    queriesEnabled && totalPages > 0,
  );

  const originalUrlQuery = useOriginalDocumentUrl(documentId, queriesEnabled);

  const handlePageChange = useCallback(
    (nextPage: number) => {
      const clamped =
        totalPages > 0 ? clampPageNumber(nextPage, totalPages) : Math.max(1, nextPage);
      if (controlledPage === undefined) {
        setLocalPage(clamped);
      }
      onPageChange?.(clamped);
    },
    [controlledPage, onPageChange, totalPages],
  );

  const effectiveHighlight = localHighlightDismissed
    ? null
    : sanitizeHighlightExcerpt(highlightProp);

  const handleClearHighlight = useCallback(() => {
    if (onClearHighlight) {
      onClearHighlight();
    } else {
      setLocalHighlightDismissed(true);
    }
  }, [onClearHighlight]);

  const resolvedFilename =
    filenameProp ??
    matchedDocMeta?.sanitized_filename ??
    matchedDocMeta?.filename ??
    formatShortDocumentLabel(documentId);

  const resolvedDocType = docTypeProp ?? matchedDocMeta?.doc_type ?? null;
  const viewerKind = detectViewerKind(
    originalUrlQuery.data?.content_type ?? matchedDocMeta?.mime_type,
    resolvedFilename,
    resolvedDocType,
  );

  const pageIndexItem = useMemo(
    () => pagesQuery.data?.items.find((item) => item.page_number === activePage) ?? null,
    [activePage, pagesQuery.data?.items],
  );

  const backHref = workspaceId
    ? `/documents?workspace=${encodeURIComponent(workspaceId)}`
    : "/documents";

  if (!validDocumentId) {
    return (
      <div className={cn("mx-auto max-w-xl px-6 py-12", className)}>
        <div
          role="alert"
          className="border-status-unresolved-border bg-status-unresolved-bg text-status-unresolved-fg space-y-3 rounded-xl border p-5 text-sm"
        >
          <div className="flex items-start gap-2.5">
            <AlertCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
            <div className="space-y-1">
              <p className="font-semibold">Invalid document identifier</p>
              <p className="leading-relaxed">
                The requested document ID is not a valid UUID. Return to the Document Library and
                select a file to inspect.
              </p>
            </div>
          </div>
          {mode === "page" ? (
            <Button asChild variant="outline" size="sm" className="gap-1.5">
              <Link href={backHref}>
                <ArrowLeft className="size-3.5" aria-hidden="true" />
                <span>Back to Document Library</span>
              </Link>
            </Button>
          ) : null}
        </div>
      </div>
    );
  }

  if (pagesQuery.isError) {
    const errorMessage =
      pagesQuery.error instanceof ApiError
        ? pagesQuery.error.message
        : "Could not load document pages.";

    return (
      <div className={cn("mx-auto max-w-xl px-6 py-12", className)}>
        <div
          role="alert"
          className="border-status-unresolved-border bg-status-unresolved-bg text-status-unresolved-fg space-y-3 rounded-xl border p-5 text-sm"
        >
          <div className="flex items-start gap-2.5">
            <AlertCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
            <p className="min-w-0 flex-1 leading-relaxed">{errorMessage}</p>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => void pagesQuery.refetch()}
              className="gap-1.5"
            >
              <RefreshCw className="size-3.5" aria-hidden="true" />
              <span>Retry</span>
            </Button>
            {mode === "page" ? (
              <Button asChild variant="outline" size="sm" className="gap-1.5">
                <Link href={backHref}>
                  <ArrowLeft className="size-3.5" aria-hidden="true" />
                  <span>Back to Document Library</span>
                </Link>
              </Button>
            ) : null}
          </div>
        </div>
      </div>
    );
  }

  const isLoadingIndex = !sessionReady || pagesQuery.isPending;
  const isEmptyDocument = !isLoadingIndex && totalPages === 0;

  const originalPanel = (
    <PdfPageCanvas
      viewerKind={viewerKind}
      filename={resolvedFilename}
      originalUrl={originalUrlQuery.data?.url ?? null}
      pageRenderUrl={pageDetailQuery.data?.page_render?.url ?? null}
      pageNumber={activePage}
      pageCount={Math.max(1, totalPages)}
      isLoadingUrl={!sessionReady || originalUrlQuery.isPending}
      urlErrorMessage={
        originalUrlQuery.error instanceof ApiError
          ? originalUrlQuery.error.message
          : originalUrlQuery.isError
            ? "Could not generate a download link for this document."
            : null
      }
      isActive={isActive}
      onPageChange={handlePageChange}
      onPdfNumPages={(numPages) => {
        if (numPages > 0) {
          setPdfDetectedPages(numPages);
        }
      }}
      onRefreshUrl={originalUrlQuery.refreshOnce}
      onManualRetryUrl={originalUrlQuery.refresh}
    />
  );

  const markdownPanel = (
    <SyncedMarkdownPanel
      pageNumber={activePage}
      markdownContent={pageDetailQuery.data?.markdown_content ?? ""}
      assets={pageDetailQuery.data?.assets ?? []}
      extractionMode={pageDetailQuery.data?.extraction_mode ?? pageIndexItem?.extraction_mode}
      pageStatus={pageDetailQuery.data?.status ?? pageIndexItem?.status}
      highlight={effectiveHighlight}
      isLoading={!sessionReady || isLoadingIndex || pageDetailQuery.isPending}
      isError={pageDetailQuery.isError && !pageDetailQuery.data}
      errorMessage={
        pageDetailQuery.error instanceof ApiError
          ? pageDetailQuery.error.message
          : "Could not load extracted Markdown for this page."
      }
      onRetry={() => void pageDetailQuery.refetch()}
      onRefreshPage={pageDetailQuery.refresh}
      onClearHighlight={highlightProp ? handleClearHighlight : undefined}
    />
  );

  return (
    <div
      data-slot="side-by-side-inspector"
      className={cn(
        "flex min-h-0 flex-1 flex-col overflow-hidden",
        mode === "page" ? "h-full" : "h-full",
        className,
      )}
    >
      {/* Top Document Header (page mode; modal renders DialogHeader outside) */}
      {mode === "page" ? (
        <header className="border-border bg-card flex flex-wrap items-center justify-between gap-3 border-b px-4 py-3">
          <div className="flex min-w-0 flex-1 items-center gap-2.5">
            <Button asChild variant="ghost" size="sm" className="h-8 shrink-0 gap-1.5 px-2">
              <Link href={backHref} aria-label="Back to Document Library">
                <ArrowLeft className="size-4" aria-hidden="true" />
                <span className="hidden sm:inline">Library</span>
              </Link>
            </Button>

            <span className="border-border bg-surface-subtle text-muted-foreground inline-flex size-7 shrink-0 items-center justify-center rounded-md border">
              <FileText className="size-3.5" aria-hidden="true" />
            </span>

            <div className="min-w-0 flex-1">
              <h1
                translate="no"
                title={resolvedFilename}
                className="text-foreground truncate text-sm font-semibold sm:text-base"
              >
                {resolvedFilename}
              </h1>
            </div>
          </div>

          <div className="flex shrink-0 items-center gap-2">
            {resolvedDocType ? <DocTypeBadge docType={resolvedDocType} /> : null}
            {totalPages > 0 ? (
              <Badge variant="outline" className="font-mono text-xs tabular-nums">
                {`${totalPages} ${totalPages === 1 ? "page" : "pages"}`}
              </Badge>
            ) : isLoadingIndex ? (
              <Skeleton className="h-5 w-16 rounded-full" />
            ) : null}
          </div>
        </header>
      ) : null}

      {/* Metadata Bar (visible across desktop & mobile) */}
      {!isEmptyDocument ? (
        <PageMetadataBar
          pageNumber={activePage}
          extractionMode={pageDetailQuery.data?.extraction_mode ?? pageIndexItem?.extraction_mode}
          triageReason={pageDetailQuery.data?.triage_reason ?? pageIndexItem?.triage_reason}
          status={pageDetailQuery.data?.status ?? pageIndexItem?.status}
          lowOcrConfidence={Boolean(
            pageDetailQuery.data?.low_ocr_confidence ?? pageIndexItem?.low_ocr_confidence,
          )}
          ocrConfidence={pageDetailQuery.data?.ocr_confidence}
          hasTables={Boolean(pageDetailQuery.data?.has_tables ?? pageIndexItem?.has_tables)}
          hasCharts={Boolean(pageDetailQuery.data?.has_charts ?? pageIndexItem?.has_charts)}
          isLoading={isLoadingIndex}
        />
      ) : null}

      {/* Empty 0-page State */}
      {isEmptyDocument ? (
        <div className="flex flex-1 flex-col items-center justify-center gap-3 px-6 py-16 text-center">
          <span className="border-border bg-surface-subtle text-muted-foreground inline-flex size-11 items-center justify-center rounded-full border">
            <FileText className="size-5" aria-hidden="true" />
          </span>
          <div className="max-w-sm space-y-1">
            <p className="text-foreground text-base font-semibold">No extracted pages yet</p>
            <p className="text-muted-foreground text-sm leading-relaxed">
              This document has no processed pages available for side-by-side inspection yet.
            </p>
          </div>
          {mode === "page" ? (
            <Button asChild variant="outline" size="sm" className="gap-1.5">
              <Link href={backHref}>
                <ArrowLeft className="size-3.5" aria-hidden="true" />
                <span>Back to Document Library</span>
              </Link>
            </Button>
          ) : null}
        </div>
      ) : isDesktop ? (
        <div className="grid min-h-0 flex-1 grid-cols-2 overflow-hidden">
          <section
            aria-label="Original document viewer"
            className="border-border flex min-h-0 flex-col overflow-hidden border-r"
          >
            {originalPanel}
          </section>
          <section
            aria-label="Extracted Markdown viewer"
            className="bg-background flex min-h-0 flex-col overflow-hidden"
          >
            {markdownPanel}
          </section>
        </div>
      ) : (
        <Tabs
          value={mobileTab}
          onValueChange={(value) => setMobileTab(value === "markdown" ? "markdown" : "original")}
          className="flex min-h-0 flex-1 flex-col gap-0 overflow-hidden"
        >
          <div className="border-border bg-card border-b px-4 py-2">
            <TabsList className="grid w-full grid-cols-2">
              <TabsTrigger value="original">Original</TabsTrigger>
              <TabsTrigger value="markdown">Markdown</TabsTrigger>
            </TabsList>
          </div>
          <TabsContent value="original" className="flex min-h-0 flex-1 flex-col overflow-hidden">
            {originalPanel}
          </TabsContent>
          <TabsContent
            value="markdown"
            className="bg-background flex min-h-0 flex-1 flex-col overflow-hidden"
          >
            {markdownPanel}
          </TabsContent>
        </Tabs>
      )}
    </div>
  );
}

export interface SideBySideModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  documentId: string;
  workspaceId?: string | null;
  filename?: string | null;
  docType?: string | null;
  initialPage?: number;
  highlight?: string | null;
}

export function SideBySideModal({
  open,
  onOpenChange,
  documentId,
  workspaceId = null,
  filename = null,
  docType = null,
  initialPage = 1,
  highlight = null,
}: SideBySideModalProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex h-[92vh] w-[96vw] max-w-[1440px] flex-col gap-0 overflow-hidden p-0 sm:max-w-[1440px]">
        <DialogHeader className="border-border shrink-0 border-b px-5 py-3.5 pr-14">
          <DialogTitle
            translate="no"
            title={filename ?? undefined}
            className="truncate text-base font-semibold"
          >
            {filename ?? "Side-by-Side Document Inspector"}
          </DialogTitle>
          <DialogDescription className="sr-only">
            Inspect original document pages side by side with extracted Markdown.
          </DialogDescription>
        </DialogHeader>

        {open ? (
          <SideBySideInspector
            key={`${documentId}:${initialPage}`}
            documentId={documentId}
            workspaceId={workspaceId}
            filename={filename}
            docType={docType}
            mode="modal"
            initialPage={initialPage}
            highlight={highlight}
            isActive={open}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  );
}
