"use client";

import {
  AlertCircle,
  CheckCircle2,
  Loader2,
  RefreshCw,
  RotateCcw,
  ScanEye,
  StopCircle,
  TriangleAlert,
  X,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  cancelDocument,
  continueVision,
  retryFailedPages,
  streamIngestionEvents,
  type DocumentItem,
} from "@/lib/api/endpoints/documents";
import { ApiError, isAbortError } from "@/lib/api/errors";
import { cn } from "@/lib/utils";

import {
  PIPELINE_STAGES,
  buildStageFallbackMessage,
  formatRetryFailedLabel,
  isActiveDocumentStatus,
  resolveDocumentStatusLabel,
  resolvePipelineStageIndex,
  seedLiveQueueFromDocuments,
  type LivePageProgress,
  type LiveQueueDocState,
} from "./document-utils";

const MAX_VISIBLE_PAGE_PILLS = 12;

export interface ProcessingQueueProps {
  workspaceId: string;
  isDemoActive: boolean;
  initialDocuments: readonly DocumentItem[];
  streamTrigger: number;
  onTerminalSync: () => void;
  onMutationSuccess?: () => void;
}

type QueueActionKind = "cancel" | "retry" | "continue_vision";

function resolvePagePillClasses(page: LivePageProgress): string {
  if (page.status === "failed") {
    return "border-status-unresolved-border bg-status-unresolved-bg text-status-unresolved-fg";
  }
  if (page.status === "pending_vision_limit") {
    return "border-status-medium-border bg-status-medium-bg text-status-medium-fg";
  }
  if (page.low_ocr_confidence) {
    return "border-status-medium-border bg-status-medium-bg text-status-medium-fg";
  }
  if (page.status === "ready") {
    return "border-status-high-border bg-status-high-bg text-status-high-fg";
  }
  if (page.status === "processing") {
    return "border-status-crosscheck-border bg-status-crosscheck-bg text-status-crosscheck-fg";
  }
  return "border-border bg-surface-subtle text-muted-foreground";
}

export function ProcessingQueue({
  workspaceId,
  isDemoActive,
  initialDocuments,
  streamTrigger,
  onTerminalSync,
  onMutationSuccess,
}: ProcessingQueueProps) {
  const [liveOverrides, setLiveOverrides] = useState<Record<string, LiveQueueDocState>>({});
  const [dismissedIds, setDismissedIds] = useState<Set<string>>(() => new Set());
  const [streamError, setStreamError] = useState<string | null>(null);
  const [isStreaming, setIsStreaming] = useState(false);
  const [internalStreamNonce, setInternalStreamNonce] = useState(0);
  const [pendingActionByDocId, setPendingActionByDocId] = useState<Record<string, QueueActionKind>>(
    {},
  );

  const [closedSessionKey, setClosedSessionKey] = useState<string | null>(null);

  const pendingLockRef = useRef<Set<string>>(new Set());
  const onTerminalSyncRef = useRef(onTerminalSync);
  const filenameMapRef = useRef<Map<string, string>>(new Map());

  useEffect(() => {
    onTerminalSyncRef.current = onTerminalSync;
  }, [onTerminalSync]);

  useEffect(() => {
    const next = new Map<string, string>();
    for (const doc of initialDocuments) {
      next.set(doc.id, doc.filename);
    }
    filenameMapRef.current = next;
  }, [initialDocuments]);

  const queueMap = useMemo(
    () => seedLiveQueueFromDocuments(initialDocuments, liveOverrides, dismissedIds),
    [dismissedIds, initialDocuments, liveOverrides],
  );

  const queueItems = useMemo(() => Object.values(queueMap), [queueMap]);

  const hasActiveInInitial = useMemo(
    () => initialDocuments.some((doc) => isActiveDocumentStatus(doc.status)),
    [initialDocuments],
  );

  const activeSessionKey = `${workspaceId}:${streamTrigger}:${internalStreamNonce}`;
  // Drive auto-open strictly from REST-loaded `initialDocuments` (plus explicit triggers),
  // never from live SSE `doc_status` state, so a final `status: "ready"` event never
  // aborts its own stream before EOF triggers `onTerminalSync()`.
  const shouldOpenStream =
    !isDemoActive &&
    (hasActiveInInitial || streamTrigger > 0 || internalStreamNonce > 0) &&
    closedSessionKey !== activeSessionKey;

  useEffect(() => {
    if (!shouldOpenStream) {
      return;
    }

    const controller = new AbortController();
    let cancelled = false;
    let sawTerminalClose = false;

    const connect = async () => {
      setStreamError(null);
      setIsStreaming(true);

      try {
        await streamIngestionEvents(workspaceId, {
          signal: controller.signal,
          onEvent: (event) => {
            if (cancelled) {
              return;
            }
            if (event.event === "doc_status") {
              const payload = event.data;
              setLiveOverrides((prev) => {
                const existing = prev[payload.document_id];
                const fallbackName =
                  existing?.filename ??
                  filenameMapRef.current.get(payload.document_id) ??
                  payload.document_id;
                return {
                  ...prev,
                  [payload.document_id]: {
                    document_id: payload.document_id,
                    filename: fallbackName,
                    status: payload.status,
                    page_count: payload.page_count,
                    ready_pages: payload.ready_pages,
                    failed_pages: payload.failed_pages,
                    pending_vision_pages: payload.pending_vision_pages,
                    current_stage: payload.current_stage,
                    message:
                      payload.message ||
                      buildStageFallbackMessage({
                        status: payload.status,
                        page_count: payload.page_count,
                        ready_pages: payload.ready_pages,
                        failed_pages: payload.failed_pages,
                        pending_vision_pages: payload.pending_vision_pages,
                      }),
                    // Preserve accumulated page_progress entries across doc_status updates.
                    pages: existing ? { ...existing.pages } : {},
                  },
                };
              });
              setDismissedIds((prev) => {
                if (!prev.has(payload.document_id) || !isActiveDocumentStatus(payload.status)) {
                  return prev;
                }
                const next = new Set(prev);
                next.delete(payload.document_id);
                return next;
              });
              return;
            }

            if (event.event === "page_progress") {
              const payload = event.data;
              setLiveOverrides((prev) => {
                const existing = prev[payload.document_id];
                const fallbackName =
                  existing?.filename ??
                  filenameMapRef.current.get(payload.document_id) ??
                  payload.document_id;
                const nextPage: LivePageProgress = {
                  page_number: payload.page_number,
                  status: payload.status,
                  extraction_mode: payload.extraction_mode,
                  low_ocr_confidence: payload.low_ocr_confidence,
                  error_message: payload.error_message ?? null,
                };
                return {
                  ...prev,
                  [payload.document_id]: {
                    document_id: payload.document_id,
                    filename: fallbackName,
                    status: existing?.status ?? "processing",
                    page_count: existing?.page_count ?? 0,
                    ready_pages: existing?.ready_pages ?? 0,
                    failed_pages: existing?.failed_pages ?? 0,
                    pending_vision_pages: existing?.pending_vision_pages ?? 0,
                    current_stage: existing?.current_stage ?? "processing",
                    message: existing?.message ?? "Processing document pages.",
                    pages: {
                      ...(existing?.pages ?? {}),
                      [payload.page_number]: nextPage,
                    },
                  },
                };
              });
            }
          },
          onError: (apiErr) => {
            if (cancelled) {
              return;
            }
            setStreamError(apiErr.message);
          },
        });

        if (!cancelled && !controller.signal.aborted) {
          sawTerminalClose = true;
          setClosedSessionKey(activeSessionKey);
          onTerminalSyncRef.current();
        }
      } catch (error) {
        if (cancelled || isAbortError(error) || controller.signal.aborted) {
          return;
        }
        setStreamError(
          error instanceof ApiError
            ? error.message
            : "Live progress stream disconnected. Reconnect to resume updates.",
        );
      } finally {
        if (!cancelled) {
          setIsStreaming(false);
          if (sawTerminalClose) {
            setStreamError(null);
          }
        }
      }
    };

    void connect();

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [activeSessionKey, shouldOpenStream, workspaceId]);

  const runDocAction = async (doc: LiveQueueDocState, action: QueueActionKind) => {
    if (isDemoActive || pendingLockRef.current.has(doc.document_id)) {
      return;
    }
    pendingLockRef.current.add(doc.document_id);
    setPendingActionByDocId((prev) => ({ ...prev, [doc.document_id]: action }));

    try {
      if (action === "cancel") {
        await cancelDocument(doc.document_id);
        setLiveOverrides((prev) => ({
          ...prev,
          [doc.document_id]: {
            ...doc,
            status: "cancelled",
            current_stage: "cancelled",
            message: "Ingestion cancelled.",
          },
        }));
        toast.success(`Cancelled processing for ${doc.filename}.`);
      } else if (action === "retry") {
        const res = await retryFailedPages(doc.document_id);
        setLiveOverrides((prev) => ({
          ...prev,
          [doc.document_id]: {
            ...doc,
            status: "queued",
            current_stage: "queued",
            message: `Re-queued ${res.queued_pages} failed page${res.queued_pages === 1 ? "" : "s"}.`,
          },
        }));
        setInternalStreamNonce((n) => n + 1);
        toast.success(`Retrying failed pages for ${doc.filename}.`);
      } else {
        const res = await continueVision(doc.document_id);
        setLiveOverrides((prev) => ({
          ...prev,
          [doc.document_id]: {
            ...doc,
            status: "queued",
            current_stage: "queued",
            message: `Queued ${res.queued_pages} Vision page${res.queued_pages === 1 ? "" : "s"}.`,
          },
        }));
        setInternalStreamNonce((n) => n + 1);
        toast.success(`Resuming Vision parsing for ${doc.filename}.`);
      }
      onMutationSuccess?.();
    } catch (error) {
      const message =
        error instanceof ApiError
          ? error.message
          : "Could not update the processing job. Please try again.";
      toast.error(message);
    } finally {
      pendingLockRef.current.delete(doc.document_id);
      setPendingActionByDocId((prev) => {
        const next = { ...prev };
        delete next[doc.document_id];
        return next;
      });
    }
  };

  const handleDismiss = (docId: string) => {
    setDismissedIds((prev) => {
      const next = new Set(prev);
      next.add(docId);
      return next;
    });
    setLiveOverrides((prev) => {
      const next = { ...prev };
      delete next[docId];
      return next;
    });
  };

  const handleReconnect = () => {
    setStreamError(null);
    setClosedSessionKey(null);
    setInternalStreamNonce((n) => n + 1);
  };

  if (queueItems.length === 0 && !streamError) {
    return null;
  }

  return (
    <section aria-label="Live processing queue" className="border-border bg-card rounded-xl border">
      <div className="border-border flex flex-wrap items-center justify-between gap-2 border-b px-4 py-2.5">
        <div className="flex items-center gap-2">
          <h2 className="text-foreground text-sm font-semibold">Processing Queue</h2>
          <Badge variant="secondary" className="tabular-nums">
            {queueItems.length}
          </Badge>
          {isStreaming ? (
            <span className="text-muted-foreground inline-flex items-center gap-1.5 text-xs">
              <Loader2 className="size-3 animate-spin" aria-hidden="true" />
              Live
            </span>
          ) : null}
        </div>
      </div>

      {streamError ? (
        <div
          role="alert"
          className="border-border bg-status-medium-bg text-status-medium-fg flex flex-wrap items-center justify-between gap-3 border-b px-4 py-2.5 text-xs"
        >
          <span className="inline-flex items-center gap-2 font-medium">
            <AlertCircle className="size-3.5 shrink-0" aria-hidden="true" />
            {streamError}
          </span>
          <Button type="button" variant="outline" size="sm" onClick={handleReconnect}>
            <RefreshCw aria-hidden="true" />
            <span>Reconnect</span>
          </Button>
        </div>
      ) : null}

      <ul className="divide-border divide-y">
        {queueItems.map((doc) => {
          const isActive = isActiveDocumentStatus(doc.status);
          const pendingAction = pendingActionByDocId[doc.document_id];
          const isBusy = pendingAction !== undefined;
          const badgeMeta = resolveDocumentStatusLabel(doc);
          const stageIndex = resolvePipelineStageIndex(doc);
          const pageEntries = Object.values(doc.pages).sort(
            (a, b) => a.page_number - b.page_number,
          );
          const visiblePages = pageEntries.slice(0, MAX_VISIBLE_PAGE_PILLS);
          const remainingPageCount = Math.max(0, pageEntries.length - visiblePages.length);

          return (
            <li key={doc.document_id} className="space-y-3 px-4 py-3.5">
              <div className="flex flex-col gap-2.5 sm:flex-row sm:items-start sm:justify-between">
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span
                      className="text-foreground max-w-full truncate text-sm font-medium"
                      title={doc.filename}
                    >
                      {doc.filename}
                    </span>
                    <Badge variant={badgeMeta.variant} className="tabular-nums">
                      {badgeMeta.label}
                    </Badge>
                    {doc.status === "pending_vision_limit" && doc.pending_vision_pages > 0 ? (
                      <span className="text-status-medium-fg text-xs tabular-nums">
                        {doc.pending_vision_pages} remaining
                      </span>
                    ) : null}
                  </div>
                  <p className="text-muted-foreground text-xs leading-relaxed">{doc.message}</p>
                </div>

                <div className="flex shrink-0 flex-wrap items-center gap-2">
                  {isActive ? (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={isDemoActive || isBusy}
                      onClick={() => void runDocAction(doc, "cancel")}
                    >
                      {pendingAction === "cancel" ? (
                        <Loader2 className="animate-spin" aria-hidden="true" />
                      ) : (
                        <StopCircle aria-hidden="true" />
                      )}
                      <span>Cancel</span>
                    </Button>
                  ) : null}

                  {doc.status === "partial" ? (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={isDemoActive || isBusy}
                      onClick={() => void runDocAction(doc, "retry")}
                    >
                      {pendingAction === "retry" ? (
                        <Loader2 className="animate-spin" aria-hidden="true" />
                      ) : (
                        <RotateCcw aria-hidden="true" />
                      )}
                      <span>{formatRetryFailedLabel(doc.failed_pages)}</span>
                    </Button>
                  ) : null}

                  {doc.status === "pending_vision_limit" ? (
                    <Button
                      type="button"
                      size="sm"
                      disabled={isDemoActive || isBusy}
                      onClick={() => void runDocAction(doc, "continue_vision")}
                    >
                      {pendingAction === "continue_vision" ? (
                        <Loader2 className="animate-spin" aria-hidden="true" />
                      ) : (
                        <ScanEye aria-hidden="true" />
                      )}
                      <span>Continue Vision Parsing</span>
                    </Button>
                  ) : null}

                  {!isActive &&
                  (doc.status === "ready" ||
                    doc.status === "cancelled" ||
                    doc.status === "failed") ? (
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon-sm"
                      aria-label={`Dismiss ${doc.filename}`}
                      onClick={() => handleDismiss(doc.document_id)}
                    >
                      <X className="size-3.5" aria-hidden="true" />
                    </Button>
                  ) : null}
                </div>
              </div>

              <ol
                aria-label={`Pipeline stages for ${doc.filename}`}
                className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px]"
              >
                {PIPELINE_STAGES.map((stage, idx) => {
                  const isCompleted = idx < stageIndex || (doc.status === "ready" && idx === 5);
                  const isCurrent = idx === stageIndex && doc.status !== "ready" && isActive;
                  return (
                    <li
                      key={stage.id}
                      className={cn(
                        "inline-flex items-center gap-1",
                        isCompleted
                          ? "text-status-high-fg font-medium"
                          : isCurrent
                            ? "text-foreground font-semibold"
                            : "text-muted-foreground",
                      )}
                    >
                      {isCompleted ? (
                        <CheckCircle2 className="size-3 shrink-0" aria-hidden="true" />
                      ) : isCurrent ? (
                        <Loader2 className="size-3 shrink-0 animate-spin" aria-hidden="true" />
                      ) : (
                        <span
                          aria-hidden="true"
                          className="bg-border-strong inline-block size-1.5 rounded-full"
                        />
                      )}
                      <span>{stage.label}</span>
                      {idx < PIPELINE_STAGES.length - 1 ? (
                        <span aria-hidden="true" className="text-border-strong pl-1">
                          →
                        </span>
                      ) : null}
                    </li>
                  );
                })}
              </ol>

              {pageEntries.length > 0 ? (
                <div className="flex flex-wrap items-center gap-1.5" aria-label="Page progress">
                  {visiblePages.map((page) => (
                    <span
                      key={page.page_number}
                      title={
                        page.error_message
                          ? `Page ${page.page_number}: ${page.error_message}`
                          : page.low_ocr_confidence
                            ? `Page ${page.page_number}: Low OCR confidence`
                            : `Page ${page.page_number}: ${page.status}`
                      }
                      className={cn(
                        "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium tabular-nums",
                        resolvePagePillClasses(page),
                      )}
                    >
                      {page.low_ocr_confidence ? (
                        <TriangleAlert className="size-2.5 shrink-0" aria-hidden="true" />
                      ) : null}
                      <span>p.{page.page_number}</span>
                    </span>
                  ))}
                  {remainingPageCount > 0 ? (
                    <span className="text-muted-foreground text-[11px] tabular-nums">
                      +{remainingPageCount} more pages
                    </span>
                  ) : null}
                </div>
              ) : null}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
