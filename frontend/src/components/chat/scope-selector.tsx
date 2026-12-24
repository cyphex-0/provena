"use client";

import { Check, ChevronDown, Filter, RotateCcw, Tag } from "lucide-react";
import { useMemo, useState } from "react";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Separator } from "@/components/ui/separator";
import type { DocumentItem } from "@/lib/api/endpoints/documents";
import { cn } from "@/lib/utils";

import { DEFAULT_CHAT_SCOPE, SEARCHABLE_DOC_STATUSES, type ChatScopeSelection } from "./types";

export interface ScopeSelectorProps {
  workspaceName: string;
  documents: readonly DocumentItem[];
  scope: ChatScopeSelection;
  isLoading?: boolean;
  onChange: (scope: ChatScopeSelection) => void;
  className?: string;
}

export function ScopeSelector({
  workspaceName,
  documents,
  scope,
  isLoading = false,
  onChange,
  className,
}: ScopeSelectorProps) {
  const [open, setOpen] = useState(false);

  const searchableDocs = useMemo(
    () => documents.filter((doc) => SEARCHABLE_DOC_STATUSES.has(doc.status)),
    [documents],
  );

  const availableTags = useMemo(() => {
    const tagSet = new Set<string>();
    for (const doc of searchableDocs) {
      for (const tag of doc.tags) {
        const cleaned = tag.trim();
        if (cleaned) {
          tagSet.add(cleaned);
        }
      }
    }
    return Array.from(tagSet).sort((a, b) => a.localeCompare(b));
  }, [searchableDocs]);

  const activeDocIds = useMemo(() => new Set(scope.documentIds), [scope.documentIds]);
  const activeTags = useMemo(() => new Set(scope.tags), [scope.tags]);
  const isFiltered =
    (scope.mode === "documents" && scope.documentIds.length > 0) ||
    (scope.mode === "tags" && scope.tags.length > 0);

  const triggerLabel = useMemo(() => {
    if (isLoading) {
      return "Loading scope…";
    }
    if (scope.mode === "documents" && scope.documentIds.length > 0) {
      return scope.documentIds.length === 1
        ? "1 Selected Doc"
        : `${scope.documentIds.length} Selected Docs`;
    }
    if (scope.mode === "tags" && scope.tags.length > 0) {
      return scope.tags.length === 1 ? `Tag: ${scope.tags[0]}` : `${scope.tags.length} Tags`;
    }
    return `All Documents (${searchableDocs.length})`;
  }, [isLoading, scope.documentIds.length, scope.mode, scope.tags, searchableDocs.length]);

  const toggleDocument = (docId: string) => {
    const next = new Set(scope.mode === "documents" ? scope.documentIds : []);
    if (next.has(docId)) {
      next.delete(docId);
    } else {
      next.add(docId);
    }
    if (next.size === 0) {
      onChange(DEFAULT_CHAT_SCOPE);
      return;
    }
    onChange({
      mode: "documents",
      documentIds: Array.from(next),
      tags: [],
    });
  };

  const toggleTag = (tag: string) => {
    const next = new Set(scope.mode === "tags" ? scope.tags : []);
    if (next.has(tag)) {
      next.delete(tag);
    } else {
      next.add(tag);
    }
    if (next.size === 0) {
      onChange(DEFAULT_CHAT_SCOPE);
      return;
    }
    onChange({
      mode: "tags",
      documentIds: [],
      tags: Array.from(next),
    });
  };

  const handleReset = () => {
    onChange(DEFAULT_CHAT_SCOPE);
  };

  return (
    <div className={cn("flex min-w-0 items-center justify-between gap-3", className)}>
      <div className="flex min-w-0 items-center gap-2">
        <h1 className="text-foreground min-w-0 truncate text-sm font-semibold tracking-tight sm:text-base">
          {workspaceName}
        </h1>
      </div>

      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger asChild>
          <Button
            type="button"
            variant={isFiltered ? "secondary" : "outline"}
            size="sm"
            aria-label={triggerLabel}
            className="h-8 max-w-60 shrink-0 gap-1.5 text-xs"
          >
            <Filter className="size-3.5 shrink-0" aria-hidden="true" />
            <span className="truncate tabular-nums">{triggerLabel}</span>
            <ChevronDown className="size-3.5 shrink-0 opacity-70" aria-hidden="true" />
          </Button>
        </PopoverTrigger>

        <PopoverContent align="end" className="w-80 p-0">
          <div className="flex items-center justify-between gap-2 px-3.5 py-2.5">
            <div className="min-w-0">
              <p className="text-foreground text-xs font-semibold">Query Scope</p>
              <p className="text-muted-foreground text-xs tabular-nums">
                {searchableDocs.length} searchable{" "}
                {searchableDocs.length === 1 ? "document" : "documents"}
              </p>
            </div>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={!isFiltered}
              onClick={handleReset}
              className="h-7 gap-1 px-2 text-xs"
            >
              <RotateCcw className="size-3" aria-hidden="true" />
              Reset Scope
            </Button>
          </div>

          <Separator />

          {availableTags.length > 0 ? (
            <div className="space-y-2 px-3.5 py-2.5">
              <p className="text-muted-foreground flex items-center gap-1.5 text-xs font-medium">
                <Tag className="size-3" aria-hidden="true" />
                <span>Filter by tag</span>
              </p>
              <div className="flex flex-wrap gap-1.5">
                {availableTags.map((tag) => {
                  const active = scope.mode === "tags" && activeTags.has(tag);
                  return (
                    <button
                      key={tag}
                      type="button"
                      aria-pressed={active}
                      onClick={() => toggleTag(tag)}
                      className={cn(
                        "focus-visible:ring-ring/35 inline-flex h-6 cursor-pointer items-center gap-1 rounded-full border px-2.5 text-xs font-medium transition-colors outline-none focus-visible:ring-2",
                        active
                          ? "bg-primary text-primary-foreground border-primary"
                          : "bg-surface-subtle border-border text-foreground hover:border-border-strong",
                      )}
                    >
                      {active ? <Check className="size-3" aria-hidden="true" /> : null}
                      <span>{tag}</span>
                    </button>
                  );
                })}
              </div>
              <Separator className="mt-2.5" />
            </div>
          ) : null}

          <div className="px-3.5 pt-2.5 pb-1">
            <p className="text-muted-foreground text-xs font-medium">Filter by document</p>
          </div>

          {searchableDocs.length === 0 ? (
            <p className="text-muted-foreground px-3.5 py-4 text-xs leading-relaxed">
              No searchable documents yet. Upload and index at least one file to scope queries.
            </p>
          ) : (
            <ScrollArea className="max-h-56 px-2 pb-2.5">
              <ul className="space-y-0.5" role="list">
                {searchableDocs.map((doc) => {
                  const checked = scope.mode === "documents" && activeDocIds.has(doc.id);
                  const checkboxId = `scope-doc-${doc.id}`;
                  return (
                    <li key={doc.id}>
                      <label
                        htmlFor={checkboxId}
                        className="hover:bg-surface-subtle flex cursor-pointer items-start gap-2.5 rounded-lg px-2 py-1.5 transition-colors"
                      >
                        <Checkbox
                          id={checkboxId}
                          checked={checked}
                          onCheckedChange={() => toggleDocument(doc.id)}
                          aria-label={doc.filename}
                          className="mt-0.5"
                        />
                        <div className="min-w-0 flex-1">
                          <span
                            title={doc.filename}
                            className="text-foreground block truncate text-xs font-medium"
                            translate="no"
                          >
                            {doc.filename}
                          </span>
                          <span className="text-muted-foreground block text-[11px] tabular-nums">
                            {doc.document_year ?? "Undated"} · {doc.page_count}{" "}
                            {doc.page_count === 1 ? "page" : "pages"}
                          </span>
                        </div>
                      </label>
                    </li>
                  );
                })}
              </ul>
            </ScrollArea>
          )}
        </PopoverContent>
      </Popover>
    </div>
  );
}
