"use client";

import { useQuery } from "@tanstack/react-query";
import { Loader2, Plus, X } from "lucide-react";
import { useState, type FormEvent } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import { listDocuments, type DocumentItem } from "@/lib/api/endpoints/documents";
import { ApiError } from "@/lib/api/errors";
import { DocumentPatchSchema } from "@/lib/schemas/workspace";
import { queryKeys } from "@/lib/state/query-keys";

const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

export interface EditMetadataModalProps {
  workspaceId: string;
  document: DocumentItem | null;
  onClose: () => void;
  onSave: (
    documentId: string,
    payload: {
      tags: string[];
      document_date: string | null;
      document_year: number | null;
      supersedes_document_ids: string[];
    },
  ) => Promise<void>;
}

interface EditMetadataFormBodyProps {
  workspaceId: string;
  document: DocumentItem;
  onClose: () => void;
  onSave: EditMetadataModalProps["onSave"];
}

function EditMetadataFormBody({
  workspaceId,
  document,
  onClose,
  onSave,
}: EditMetadataFormBodyProps) {
  const [tags, setTags] = useState<string[]>(() => [...document.tags]);
  const [tagDraft, setTagDraft] = useState("");
  const [documentDate, setDocumentDate] = useState<string>(document.document_date ?? "");
  const [documentYear, setDocumentYear] = useState<string>(
    document.document_year !== null && document.document_year !== undefined
      ? String(document.document_year)
      : "",
  );
  const [supersedesIds, setSupersedesIds] = useState<string[]>(() => [
    ...(document.supersedes_document_ids ?? []),
  ]);
  const [formError, setFormError] = useState<string | null>(null);
  const [isSaving, setIsSaving] = useState(false);

  const candidatesQuery = useQuery({
    queryKey: queryKeys.documents.list(workspaceId, { page: 1, page_size: 100 }),
    queryFn: ({ signal }) => listDocuments(workspaceId, { page: 1, page_size: 100 }, signal),
    staleTime: 30_000,
  });

  const candidateDocs = (candidatesQuery.data?.items ?? []).filter((d) => d.id !== document.id);

  const handleAddTag = () => {
    const cleaned = tagDraft.normalize("NFC").trim();
    if (!cleaned) {
      return;
    }
    if (cleaned.length > 64) {
      setFormError("Tags must be 1–64 characters.");
      return;
    }
    const lower = cleaned.toLowerCase();
    if (!tags.some((t) => t.toLowerCase() === lower)) {
      setTags((prev) => [...prev, cleaned]);
    }
    setTagDraft("");
    setFormError(null);
  };

  const handleRemoveTag = (tagToRemove: string) => {
    setTags((prev) => prev.filter((t) => t !== tagToRemove));
  };

  const handleDateChange = (nextDate: string) => {
    setDocumentDate(nextDate);
    // Auto-populate 4-digit year cleanly when a valid YYYY-MM-DD date is entered while year is empty.
    if (ISO_DATE_RE.test(nextDate) && !documentYear.trim()) {
      setDocumentYear(nextDate.slice(0, 4));
    }
    setFormError(null);
  };

  const handleToggleSupersedes = (targetId: string, checked: boolean) => {
    setSupersedesIds((prev) => {
      if (checked) {
        return prev.includes(targetId) ? prev : [...prev, targetId];
      }
      return prev.filter((id) => id !== targetId);
    });
  };

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setFormError(null);

    const trimmedDate = documentDate.trim();
    const trimmedYear = documentYear.trim();

    let parsedYear: number | null = null;
    if (trimmedYear !== "") {
      const numeric = Number.parseInt(trimmedYear, 10);
      if (!Number.isFinite(numeric) || !/^\d{4}$/.test(trimmedYear)) {
        setFormError("Document year must be a 4-digit number between 1900 and 2200.");
        return;
      }
      parsedYear = numeric;
    }

    const candidatePayload = {
      tags,
      document_date: trimmedDate === "" ? null : trimmedDate,
      document_year: parsedYear,
      supersedes_document_ids: supersedesIds,
    };

    const validated = DocumentPatchSchema.safeParse(candidatePayload);
    if (!validated.success) {
      setFormError(validated.error.issues[0]?.message ?? "Please review your metadata fields.");
      return;
    }

    setIsSaving(true);
    try {
      await onSave(document.id, {
        tags: validated.data.tags ?? [],
        document_date: validated.data.document_date ?? null,
        document_year: validated.data.document_year ?? null,
        supersedes_document_ids: validated.data.supersedes_document_ids ?? [],
      });
      onClose();
    } catch (error) {
      setFormError(
        error instanceof ApiError
          ? error.message
          : "Could not save document metadata. Please try again.",
      );
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <form onSubmit={(event) => void handleSubmit(event)} className="space-y-4">
      <DialogHeader>
        <DialogTitle>Edit Metadata</DialogTitle>
        <DialogDescription className="truncate" title={document.filename}>
          Update tags, effective date, and superseding links for {document.filename}.
        </DialogDescription>
      </DialogHeader>

      <div className="space-y-2">
        <label htmlFor="meta-tag-input" className="text-foreground text-xs font-semibold">
          Custom Tags
        </label>
        <div className="flex gap-2">
          <Input
            id="meta-tag-input"
            value={tagDraft}
            onChange={(event) => setTagDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" || event.key === ",") {
                event.preventDefault();
                handleAddTag();
              }
            }}
            placeholder="Add a tag and press Enter"
            maxLength={64}
          />
          <Button type="button" variant="outline" size="sm" onClick={handleAddTag}>
            <Plus aria-hidden="true" />
            Add
          </Button>
        </div>
        {tags.length > 0 ? (
          <div className="flex flex-wrap gap-1.5 pt-1">
            {tags.map((tag) => (
              <Badge key={tag} variant="secondary" className="gap-1 pr-1">
                <span>{tag}</span>
                <button
                  type="button"
                  aria-label={`Remove tag ${tag}`}
                  onClick={() => handleRemoveTag(tag)}
                  className="hover:bg-border/60 rounded-full p-0.5 transition-colors"
                >
                  <X className="size-3" aria-hidden="true" />
                </button>
              </Badge>
            ))}
          </div>
        ) : (
          <p className="text-muted-foreground text-xs">No tags assigned.</p>
        )}
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1.5">
          <label htmlFor="meta-doc-date" className="text-foreground text-xs font-semibold">
            Document Date
          </label>
          <Input
            id="meta-doc-date"
            type="date"
            value={documentDate}
            onChange={(event) => handleDateChange(event.target.value)}
          />
        </div>

        <div className="space-y-1.5">
          <div className="flex items-center justify-between gap-2">
            <label htmlFor="meta-doc-year" className="text-foreground text-xs font-semibold">
              Document Year
            </label>
            <Badge
              variant={document.date_source === "user" ? "crossChecked" : "secondary"}
              className="px-1.5 py-0 text-[10px]"
            >
              {document.date_source}
            </Badge>
          </div>
          <Input
            id="meta-doc-year"
            type="number"
            min={1900}
            max={2200}
            placeholder="e.g. 2025"
            value={documentYear}
            onChange={(event) => {
              setDocumentYear(event.target.value);
              setFormError(null);
            }}
          />
        </div>
      </div>
      <p className="text-muted-foreground -mt-2 text-[11px]">
        Saving date or year overrides auto-detection and sets the source badge to user.
      </p>

      <div className="space-y-2">
        <p className="text-foreground text-xs font-semibold">Supersedes Older Documents</p>
        {candidatesQuery.isLoading ? (
          <p className="text-muted-foreground text-xs">Loading workspace documents...</p>
        ) : candidatesQuery.isError ? (
          <p className="text-status-unresolved-fg text-xs">
            Could not load other workspace documents.
          </p>
        ) : candidateDocs.length === 0 ? (
          <p className="text-muted-foreground text-xs">
            No other documents in this workspace to link.
          </p>
        ) : (
          <ScrollArea className="border-border max-h-40 rounded-lg border p-2">
            <ul className="space-y-1.5">
              {candidateDocs.map((candidate) => {
                const checkboxId = `supersede-${candidate.id}`;
                const checked = supersedesIds.includes(candidate.id);
                return (
                  <li key={candidate.id} className="flex items-center gap-2.5 px-1 py-0.5">
                    <Checkbox
                      id={checkboxId}
                      aria-label={candidate.filename}
                      checked={checked}
                      onCheckedChange={(nextChecked) =>
                        handleToggleSupersedes(candidate.id, nextChecked === true)
                      }
                    />
                    <label
                      htmlFor={checkboxId}
                      title={candidate.filename}
                      className="text-foreground min-w-0 cursor-pointer truncate text-xs"
                    >
                      {candidate.filename}
                    </label>
                  </li>
                );
              })}
            </ul>
          </ScrollArea>
        )}
      </div>

      {formError ? (
        <p role="alert" className="text-status-unresolved-fg text-xs font-medium">
          {formError}
        </p>
      ) : null}

      <DialogFooter>
        <Button type="button" variant="outline" disabled={isSaving} onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" disabled={isSaving}>
          {isSaving ? <Loader2 className="animate-spin" aria-hidden="true" /> : null}
          Save Changes
        </Button>
      </DialogFooter>
    </form>
  );
}

export function EditMetadataModal({
  workspaceId,
  document,
  onClose,
  onSave,
}: EditMetadataModalProps) {
  return (
    <Dialog
      open={document !== null}
      onOpenChange={(open) => {
        if (!open) {
          onClose();
        }
      }}
    >
      <DialogContent className="sm:max-w-lg">
        {document ? (
          <EditMetadataFormBody
            key={document.id}
            workspaceId={workspaceId}
            document={document}
            onClose={onClose}
            onSave={onSave}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  );
}
