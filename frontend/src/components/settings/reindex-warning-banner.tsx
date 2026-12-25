"use client";

import { AlertTriangle, ArrowRight, Loader2, RefreshCw } from "lucide-react";
import Link from "next/link";

import { buildHrefWithWorkspace } from "@/components/layout/nav-items";
import { Button } from "@/components/ui/button";
import type { WorkspaceSummary } from "@/lib/api/endpoints/workspaces";

export interface ReindexWarningBannerProps {
  affectedWorkspaces: readonly WorkspaceSummary[];
  /** Explicit flag from the most recent `PUT /providers/routing` response. */
  justSwitched?: boolean;
  /** Workspace IDs currently triggering a re-index request. */
  reindexingIds: ReadonlySet<string>;
  onReindexWorkspace: (workspaceId: string) => void;
}

export function ReindexWarningBanner({
  affectedWorkspaces,
  justSwitched = false,
  reindexingIds,
  onReindexWorkspace,
}: ReindexWarningBannerProps) {
  if (!justSwitched && affectedWorkspaces.length === 0) {
    return null;
  }

  const writableWorkspaces = affectedWorkspaces.filter((ws) => !ws.is_demo);
  const hasDemoOnly = affectedWorkspaces.length > 0 && writableWorkspaces.length === 0;

  return (
    <div
      role="alert"
      data-slot="reindex-warning-banner"
      className="border-status-medium-border bg-status-medium-bg text-status-medium-fg flex flex-col gap-3 rounded-xl border px-4 py-3.5 sm:flex-row sm:items-start sm:justify-between"
    >
      <div className="flex min-w-0 items-start gap-2.5">
        <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <div className="min-w-0 space-y-1">
          <p className="text-sm leading-snug font-semibold">Re-index Workspace Required</p>
          <p className="text-xs leading-relaxed opacity-95">
            {writableWorkspaces.length > 0 ? (
              <>
                The active embedding space changed. Vector search stays blocked for{" "}
                <span className="font-medium">
                  {writableWorkspaces.map((ws) => ws.name).join(", ")}
                </span>{" "}
                until documents are atomically re-indexed under the new embedding profile.
              </>
            ) : hasDemoOnly ? (
              <>
                The active embedding space changed. The public Demo Workspace remains read-only;
                create a personal workspace or open your Library to index under the new space.
              </>
            ) : (
              <>
                The active embedding space changed. Re-index existing workspaces from the Document
                Library before querying so vector spaces are never mixed.
              </>
            )}
          </p>
        </div>
      </div>

      <div className="flex shrink-0 flex-wrap items-center gap-2 sm:pl-4">
        {writableWorkspaces.map((ws) => {
          const isPending = reindexingIds.has(ws.id);
          return (
            <Button
              key={ws.id}
              type="button"
              size="sm"
              variant="outline"
              disabled={isPending}
              onClick={() => onReindexWorkspace(ws.id)}
              className="border-status-medium-border bg-card text-foreground hover:bg-surface-subtle"
            >
              {isPending ? (
                <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <RefreshCw className="size-3.5" aria-hidden="true" />
              )}
              <span>
                {isPending
                  ? "Re-indexing…"
                  : writableWorkspaces.length > 1
                    ? `Re-index ${ws.name}`
                    : "Re-index Workspace"}
              </span>
            </Button>
          );
        })}

        <Button
          asChild
          size="sm"
          variant="ghost"
          className="text-status-medium-fg hover:bg-card/60"
        >
          <Link href={buildHrefWithWorkspace("/documents", writableWorkspaces[0]?.id ?? null)}>
            <span>Open Document Library</span>
            <ArrowRight className="size-3.5" aria-hidden="true" />
          </Link>
        </Button>
      </div>
    </div>
  );
}
