"use client";

import { AlertTriangle, Clock, FileUp, KeyRound, RefreshCw, X } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";

import { buildHrefWithWorkspace } from "@/components/layout/nav-items";
import { Button } from "@/components/ui/button";
import { formatRetryCountdown } from "@/lib/utils/format";

import type { RateLimitBannerState } from "./types";

export interface EmptyWorkspaceCardProps {
  workspaceId: string;
  totalDocumentCount: number;
}

export function EmptyWorkspaceCard({ workspaceId, totalDocumentCount }: EmptyWorkspaceCardProps) {
  const docsHref = buildHrefWithWorkspace("/documents", workspaceId);
  const hasNonReadyDocs = totalDocumentCount > 0;

  return (
    <div className="mx-auto flex h-full max-w-lg flex-col items-center justify-center px-6 py-12 text-center">
      <div className="border-border bg-card w-full rounded-2xl border p-8">
        <div className="bg-surface-subtle text-muted-foreground mx-auto flex size-11 items-center justify-center rounded-xl">
          <FileUp className="size-5" aria-hidden="true" />
        </div>
        <h2 className="text-foreground mt-4 text-base font-semibold tracking-tight">
          Upload at least one document to start querying.
        </h2>
        <p className="text-muted-foreground mt-2 text-sm leading-relaxed">
          {hasNonReadyDocs
            ? `This workspace has ${totalDocumentCount} ${totalDocumentCount === 1 ? "file" : "files"} still processing or unavailable for search. Check progress in the Document Library.`
            : "Add PDF, image, Markdown, TXT, or CSV files in the Document Library, or load the canonical sample pack."}
        </p>
        <div className="mt-5">
          <Button asChild size="sm">
            <Link href={docsHref}>Go to Document Library</Link>
          </Button>
        </div>
      </div>
    </div>
  );
}

export interface RateLimitBannerProps {
  banner: RateLimitBannerState;
  workspaceId: string | null;
  onDismiss: () => void;
}

/**
 * Displays live `Retry-After` countdown and stops/clears its `1s` interval
 * immediately once remaining seconds reach `0`.
 */
export function RateLimitBanner({ banner, workspaceId, onDismiss }: RateLimitBannerProps) {
  const [nowMs, setNowMs] = useState<number>(() => Date.now());

  useEffect(() => {
    if (banner.expiresAtMs - Date.now() <= 0) {
      return;
    }

    const timer = window.setInterval(() => {
      const current = Date.now();
      setNowMs(current);
      if (banner.expiresAtMs - current <= 0) {
        window.clearInterval(timer);
      }
    }, 1000);

    return () => {
      window.clearInterval(timer);
    };
  }, [banner.expiresAtMs]);

  const remainingSeconds = Math.max(0, Math.ceil((banner.expiresAtMs - nowMs) / 1000));
  const settingsHref = buildHrefWithWorkspace("/settings", workspaceId);

  return (
    <div
      role="alert"
      data-slot="rate-limit-banner"
      className="border-status-medium-border bg-status-medium-bg text-status-medium-fg mx-4 mt-3 flex flex-wrap items-center justify-between gap-3 rounded-xl border px-4 py-3 text-xs sm:mx-6"
    >
      <div className="flex min-w-0 items-start gap-2.5">
        <Clock className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <div className="min-w-0 space-y-0.5">
          <p className="font-semibold">{banner.message}</p>
          <p className="leading-relaxed">
            {remainingSeconds > 0 ? (
              <>
                Retry in{" "}
                <span className="font-mono font-semibold tabular-nums">
                  {formatRetryCountdown(remainingSeconds)}
                </span>{" "}
                or add your own API key to continue right away.
              </>
            ) : (
              "You can retry now or add your own API key in Provider Settings."
            )}
          </p>
        </div>
      </div>

      <div className="flex shrink-0 items-center gap-2">
        <Button asChild variant="outline" size="sm" className="h-7 gap-1.5 px-2.5 text-xs">
          <Link href={settingsHref}>
            <KeyRound className="size-3" aria-hidden="true" />
            <span>Add BYOK Key</span>
          </Link>
        </Button>
        <button
          type="button"
          onClick={onDismiss}
          aria-label="Dismiss rate limit notice"
          className="text-status-medium-fg hover:bg-background/50 focus-visible:ring-ring/35 inline-flex size-7 cursor-pointer items-center justify-center rounded-md outline-none focus-visible:ring-2"
        >
          <X className="size-3.5" aria-hidden="true" />
        </button>
      </div>
    </div>
  );
}

export interface ReindexRequiredBannerProps {
  workspaceId: string | null;
}

export function ReindexRequiredBanner({ workspaceId }: ReindexRequiredBannerProps) {
  const settingsHref = buildHrefWithWorkspace("/settings", workspaceId);
  const docsHref = buildHrefWithWorkspace("/documents", workspaceId);

  return (
    <div
      role="alert"
      data-slot="reindex-required-banner"
      className="border-status-conflict-border bg-status-conflict-bg text-status-conflict-fg mx-4 mt-3 flex flex-wrap items-center justify-between gap-3 rounded-xl border px-4 py-3 text-xs sm:mx-6"
    >
      <div className="flex min-w-0 items-start gap-2.5">
        <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <div className="min-w-0 space-y-0.5">
          <p className="font-semibold">Re-index workspace required</p>
          <p className="leading-relaxed">
            The active embedding profile changed. Re-index documents before sending new queries to
            avoid mixing vector spaces.
          </p>
        </div>
      </div>

      <div className="flex shrink-0 items-center gap-2">
        <Button asChild variant="outline" size="sm" className="h-7 gap-1.5 px-2.5 text-xs">
          <Link href={docsHref}>
            <RefreshCw className="size-3" aria-hidden="true" />
            <span>Open Documents</span>
          </Link>
        </Button>
        <Button asChild variant="outline" size="sm" className="h-7 gap-1.5 px-2.5 text-xs">
          <Link href={settingsHref}>Open Provider Settings</Link>
        </Button>
      </div>
    </div>
  );
}
