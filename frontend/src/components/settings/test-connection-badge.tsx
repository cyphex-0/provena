"use client";

import { AlertCircle, CheckCircle2, Loader2, Minus } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

export interface TestConnectionBadgeProps {
  status: string | null;
  latencyMs: number | null;
  errorCode?: string | null;
  errorMessage?: string | null;
  isTesting?: boolean;
  className?: string;
}

export function TestConnectionBadge({
  status,
  latencyMs,
  errorCode,
  errorMessage,
  isTesting = false,
  className,
}: TestConnectionBadgeProps) {
  if (isTesting) {
    return (
      <div
        role="status"
        aria-live="polite"
        className={cn("inline-flex min-w-0 items-center gap-1.5", className)}
      >
        <Badge variant="outline" className="gap-1.5">
          <Loader2 className="size-3 animate-spin" aria-hidden="true" />
          <span>Testing…</span>
        </Badge>
      </div>
    );
  }

  if (status === "ok" || status === "connected") {
    const latencyLabel =
      latencyMs !== null && Number.isFinite(latencyMs)
        ? `Connected (${Math.round(latencyMs)}ms)`
        : "Connected";
    return (
      <div
        role="status"
        aria-live="polite"
        className={cn("inline-flex min-w-0 items-center gap-1.5", className)}
      >
        <Badge variant="high" className="tabular-nums">
          <CheckCircle2 className="size-3" aria-hidden="true" />
          <span>{latencyLabel}</span>
        </Badge>
      </div>
    );
  }

  if (status === "error" || status === "failed") {
    const reason =
      errorMessage && errorMessage.trim().length > 0
        ? errorMessage.trim()
        : errorCode && errorCode.trim().length > 0
          ? errorCode.trim()
          : "Connection test failed.";

    return (
      <div
        role="status"
        aria-live="polite"
        className={cn("flex min-w-0 flex-wrap items-center gap-1.5", className)}
      >
        <Badge variant="unresolved" className="max-w-full whitespace-normal text-left">
          <AlertCircle className="size-3 shrink-0" aria-hidden="true" />
          <span className="break-words">{reason}</span>
        </Badge>
        {errorCode && errorMessage && !errorMessage.includes(errorCode) ? (
          <span className="text-muted-foreground font-mono text-[11px]">{errorCode}</span>
        ) : null}
      </div>
    );
  }

  return (
    <div
      role="status"
      aria-live="polite"
      className={cn("inline-flex items-center gap-1", className)}
    >
      <span className="text-muted-foreground inline-flex items-center gap-1 text-xs">
        <Minus className="size-3" aria-hidden="true" />
        <span>Not tested</span>
      </span>
    </div>
  );
}
