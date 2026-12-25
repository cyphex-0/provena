"use client";

import { FolderPlus, Loader2 } from "lucide-react";
import { useState, type DragEvent } from "react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export interface EmptyLibraryStateProps {
  isDemoActive: boolean;
  isLoadingSample: boolean;
  onLoadSample: () => Promise<void>;
  onDropFiles?: (files: File[]) => void;
}

export function EmptyLibraryState({
  isDemoActive,
  isLoadingSample,
  onLoadSample,
  onDropFiles,
}: EmptyLibraryStateProps) {
  const [isDragging, setIsDragging] = useState(false);

  const handleDragOver = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    if (!isDemoActive && onDropFiles) {
      setIsDragging(true);
    }
  };

  const handleDragLeave = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setIsDragging(false);
  };

  const handleDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setIsDragging(false);
    if (isDemoActive || !onDropFiles) {
      return;
    }
    const files = Array.from(event.dataTransfer.files);
    if (files.length > 0) {
      onDropFiles(files);
    }
  };

  return (
    <div
      onDragOver={handleDragOver}
      onDragLeave={handleDragLeave}
      onDrop={handleDrop}
      className={cn(
        "border-border bg-card flex flex-col items-center justify-center rounded-xl border px-6 py-14 text-center transition-colors duration-150 ease-[var(--ease-out-expo)]",
        isDragging && "border-primary bg-accent/40",
      )}
    >
      <svg
        viewBox="0 0 96 72"
        width="96"
        height="72"
        fill="none"
        aria-hidden="true"
        className="text-muted-foreground mb-5"
      >
        <rect
          x="18"
          y="10"
          width="42"
          height="52"
          rx="4"
          stroke="currentColor"
          strokeWidth="1.5"
          opacity="0.35"
        />
        <rect
          x="27"
          y="15"
          width="42"
          height="52"
          rx="4"
          stroke="currentColor"
          strokeWidth="1.5"
          opacity="0.65"
        />
        <rect
          x="36"
          y="6"
          width="42"
          height="52"
          rx="4"
          className="fill-surface-subtle stroke-primary"
          strokeWidth="1.5"
        />
        <line x1="45" y1="20" x2="69" y2="20" stroke="currentColor" strokeWidth="1.5" />
        <line
          x1="45"
          y1="28"
          x2="69"
          y2="28"
          stroke="currentColor"
          strokeWidth="1.5"
          opacity="0.7"
        />
        <line
          x1="45"
          y1="36"
          x2="61"
          y2="36"
          stroke="currentColor"
          strokeWidth="1.5"
          opacity="0.7"
        />
        <rect
          x="45"
          y="43"
          width="24"
          height="7"
          rx="1.5"
          stroke="currentColor"
          strokeWidth="1.25"
          opacity="0.6"
        />
      </svg>

      <h2 className="text-foreground text-base font-semibold tracking-tight">
        No documents in this workspace yet
      </h2>
      <p className="text-muted-foreground mt-2 max-w-md text-sm leading-relaxed">
        Drag and drop PDFs, scanned images, Markdown, TXT, or CSV files above, or load the sample
        linked document pack to test cross-checking immediately with zero quota cost.
      </p>

      <Button
        type="button"
        disabled={isDemoActive || isLoadingSample}
        onClick={() => void onLoadSample()}
        className="mt-6"
      >
        {isLoadingSample ? (
          <Loader2 className="animate-spin" aria-hidden="true" />
        ) : (
          <FolderPlus aria-hidden="true" />
        )}
        <span>Load Sample Documents</span>
      </Button>
    </div>
  );
}
