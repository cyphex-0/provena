"use client";

import {
  AlertCircle,
  AlertTriangle,
  ExternalLink,
  FileSearch,
  FileText,
  ImageOff,
  Loader2,
  RefreshCw,
} from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError } from "@/lib/api/errors";
import { useDocumentPageDetail } from "@/lib/hooks/use-signed-url";
import type { CitationPayload } from "@/lib/schemas/sse";
import { cn } from "@/lib/utils";

import {
  buildDocumentInspectorHref,
  formatPageNumbersLabel,
  isCropAsset,
  type PageAssetItem,
} from "./inspector-utils";

export interface SourceInspectorTabProps {
  citation: CitationPayload | null;
  workspaceId: string | null;
  enabled?: boolean;
  className?: string;
}

interface PageCropPreviewsProps {
  assets: readonly PageAssetItem[];
  onRefresh: () => Promise<unknown>;
}

/**
 * Keyed per `(document_id, primary_page)` so switching citations resets all
 * one-shot refresh tracking cleanly without `useEffect` state resets.
 */
function PageCropPreviews({ assets, onRefresh }: PageCropPreviewsProps) {
  const attemptedAssetIdsRef = useRef<Set<string>>(new Set());
  const inFlightRefreshRef = useRef<Promise<unknown> | null>(null);
  const isMountedRef = useRef(true);

  const [refreshingAssetIds, setRefreshingAssetIds] = useState<ReadonlySet<string>>(
    () => new Set(),
  );
  const [failedAssetIds, setFailedAssetIds] = useState<ReadonlySet<string>>(() => new Set());
  const [attemptCounts, setAttemptCounts] = useState<ReadonlyMap<string, number>>(() => new Map());

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
    };
  }, []);

  const triggerSharedRefresh = useCallback(
    async (assetId: string, isManualReload: boolean) => {
      if (!isManualReload && attemptedAssetIdsRef.current.has(assetId)) {
        setFailedAssetIds((prev) => {
          const next = new Set(prev);
          next.add(assetId);
          return next;
        });
        return;
      }

      if (isManualReload) {
        attemptedAssetIdsRef.current.delete(assetId);
        setFailedAssetIds((prev) => {
          const next = new Set(prev);
          next.delete(assetId);
          return next;
        });
      } else {
        attemptedAssetIdsRef.current.add(assetId);
      }

      setRefreshingAssetIds((prev) => {
        const next = new Set(prev);
        next.add(assetId);
        return next;
      });

      if (!inFlightRefreshRef.current) {
        inFlightRefreshRef.current = onRefresh().finally(() => {
          inFlightRefreshRef.current = null;
        });
      }

      try {
        await inFlightRefreshRef.current;
        if (!isMountedRef.current) {
          return;
        }
        setRefreshingAssetIds((prev) => {
          const next = new Set(prev);
          next.delete(assetId);
          return next;
        });
        if (isManualReload) {
          setAttemptCounts((prev) => {
            const next = new Map(prev);
            next.set(assetId, (next.get(assetId) ?? 0) + 1);
            return next;
          });
        }
      } catch {
        if (!isMountedRef.current) {
          return;
        }
        setRefreshingAssetIds((prev) => {
          const next = new Set(prev);
          next.delete(assetId);
          return next;
        });
        setFailedAssetIds((prev) => {
          const next = new Set(prev);
          next.add(assetId);
          return next;
        });
      }
    },
    [onRefresh],
  );

  if (assets.length === 0) {
    return (
      <p className="text-muted-foreground text-xs leading-relaxed">
        No chart or diagram crops linked to this page.
      </p>
    );
  }

  return (
    <div className="space-y-3">
      {assets.map((asset) => {
        const isRefreshing = refreshingAssetIds.has(asset.id);
        const isFailed = failedAssetIds.has(asset.id);
        const attempt = attemptCounts.get(asset.id) ?? 0;
        const kindLabel = asset.asset_type === "chart_crop" ? "Chart" : "Diagram";
        const captionText = asset.caption?.trim() || `${kindLabel} preview`;

        return (
          <figure
            key={asset.id}
            data-slot="source-crop-preview"
            data-asset-type={asset.asset_type}
            className="border-border bg-surface-subtle/50 overflow-hidden rounded-lg border"
          >
            <div className="bg-background relative flex min-h-32 items-center justify-center p-2">
              {isFailed ? (
                <div className="flex flex-col items-center justify-center gap-2 py-4 text-center">
                  <ImageOff className="text-muted-foreground size-5" aria-hidden="true" />
                  <p className="text-muted-foreground text-xs">Preview expired or unavailable.</p>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={isRefreshing}
                    onClick={() => void triggerSharedRefresh(asset.id, true)}
                    className="h-7 gap-1.5 px-2.5 text-xs"
                  >
                    <RefreshCw className="size-3" aria-hidden="true" />
                    <span>Reload preview</span>
                  </Button>
                </div>
              ) : (
                <>
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    key={`${asset.id}:${asset.url}:${attempt}`}
                    src={asset.url}
                    alt={captionText}
                    loading="lazy"
                    decoding="async"
                    referrerPolicy="no-referrer"
                    onLoad={() => {
                      setRefreshingAssetIds((prev) => {
                        if (!prev.has(asset.id)) {
                          return prev;
                        }
                        const next = new Set(prev);
                        next.delete(asset.id);
                        return next;
                      });
                    }}
                    onError={() => {
                      void triggerSharedRefresh(asset.id, false);
                    }}
                    className={cn(
                      "max-h-56 w-auto max-w-full rounded object-contain",
                      isRefreshing && "opacity-40",
                    )}
                  />
                  {isRefreshing ? (
                    <div
                      role="status"
                      aria-live="polite"
                      className="bg-background/75 text-foreground absolute inset-0 flex items-center justify-center gap-1.5 text-xs font-medium"
                    >
                      <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
                      <span>Refreshing preview…</span>
                    </div>
                  ) : null}
                </>
              )}
            </div>

            <figcaption className="border-border flex items-center justify-between gap-2 border-t px-2.5 py-2 text-xs">
              <span className="text-foreground min-w-0 truncate" title={captionText}>
                {captionText}
              </span>
              <Badge variant="outline" className="shrink-0 px-1.5 py-0 text-[10px] leading-4">
                {kindLabel}
              </Badge>
            </figcaption>
          </figure>
        );
      })}
    </div>
  );
}

export function SourceInspectorTab({
  citation,
  workspaceId,
  enabled = true,
  className,
}: SourceInspectorTabProps) {
  const pageDetailQuery = useDocumentPageDetail(
    citation?.document_id ?? null,
    citation?.primary_page ?? null,
    Boolean(citation && enabled),
  );

  const cropAssets = useMemo(
    () => (pageDetailQuery.data?.assets ?? []).filter(isCropAsset),
    [pageDetailQuery.data?.assets],
  );

  if (!citation) {
    return (
      <div
        data-slot="source-inspector-tab"
        className={cn(
          "flex flex-col items-center justify-center gap-2.5 px-4 py-12 text-center",
          className,
        )}
      >
        <span className="border-border bg-surface-subtle text-muted-foreground inline-flex size-10 items-center justify-center rounded-full border">
          <FileSearch className="size-4" aria-hidden="true" />
        </span>
        <div className="max-w-xs space-y-1">
          <p className="text-foreground text-sm font-semibold">No source selected</p>
          <p className="text-muted-foreground text-xs leading-relaxed">
            Click any citation pill in an answer to inspect its exact file, page range, highlighted
            excerpt, and linked chart crops.
          </p>
        </div>
      </div>
    );
  }

  const pageMeta = formatPageNumbersLabel(citation.primary_page, citation.page_numbers);
  const showLowOcrWarning = Boolean(
    citation.low_ocr_confidence || pageDetailQuery.data?.low_ocr_confidence,
  );
  const fullInspectorHref = buildDocumentInspectorHref(citation, workspaceId);
  const pageDetailErrorMsg =
    pageDetailQuery.error instanceof ApiError
      ? pageDetailQuery.error.message
      : "Could not load linked visuals for this page.";

  return (
    <div data-slot="source-inspector-tab" className={cn("space-y-4", className)}>
      <section aria-label="Source metadata" className="space-y-2.5">
        <div className="flex items-start gap-2">
          <span className="border-border bg-surface-subtle text-muted-foreground mt-0.5 inline-flex size-7 shrink-0 items-center justify-center rounded-md border">
            <FileText className="size-3.5" aria-hidden="true" />
          </span>
          <div className="min-w-0 flex-1 space-y-1">
            <p
              translate="no"
              title={citation.document_filename}
              className="text-foreground text-sm leading-snug font-semibold break-words"
            >
              {citation.document_filename}
            </p>
            <div className="flex flex-wrap items-center gap-1.5">
              <Badge variant="outline" className="font-mono text-[11px] tabular-nums">
                {pageMeta.label}
              </Badge>
              {pageMeta.isMultiPage ? (
                <Badge variant="crossChecked" className="text-[11px]">
                  {pageMeta.isRange ? "Multi-page range" : "Multiple pages"}
                </Badge>
              ) : null}
            </div>
          </div>
        </div>

        {citation.section_heading ? (
          <div className="border-border bg-surface-subtle/50 rounded-lg border px-3 py-2 text-xs">
            <span className="text-muted-foreground font-medium">Section: </span>
            <span className="text-foreground break-words">{citation.section_heading}</span>
          </div>
        ) : null}
      </section>

      {showLowOcrWarning ? (
        <aside
          role="note"
          aria-label="Low OCR Confidence"
          data-slot="low-ocr-warning"
          className="border-status-medium-border bg-status-medium-bg text-status-medium-fg flex items-start gap-2.5 rounded-xl border p-3 text-xs leading-relaxed"
        >
          <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <div className="min-w-0 space-y-0.5">
            <p className="font-semibold">Low OCR Confidence</p>
            <p>
              This page came from a blurry or low-resolution scan. Double-check exact figures in the
              full side-by-side inspector.
            </p>
          </div>
        </aside>
      ) : null}

      <section aria-label="Supporting excerpt" className="space-y-1.5">
        <h3 className="text-muted-foreground text-xs font-semibold">Supporting excerpt</h3>
        <blockquote
          data-slot="source-excerpt"
          className="border-status-crosscheck-border/75 bg-status-crosscheck-bg/45 text-foreground rounded-lg border p-3.5 text-sm leading-relaxed break-words"
        >
          <mark className="bg-status-medium-bg/65 text-foreground rounded-xs px-0.5">
            {citation.excerpt}
          </mark>
        </blockquote>
      </section>

      <section aria-label="Linked visual crops" className="border-border space-y-2.5 border-t pt-4">
        <h3 className="text-muted-foreground text-xs font-semibold">
          Linked charts &amp; diagrams
        </h3>

        {pageDetailQuery.isPending ? (
          <div aria-busy="true" className="space-y-2">
            <Skeleton className="h-32 w-full rounded-lg" />
            <p className="text-muted-foreground text-xs">Loading linked visuals…</p>
          </div>
        ) : pageDetailQuery.isError && !pageDetailQuery.data ? (
          <div
            role="alert"
            className="border-status-unresolved-border bg-status-unresolved-bg text-status-unresolved-fg space-y-2 rounded-xl border p-3 text-xs"
          >
            <div className="flex items-start gap-2">
              <AlertCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
              <p className="min-w-0 flex-1 leading-relaxed">{pageDetailErrorMsg}</p>
            </div>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => void pageDetailQuery.refetch()}
              className="h-7 gap-1.5 px-2.5 text-xs"
            >
              <RefreshCw className="size-3" aria-hidden="true" />
              <span>Retry</span>
            </Button>
          </div>
        ) : (
          <PageCropPreviews
            key={`${citation.document_id}:${citation.primary_page}`}
            assets={cropAssets}
            onRefresh={pageDetailQuery.refresh}
          />
        )}
      </section>

      <div className="border-border border-t pt-4">
        <Button asChild className="w-full gap-2">
          <Link href={fullInspectorHref}>
            <ExternalLink className="size-4 shrink-0" aria-hidden="true" />
            <span>Open Full Side-by-Side Inspector</span>
          </Link>
        </Button>
      </div>
    </div>
  );
}
