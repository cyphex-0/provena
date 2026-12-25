"use client";

import { Loader2, Search, Tag, Trash2, X } from "lucide-react";
import { useState } from "react";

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
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

import {
  ALL_FILTER_SENTINEL,
  DOC_TYPE_FILTER_OPTIONS,
  buildStatusFilterOptions,
} from "./document-utils";

export interface LibraryToolbarProps {
  searchInput: string;
  onSearchInputChange: (value: string) => void;
  statusFilter: string | undefined;
  onStatusFilterChange: (value: string | undefined) => void;
  docTypeFilter: string | undefined;
  onDocTypeFilterChange: (value: string | undefined) => void;
  tagFilter: string | undefined;
  onTagFilterChange: (value: string | undefined) => void;
  statusFacets?: Record<string, number>;
  tagFacets?: Record<string, number>;
  hasActiveFilters: boolean;
  onClearFilters: () => void;
  selectedCount: number;
  isDemoActive: boolean;
  isBulkPending: boolean;
  onClearSelection: () => void;
  onBulkAddTag: (tag: string) => Promise<void>;
  onBulkDeleteConfirm: () => Promise<void>;
}

export function LibraryToolbar({
  searchInput,
  onSearchInputChange,
  statusFilter,
  onStatusFilterChange,
  docTypeFilter,
  onDocTypeFilterChange,
  tagFilter,
  onTagFilterChange,
  statusFacets,
  tagFacets,
  hasActiveFilters,
  onClearFilters,
  selectedCount,
  isDemoActive,
  isBulkPending,
  onClearSelection,
  onBulkAddTag,
  onBulkDeleteConfirm,
}: LibraryToolbarProps) {
  const [tagPopoverOpen, setTagPopoverOpen] = useState(false);
  const [bulkTagValue, setBulkTagValue] = useState("");
  const [bulkTagError, setBulkTagError] = useState<string | null>(null);
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);

  const statusOptions = buildStatusFilterOptions(statusFacets);
  const sortedTags = Object.entries(tagFacets ?? {}).sort(([a], [b]) => a.localeCompare(b));

  const handleApplyTag = async () => {
    const cleaned = bulkTagValue.normalize("NFC").trim();
    if (!cleaned || cleaned.length > 64) {
      setBulkTagError("Enter a tag between 1 and 64 characters.");
      return;
    }
    setBulkTagError(null);
    await onBulkAddTag(cleaned);
    setBulkTagValue("");
    setTagPopoverOpen(false);
  };

  const handleConfirmDelete = async () => {
    await onBulkDeleteConfirm();
    setDeleteDialogOpen(false);
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-col gap-2.5 lg:flex-row lg:items-center">
        <div className="relative min-w-0 flex-1">
          <Search
            className="text-muted-foreground pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2"
            aria-hidden="true"
          />
          <Input
            type="search"
            value={searchInput}
            onChange={(event) => onSearchInputChange(event.target.value)}
            placeholder="Search filename..."
            aria-label="Search documents by filename"
            className="pr-9 pl-9"
          />
          {searchInput ? (
            <button
              type="button"
              aria-label="Clear filename search"
              onClick={() => onSearchInputChange("")}
              className="text-muted-foreground hover:text-foreground absolute top-1/2 right-2.5 -translate-y-1/2 rounded p-0.5 transition-colors"
            >
              <X className="size-3.5" aria-hidden="true" />
            </button>
          ) : null}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Select
            value={statusFilter ?? ALL_FILTER_SENTINEL}
            onValueChange={(value) =>
              onStatusFilterChange(value === ALL_FILTER_SENTINEL ? undefined : value)
            }
          >
            <SelectTrigger aria-label="Filter by status" className="w-[152px]">
              <SelectValue placeholder="All statuses" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL_FILTER_SENTINEL}>All statuses</SelectItem>
              {statusOptions.map((option) => (
                <SelectItem key={option.value} value={option.value}>
                  {option.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>

          <Select
            value={docTypeFilter ?? ALL_FILTER_SENTINEL}
            onValueChange={(value) =>
              onDocTypeFilterChange(value === ALL_FILTER_SENTINEL ? undefined : value)
            }
          >
            <SelectTrigger aria-label="Filter by type" className="w-[140px]">
              <SelectValue placeholder="All types" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL_FILTER_SENTINEL}>All types</SelectItem>
              {DOC_TYPE_FILTER_OPTIONS.map((option) => (
                <SelectItem key={option.value} value={option.value}>
                  {option.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>

          <Select
            value={tagFilter ?? ALL_FILTER_SENTINEL}
            onValueChange={(value) =>
              onTagFilterChange(value === ALL_FILTER_SENTINEL ? undefined : value)
            }
          >
            <SelectTrigger aria-label="Filter by tag" className="w-[148px]">
              <SelectValue placeholder="All tags" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL_FILTER_SENTINEL}>All tags</SelectItem>
              {sortedTags.map(([tag, count]) => (
                <SelectItem key={tag} value={tag}>
                  {tag} ({count})
                </SelectItem>
              ))}
            </SelectContent>
          </Select>

          {hasActiveFilters ? (
            <Button type="button" variant="ghost" size="sm" onClick={onClearFilters}>
              Clear filters
            </Button>
          ) : null}
        </div>
      </div>

      {selectedCount > 0 ? (
        <div
          role="region"
          aria-label="Bulk actions"
          className="border-border bg-surface-subtle flex flex-wrap items-center justify-between gap-3 rounded-xl border px-4 py-2.5"
        >
          <div className="flex items-center gap-3">
            <span className="text-foreground text-sm font-medium tabular-nums">
              {selectedCount} selected
            </span>
            <Button type="button" variant="ghost" size="sm" onClick={onClearSelection}>
              Clear
            </Button>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <Popover open={tagPopoverOpen} onOpenChange={setTagPopoverOpen}>
              <PopoverTrigger asChild>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={isDemoActive || isBulkPending}
                >
                  <Tag aria-hidden="true" />
                  <span>Add Tag</span>
                </Button>
              </PopoverTrigger>
              <PopoverContent align="end" className="w-64 space-y-2.5 p-3">
                <p className="text-foreground text-xs font-medium">
                  Apply tag to {selectedCount} document{selectedCount === 1 ? "" : "s"}
                </p>
                <Input
                  value={bulkTagValue}
                  onChange={(event) => {
                    setBulkTagValue(event.target.value);
                    setBulkTagError(null);
                  }}
                  onKeyDown={(event) => {
                    if (event.key === "Enter") {
                      event.preventDefault();
                      void handleApplyTag();
                    }
                  }}
                  placeholder="e.g. 2025, policy"
                  aria-label="Bulk tag name"
                  maxLength={64}
                />
                {bulkTagError ? (
                  <p role="alert" className="text-status-unresolved-fg text-xs">
                    {bulkTagError}
                  </p>
                ) : null}
                <div className="flex justify-end gap-2">
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => setTagPopoverOpen(false)}
                  >
                    Cancel
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    disabled={isBulkPending}
                    onClick={() => void handleApplyTag()}
                  >
                    {isBulkPending ? <Loader2 className="animate-spin" aria-hidden="true" /> : null}
                    Apply Tag
                  </Button>
                </div>
              </PopoverContent>
            </Popover>

            <Button
              type="button"
              variant="destructive"
              size="sm"
              disabled={isDemoActive || isBulkPending}
              onClick={() => setDeleteDialogOpen(true)}
            >
              <Trash2 aria-hidden="true" />
              <span>Delete Selected</span>
            </Button>
          </div>
        </div>
      ) : null}

      <AlertDialog open={deleteDialogOpen} onOpenChange={setDeleteDialogOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              Delete {selectedCount} selected document{selectedCount === 1 ? "" : "s"}?
            </AlertDialogTitle>
            <AlertDialogDescription>
              This permanently removes the selected files, extracted pages, chunks, search indexes,
              and cached crops from this workspace. This action cannot be undone.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={isBulkPending}>Cancel</AlertDialogCancel>
            <AlertDialogAction
              disabled={isBulkPending}
              className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
              onClick={(event) => {
                event.preventDefault();
                void handleConfirmDelete();
              }}
            >
              {isBulkPending ? <Loader2 className="animate-spin" aria-hidden="true" /> : null}
              Delete
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
