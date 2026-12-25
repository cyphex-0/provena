"use client";

import {
  AlertCircle,
  ChevronLeft,
  ChevronRight,
  ExternalLink,
  GitCompareArrows,
  Loader2,
  MoreHorizontal,
  Pencil,
  RefreshCw,
  Trash2,
  TriangleAlert,
} from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { DocTypeBadge } from "@/components/demo/demo-badge";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import type { DocumentItem } from "@/lib/api/endpoints/documents";
import { formatBytes } from "@/lib/utils/format";

import {
  buildFilenameByIdMap,
  buildInspectHref,
  formatDocumentDate,
  isActiveDocumentStatus,
  resolveDocumentStatusLabel,
} from "./document-utils";

const MAX_VISIBLE_TAGS = 3;

export interface DocumentTableProps {
  workspaceId: string;
  items: readonly DocumentItem[];
  allKnownDocuments?: readonly DocumentItem[];
  total: number;
  page: number;
  pageSize: number;
  hasMore: boolean;
  isLoading: boolean;
  isError: boolean;
  errorMessage?: string | null;
  hasActiveFilters: boolean;
  isDemoActive: boolean;
  selectedIds: ReadonlySet<string>;
  onToggleSelect: (documentId: string, checked: boolean) => void;
  onToggleSelectAll: (checked: boolean) => void;
  onClearFilters: () => void;
  onRetryLoad: () => void;
  onPageChange: (nextPage: number) => void;
  onEditMetadata: (doc: DocumentItem) => void;
  onReindex: (doc: DocumentItem) => Promise<void>;
  onDelete: (doc: DocumentItem) => Promise<void>;
}

export function DocumentTable({
  workspaceId,
  items,
  allKnownDocuments,
  total,
  page,
  pageSize,
  hasMore,
  isLoading,
  isError,
  errorMessage,
  hasActiveFilters,
  isDemoActive,
  selectedIds,
  onToggleSelect,
  onToggleSelectAll,
  onClearFilters,
  onRetryLoad,
  onPageChange,
  onEditMetadata,
  onReindex,
  onDelete,
}: DocumentTableProps) {
  const [deleteTarget, setDeleteTarget] = useState<DocumentItem | null>(null);
  const [isDeleting, setIsDeleting] = useState(false);

  const filenameMap = buildFilenameByIdMap(allKnownDocuments ?? items);
  const visibleIds = items.map((doc) => doc.id);
  const selectedOnPage = visibleIds.filter((id) => selectedIds.has(id)).length;
  const headerChecked: boolean | "indeterminate" =
    items.length === 0 || selectedOnPage === 0
      ? false
      : selectedOnPage === items.length
        ? true
        : "indeterminate";

  const startIndex = total === 0 ? 0 : (page - 1) * pageSize + 1;
  const endIndex = Math.min(total, page * pageSize);
  const showPagination = total > pageSize || page > 1;

  const handleConfirmDelete = async () => {
    if (!deleteTarget) {
      return;
    }
    setIsDeleting(true);
    try {
      await onDelete(deleteTarget);
      setDeleteTarget(null);
    } finally {
      setIsDeleting(false);
    }
  };

  if (isLoading) {
    return (
      <div
        aria-label="Loading documents"
        className="border-border bg-card divide-border divide-y rounded-xl border"
      >
        {Array.from({ length: 5 }, (_, idx) => (
          <div key={idx} className="flex items-center gap-4 px-4 py-3.5">
            <Skeleton className="size-4 shrink-0 rounded" />
            <Skeleton className="h-4 w-48" />
            <Skeleton className="h-5 w-16 rounded-full" />
            <Skeleton className="ml-auto h-4 w-12" />
            <Skeleton className="h-4 w-16" />
            <Skeleton className="h-5 w-20 rounded-full" />
          </div>
        ))}
      </div>
    );
  }

  if (isError) {
    return (
      <div
        role="alert"
        className="border-status-unresolved-border bg-status-unresolved-bg flex flex-col items-start justify-between gap-3 rounded-xl border px-5 py-4 sm:flex-row sm:items-center"
      >
        <div className="flex items-start gap-2.5">
          <AlertCircle
            className="text-status-unresolved-fg mt-0.5 size-4 shrink-0"
            aria-hidden="true"
          />
          <div className="space-y-0.5">
            <p className="text-foreground text-sm font-medium">Could not load documents</p>
            <p className="text-status-unresolved-fg text-xs leading-relaxed">
              {errorMessage ?? "Check your connection and retry."}
            </p>
          </div>
        </div>
        <Button type="button" variant="outline" size="sm" onClick={onRetryLoad}>
          <RefreshCw aria-hidden="true" />
          Retry
        </Button>
      </div>
    );
  }

  if (items.length === 0 && hasActiveFilters) {
    return (
      <div className="border-border bg-card flex flex-col items-center justify-center gap-3 rounded-xl border px-6 py-12 text-center">
        <p className="text-foreground text-sm font-medium">No documents match your filters.</p>
        <p className="text-muted-foreground max-w-sm text-xs leading-relaxed">
          Adjust your search term, status, document type, or tag filter to see workspace files.
        </p>
        <Button type="button" variant="outline" size="sm" onClick={onClearFilters}>
          Clear filters
        </Button>
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <div className="border-border bg-card overflow-hidden rounded-xl border">
        <Table>
          <TableHeader>
            <TableRow className="hover:bg-surface-subtle">
              <TableHead className="w-10">
                <Checkbox
                  aria-label="Select all documents"
                  checked={headerChecked}
                  disabled={isDemoActive || items.length === 0}
                  onCheckedChange={(checked) => onToggleSelectAll(checked === true)}
                />
              </TableHead>
              <TableHead>Filename</TableHead>
              <TableHead>Type</TableHead>
              <TableHead className="text-right">Pages</TableHead>
              <TableHead className="text-right">Size</TableHead>
              <TableHead>Date / Year</TableHead>
              <TableHead>Tags</TableHead>
              <TableHead>Supersedes</TableHead>
              <TableHead>Status</TableHead>
              <TableHead className="text-right">Actions</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {items.map((doc) => {
              const isSelected = selectedIds.has(doc.id);
              const statusMeta = resolveDocumentStatusLabel(doc);
              const inspectHref = buildInspectHref(doc.id, workspaceId);
              const visibleTags = doc.tags.slice(0, MAX_VISIBLE_TAGS);
              const extraTagCount = Math.max(0, doc.tags.length - visibleTags.length);
              const supersedesIds = doc.supersedes_document_ids ?? [];
              const firstSupersededName =
                supersedesIds.length > 0 ? filenameMap.get(supersedesIds[0]!) : undefined;
              const isActiveJob = isActiveDocumentStatus(doc.status);

              return (
                <TableRow key={doc.id} data-state={isSelected ? "selected" : undefined}>
                  <TableCell>
                    <Checkbox
                      aria-label={`Select ${doc.filename}`}
                      checked={isSelected}
                      disabled={isDemoActive}
                      onCheckedChange={(checked) => onToggleSelect(doc.id, checked === true)}
                    />
                  </TableCell>

                  <TableCell className="max-w-[260px]">
                    <div className="flex min-w-0 flex-col gap-0.5">
                      <Link
                        href={inspectHref}
                        title={doc.filename}
                        className="text-foreground hover:text-primary truncate font-medium transition-colors"
                      >
                        {doc.filename}
                      </Link>
                      {doc.version_label ? (
                        <span className="text-muted-foreground text-[11px]">
                          {doc.version_label}
                        </span>
                      ) : null}
                    </div>
                  </TableCell>

                  <TableCell>
                    <DocTypeBadge docType={doc.doc_type} />
                  </TableCell>

                  <TableCell className="text-muted-foreground text-right tabular-nums">
                    {doc.page_count > 0 ? doc.page_count : "—"}
                  </TableCell>

                  <TableCell className="text-muted-foreground text-right whitespace-nowrap tabular-nums">
                    {formatBytes(doc.size_bytes)}
                  </TableCell>

                  <TableCell className="whitespace-nowrap">
                    <div className="flex flex-col gap-0.5">
                      <span className="text-foreground text-xs tabular-nums">
                        {formatDocumentDate(doc.created_at)}
                      </span>
                      <div className="flex items-center gap-1.5">
                        <span className="text-muted-foreground text-[11px] tabular-nums">
                          {doc.document_year ?? "—"}
                        </span>
                        <Badge
                          variant={doc.date_source === "user" ? "crossChecked" : "secondary"}
                          className="px-1.5 py-0 text-[10px]"
                        >
                          {doc.date_source}
                        </Badge>
                      </div>
                    </div>
                  </TableCell>

                  <TableCell>
                    {doc.tags.length === 0 ? (
                      <span className="text-muted-foreground text-xs">—</span>
                    ) : (
                      <div className="flex flex-wrap items-center gap-1">
                        {visibleTags.map((tag) => (
                          <Badge key={tag} variant="outline" className="px-2 py-0 text-[11px]">
                            {tag}
                          </Badge>
                        ))}
                        {extraTagCount > 0 ? (
                          <Tooltip>
                            <TooltipTrigger asChild>
                              <Badge
                                variant="secondary"
                                className="px-1.5 py-0 text-[11px] tabular-nums"
                              >
                                +{extraTagCount}
                              </Badge>
                            </TooltipTrigger>
                            <TooltipContent>
                              {doc.tags.slice(MAX_VISIBLE_TAGS).join(", ")}
                            </TooltipContent>
                          </Tooltip>
                        ) : null}
                      </div>
                    )}
                  </TableCell>

                  <TableCell>
                    {supersedesIds.length === 0 ? (
                      <span className="text-muted-foreground text-xs">—</span>
                    ) : (
                      <Tooltip>
                        <TooltipTrigger asChild>
                          <Badge variant="conflict" className="max-w-[140px]">
                            <GitCompareArrows aria-hidden="true" />
                            <span className="truncate">
                              Supersedes
                              {supersedesIds.length > 1 ? ` (${supersedesIds.length})` : ""}
                            </span>
                          </Badge>
                        </TooltipTrigger>
                        <TooltipContent>
                          {supersedesIds.length === 1 && firstSupersededName
                            ? `Supersedes ${firstSupersededName}`
                            : `Supersedes ${supersedesIds.length} document${supersedesIds.length === 1 ? "" : "s"}`}
                        </TooltipContent>
                      </Tooltip>
                    )}
                  </TableCell>

                  <TableCell>
                    <div className="flex items-center gap-1.5">
                      <Badge variant={statusMeta.variant} className="tabular-nums">
                        {statusMeta.label}
                      </Badge>
                      {doc.has_low_ocr_pages ? (
                        <Tooltip>
                          <TooltipTrigger asChild>
                            <span
                              tabIndex={0}
                              aria-label="Low OCR confidence"
                              className="text-status-medium-fg inline-flex size-5 items-center justify-center rounded-full"
                            >
                              <TriangleAlert className="size-3.5" aria-hidden="true" />
                            </span>
                          </TooltipTrigger>
                          <TooltipContent>
                            Low OCR confidence detected on one or more scanned pages.
                          </TooltipContent>
                        </Tooltip>
                      ) : null}
                    </div>
                  </TableCell>

                  <TableCell className="text-right">
                    <div className="flex items-center justify-end gap-1">
                      <Button asChild variant="outline" size="sm">
                        <Link href={inspectHref}>
                          <ExternalLink aria-hidden="true" />
                          <span>Inspect</span>
                        </Link>
                      </Button>

                      <DropdownMenu>
                        <DropdownMenuTrigger asChild>
                          <Button
                            type="button"
                            variant="ghost"
                            size="icon-sm"
                            aria-label={`Actions for ${doc.filename}`}
                          >
                            <MoreHorizontal className="size-4" aria-hidden="true" />
                          </Button>
                        </DropdownMenuTrigger>
                        <DropdownMenuContent align="end" className="w-56">
                          <DropdownMenuItem
                            disabled={isDemoActive}
                            onSelect={() => onEditMetadata(doc)}
                          >
                            <Pencil aria-hidden="true" />
                            <span>Edit Tags / Date / Supersedes</span>
                          </DropdownMenuItem>
                          <DropdownMenuItem
                            disabled={isDemoActive || isActiveJob}
                            onSelect={() => {
                              void onReindex(doc);
                            }}
                          >
                            <RefreshCw aria-hidden="true" />
                            <span>Re-Index</span>
                          </DropdownMenuItem>
                          <DropdownMenuSeparator />
                          <DropdownMenuItem
                            variant="destructive"
                            disabled={isDemoActive}
                            onSelect={() => setDeleteTarget(doc)}
                          >
                            <Trash2 aria-hidden="true" />
                            <span>Delete</span>
                          </DropdownMenuItem>
                        </DropdownMenuContent>
                      </DropdownMenu>
                    </div>
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </div>

      {showPagination ? (
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <p className="text-muted-foreground tabular-nums">
            Showing {startIndex}–{endIndex} of {total}
          </p>
          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={page <= 1}
              onClick={() => onPageChange(Math.max(1, page - 1))}
            >
              <ChevronLeft aria-hidden="true" />
              <span>Previous</span>
            </Button>
            <span className="text-muted-foreground px-1 tabular-nums">Page {page}</span>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={!hasMore}
              onClick={() => onPageChange(page + 1)}
            >
              <span>Next</span>
              <ChevronRight aria-hidden="true" />
            </Button>
          </div>
        </div>
      ) : null}

      <AlertDialog
        open={deleteTarget !== null}
        onOpenChange={(open) => {
          if (!open && !isDeleting) {
            setDeleteTarget(null);
          }
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete document?</AlertDialogTitle>
            <AlertDialogDescription>
              {deleteTarget
                ? `"${deleteTarget.filename}" and all of its extracted pages, chunks, search indexes, and crops will be permanently removed.`
                : "This action cannot be undone."}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={isDeleting}>Cancel</AlertDialogCancel>
            <AlertDialogAction
              disabled={isDeleting}
              className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
              onClick={(event) => {
                event.preventDefault();
                void handleConfirmDelete();
              }}
            >
              {isDeleting ? <Loader2 className="animate-spin" aria-hidden="true" /> : null}
              Delete
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
