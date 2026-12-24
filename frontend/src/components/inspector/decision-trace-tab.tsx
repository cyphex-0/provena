"use client";

import { useQuery } from "@tanstack/react-query";
import { Activity, AlertCircle, Loader2, RefreshCw } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { getMessageTrace } from "@/lib/api/endpoints/chat";
import { ApiError } from "@/lib/api/errors";
import { UuidSchema } from "@/lib/schemas/common";
import type { TraceStepPayload } from "@/lib/schemas/sse";
import { queryKeys } from "@/lib/state/query-keys";
import { cn } from "@/lib/utils";

import { TraceTimeline } from "./trace-timeline";

export interface DecisionTraceTabProps {
  activeTraceMessageId: string | null;
  streamingTraceMessageId?: string | null;
  streamingTraceSteps: readonly TraceStepPayload[];
  isTraceStreaming: boolean;
  enabled?: boolean;
  className?: string;
}

function TraceLoadingSkeleton() {
  return (
    <div aria-busy="true" aria-label="Loading decision trace" className="space-y-4 py-2">
      <div className="flex items-center justify-between">
        <Skeleton className="h-4 w-20" />
        <Skeleton className="h-4 w-14" />
      </div>
      {[0, 1, 2].map((item) => (
        <div key={item} className="flex gap-3">
          <Skeleton className="size-7 shrink-0 rounded-full" />
          <div className="flex-1 space-y-2">
            <Skeleton className="h-4 w-28" />
            <Skeleton className="h-4 w-4/5" />
            <Skeleton className="h-1.5 w-full rounded-full" />
          </div>
        </div>
      ))}
    </div>
  );
}

export function DecisionTraceTab({
  activeTraceMessageId,
  streamingTraceMessageId = null,
  streamingTraceSteps,
  isTraceStreaming,
  enabled = true,
  className,
}: DecisionTraceTabProps) {
  const isValidMessageUuid =
    activeTraceMessageId !== null && UuidSchema.safeParse(activeTraceMessageId).success;

  // Use live SSE steps strictly for the matching streaming/just-completed message —
  // never leak another message's buffered trace steps onto a different historical message.
  const isViewingLiveStream =
    isTraceStreaming &&
    (activeTraceMessageId === null ||
      streamingTraceMessageId === null ||
      activeTraceMessageId === streamingTraceMessageId);

  const isViewingMatchingLiveBuffer =
    !isTraceStreaming &&
    streamingTraceSteps.length > 0 &&
    ((activeTraceMessageId === null && streamingTraceMessageId !== null) ||
      activeTraceMessageId === null ||
      (streamingTraceMessageId !== null && activeTraceMessageId === streamingTraceMessageId));

  const useLiveSteps = isViewingLiveStream || isViewingMatchingLiveBuffer;
  const shouldFetchHistory = enabled && !useLiveSteps && isValidMessageUuid;

  const traceQuery = useQuery({
    queryKey: isValidMessageUuid
      ? queryKeys.chat.trace(activeTraceMessageId)
      : queryKeys.chat.all(),
    queryFn: ({ signal }) => getMessageTrace(activeTraceMessageId as string, signal),
    enabled: shouldFetchHistory,
    staleTime: 60_000,
  });

  if (useLiveSteps) {
    return (
      <div data-slot="decision-trace-tab" className={cn("space-y-3", className)}>
        <div className="flex items-center justify-between gap-2">
          <Badge variant="crossChecked" className="text-[11px]">
            {isTraceStreaming ? (
              <Loader2 className="size-3 animate-spin" aria-hidden="true" />
            ) : (
              <Activity className="size-3" aria-hidden="true" />
            )}
            <span>{isTraceStreaming ? "Live" : "Latest Run"}</span>
          </Badge>
        </div>

        <TraceTimeline
          steps={streamingTraceSteps}
          isStreaming={isTraceStreaming}
          emptyMessage={
            isTraceStreaming
              ? "Waiting for trace steps…"
              : "No trace steps were recorded for this message."
          }
        />
      </div>
    );
  }

  if (!isValidMessageUuid) {
    return (
      <div
        data-slot="decision-trace-tab"
        className={cn(
          "flex flex-col items-center justify-center gap-2.5 px-4 py-12 text-center",
          className,
        )}
      >
        <span className="border-border bg-surface-subtle text-muted-foreground inline-flex size-10 items-center justify-center rounded-full border">
          <Activity className="size-4" aria-hidden="true" />
        </span>
        <div className="max-w-xs space-y-1">
          <p className="text-foreground text-sm font-semibold">No trace selected</p>
          <p className="text-muted-foreground text-xs leading-relaxed">
            Ask a question to watch live reasoning steps, or click View Trace on any answer to
            replay its recorded execution timeline.
          </p>
        </div>
      </div>
    );
  }

  if (traceQuery.isPending) {
    return (
      <div data-slot="decision-trace-tab" className={cn("space-y-3", className)}>
        <TraceLoadingSkeleton />
      </div>
    );
  }

  if (traceQuery.isError) {
    const errorMessage =
      traceQuery.error instanceof ApiError
        ? traceQuery.error.message
        : "Unable to load execution trace for this message.";

    return (
      <div data-slot="decision-trace-tab" className={cn("py-2", className)}>
        <div
          role="alert"
          className="border-status-unresolved-border bg-status-unresolved-bg text-status-unresolved-fg space-y-2.5 rounded-xl border p-3.5 text-xs"
        >
          <div className="flex items-start gap-2">
            <AlertCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
            <div className="min-w-0 space-y-0.5">
              <p className="font-semibold">Could not load Decision Trace</p>
              <p className="leading-relaxed">{errorMessage}</p>
            </div>
          </div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => void traceQuery.refetch()}
            className="h-7 gap-1.5 px-2.5 text-xs"
          >
            <RefreshCw className="size-3" aria-hidden="true" />
            <span>Retry</span>
          </Button>
        </div>
      </div>
    );
  }

  const steps = traceQuery.data?.steps ?? [];

  return (
    <div data-slot="decision-trace-tab" className={cn("space-y-3", className)}>
      <div className="flex items-center justify-between gap-2">
        <Badge variant="notFound" className="text-[11px]">
          <Activity className="size-3" aria-hidden="true" />
          <span>Recorded</span>
        </Badge>
      </div>

      <TraceTimeline
        steps={steps}
        isStreaming={false}
        emptyMessage="No trace steps were recorded for this message."
      />
    </div>
  );
}
