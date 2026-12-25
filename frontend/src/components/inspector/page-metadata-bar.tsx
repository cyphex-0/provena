"use client";

import { AlertTriangle, BarChart3, Eye, FileText, Info, MinusCircle, Table2 } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

import { describeExtractionMode, describeTriageReason } from "./document-inspector-utils";

export interface PageMetadataBarProps {
  pageNumber: number;
  extractionMode: string | null | undefined;
  triageReason: string | null | undefined;
  status: string | null | undefined;
  lowOcrConfidence: boolean;
  ocrConfidence: number | null | undefined;
  hasTables: boolean;
  hasCharts: boolean;
  isLoading?: boolean;
  className?: string;
}

function ExtractionModeIcon({ mode }: { mode: string | null | undefined }) {
  switch (mode) {
    case "vision":
      return <Eye className="size-3 shrink-0" aria-hidden="true" />;
    case "skipped_blank":
      return <MinusCircle className="size-3 shrink-0" aria-hidden="true" />;
    default:
      return <FileText className="size-3 shrink-0" aria-hidden="true" />;
  }
}

export function PageMetadataBar({
  pageNumber,
  extractionMode,
  triageReason,
  status,
  lowOcrConfidence,
  ocrConfidence,
  hasTables,
  hasCharts,
  isLoading = false,
  className,
}: PageMetadataBarProps) {
  if (isLoading) {
    return (
      <div
        data-slot="page-metadata-bar"
        aria-busy="true"
        aria-label="Loading page metadata"
        className={cn(
          "border-border bg-surface-subtle/40 flex flex-wrap items-center gap-2 border-b px-4 py-2.5",
          className,
        )}
      >
        <Skeleton className="h-5 w-36 rounded-full" />
        <Skeleton className="h-5 w-20 rounded-full" />
        <Skeleton className="h-5 w-28 rounded-full" />
      </div>
    );
  }

  const effectiveMode = extractionMode ?? (status === "skipped" ? "skipped_blank" : null);
  const modeMeta = describeExtractionMode(effectiveMode);
  const triageTooltipText = describeTriageReason(triageReason);
  const ocrPercent =
    typeof ocrConfidence === "number" && Number.isFinite(ocrConfidence)
      ? Math.round(Math.min(1, Math.max(0, ocrConfidence)) * 100)
      : null;

  return (
    <div
      data-slot="page-metadata-bar"
      className={cn(
        "border-border bg-surface-subtle/40 flex flex-wrap items-center justify-between gap-2 border-b px-4 py-2.5",
        className,
      )}
    >
      <div className="flex flex-wrap items-center gap-2">
        <div className="inline-flex items-center gap-1">
          <Badge variant={modeMeta.variant} className="gap-1.5 text-xs">
            <ExtractionModeIcon mode={effectiveMode} />
            <span>{modeMeta.label}</span>
          </Badge>

          <Tooltip>
            <TooltipTrigger asChild>
              <button
                type="button"
                aria-label="Triage reason"
                className="text-muted-foreground hover:text-foreground hover:bg-surface-subtle focus-visible:ring-ring/35 inline-flex size-6 cursor-pointer items-center justify-center rounded-full transition-colors outline-none focus-visible:ring-2"
              >
                <Info className="size-3.5" aria-hidden="true" />
              </button>
            </TooltipTrigger>
            <TooltipContent side="bottom" align="start">
              <p>{triageTooltipText}</p>
            </TooltipContent>
          </Tooltip>
        </div>

        {lowOcrConfidence ? (
          <Badge
            role="note"
            data-slot="low-ocr-badge"
            variant="medium"
            className="gap-1.5 text-xs font-medium"
          >
            <AlertTriangle className="size-3.5 shrink-0" aria-hidden="true" />
            <span className="tabular-nums">{`Low OCR Confidence on p.${pageNumber}`}</span>
          </Badge>
        ) : null}
      </div>

      <div className="flex flex-wrap items-center gap-1.5">
        {hasTables ? (
          <Badge variant="outline" className="gap-1 text-[11px]">
            <Table2 className="size-3 shrink-0" aria-hidden="true" />
            <span>Tables</span>
          </Badge>
        ) : null}
        {hasCharts ? (
          <Badge variant="outline" className="gap-1 text-[11px]">
            <BarChart3 className="size-3 shrink-0" aria-hidden="true" />
            <span>Charts</span>
          </Badge>
        ) : null}
        {ocrPercent !== null ? (
          <Badge variant="outline" className="font-mono text-[11px] tabular-nums">
            {`OCR ${ocrPercent}%`}
          </Badge>
        ) : null}
      </div>
    </div>
  );
}
