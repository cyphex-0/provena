"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback } from "react";

import { useWorkbenchShell } from "@/components/layout/workbench-context";

import {
  buildInspectorPageUrl,
  parsePageParam,
  sanitizeHighlightExcerpt,
} from "./document-inspector-utils";
import { SideBySideInspector } from "./side-by-side-modal";

export interface DocumentInspectorClientProps {
  documentId: string;
}

export function DocumentInspectorClient({ documentId }: DocumentInspectorClientProps) {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const { state } = useWorkbenchShell();

  const workspaceParam = searchParams.get("workspace");
  const resolvedWorkspaceId = workspaceParam ?? state.activeWorkspaceId;
  const pageFromUrl = parsePageParam(searchParams.get("page"));
  const highlightFromUrl = sanitizeHighlightExcerpt(searchParams.get("highlight"));

  const sessionReady =
    state.authStatus === "authenticated" && !state.requiresReLogin && !state.isOffline;

  const handlePageChange = useCallback(
    (nextPage: number) => {
      const nextUrl = buildInspectorPageUrl(pathname, {
        page: nextPage,
        workspaceId: workspaceParam ?? state.activeWorkspaceId,
        highlight: highlightFromUrl,
      });
      router.replace(nextUrl, { scroll: false });
    },
    [highlightFromUrl, pathname, router, state.activeWorkspaceId, workspaceParam],
  );

  const handleClearHighlight = useCallback(() => {
    const nextUrl = buildInspectorPageUrl(pathname, {
      page: pageFromUrl,
      workspaceId: workspaceParam ?? state.activeWorkspaceId,
      highlight: null,
    });
    router.replace(nextUrl, { scroll: false });
  }, [pageFromUrl, pathname, router, state.activeWorkspaceId, workspaceParam]);

  return (
    <SideBySideInspector
      documentId={documentId}
      workspaceId={resolvedWorkspaceId}
      mode="page"
      page={pageFromUrl}
      highlight={highlightFromUrl}
      sessionReady={sessionReady}
      onPageChange={handlePageChange}
      onClearHighlight={handleClearHighlight}
    />
  );
}
