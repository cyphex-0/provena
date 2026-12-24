"use client";

import { Activity, Check, Copy, FileDown } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { useUiStore } from "@/lib/state/ui-store";
import { formatDurationMs } from "@/lib/utils/format";
import { cn } from "@/lib/utils";

export interface TransparencyFooterProps {
  messageId: string;
  contentMarkdown: string;
  latencyMs: number | null;
  modelId: string | null;
  providerId: string | null;
  inputTokens: number;
  outputTokens: number;
  estimatedCostUsd: number | null;
  exportDisabled?: boolean;
  onExport: (messageId: string) => void;
  className?: string;
}

function formatFooterCost(usd: number | null | undefined): string {
  if (usd === null || usd === undefined || !Number.isFinite(usd)) {
    return "N/A";
  }
  if (usd === 0) {
    return "$0.000";
  }
  if (usd < 0.01) {
    return `$${usd.toFixed(4)}`;
  }
  return `$${usd.toFixed(3)}`;
}

export function TransparencyFooter({
  messageId,
  contentMarkdown,
  latencyMs,
  modelId,
  providerId,
  inputTokens,
  outputTokens,
  estimatedCostUsd,
  exportDisabled = false,
  onExport,
  className,
}: TransparencyFooterProps) {
  const openTraceForMessage = useUiStore((s) => s.openTraceForMessage);
  const [copied, setCopied] = useState(false);
  const timerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current);
      }
    };
  }, []);

  const totalTokens = Math.max(0, inputTokens) + Math.max(0, outputTokens);
  const modelLabel = modelId ?? providerId ?? "—";

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(contentMarkdown);
      setCopied(true);
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current);
      }
      timerRef.current = window.setTimeout(() => {
        setCopied(false);
        timerRef.current = null;
      }, 2000);
    } catch {
      toast.error("Could not copy to clipboard.");
    }
  };

  return (
    <footer
      data-slot="transparency-footer"
      className={cn(
        "border-border flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-t pt-2.5 text-xs",
        className,
      )}
    >
      <div className="text-muted-foreground flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
        <span className="font-mono text-[11px] tabular-nums" title="Response latency">
          {latencyMs !== null && latencyMs !== undefined ? formatDurationMs(latencyMs) : "—"}
        </span>
        <span aria-hidden="true" className="opacity-50">
          ·
        </span>
        <span
          className="max-w-48 truncate text-[11px] font-medium"
          title={modelLabel}
          translate="no"
        >
          {modelLabel}
        </span>
        <span aria-hidden="true" className="opacity-50">
          ·
        </span>
        <span
          className="font-mono text-[11px] tabular-nums"
          title={`${inputTokens.toLocaleString()} input / ${outputTokens.toLocaleString()} output`}
        >
          {totalTokens.toLocaleString()} tokens
        </span>
        <span aria-hidden="true" className="opacity-50">
          ·
        </span>
        <span className="font-mono text-[11px] tabular-nums" title="Estimated API cost">
          {formatFooterCost(estimatedCostUsd)}
        </span>
      </div>

      <div className="flex shrink-0 flex-wrap items-center gap-1">
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={() => void handleCopy()}
          className="h-7 gap-1 px-2 text-xs"
        >
          {copied ? (
            <>
              <Check className="text-status-high-fg size-3" aria-hidden="true" />
              <span>Copied</span>
            </>
          ) : (
            <>
              <Copy className="size-3" aria-hidden="true" />
              <span>Copy Markdown</span>
            </>
          )}
        </Button>

        <Button
          type="button"
          variant="ghost"
          size="sm"
          disabled={exportDisabled}
          onClick={() => onExport(messageId)}
          className="h-7 gap-1 px-2 text-xs"
        >
          <FileDown className="size-3" aria-hidden="true" />
          <span>Export Report</span>
        </Button>

        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={() => openTraceForMessage(messageId)}
          className="h-7 gap-1 px-2 text-xs"
        >
          <Activity className="size-3" aria-hidden="true" />
          <span>View Trace</span>
        </Button>
      </div>
    </footer>
  );
}
