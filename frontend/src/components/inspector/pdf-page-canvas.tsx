"use client";

import {
  AlertCircle,
  ChevronLeft,
  ChevronRight,
  Code2,
  Download,
  Loader2,
  Maximize2,
  RefreshCw,
  Table2,
  WrapText,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import dynamic from "next/dynamic";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
} from "react";
import { toast } from "sonner";

import { isEditableTarget } from "@/components/layout/nav-items";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { MintedUrlResponse } from "@/lib/api/endpoints/inspector";
import { isAbortError } from "@/lib/api/errors";
import { cn } from "@/lib/utils";
import { downloadFromSignedUrl } from "@/lib/utils/download";

import {
  clampPageNumber,
  computeRenderedPdfWidth,
  CSV_PREVIEW_MAX_ROWS,
  DEFAULT_PDF_WIDTH_PX,
  isExpiredSignedUrlError,
  MAX_ZOOM,
  MIN_ZOOM,
  parseCsvPreview,
  ZOOM_STEP,
  type ViewerKind,
} from "./document-inspector-utils";

const DynamicPdfReactViewer = dynamic(() => import("./pdf-react-viewer"), {
  ssr: false,
  loading: () => (
    <div aria-busy="true" className="flex flex-col items-center justify-center gap-2 py-8">
      <Skeleton className="h-[520px] w-full max-w-[600px] rounded-lg" />
      <p className="text-muted-foreground text-xs">Initializing PDF viewer…</p>
    </div>
  ),
});

const INTERACTIVE_ARROW_ROLE_SELECTOR =
  '[role="tablist"], [role="tab"], [role="menu"], [role="slider"]';

export interface PdfPageCanvasProps {
  viewerKind: ViewerKind;
  filename: string;
  originalUrl: string | null;
  pageRenderUrl?: string | null;
  pageNumber: number;
  pageCount: number;
  isLoadingUrl?: boolean;
  urlErrorMessage?: string | null;
  /** Disable global ArrowLeft/ArrowRight navigation (e.g. when a modal is closed). */
  isActive?: boolean;
  onPageChange: (nextPage: number) => void;
  onPdfNumPages?: (numPages: number) => void;
  onRefreshUrl: (failedUrl: string) => Promise<MintedUrlResponse | null>;
  onManualRetryUrl?: () => Promise<unknown> | void;
  className?: string;
}

interface RawTextLoadState {
  url: string;
  status: "loading" | "ready" | "error";
  content: string;
  errorMessage: string | null;
}

function shouldIgnoreArrowTarget(target: EventTarget | null): boolean {
  if (isEditableTarget(target)) {
    return true;
  }
  if (target instanceof HTMLElement && typeof target.closest === "function") {
    return target.closest(INTERACTIVE_ARROW_ROLE_SELECTOR) !== null;
  }
  return false;
}

export function PdfPageCanvas({
  viewerKind,
  filename,
  originalUrl,
  pageRenderUrl = null,
  pageNumber,
  pageCount,
  isLoadingUrl = false,
  urlErrorMessage = null,
  isActive = true,
  onPageChange,
  onPdfNumPages,
  onRefreshUrl,
  onManualRetryUrl,
  className,
}: PdfPageCanvasProps) {
  const viewportRef = useRef<HTMLDivElement | null>(null);
  const attemptedUrlsRef = useRef<Set<string>>(new Set());
  const autoRefreshCountRef = useRef(0);
  const dragStateRef = useRef<{
    startX: number;
    startY: number;
    scrollLeft: number;
    scrollTop: number;
  } | null>(null);

  const [containerWidth, setContainerWidth] = useState<number>(DEFAULT_PDF_WIDTH_PX);
  const [zoom, setZoom] = useState<number>(1);
  const [draftPageInput, setDraftPageInput] = useState<string | null>(null);
  const [isDownloading, setIsDownloading] = useState(false);
  const [csvViewMode, setCsvViewMode] = useState<"table" | "raw">("table");
  const [softWrap, setSoftWrap] = useState(true);
  const [rawRetryNonce, setRawRetryNonce] = useState(0);

  const [refreshedOverride, setRefreshedOverride] = useState<{
    baseUrl: string;
    url: string;
  } | null>(null);
  const [viewerError, setViewerError] = useState<{ url: string; message: string } | null>(null);
  const [rawLoadState, setRawLoadState] = useState<RawTextLoadState | null>(null);

  const activeUrl =
    originalUrl && refreshedOverride?.baseUrl === originalUrl ? refreshedOverride.url : originalUrl;

  const safePageCount = Math.max(1, pageCount);
  const safePageNumber = clampPageNumber(pageNumber, safePageCount);
  const canZoom = viewerKind === "pdf" || viewerKind === "image";
  const renderedWidth = computeRenderedPdfWidth(containerWidth, zoom);

  // Measure container width with ResizeObserver while guaranteeing a positive fallback.
  useEffect(() => {
    const node = viewportRef.current;
    if (!node) {
      return;
    }

    const updateWidth = (rawWidth: number) => {
      const padded = Math.floor(rawWidth - 32);
      if (Number.isFinite(padded) && padded > 0) {
        setContainerWidth(padded);
      }
    };

    if (node.clientWidth > 0) {
      updateWidth(node.clientWidth);
    }

    if (typeof ResizeObserver === "undefined") {
      return;
    }

    const observer = new ResizeObserver((entries) => {
      const entry = entries[0];
      if (entry && entry.contentRect.width > 0) {
        updateWidth(entry.contentRect.width);
      }
    });
    observer.observe(node);
    return () => {
      observer.disconnect();
    };
  }, []);

  // Arrow-key navigation (ArrowLeft / ArrowRight) ignoring inputs, tablists, and modifiers.
  useEffect(() => {
    if (!isActive || safePageCount <= 1) {
      return;
    }

    const handleKeyDown = (event: KeyboardEvent) => {
      if (
        event.defaultPrevented ||
        event.metaKey ||
        event.ctrlKey ||
        event.altKey ||
        event.shiftKey
      ) {
        return;
      }
      if (shouldIgnoreArrowTarget(event.target)) {
        return;
      }
      if (event.key === "ArrowLeft" && safePageNumber > 1) {
        event.preventDefault();
        onPageChange(safePageNumber - 1);
      } else if (event.key === "ArrowRight" && safePageNumber < safePageCount) {
        event.preventDefault();
        onPageChange(safePageNumber + 1);
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [isActive, onPageChange, safePageCount, safePageNumber]);

  const tryOneShotUrlRefresh = useCallback(
    async (failedUrl: string): Promise<string | null> => {
      if (autoRefreshCountRef.current >= 1 || attemptedUrlsRef.current.has(failedUrl)) {
        return null;
      }
      attemptedUrlsRef.current.add(failedUrl);
      autoRefreshCountRef.current += 1;

      try {
        const fresh = await onRefreshUrl(failedUrl);
        if (fresh?.url) {
          if (originalUrl) {
            setRefreshedOverride({ baseUrl: originalUrl, url: fresh.url });
          }
          setViewerError(null);
          return fresh.url;
        }
        return null;
      } catch {
        return null;
      }
    },
    [onRefreshUrl, originalUrl],
  );

  const handleViewerLoadError = useCallback(
    (error: Error) => {
      if (!activeUrl) {
        return;
      }
      if (isExpiredSignedUrlError(error)) {
        void tryOneShotUrlRefresh(activeUrl).then((nextUrl) => {
          if (!nextUrl) {
            setViewerError({
              url: activeUrl,
              message: "The document link expired or could not be authorized.",
            });
          }
        });
        return;
      }
      setViewerError({
        url: activeUrl,
        message: error.message || "Could not render the original document.",
      });
    },
    [activeUrl, tryOneShotUrlRefresh],
  );

  const handleImageError = useCallback(() => {
    if (!activeUrl) {
      return;
    }
    void tryOneShotUrlRefresh(activeUrl).then((nextUrl) => {
      if (!nextUrl) {
        setViewerError({
          url: activeUrl,
          message: "Image preview expired or could not be loaded.",
        });
      }
    });
  }, [activeUrl, tryOneShotUrlRefresh]);

  const handleManualRetry = useCallback(() => {
    autoRefreshCountRef.current = 0;
    attemptedUrlsRef.current.clear();
    setViewerError(null);
    setRawRetryNonce((prev) => prev + 1);
    if (onManualRetryUrl) {
      void onManualRetryUrl();
    } else if (activeUrl) {
      void Promise.resolve(onRefreshUrl(activeUrl)).then((fresh) => {
        if (fresh?.url && originalUrl) {
          setRefreshedOverride({ baseUrl: originalUrl, url: fresh.url });
        }
      });
    }
  }, [activeUrl, onManualRetryUrl, onRefreshUrl, originalUrl]);

  // Abort-safe raw text fetching for CSV, Markdown, and TXT previews.
  useEffect(() => {
    const isTextKind = viewerKind === "csv" || viewerKind === "markdown" || viewerKind === "text";
    if (!isTextKind || !activeUrl) {
      return;
    }

    const controller = new AbortController();

    async function loadRawText(targetUrl: string) {
      setRawLoadState({ url: targetUrl, status: "loading", content: "", errorMessage: null });

      try {
        const response = await fetch(targetUrl, {
          method: "GET",
          credentials: "omit",
          signal: controller.signal,
        });

        if (controller.signal.aborted) {
          return;
        }

        if (response.status === 401 || response.status === 403) {
          const freshUrl = await tryOneShotUrlRefresh(targetUrl);
          if (controller.signal.aborted) {
            return;
          }
          if (freshUrl && freshUrl !== targetUrl) {
            // Effect re-runs cleanly with the refreshed `activeUrl`.
            return;
          }
          setRawLoadState({
            url: targetUrl,
            status: "error",
            content: "",
            errorMessage: "Preview link expired or could not be authorized.",
          });
          return;
        }

        if (!response.ok) {
          setRawLoadState({
            url: targetUrl,
            status: "error",
            content: "",
            errorMessage: `Failed to load file preview (HTTP ${response.status}).`,
          });
          return;
        }

        const text = await response.text();
        if (controller.signal.aborted) {
          return;
        }
        setRawLoadState({ url: targetUrl, status: "ready", content: text, errorMessage: null });
      } catch (error) {
        if (controller.signal.aborted || isAbortError(error)) {
          return;
        }
        setRawLoadState({
          url: targetUrl,
          status: "error",
          content: "",
          errorMessage: "Network error while loading file preview.",
        });
      }
    }

    void loadRawText(activeUrl);

    return () => {
      controller.abort();
    };
  }, [activeUrl, rawRetryNonce, tryOneShotUrlRefresh, viewerKind]);

  const csvPreview = useMemo(() => {
    if (viewerKind !== "csv" || rawLoadState?.status !== "ready") {
      return null;
    }
    return parseCsvPreview(rawLoadState.content, CSV_PREVIEW_MAX_ROWS);
  }, [rawLoadState, viewerKind]);

  const handleDownloadOriginal = useCallback(async () => {
    if (!activeUrl || isDownloading) {
      return;
    }
    setIsDownloading(true);
    try {
      await downloadFromSignedUrl(activeUrl, filename);
    } catch (error) {
      if (isExpiredSignedUrlError(error)) {
        const freshUrl = await tryOneShotUrlRefresh(activeUrl);
        if (freshUrl) {
          try {
            await downloadFromSignedUrl(freshUrl, filename);
            return;
          } catch {
            toast.error("Could not download the original file after refreshing the link.");
            return;
          }
        }
      }
      toast.error("Could not download the original file. Please retry.");
    } finally {
      setIsDownloading(false);
    }
  }, [activeUrl, filename, isDownloading, tryOneShotUrlRefresh]);

  const commitJumpPage = useCallback(() => {
    if (draftPageInput === null) {
      return;
    }
    const parsed = Number.parseInt(draftPageInput, 10);
    setDraftPageInput(null);
    if (!Number.isInteger(parsed)) {
      return;
    }
    const clamped = clampPageNumber(parsed, safePageCount);
    if (clamped !== safePageNumber) {
      onPageChange(clamped);
    }
  }, [draftPageInput, onPageChange, safePageCount, safePageNumber]);

  const handleImagePointerDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (viewerKind !== "image" || zoom <= 1) {
      return;
    }
    const node = viewportRef.current;
    if (!node) {
      return;
    }
    dragStateRef.current = {
      startX: event.clientX,
      startY: event.clientY,
      scrollLeft: node.scrollLeft,
      scrollTop: node.scrollTop,
    };
  };

  const handleImagePointerMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    const drag = dragStateRef.current;
    const node = viewportRef.current;
    if (!drag || !node) {
      return;
    }
    node.scrollLeft = drag.scrollLeft - (event.clientX - drag.startX);
    node.scrollTop = drag.scrollTop - (event.clientY - drag.startY);
  };

  const handleImagePointerEnd = () => {
    dragStateRef.current = null;
  };

  const currentViewerError = activeUrl && viewerError?.url === activeUrl ? viewerError : null;
  const activeRawState = activeUrl && rawLoadState?.url === activeUrl ? rawLoadState : null;

  return (
    <div
      data-slot="pdf-page-canvas"
      className={cn("flex min-h-0 flex-1 flex-col overflow-hidden", className)}
    >
      {/* Toolbar */}
      <div className="border-border bg-surface-subtle/50 flex flex-wrap items-center justify-between gap-2 border-b px-3 py-2">
        <div className="flex items-center gap-1">
          <Button
            type="button"
            variant="outline"
            size="sm"
            aria-label="Previous page"
            disabled={safePageNumber <= 1}
            onClick={() => onPageChange(safePageNumber - 1)}
            className="h-7 w-7 p-0"
          >
            <ChevronLeft className="size-3.5" aria-hidden="true" />
          </Button>

          <div className="flex items-center gap-1 px-1">
            <Input
              type="number"
              min={1}
              max={safePageCount}
              aria-label="Jump to page"
              value={draftPageInput ?? String(safePageNumber)}
              disabled={safePageCount <= 1}
              onChange={(event) => setDraftPageInput(event.target.value)}
              onBlur={commitJumpPage}
              onKeyDown={(event) => {
                if (event.key === "Enter") {
                  event.preventDefault();
                  commitJumpPage();
                } else if (event.key === "Escape") {
                  setDraftPageInput(null);
                }
              }}
              className="h-7 w-13 px-1.5 text-center font-mono text-xs tabular-nums"
            />
            <span className="text-muted-foreground font-mono text-xs tabular-nums">
              {`/ ${safePageCount}`}
            </span>
          </div>

          <Button
            type="button"
            variant="outline"
            size="sm"
            aria-label="Next page"
            disabled={safePageNumber >= safePageCount}
            onClick={() => onPageChange(safePageNumber + 1)}
            className="h-7 w-7 p-0"
          >
            <ChevronRight className="size-3.5" aria-hidden="true" />
          </Button>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {canZoom ? (
            <div className="flex items-center gap-1">
              <Button
                type="button"
                variant="outline"
                size="sm"
                aria-label="Zoom out"
                disabled={zoom <= MIN_ZOOM}
                onClick={() =>
                  setZoom((z) => Math.max(MIN_ZOOM, Number((z - ZOOM_STEP).toFixed(2))))
                }
                className="h-7 w-7 p-0"
              >
                <ZoomOut className="size-3.5" aria-hidden="true" />
              </Button>
              <span className="text-foreground min-w-11 text-center font-mono text-xs tabular-nums">
                {`${Math.round(zoom * 100)}%`}
              </span>
              <Button
                type="button"
                variant="outline"
                size="sm"
                aria-label="Zoom in"
                disabled={zoom >= MAX_ZOOM}
                onClick={() =>
                  setZoom((z) => Math.min(MAX_ZOOM, Number((z + ZOOM_STEP).toFixed(2))))
                }
                className="h-7 w-7 p-0"
              >
                <ZoomIn className="size-3.5" aria-hidden="true" />
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => setZoom(1)}
                className="h-7 gap-1 px-2 text-xs"
              >
                <Maximize2 className="size-3" aria-hidden="true" />
                <span>Fit Width</span>
              </Button>
            </div>
          ) : viewerKind === "csv" ? (
            <div className="flex items-center gap-1">
              <Button
                type="button"
                variant={csvViewMode === "table" ? "secondary" : "outline"}
                size="sm"
                onClick={() => setCsvViewMode("table")}
                className="h-7 gap-1 px-2 text-xs"
              >
                <Table2 className="size-3" aria-hidden="true" />
                <span>Table</span>
              </Button>
              <Button
                type="button"
                variant={csvViewMode === "raw" ? "secondary" : "outline"}
                size="sm"
                onClick={() => setCsvViewMode("raw")}
                className="h-7 gap-1 px-2 text-xs"
              >
                <Code2 className="size-3" aria-hidden="true" />
                <span>Raw</span>
              </Button>
            </div>
          ) : (
            <Button
              type="button"
              variant={softWrap ? "secondary" : "outline"}
              size="sm"
              onClick={() => setSoftWrap((prev) => !prev)}
              className="h-7 gap-1 px-2 text-xs"
            >
              <WrapText className="size-3" aria-hidden="true" />
              <span>Wrap</span>
            </Button>
          )}

          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={!activeUrl || isDownloading}
            onClick={() => void handleDownloadOriginal()}
            className="h-7 gap-1.5 px-2.5 text-xs"
          >
            {isDownloading ? (
              <Loader2 className="size-3 animate-spin" aria-hidden="true" />
            ) : (
              <Download className="size-3" aria-hidden="true" />
            )}
            <span>{isDownloading ? "Downloading…" : "Download Original"}</span>
          </Button>
        </div>
      </div>

      {/* Viewport */}
      <div
        ref={viewportRef}
        onPointerDown={handleImagePointerDown}
        onPointerMove={handleImagePointerMove}
        onPointerUp={handleImagePointerEnd}
        role="region"
        aria-label="Original document preview"
        tabIndex={0}
        onPointerCancel={handleImagePointerEnd}
        onPointerLeave={handleImagePointerEnd}
        className={cn(
          "bg-muted/35 min-h-0 flex-1 overflow-auto p-4",
          viewerKind === "image" && zoom > 1 && "cursor-grab active:cursor-grabbing",
        )}
      >
        {isLoadingUrl && !activeUrl ? (
          <div aria-busy="true" className="flex flex-col items-center justify-center gap-2 py-8">
            <Skeleton className="h-[520px] w-full max-w-[600px] rounded-lg" />
            <p className="text-muted-foreground text-xs">Loading original document…</p>
          </div>
        ) : !activeUrl ? (
          <div className="mx-auto max-w-md py-8">
            <div
              role="alert"
              className="border-status-unresolved-border bg-status-unresolved-bg text-status-unresolved-fg space-y-3 rounded-xl border p-4 text-sm"
            >
              <div className="flex items-start gap-2">
                <AlertCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                <p className="min-w-0 flex-1 leading-relaxed">
                  {urlErrorMessage || "Original file link is currently unavailable."}
                </p>
              </div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={handleManualRetry}
                className="gap-1.5"
              >
                <RefreshCw className="size-3.5" aria-hidden="true" />
                <span>Retry</span>
              </Button>
            </div>
          </div>
        ) : viewerKind === "pdf" ? (
          currentViewerError ? (
            pageRenderUrl ? (
              <div className="space-y-3">
                <div
                  role="note"
                  className="border-status-medium-border bg-status-medium-bg text-status-medium-fg flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2 text-xs"
                >
                  <span>
                    Showing rendered page image fallback because interactive PDF loading failed.
                  </span>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={handleManualRetry}
                    className="h-7 gap-1 px-2 text-xs"
                  >
                    <RefreshCw className="size-3" aria-hidden="true" />
                    <span>Retry PDF</span>
                  </Button>
                </div>
                <div className="flex justify-center">
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    src={pageRenderUrl}
                    alt={`Page ${safePageNumber} rendered preview`}
                    referrerPolicy="no-referrer"
                    style={{ width: renderedWidth }}
                    className="border-border h-auto max-w-none rounded border bg-white object-contain"
                  />
                </div>
              </div>
            ) : (
              <div className="mx-auto max-w-md py-8">
                <div
                  role="alert"
                  className="border-status-unresolved-border bg-status-unresolved-bg text-status-unresolved-fg space-y-3 rounded-xl border p-4 text-sm"
                >
                  <div className="flex items-start gap-2">
                    <AlertCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                    <p className="min-w-0 flex-1 leading-relaxed">{currentViewerError.message}</p>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={handleManualRetry}
                      className="gap-1.5"
                    >
                      <RefreshCw className="size-3.5" aria-hidden="true" />
                      <span>Retry</span>
                    </Button>
                  </div>
                </div>
              </div>
            )
          ) : (
            <div className="flex justify-center">
              <DynamicPdfReactViewer
                url={activeUrl}
                pageNumber={safePageNumber}
                width={renderedWidth}
                onLoadSuccess={onPdfNumPages}
                onLoadError={handleViewerLoadError}
                onSourceError={handleViewerLoadError}
              />
            </div>
          )
        ) : viewerKind === "image" ? (
          currentViewerError ? (
            <div className="mx-auto max-w-md py-8">
              <div
                role="alert"
                className="border-status-unresolved-border bg-status-unresolved-bg text-status-unresolved-fg space-y-3 rounded-xl border p-4 text-sm"
              >
                <div className="flex items-start gap-2">
                  <AlertCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                  <p className="min-w-0 flex-1 leading-relaxed">{currentViewerError.message}</p>
                </div>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={handleManualRetry}
                  className="gap-1.5"
                >
                  <RefreshCw className="size-3.5" aria-hidden="true" />
                  <span>Retry</span>
                </Button>
              </div>
            </div>
          ) : (
            <div className="flex justify-center">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src={activeUrl}
                alt={filename}
                referrerPolicy="no-referrer"
                onError={handleImageError}
                draggable={false}
                style={{ width: zoom === 1 ? undefined : `${Math.round(zoom * 100)}%` }}
                className={cn(
                  "border-border h-auto rounded border bg-white object-contain select-none",
                  zoom === 1 ? "max-w-full" : "max-w-none",
                )}
              />
            </div>
          )
        ) : !activeRawState || activeRawState.status === "loading" ? (
          <div aria-busy="true" className="space-y-2.5 p-2">
            <Skeleton className="h-6 w-2/3" />
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-5/6" />
            <Skeleton className="h-48 w-full rounded-lg" />
          </div>
        ) : activeRawState.status === "error" ? (
          <div className="mx-auto max-w-md py-8">
            <div
              role="alert"
              className="border-status-unresolved-border bg-status-unresolved-bg text-status-unresolved-fg space-y-3 rounded-xl border p-4 text-sm"
            >
              <div className="flex items-start gap-2">
                <AlertCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                <p className="min-w-0 flex-1 leading-relaxed">
                  {activeRawState.errorMessage || "Could not load original file preview."}
                </p>
              </div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={handleManualRetry}
                className="gap-1.5"
              >
                <RefreshCw className="size-3.5" aria-hidden="true" />
                <span>Retry</span>
              </Button>
            </div>
          </div>
        ) : viewerKind === "csv" && csvViewMode === "table" && csvPreview ? (
          <div className="space-y-2">
            {csvPreview.truncated ? (
              <p className="border-border bg-surface-subtle text-muted-foreground rounded-lg border px-3 py-1.5 text-xs tabular-nums">
                {`Showing first ${CSV_PREVIEW_MAX_ROWS} of ${csvPreview.totalRows} rows — download original for full file.`}
              </p>
            ) : null}
            {csvPreview.headers.length === 0 ? (
              <p className="text-muted-foreground py-8 text-center text-xs">
                This CSV file is empty.
              </p>
            ) : (
              <div className="border-border bg-card overflow-x-auto rounded-lg border">
                <Table>
                  <TableHeader>
                    <TableRow>
                      {csvPreview.headers.map((header, idx) => (
                        <TableHead key={`h-${idx}`} className="whitespace-nowrap">
                          {header || `Column ${idx + 1}`}
                        </TableHead>
                      ))}
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {csvPreview.rows.map((cells, rowIdx) => (
                      <TableRow key={`r-${rowIdx}`}>
                        {csvPreview.headers.map((_, colIdx) => (
                          <TableCell key={`c-${rowIdx}-${colIdx}`} className="tabular-nums">
                            {cells[colIdx] ?? ""}
                          </TableCell>
                        ))}
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
          </div>
        ) : (
          <div className="space-y-2">
            {viewerKind === "csv" && csvViewMode === "table" && !csvPreview ? (
              <p className="border-status-medium-border bg-status-medium-bg text-status-medium-fg rounded-lg border px-3 py-1.5 text-xs">
                Could not parse CSV columns cleanly — showing raw text preview.
              </p>
            ) : null}
            <pre
              className={cn(
                "border-border bg-card text-foreground overflow-x-auto rounded-lg border p-4 font-mono text-xs leading-relaxed",
                softWrap ? "break-words whitespace-pre-wrap" : "whitespace-pre",
              )}
            >
              {activeRawState.content || "File is empty."}
            </pre>
          </div>
        )}
      </div>
    </div>
  );
}
