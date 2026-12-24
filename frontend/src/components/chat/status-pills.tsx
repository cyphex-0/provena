"use client";

import { FileText, Loader2 } from "lucide-react";

import type { StatusPayload } from "@/lib/schemas/sse";
import { cn } from "@/lib/utils";

export interface StatusPillsProps {
  status: StatusPayload | null;
  className?: string;
}

export function StatusPills({ status, className }: StatusPillsProps) {
  if (!status) {
    return null;
  }

  return (
    <div
      role="status"
      aria-live="polite"
      data-slot="status-pills"
      className={cn(
        "border-status-crosscheck-border bg-status-crosscheck-bg/70 text-status-crosscheck-fg flex flex-wrap items-center gap-2 rounded-xl border px-3 py-2 text-xs",
        className,
      )}
    >
      <span className="inline-flex min-w-0 items-center gap-1.5 font-medium">
        <Loader2 className="size-3.5 shrink-0 animate-spin" aria-hidden="true" />
        <span className="min-w-0 break-words">{status.label}</span>
      </span>

      {status.referenced_files.length > 0 ? (
        <div className="flex flex-wrap items-center gap-1.5">
          {status.referenced_files.map((filename) => (
            <span
              key={filename}
              title={filename}
              translate="no"
              className="border-status-crosscheck-border/80 bg-background/80 text-foreground inline-flex max-w-48 items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium"
            >
              <FileText className="text-status-crosscheck-fg size-3 shrink-0" aria-hidden="true" />
              <span className="truncate">{filename}</span>
            </span>
          ))}
        </div>
      ) : null}
    </div>
  );
}
