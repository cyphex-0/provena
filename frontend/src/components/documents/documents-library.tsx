"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { useWorkbenchShell } from "@/components/layout/workbench-context";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import {
  bulkDocuments,
  deleteDocument,
  listDocuments,
  patchDocument,
  reindexDocument,
  type DocumentItem,
} from "@/lib/api/endpoints/documents";
import { loadSampleDocuments } from "@/lib/api/endpoints/workspaces";
import { ApiError } from "@/lib/api/errors";
import { queryKeys } from "@/lib/state/query-keys";

import { DocumentTable } from "./document-table";
import { EditMetadataModal } from "./edit-metadata-modal";
import { EmptyLibraryState } from "./empty-library-state";
import { LibraryToolbar } from "./library-toolbar";
import { ProcessingQueue } from "./processing-queue";
import { UploadDropzone } from "./upload-dropzone";

const DEFAULT_PAGE_SIZE = 20;
const SEARCH_DEBOUNCE_MS = 300;

interface DocumentsLibraryBodyProps {
  workspaceId: string;
  workspaceName: string;
  isDemoActive: boolean;
  onSelectWorkspace: (workspaceId: string) => void;
}

function DocumentsLibraryBody({
  workspaceId,
  workspaceName,
  isDemoActive,
  onSelectWorkspace,
}: DocumentsLibraryBodyProps) {
  const queryClient = useQueryClient();
  const enqueueRef = useRef<((files: File[]) => void) | null>(null);

  const [searchInput, setSearchInput] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<string | undefined>(undefined);
  const [docTypeFilter, setDocTypeFilter] = useState<string | undefined>(undefined);
  const [tagFilter, setTagFilter] = useState<string | undefined>(undefined);
  const [page, setPage] = useState(1);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(() => new Set());
  const [editingDocument, setEditingDocument] = useState<DocumentItem | null>(null);
  const [streamTrigger, setStreamTrigger] = useState(0);
  const [isBulkPending, setIsBulkPending] = useState(false);
  const [isLoadingSample, setIsLoadingSample] = useState(false);

  useEffect(() => {
    const trimmed = searchInput.trim();
    if (trimmed === debouncedQuery) {
      return;
    }
    const timer = window.setTimeout(() => {
      setDebouncedQuery(trimmed);
      setPage(1);
    }, SEARCH_DEBOUNCE_MS);
    return () => {
      window.clearTimeout(timer);
    };
  }, [debouncedQuery, searchInput]);

  const queryParams = {
    ...(debouncedQuery ? { q: debouncedQuery } : {}),
    ...(statusFilter ? { status: statusFilter } : {}),
    ...(docTypeFilter ? { doc_type: docTypeFilter } : {}),
    ...(tagFilter ? { tag: tagFilter } : {}),
    page,
    page_size: DEFAULT_PAGE_SIZE,
  };

  const documentsQuery = useQuery({
    queryKey: queryKeys.documents.list(workspaceId, queryParams),
    queryFn: ({ signal }) => listDocuments(workspaceId, queryParams, signal),
    staleTime: 10_000,
  });

  const invalidateWorkspaceDocs = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: queryKeys.documents.lists(workspaceId) });
    void queryClient.invalidateQueries({ queryKey: queryKeys.workspaces.list() });
  }, [queryClient, workspaceId]);

  const handleTerminalSync = useCallback(() => {
    invalidateWorkspaceDocs();
  }, [invalidateWorkspaceDocs]);

  const items = documentsQuery.data?.items ?? [];
  const total = documentsQuery.data?.total ?? 0;
  const hasMore = documentsQuery.data?.has_more ?? false;
  const facets = documentsQuery.data?.facets;

  const hasActiveFilters = Boolean(debouncedQuery || statusFilter || docTypeFilter || tagFilter);
  const totalFacetCount = facets
    ? Object.values(facets.status).reduce((sum, count) => sum + count, 0)
    : 0;
  const isWorkspaceEmpty =
    !documentsQuery.isLoading &&
    !documentsQuery.isError &&
    !hasActiveFilters &&
    total === 0 &&
    totalFacetCount === 0 &&
    !isDemoActive;

  const handleStatusFilterChange = (next: string | undefined) => {
    setStatusFilter(next);
    setPage(1);
  };

  const handleDocTypeFilterChange = (next: string | undefined) => {
    setDocTypeFilter(next);
    setPage(1);
  };

  const handleTagFilterChange = (next: string | undefined) => {
    setTagFilter(next);
    setPage(1);
  };

  const handleClearFilters = () => {
    setSearchInput("");
    setDebouncedQuery("");
    setStatusFilter(undefined);
    setDocTypeFilter(undefined);
    setTagFilter(undefined);
    setPage(1);
  };

  const handleToggleSelect = (documentId: string, checked: boolean) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (checked) {
        next.add(documentId);
      } else {
        next.delete(documentId);
      }
      return next;
    });
  };

  const handleToggleSelectAll = (checked: boolean) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (checked) {
        for (const doc of items) {
          next.add(doc.id);
        }
      } else {
        for (const doc of items) {
          next.delete(doc.id);
        }
      }
      return next;
    });
  };

  const pruneAndMaybeStepBack = (removedIds: readonly string[]) => {
    const removedSet = new Set(removedIds);
    setSelectedIds((prev) => {
      const next = new Set(prev);
      for (const id of removedIds) {
        next.delete(id);
      }
      return next;
    });

    const remainingVisible = items.filter((doc) => !removedSet.has(doc.id)).length;
    if (remainingVisible === 0 && page > 1) {
      setPage((prev) => Math.max(1, prev - 1));
    }
  };

  const handleBulkAddTag = async (tag: string) => {
    if (isDemoActive || selectedIds.size === 0) {
      return;
    }
    setIsBulkPending(true);
    try {
      const documentIds = Array.from(selectedIds);
      const res = await bulkDocuments(workspaceId, {
        action: "add_tag",
        document_ids: documentIds,
        tag,
      });
      toast.success(
        `Added tag "${tag}" to ${res.affected_count} document${res.affected_count === 1 ? "" : "s"}.`,
      );
      invalidateWorkspaceDocs();
    } catch (error) {
      toast.error(
        error instanceof ApiError ? error.message : "Could not add tag to selected documents.",
      );
    } finally {
      setIsBulkPending(false);
    }
  };

  const handleBulkDeleteConfirm = async () => {
    if (isDemoActive || selectedIds.size === 0) {
      return;
    }
    setIsBulkPending(true);
    try {
      const documentIds = Array.from(selectedIds);
      const res = await bulkDocuments(workspaceId, {
        action: "delete_selected",
        document_ids: documentIds,
      });
      pruneAndMaybeStepBack(res.document_ids);
      toast.success(
        `Deleted ${res.affected_count} document${res.affected_count === 1 ? "" : "s"}.`,
      );
      invalidateWorkspaceDocs();
    } catch (error) {
      toast.error(
        error instanceof ApiError ? error.message : "Could not delete selected documents.",
      );
    } finally {
      setIsBulkPending(false);
    }
  };

  const handleSaveMetadata = async (
    documentId: string,
    payload: {
      tags: string[];
      document_date: string | null;
      document_year: number | null;
      supersedes_document_ids: string[];
    },
  ) => {
    await patchDocument(documentId, payload);
    toast.success("Document metadata updated.");
    invalidateWorkspaceDocs();
  };

  const handleReindex = async (doc: DocumentItem) => {
    if (isDemoActive) {
      return;
    }
    try {
      await reindexDocument(doc.id);
      setStreamTrigger((n) => n + 1);
      toast.success(`Queued re-indexing for ${doc.filename}.`);
      invalidateWorkspaceDocs();
    } catch (error) {
      toast.error(error instanceof ApiError ? error.message : "Could not re-index this document.");
    }
  };

  const handleDelete = async (doc: DocumentItem) => {
    if (isDemoActive) {
      return;
    }
    try {
      await deleteDocument(doc.id);
      pruneAndMaybeStepBack([doc.id]);
      toast.success(`Deleted ${doc.filename}.`);
      invalidateWorkspaceDocs();
    } catch (error) {
      toast.error(error instanceof ApiError ? error.message : "Could not delete this document.");
      throw error;
    }
  };

  const handleLoadSample = async () => {
    if (isDemoActive || isLoadingSample) {
      return;
    }
    setIsLoadingSample(true);
    try {
      const res = await loadSampleDocuments(workspaceId);
      toast.success(
        `Loaded ${res.cloned_document_count} sample document${res.cloned_document_count === 1 ? "" : "s"}.`,
        {
          description:
            res.cloned_eval_cases > 0
              ? `Also cloned ${res.cloned_eval_cases} golden evaluation cases.`
              : undefined,
        },
      );
      invalidateWorkspaceDocs();
      void queryClient.invalidateQueries({ queryKey: queryKeys.evals.datasets(workspaceId) });
    } catch (error) {
      toast.error(
        error instanceof ApiError
          ? error.message
          : "Could not load sample documents. Please try again.",
      );
    } finally {
      setIsLoadingSample(false);
    }
  };

  const handleWorkspaceCreated = (newWorkspaceId: string) => {
    void queryClient.invalidateQueries({ queryKey: queryKeys.workspaces.list() });
    onSelectWorkspace(newWorkspaceId);
  };

  const handleUploadSucceeded = () => {
    setStreamTrigger((n) => n + 1);
    invalidateWorkspaceDocs();
  };

  const errorMessage =
    documentsQuery.error instanceof ApiError
      ? documentsQuery.error.message
      : "Could not load documents. Please try again.";

  return (
    <div className="mx-auto flex w-full max-w-6xl flex-col gap-5 px-4 py-6 sm:px-6 lg:py-8">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-foreground text-xl font-semibold tracking-tight">
              Document Library
            </h1>
            {isDemoActive ? <Badge variant="secondary">Read-Only Sample</Badge> : null}
          </div>
          <p className="text-muted-foreground text-sm">
            Upload, verify, and manage documents in{" "}
            <span className="text-foreground font-medium">{workspaceName}</span>.
          </p>
        </div>
        {!documentsQuery.isLoading && !documentsQuery.isError ? (
          <p className="text-muted-foreground text-xs tabular-nums">
            {totalFacetCount} total document{totalFacetCount === 1 ? "" : "s"}
          </p>
        ) : null}
      </header>

      <UploadDropzone
        workspaceId={workspaceId}
        isDemoActive={isDemoActive}
        enqueueRef={enqueueRef}
        onUploadSucceeded={handleUploadSucceeded}
        onWorkspaceCreated={handleWorkspaceCreated}
      />

      <ProcessingQueue
        workspaceId={workspaceId}
        isDemoActive={isDemoActive}
        initialDocuments={items}
        streamTrigger={streamTrigger}
        onTerminalSync={handleTerminalSync}
        onMutationSuccess={invalidateWorkspaceDocs}
      />

      {isWorkspaceEmpty ? (
        <EmptyLibraryState
          isDemoActive={isDemoActive}
          isLoadingSample={isLoadingSample}
          onLoadSample={handleLoadSample}
          onDropFiles={(files) => enqueueRef.current?.(files)}
        />
      ) : (
        <div className="space-y-4">
          <LibraryToolbar
            searchInput={searchInput}
            onSearchInputChange={setSearchInput}
            statusFilter={statusFilter}
            onStatusFilterChange={handleStatusFilterChange}
            docTypeFilter={docTypeFilter}
            onDocTypeFilterChange={handleDocTypeFilterChange}
            tagFilter={tagFilter}
            onTagFilterChange={handleTagFilterChange}
            statusFacets={facets?.status}
            tagFacets={facets?.tags}
            hasActiveFilters={hasActiveFilters}
            onClearFilters={handleClearFilters}
            selectedCount={selectedIds.size}
            isDemoActive={isDemoActive}
            isBulkPending={isBulkPending}
            onClearSelection={() => setSelectedIds(new Set())}
            onBulkAddTag={handleBulkAddTag}
            onBulkDeleteConfirm={handleBulkDeleteConfirm}
          />

          <DocumentTable
            workspaceId={workspaceId}
            items={items}
            total={total}
            page={page}
            pageSize={DEFAULT_PAGE_SIZE}
            hasMore={hasMore}
            isLoading={documentsQuery.isLoading}
            isError={documentsQuery.isError}
            errorMessage={errorMessage}
            hasActiveFilters={hasActiveFilters}
            isDemoActive={isDemoActive}
            selectedIds={selectedIds}
            onToggleSelect={handleToggleSelect}
            onToggleSelectAll={handleToggleSelectAll}
            onClearFilters={handleClearFilters}
            onRetryLoad={() => void documentsQuery.refetch()}
            onPageChange={setPage}
            onEditMetadata={setEditingDocument}
            onReindex={handleReindex}
            onDelete={handleDelete}
          />
        </div>
      )}

      <EditMetadataModal
        workspaceId={workspaceId}
        document={editingDocument}
        onClose={() => setEditingDocument(null)}
        onSave={handleSaveMetadata}
      />
    </div>
  );
}

export function DocumentsLibrary() {
  const { state, actions, meta } = useWorkbenchShell();

  if (state.isWorkspacesLoading || !state.activeWorkspaceId || !state.activeWorkspace) {
    return (
      <div className="mx-auto flex w-full max-w-6xl flex-col gap-5 px-4 py-6 sm:px-6 lg:py-8">
        <div className="space-y-2">
          <Skeleton className="h-7 w-48" />
          <Skeleton className="h-4 w-72" />
        </div>
        <Skeleton className="h-28 w-full rounded-xl" />
        <Skeleton className="h-10 w-full rounded-lg" />
        <Skeleton className="h-64 w-full rounded-xl" />
      </div>
    );
  }

  return (
    <DocumentsLibraryBody
      key={state.activeWorkspaceId}
      workspaceId={state.activeWorkspaceId}
      workspaceName={state.activeWorkspace.name}
      isDemoActive={meta.isDemoActive}
      onSelectWorkspace={actions.selectWorkspace}
    />
  );
}
