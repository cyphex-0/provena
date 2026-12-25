"use client";

import { GitCompareArrows, Layers, Loader2 } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import type { UploadResolution } from "@/lib/api/upload";

import type { VersionConflictItem } from "./document-utils";

export interface VersionConflictModalProps {
  conflict: VersionConflictItem | null;
  queueIndex: number;
  queueTotal: number;
  isResolving: boolean;
  onResolve: (conflict: VersionConflictItem, resolution: UploadResolution) => void;
  onSkip: (conflict: VersionConflictItem) => void;
}

export function VersionConflictModal({
  conflict,
  queueIndex,
  queueTotal,
  isResolving,
  onResolve,
  onSkip,
}: VersionConflictModalProps) {
  const open = conflict !== null;

  return (
    <Dialog
      open={open}
      onOpenChange={(nextOpen) => {
        if (!nextOpen && !isResolving && conflict) {
          onSkip(conflict);
        }
      }}
    >
      <DialogContent className="sm:max-w-lg" showCloseButton={!isResolving}>
        <DialogHeader>
          <div className="flex items-center gap-2">
            <DialogTitle>Version Conflict Detected</DialogTitle>
            {queueTotal > 1 ? (
              <Badge variant="conflict" className="tabular-nums">
                {queueIndex + 1} of {queueTotal}
              </Badge>
            ) : null}
          </div>
          <DialogDescription>
            A document with this filename already exists in your workspace with different content.
            Choose how Provena should link this upload for cross-document conflict resolution.
          </DialogDescription>
        </DialogHeader>

        {conflict ? (
          <div className="border-border bg-surface-subtle space-y-2 rounded-xl border px-4 py-3 text-sm">
            <div className="flex items-center justify-between gap-3">
              <span className="text-muted-foreground shrink-0 text-xs font-medium">
                Incoming file
              </span>
              <span
                className="text-foreground min-w-0 truncate font-medium"
                title={conflict.file.name}
              >
                {conflict.file.name}
              </span>
            </div>
            {conflict.matchedFilename ? (
              <div className="flex items-center justify-between gap-3">
                <span className="text-muted-foreground shrink-0 text-xs font-medium">
                  Existing file
                </span>
                <span
                  className="text-foreground min-w-0 truncate font-medium"
                  title={conflict.matchedFilename}
                >
                  {conflict.matchedFilename}
                </span>
              </div>
            ) : null}
          </div>
        ) : null}

        <div className="text-muted-foreground space-y-1.5 text-xs leading-relaxed">
          <p>
            <strong className="text-foreground font-medium">Keep as Separate Version</strong> keeps
            both files searchable side by side without marking either as overriding the other.
          </p>
          <p>
            <strong className="text-foreground font-medium">Mark as Superseding Update</strong>{" "}
            links this upload as superseding the existing file during conflict checks.
          </p>
        </div>

        <DialogFooter className="gap-2 sm:flex-wrap sm:justify-between">
          <Button
            type="button"
            variant="ghost"
            disabled={isResolving || !conflict}
            onClick={() => {
              if (conflict) {
                onSkip(conflict);
              }
            }}
          >
            Skip File
          </Button>
          <div className="flex flex-col-reverse gap-2 sm:flex-row">
            <Button
              type="button"
              variant="outline"
              disabled={isResolving || !conflict}
              onClick={() => {
                if (conflict) {
                  onResolve(conflict, "keep_separate");
                }
              }}
            >
              {isResolving ? (
                <Loader2 className="animate-spin" aria-hidden="true" />
              ) : (
                <Layers aria-hidden="true" />
              )}
              <span>Keep as Separate Version</span>
            </Button>
            <Button
              type="button"
              disabled={isResolving || !conflict}
              onClick={() => {
                if (conflict) {
                  onResolve(conflict, "supersede");
                }
              }}
            >
              {isResolving ? (
                <Loader2 className="animate-spin" aria-hidden="true" />
              ) : (
                <GitCompareArrows aria-hidden="true" />
              )}
              <span>Mark as Superseding Update</span>
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
