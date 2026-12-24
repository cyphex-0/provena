"use client";

import { AlertCircle, Archive, GitCompareArrows, MinusCircle, ShieldCheck } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type { Confidence } from "@/lib/schemas/common";
import { cn } from "@/lib/utils";

export interface BadgeStripProps {
  confidence: Confidence | null;
  crossCheckedDocCount: number;
  isCachedDemo: boolean;
  className?: string;
}

export function BadgeStrip({
  confidence,
  crossCheckedDocCount,
  isCachedDemo,
  className,
}: BadgeStripProps) {
  const showCrossChecked = crossCheckedDocCount >= 2;
  if (!confidence && !showCrossChecked && !isCachedDemo) {
    return null;
  }

  return (
    <div data-slot="badge-strip" className={cn("flex flex-wrap items-center gap-1.5", className)}>
      {confidence === "high" ? (
        <Badge variant="high">
          <ShieldCheck aria-hidden="true" />
          <span>High Confidence</span>
        </Badge>
      ) : confidence === "medium" ? (
        <Badge variant="medium">
          <AlertCircle aria-hidden="true" />
          <span>Medium Confidence</span>
        </Badge>
      ) : confidence === "not_found" ? (
        <Badge variant="notFound">
          <MinusCircle aria-hidden="true" />
          <span>Not Found</span>
        </Badge>
      ) : null}

      {showCrossChecked ? (
        <Badge variant="crossChecked" className="tabular-nums">
          <GitCompareArrows aria-hidden="true" />
          <span>Cross-Checked across {crossCheckedDocCount} Docs</span>
        </Badge>
      ) : null}

      {isCachedDemo ? (
        <Badge variant="secondary">
          <Archive aria-hidden="true" />
          <span>Cached Snapshot</span>
        </Badge>
      ) : null}
    </div>
  );
}
