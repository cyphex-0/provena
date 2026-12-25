"use client";

import { AlertCircle, Highlighter, ImageOff, Loader2, RefreshCw, X } from "lucide-react";
import {
  Children,
  createContext,
  isValidElement,
  use,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import rehypeSanitize from "rehype-sanitize";
import remarkGfm from "remark-gfm";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import type { PageDetailResponse } from "@/lib/api/endpoints/inspector";
import { cn } from "@/lib/utils";

import {
  extractProvenaAssetId,
  extractReferencedAssetIds,
  INSPECTOR_SANITIZE_SCHEMA,
  inspectorUrlTransform,
  splitTextByHighlight,
} from "./document-inspector-utils";

export { INSPECTOR_SANITIZE_SCHEMA, inspectorUrlTransform };

type PageAsset = PageDetailResponse["assets"][number];

export interface SyncedMarkdownPanelProps {
  pageNumber: number;
  markdownContent: string;
  assets: readonly PageAsset[];
  extractionMode: string | null | undefined;
  pageStatus?: string | null;
  highlight?: string | null;
  isLoading?: boolean;
  isError?: boolean;
  errorMessage?: string | null;
  onRetry?: () => void;
  onRefreshPage?: () => Promise<unknown>;
  onClearHighlight?: () => void;
  className?: string;
}

function renderHighlightedChildren(children: ReactNode, highlight: string | null): ReactNode {
  if (!highlight) {
    return children;
  }
  return Children.map(children, (child) => {
    if (typeof child === "string") {
      const segments = splitTextByHighlight(child, highlight);
      if (segments.length === 1 && !segments[0]?.matched) {
        return child;
      }
      return segments.map((seg, idx) =>
        seg.matched ? (
          <mark key={`hl-${idx}`} className="bg-status-medium-bg text-foreground rounded-xs px-0.5">
            {seg.text}
          </mark>
        ) : (
          <span key={`tx-${idx}`}>{seg.text}</span>
        ),
      );
    }
    if (isValidElement(child)) {
      return child;
    }
    return child;
  });
}

interface AssetFigureProps {
  asset: PageAsset;
  altText?: string;
  isRefreshing: boolean;
  isFailed: boolean;
  attempt: number;
  onLoad: () => void;
  onError: () => void;
  onManualReload: () => void;
}

function AssetFigure({
  asset,
  altText,
  isRefreshing,
  isFailed,
  attempt,
  onLoad,
  onError,
  onManualReload,
}: AssetFigureProps) {
  const kindLabel = asset.asset_type === "chart_crop" ? "Chart" : "Diagram";
  const captionText = altText?.trim() || asset.caption?.trim() || `${kindLabel} preview`;

  return (
    <figure
      data-slot="inspector-asset-figure"
      data-asset-id={asset.id}
      className="border-border bg-surface-subtle/50 my-3 overflow-hidden rounded-lg border"
    >
      <div className="bg-background relative flex min-h-28 items-center justify-center p-2">
        {isFailed ? (
          <div className="flex flex-col items-center justify-center gap-2 py-4 text-center">
            <ImageOff className="text-muted-foreground size-5" aria-hidden="true" />
            <p className="text-muted-foreground text-xs">Preview expired or unavailable.</p>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={isRefreshing}
              onClick={onManualReload}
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
              onLoad={onLoad}
              onError={onError}
              className={cn(
                "max-h-72 w-auto max-w-full rounded object-contain",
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
}

interface AssetImageContextValue {
  assetsById: ReadonlyMap<string, PageAsset>;
  refreshingAssetIds: ReadonlySet<string>;
  failedAssetIds: ReadonlySet<string>;
  attemptCounts: ReadonlyMap<string, number>;
  onAssetLoad: (assetId: string) => void;
  onAssetError: (assetId: string) => void;
  onAssetManualReload: (assetId: string) => void;
}

const AssetImageContext = createContext<AssetImageContextValue | null>(null);

function InspectorMarkdownImage({ src, alt }: { src?: string | Blob; alt?: string }) {
  const ctx = use(AssetImageContext);
  if (!ctx || typeof src !== "string") {
    return null;
  }
  const assetId = extractProvenaAssetId(src);
  if (!assetId) {
    // Defense in depth: never emit non-provena-asset images.
    return null;
  }
  const asset = ctx.assetsById.get(assetId);
  if (!asset) {
    return (
      <span
        data-slot="missing-asset-placeholder"
        className="border-border bg-surface-subtle/60 text-muted-foreground my-2 inline-flex items-center gap-1.5 rounded-lg border px-3 py-2 text-xs"
      >
        <ImageOff className="size-3.5 shrink-0" aria-hidden="true" />
        <span>Visual crop unavailable</span>
      </span>
    );
  }
  return (
    <AssetFigure
      asset={asset}
      altText={typeof alt === "string" ? alt : undefined}
      isRefreshing={ctx.refreshingAssetIds.has(asset.id)}
      isFailed={ctx.failedAssetIds.has(asset.id)}
      attempt={ctx.attemptCounts.get(asset.id) ?? 0}
      onLoad={() => ctx.onAssetLoad(asset.id)}
      onError={() => ctx.onAssetError(asset.id)}
      onManualReload={() => ctx.onAssetManualReload(asset.id)}
    />
  );
}

/**
 * Inner stateful body keyed by `pageNumber` so one-shot asset refresh tracking resets
 * on page change while persisting across refreshed signed URLs for the same page.
 */
function SyncedMarkdownPanelBody({
  pageNumber,
  markdownContent,
  assets,
  extractionMode,
  pageStatus,
  highlight = null,
  onRefreshPage,
  onClearHighlight,
  className,
}: Omit<SyncedMarkdownPanelProps, "isLoading" | "isError" | "errorMessage" | "onRetry">) {
  const containerRef = useRef<HTMLDivElement | null>(null);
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

  const assetsById = useMemo(() => {
    const map = new Map<string, PageAsset>();
    for (const asset of assets) {
      map.set(asset.id, asset);
    }
    return map;
  }, [assets]);

  const unreferencedCrops = useMemo(() => {
    const referenced = extractReferencedAssetIds(markdownContent);
    return assets.filter(
      (asset) =>
        (asset.asset_type === "chart_crop" || asset.asset_type === "diagram_crop") &&
        !referenced.has(asset.id),
    );
  }, [assets, markdownContent]);

  const normalizedHighlight = highlight?.trim() || null;
  const hasHighlightMatch = useMemo(() => {
    if (!normalizedHighlight || !markdownContent) {
      return false;
    }
    return markdownContent.toLowerCase().includes(normalizedHighlight.toLowerCase());
  }, [markdownContent, normalizedHighlight]);

  useEffect(() => {
    if (!normalizedHighlight || !hasHighlightMatch) {
      return;
    }
    const markEl = containerRef.current?.querySelector("mark");
    if (markEl && typeof markEl.scrollIntoView === "function") {
      markEl.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }, [pageNumber, normalizedHighlight, hasHighlightMatch]);

  const triggerAssetRefresh = useCallback(
    async (assetId: string, isManualReload: boolean) => {
      if (!onRefreshPage) {
        setFailedAssetIds((prev) => {
          const next = new Set(prev);
          next.add(assetId);
          return next;
        });
        return;
      }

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
        inFlightRefreshRef.current = onRefreshPage().finally(() => {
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
    [onRefreshPage],
  );

  const handleAssetLoad = useCallback((assetId: string) => {
    setRefreshingAssetIds((prev) => {
      if (!prev.has(assetId)) {
        return prev;
      }
      const next = new Set(prev);
      next.delete(assetId);
      return next;
    });
  }, []);

  const handleAssetError = useCallback(
    (assetId: string) => {
      void triggerAssetRefresh(assetId, false);
    },
    [triggerAssetRefresh],
  );

  const handleAssetManualReload = useCallback(
    (assetId: string) => {
      void triggerAssetRefresh(assetId, true);
    },
    [triggerAssetRefresh],
  );

  const assetImageContextValue = useMemo<AssetImageContextValue>(
    () => ({
      assetsById,
      refreshingAssetIds,
      failedAssetIds,
      attemptCounts,
      onAssetLoad: handleAssetLoad,
      onAssetError: handleAssetError,
      onAssetManualReload: handleAssetManualReload,
    }),
    [
      assetsById,
      attemptCounts,
      failedAssetIds,
      handleAssetError,
      handleAssetLoad,
      handleAssetManualReload,
      refreshingAssetIds,
    ],
  );

  // Keep `components` completely independent of `refreshingAssetIds` / `failedAssetIds` /
  // `attemptCounts` so React never unmounts & remounts `<img>` nodes during URL refreshes.
  const components = useMemo<Components>(
    () => ({
      img: InspectorMarkdownImage,
      a: ({ href, children }) => {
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
          {renderHighlightedChildren(children, normalizedHighlight)}
        </th>
      ),
      td: ({ children }) => (
        <td className="border-border border-b px-3 py-2 align-top tabular-nums last:border-b-0">
          {renderHighlightedChildren(children, normalizedHighlight)}
        </td>
      ),
      p: ({ children, node }) => {
        const hasBlockImage =
          node?.children.some((child) => child.type === "element" && child.tagName === "img") ??
          false;
        if (hasBlockImage) {
          return <div className="my-2.5 min-w-0">{children}</div>;
        }
        return (
          <p className="text-foreground my-2.5 max-w-[75ch] leading-relaxed break-words first:mt-0 last:mb-0">
            {renderHighlightedChildren(children, normalizedHighlight)}
          </p>
        );
      },
      h1: ({ children }) => (
        <h2 className="text-foreground mt-5 mb-2 text-base font-semibold tracking-tight first:mt-0">
          {renderHighlightedChildren(children, normalizedHighlight)}
        </h2>
      ),
      h2: ({ children }) => (
        <h3 className="text-foreground mt-4 mb-1.5 text-sm font-semibold tracking-tight first:mt-0">
          {renderHighlightedChildren(children, normalizedHighlight)}
        </h3>
      ),
      h3: ({ children }) => (
        <h4 className="text-foreground mt-3 mb-1 text-sm font-medium first:mt-0">
          {renderHighlightedChildren(children, normalizedHighlight)}
        </h4>
      ),
      h4: ({ children }) => (
        <h5 className="text-foreground mt-3 mb-1 text-sm font-medium first:mt-0">
          {renderHighlightedChildren(children, normalizedHighlight)}
        </h5>
      ),
      ul: ({ children }) => (
        <ul className="my-2 list-disc space-y-1 pl-5 leading-relaxed">{children}</ul>
      ),
      ol: ({ children }) => (
        <ol className="my-2 list-decimal space-y-1 pl-5 leading-relaxed">{children}</ol>
      ),
      li: ({ children }) => (
        <li className="text-foreground max-w-[72ch] break-words">
          {renderHighlightedChildren(children, normalizedHighlight)}
        </li>
      ),
      blockquote: ({ children }) => (
        <blockquote className="border-border bg-surface-subtle/60 text-muted-foreground my-2.5 rounded-lg border px-3.5 py-2 text-sm italic">
          {renderHighlightedChildren(children, normalizedHighlight)}
        </blockquote>
      ),
      pre: ({ children }) => (
        <pre className="border-border bg-surface-subtle my-2.5 overflow-x-auto rounded-lg border p-3 font-mono text-xs leading-relaxed">
          {children}
        </pre>
      ),
      code: ({ children, className: codeClassName }) => {
        if (codeClassName) {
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
    [normalizedHighlight],
  );

  const isBlankSkipped = extractionMode === "skipped_blank" || pageStatus === "skipped";
  const hasContent = markdownContent.trim().length > 0;

  return (
    <div
      ref={containerRef}
      data-slot="synced-markdown-panel"
      className={cn("min-h-0 flex-1 overflow-y-auto px-5 py-4", className)}
    >
      {normalizedHighlight ? (
        <div
          data-slot="highlight-banner"
          className="border-status-medium-border bg-status-medium-bg/70 text-foreground mb-4 flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2 text-xs"
        >
          <div className="flex min-w-0 flex-1 items-center gap-2">
            <Highlighter className="text-status-medium-fg size-3.5 shrink-0" aria-hidden="true" />
            <div className="min-w-0 space-y-0.5">
              <p className="text-status-medium-fg font-medium">
                {hasHighlightMatch
                  ? `Matched on p.${pageNumber}`
                  : "Excerpt not matched verbatim on this page"}
              </p>
              <p className="text-foreground/80 truncate" title={normalizedHighlight}>
                {normalizedHighlight}
              </p>
            </div>
          </div>
          {onClearHighlight ? (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              aria-label="Clear highlight"
              onClick={onClearHighlight}
              className="h-7 shrink-0 gap-1 px-2 text-xs"
            >
              <X className="size-3" aria-hidden="true" />
              <span>Clear</span>
            </Button>
          ) : null}
        </div>
      ) : null}

      {isBlankSkipped && !hasContent ? (
        <div className="border-border bg-surface-subtle/40 flex flex-col items-center justify-center gap-1.5 rounded-xl border px-6 py-12 text-center">
          <p className="text-foreground text-sm font-medium">Skipped (Blank)</p>
          <p className="text-muted-foreground max-w-sm text-xs leading-relaxed">
            This page was detected as blank during triage and skipped.
          </p>
        </div>
      ) : !hasContent ? (
        <div className="border-border bg-surface-subtle/40 flex flex-col items-center justify-center gap-1.5 rounded-xl border px-6 py-12 text-center">
          <p className="text-foreground text-sm font-medium">No extracted Markdown for this page</p>
          <p className="text-muted-foreground max-w-sm text-xs leading-relaxed">
            This page may still be processing or produced no selectable text.
          </p>
        </div>
      ) : (
        <AssetImageContext value={assetImageContextValue}>
          <article className="text-foreground min-w-0 text-sm leading-relaxed">
            <ReactMarkdown
              remarkPlugins={[remarkGfm]}
              rehypePlugins={[[rehypeSanitize, INSPECTOR_SANITIZE_SCHEMA]]}
              urlTransform={inspectorUrlTransform}
              components={components}
            >
              {markdownContent}
            </ReactMarkdown>
          </article>
        </AssetImageContext>
      )}

      {unreferencedCrops.length > 0 ? (
        <section
          aria-label="Page visual crops"
          className="border-border mt-6 space-y-2 border-t pt-4"
        >
          <h3 className="text-muted-foreground text-xs font-semibold">Page visual crops</h3>
          <div className="space-y-3">
            {unreferencedCrops.map((asset) => (
              <AssetFigure
                key={asset.id}
                asset={asset}
                isRefreshing={refreshingAssetIds.has(asset.id)}
                isFailed={failedAssetIds.has(asset.id)}
                attempt={attemptCounts.get(asset.id) ?? 0}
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
                  void triggerAssetRefresh(asset.id, false);
                }}
                onManualReload={() => {
                  void triggerAssetRefresh(asset.id, true);
                }}
              />
            ))}
          </div>
        </section>
      ) : null}
    </div>
  );
}

export function SyncedMarkdownPanel({
  isLoading = false,
  isError = false,
  errorMessage,
  onRetry,
  className,
  ...bodyProps
}: SyncedMarkdownPanelProps) {
  if (isLoading) {
    return (
      <div
        data-slot="synced-markdown-panel"
        aria-busy="true"
        aria-label="Loading extracted Markdown"
        className={cn("min-h-0 flex-1 space-y-3 overflow-y-auto px-5 py-5", className)}
      >
        <Skeleton className="h-5 w-2/5" />
        <Skeleton className="h-4 w-full" />
        <Skeleton className="h-4 w-11/12" />
        <Skeleton className="h-4 w-4/5" />
        <Skeleton className="mt-4 h-28 w-full rounded-lg" />
        <Skeleton className="h-4 w-3/4" />
      </div>
    );
  }

  if (isError) {
    return (
      <div
        data-slot="synced-markdown-panel"
        className={cn("min-h-0 flex-1 overflow-y-auto px-5 py-6", className)}
      >
        <div
          role="alert"
          className="border-status-unresolved-border bg-status-unresolved-bg text-status-unresolved-fg space-y-3 rounded-xl border p-4 text-sm"
        >
          <div className="flex items-start gap-2">
            <AlertCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
            <p className="min-w-0 flex-1 leading-relaxed">
              {errorMessage || "Could not load extracted Markdown for this page."}
            </p>
          </div>
          {onRetry ? (
            <Button type="button" variant="outline" size="sm" onClick={onRetry} className="gap-1.5">
              <RefreshCw className="size-3.5" aria-hidden="true" />
              <span>Retry</span>
            </Button>
          ) : null}
        </div>
      </div>
    );
  }

  return (
    <SyncedMarkdownPanelBody key={bodyProps.pageNumber} className={className} {...bodyProps} />
  );
}
