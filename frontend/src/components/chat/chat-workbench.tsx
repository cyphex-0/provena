"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { toast } from "sonner";

import { buildHrefWithWorkspace } from "@/components/layout/nav-items";
import { useWorkbenchShell } from "@/components/layout/workbench-context";
import {
  createConversation,
  listConversationMessages,
  streamChatQuery,
  stopMessage,
  updateConversation,
} from "@/lib/api/endpoints/chat";
import { getDemoOverview } from "@/lib/api/endpoints/demo";
import { listDocuments } from "@/lib/api/endpoints/documents";
import { ApiError, ERROR_COPY_MAP } from "@/lib/api/errors";
import { getFrontendEnv } from "@/lib/schemas/env";
import type { ChatStreamEvent } from "@/lib/schemas/sse";
import { queryKeys } from "@/lib/state/query-keys";
import { useUiStore } from "@/lib/state/ui-store";

import { EmptyWorkspaceCard, RateLimitBanner, ReindexRequiredBanner } from "./chat-banners";
import {
  Composer,
  DEFAULT_DEMO_MAX_PROMPT_CHARS,
  DEFAULT_WORKSPACE_MAX_PROMPT_CHARS,
} from "./composer";
import { ExportModal } from "./export-modal";
import { MessageStream } from "./message-stream";
import { ScopeSelector } from "./scope-selector";
import {
  DEFAULT_CHAT_SCOPE,
  SEARCHABLE_DOC_STATUSES,
  fromMessageItem,
  isRateLimitErrorCode,
  normalizeConflictSummary,
  type ChatMessageEntry,
  type ChatScopeSelection,
  type CitationItem,
  type RateLimitBannerState,
  type RightInspectorSlotProps,
} from "./types";

export interface ChatWorkbenchProps {
  /** Override ceiling for Demo workspaces (defaults to backend `DEMO_MAX_PROMPT_CHARS` = 1500). */
  demoMaxPromptChars?: number;
  /** Override ceiling for personal workspaces (defaults to backend `USER_DEFAULT_MIN_PROMPT_CHARS` = 8000). */
  workspaceMaxPromptChars?: number;
  /** Optional Cloudflare Turnstile site key override (defaults to `NEXT_PUBLIC_TURNSTILE_SITE_KEY`). */
  turnstileSiteKey?: string;
  /**
   * Clean responsive slot hook for `P25`'s Right Dual-Tab Inspector Pane
   * (Source Inspector + Decision Trace).
   */
  renderInspector?: (props: RightInspectorSlotProps) => ReactNode;
}

function makeLocalId(prefix: string): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `${prefix}-${crypto.randomUUID()}`;
  }
  return `${prefix}-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function toCitationItemFromEvent(
  event: Extract<ChatStreamEvent, { event: "citation" }>["data"],
): CitationItem {
  return {
    citation_key: event.citation_key,
    document_id: event.document_id,
    document_filename: event.document_filename,
    primary_page: event.primary_page,
    page_numbers: event.page_numbers,
    section_heading: event.section_heading,
    excerpt: event.excerpt,
    low_ocr_confidence: event.low_ocr_confidence,
  };
}

export function ChatWorkbench({
  demoMaxPromptChars = DEFAULT_DEMO_MAX_PROMPT_CHARS,
  workspaceMaxPromptChars = DEFAULT_WORKSPACE_MAX_PROMPT_CHARS,
  turnstileSiteKey,
  renderInspector,
}: ChatWorkbenchProps) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const queryClient = useQueryClient();
  const { state: shellState, actions: shellActions, meta: shellMeta } = useWorkbenchShell();

  const workspace = shellState.activeWorkspace;
  const workspaceId = shellState.activeWorkspaceId;
  const activeConversationId = shellState.activeConversationId;
  const isDemo = shellMeta.isDemoActive;
  const turnstileMode = shellState.me?.turnstile_mode ?? getFrontendEnv().turnstileMode;

  const inspectorOpen = useUiStore((s) => s.inspectorOpen);
  const inspectorTab = useUiStore((s) => s.inspectorTab);
  const activeCitation = useUiStore((s) => s.activeCitation);
  const activeTraceMessageId = useUiStore((s) => s.activeTraceMessageId);
  const streamingTraceMessageId = useUiStore((s) => s.streamingTraceMessageId);
  const streamingTraceSteps = useUiStore((s) => s.streamingTraceSteps);
  const isTraceStreaming = useUiStore((s) => s.isTraceStreaming);
  const closeInspector = useUiStore((s) => s.closeInspector);
  const setInspectorTab = useUiStore((s) => s.setInspectorTab);
  const turnstile = useUiStore((s) => s.turnstile);
  const setTurnstileToken = useUiStore((s) => s.setTurnstileToken);
  const setTurnstileError = useUiStore((s) => s.setTurnstileError);

  const [scope, setScope] = useState<ChatScopeSelection>(DEFAULT_CHAT_SCOPE);
  const [localMessages, setLocalMessages] = useState<ChatMessageEntry[]>([]);
  const [isStreaming, setIsStreaming] = useState(false);
  const [rateLimitBanner, setRateLimitBanner] = useState<RateLimitBannerState | null>(null);
  const [reindexTriggered, setReindexTriggered] = useState(false);
  const [turnstileResetKey, setTurnstileResetKey] = useState(0);
  const [exportTarget, setExportTarget] = useState<{
    open: boolean;
    messageId: string | null;
  }>({ open: false, messageId: null });
  const [selfCreatedConvId, setSelfCreatedConvId] = useState<string | null>(null);

  const abortControllerRef = useRef<AbortController | null>(null);
  const activeStreamingServerMsgIdRef = useRef<string | null>(null);
  const activeStreamingLocalIdRef = useRef<string | null>(null);
  const selfCreatedConvIdRef = useRef<string | null>(null);
  const prevWorkspaceIdRef = useRef<string | null>(workspaceId);
  const prevConversationIdRef = useRef<string | null>(activeConversationId);
  const handledStarterRef = useRef<string | null>(null);
  const isMountedRef = useRef(true);

  const documentsQuery = useQuery({
    queryKey: workspaceId
      ? queryKeys.documents.list(workspaceId, { scope: "chat" })
      : queryKeys.documents.all(),
    queryFn: ({ signal }) =>
      listDocuments(workspaceId as string, { page: 1, page_size: 100 }, signal),
    enabled: Boolean(workspaceId) && !shellState.requiresReLogin && !shellState.isOffline,
    staleTime: 20_000,
  });

  const allDocuments = useMemo(
    () => documentsQuery.data?.items ?? [],
    [documentsQuery.data?.items],
  );
  const searchableDocuments = useMemo(
    () => allDocuments.filter((doc) => SEARCHABLE_DOC_STATUSES.has(doc.status)),
    [allDocuments],
  );

  const messagesQuery = useQuery({
    queryKey: activeConversationId
      ? queryKeys.chat.messages(activeConversationId, { page: 1, page_size: 50 })
      : queryKeys.chat.all(),
    queryFn: ({ signal }) =>
      listConversationMessages(activeConversationId as string, { page: 1, page_size: 50 }, signal),
    enabled:
      Boolean(activeConversationId) &&
      activeConversationId !== selfCreatedConvId &&
      !shellState.requiresReLogin &&
      !shellState.isOffline,
    staleTime: 15_000,
  });

  const persistedMessages = useMemo(
    () => (messagesQuery.data?.items ?? []).map(fromMessageItem),
    [messagesQuery.data?.items],
  );

  const mergedMessages = useMemo(() => {
    if (localMessages.length === 0) {
      return persistedMessages;
    }
    const persistedIds = new Set(persistedMessages.map((m) => m.id));
    const extras = localMessages.filter(
      (msg) =>
        !persistedIds.has(msg.id) &&
        (!msg.serverMessageId || !persistedIds.has(msg.serverMessageId)),
    );
    return [...persistedMessages, ...extras];
  }, [localMessages, persistedMessages]);

  const abortActiveStream = useCallback(() => {
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
    }
    activeStreamingServerMsgIdRef.current = null;
    activeStreamingLocalIdRef.current = null;
  }, []);

  // Abort cleanly on unmount.
  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
      abortActiveStream();
      useUiStore.getState().setTraceStreaming(false);
    };
  }, [abortActiveStream]);

  // Refinement #1: Clean stream & trace teardown on external workspace/thread switch.
  // Never self-abort when lazy conversation creation switches `null` -> `selfCreatedConvIdRef`.
  useEffect(() => {
    const wsChanged = prevWorkspaceIdRef.current !== workspaceId;
    const convChanged = prevConversationIdRef.current !== activeConversationId;
    prevWorkspaceIdRef.current = workspaceId;
    prevConversationIdRef.current = activeConversationId;

    if (!wsChanged && !convChanged) {
      return;
    }

    if (
      !wsChanged &&
      activeConversationId &&
      activeConversationId === selfCreatedConvIdRef.current
    ) {
      return;
    }

    abortActiveStream();
    selfCreatedConvIdRef.current = null;
    useUiStore.getState().clearStreamingTrace();

    // Defer UI reset slightly so React 19 `react-hooks/set-state-in-effect` stays clean.
    const resetTimer = window.setTimeout(() => {
      if (!isMountedRef.current) {
        return;
      }
      setIsStreaming(false);
      setLocalMessages([]);
      setRateLimitBanner(null);
      setSelfCreatedConvId(null);
      if (wsChanged) {
        setScope(DEFAULT_CHAT_SCOPE);
        setReindexTriggered(false);
        useUiStore.getState().clearTurnstile();
      }
    }, 0);
    return () => {
      window.clearTimeout(resetTimer);
    };
  }, [abortActiveStream, activeConversationId, workspaceId]);

  const handleChatApiError = useCallback(
    (error: ApiError, assistantLocalId: string, partialSaved: boolean) => {
      if (isRateLimitErrorCode(error.code)) {
        const waitSeconds =
          error.retryAfterSeconds !== null && error.retryAfterSeconds > 0
            ? error.retryAfterSeconds
            : 60;
        setRateLimitBanner({
          code: error.code,
          message: ERROR_COPY_MAP[error.code].userMessage,
          retryAfterSeconds: waitSeconds,
          expiresAtMs: Date.now() + waitSeconds * 1000,
        });
      } else if (error.code === "REINDEX_REQUIRED") {
        setReindexTriggered(true);
      } else if (error.code === "TURNSTILE_REQUIRED" || error.code === "TURNSTILE_FAILED") {
        useUiStore.getState().requireTurnstile();
        setTurnstileResetKey((prev) => prev + 1);
        if (error.code === "TURNSTILE_FAILED") {
          useUiStore.getState().setTurnstileError(error.message);
        }
      }

      setLocalMessages((prev) =>
        prev.map((msg) =>
          msg.id === assistantLocalId
            ? {
                ...msg,
                status: "error",
                liveStatus: null,
                errorCode: error.code,
                errorMessage: partialSaved
                  ? `${error.message} Partial response was saved.`
                  : error.message,
              }
            : msg,
        ),
      );
    },
    [],
  );

  const sendQuery = useCallback(
    async (params: {
      prompt: string;
      starterPromptId?: string | null;
      overrideConversationId?: string | null;
    }) => {
      if (!workspaceId || searchableDocuments.length === 0) {
        return;
      }

      abortActiveStream();
      useUiStore.getState().clearStreamingTrace();
      useUiStore.getState().setTraceStreaming(true);
      setRateLimitBanner(null);

      const usedTurnstileToken =
        isDemo && !params.starterPromptId ? useUiStore.getState().turnstile.token : null;

      let convId = params.overrideConversationId ?? activeConversationId;
      const userLocalId = makeLocalId("user");
      const assistantLocalId = makeLocalId("assistant");
      const nowIso = new Date().toISOString();

      const userEntry: ChatMessageEntry = {
        id: userLocalId,
        serverMessageId: null,
        role: "user",
        contentMarkdown: params.prompt,
        status: "complete",
        confidence: null,
        crossCheckedDocCount: 0,
        conflictStatus: "none",
        conflictSummary: null,
        abstained: false,
        isCachedDemo: false,
        pipelineMode: "provena",
        providerId: null,
        modelId: null,
        latencyMs: null,
        inputTokens: 0,
        outputTokens: 0,
        estimatedCostUsd: null,
        citations: [],
        traceStepCount: 0,
        errorCode: null,
        errorMessage: null,
        createdAt: nowIso,
        liveStatus: null,
      };

      const assistantEntry: ChatMessageEntry = {
        id: assistantLocalId,
        serverMessageId: null,
        role: "assistant",
        contentMarkdown: "",
        status: "streaming",
        confidence: null,
        crossCheckedDocCount: 0,
        conflictStatus: "none",
        conflictSummary: null,
        abstained: false,
        isCachedDemo: Boolean(params.starterPromptId),
        pipelineMode: "provena",
        providerId: null,
        modelId: null,
        latencyMs: null,
        inputTokens: 0,
        outputTokens: 0,
        estimatedCostUsd: null,
        citations: [],
        traceStepCount: 0,
        errorCode: null,
        errorMessage: null,
        createdAt: nowIso,
        liveStatus: null,
      };

      const controller = new AbortController();
      abortControllerRef.current = controller;
      activeStreamingServerMsgIdRef.current = null;
      activeStreamingLocalIdRef.current = assistantLocalId;

      setLocalMessages((prev) => [...prev, userEntry, assistantEntry]);
      setIsStreaming(true);

      try {
        if (!convId) {
          const created = await createConversation(
            workspaceId,
            {
              scope_mode: scope.mode,
              scope_document_ids: scope.mode === "documents" ? scope.documentIds : [],
              scope_tags: scope.mode === "tags" ? scope.tags : [],
            },
            controller.signal,
          );
          if (controller.signal.aborted || !isMountedRef.current) {
            return;
          }
          convId = created.id;
          selfCreatedConvIdRef.current = created.id;
          setSelfCreatedConvId(created.id);
          shellActions.selectConversation(created.id);
          void queryClient.invalidateQueries({
            queryKey: queryKeys.chat.conversations(workspaceId),
          });
        }

        // Single-use Turnstile token cleared immediately upon dispatch.
        if (usedTurnstileToken) {
          useUiStore.getState().setTurnstileToken(null);
        }

        await streamChatQuery(
          convId,
          {
            prompt: params.prompt,
            scope_mode: scope.mode,
            scope_document_ids: scope.mode === "documents" ? scope.documentIds : null,
            scope_tags: scope.mode === "tags" ? scope.tags : null,
            starter_prompt_id: params.starterPromptId ?? null,
            turnstile_token: usedTurnstileToken,
            pipeline_mode: "provena",
          },
          {
            signal: controller.signal,
            onEvent: (event) => {
              if (controller.signal.aborted || !isMountedRef.current) {
                return;
              }
              switch (event.event) {
                case "meta": {
                  activeStreamingServerMsgIdRef.current = event.data.message_id;
                  useUiStore.getState().setStreamingTraceMessageId(event.data.message_id);
                  setLocalMessages((prev) =>
                    prev.map((msg) =>
                      msg.id === assistantLocalId
                        ? {
                            ...msg,
                            serverMessageId: event.data.message_id,
                            pipelineMode: event.data.pipeline_mode,
                            isCachedDemo: event.data.is_cached_demo,
                          }
                        : msg,
                    ),
                  );
                  if (event.data.auto_title) {
                    void queryClient.invalidateQueries({
                      queryKey: queryKeys.chat.conversations(workspaceId),
                    });
                  }
                  break;
                }
                case "status": {
                  setLocalMessages((prev) =>
                    prev.map((msg) =>
                      msg.id === assistantLocalId ? { ...msg, liveStatus: event.data } : msg,
                    ),
                  );
                  break;
                }
                case "trace_step": {
                  useUiStore.getState().appendStreamingTraceStep(event.data);
                  setLocalMessages((prev) =>
                    prev.map((msg) =>
                      msg.id === assistantLocalId
                        ? { ...msg, traceStepCount: msg.traceStepCount + 1 }
                        : msg,
                    ),
                  );
                  break;
                }
                case "citation": {
                  const incoming = toCitationItemFromEvent(event.data);
                  setLocalMessages((prev) =>
                    prev.map((msg) => {
                      if (msg.id !== assistantLocalId) {
                        return msg;
                      }
                      const next = msg.citations.filter(
                        (c) => c.citation_key !== incoming.citation_key,
                      );
                      next.push(incoming);
                      return { ...msg, citations: next };
                    }),
                  );
                  break;
                }
                case "token": {
                  setLocalMessages((prev) =>
                    prev.map((msg) =>
                      msg.id === assistantLocalId
                        ? { ...msg, contentMarkdown: msg.contentMarkdown + event.data.delta }
                        : msg,
                    ),
                  );
                  break;
                }
                case "failover_toast": {
                  toast.info(event.data.message, {
                    description: `Switched from ${event.data.from_provider} to ${event.data.to_provider}`,
                  });
                  break;
                }
                case "done": {
                  const finalCitations = event.data.citations.map(toCitationItemFromEvent);
                  useUiStore.getState().setTraceStreaming(false);
                  setLocalMessages((prev) =>
                    prev.map((msg) =>
                      msg.id === assistantLocalId
                        ? {
                            ...msg,
                            serverMessageId: event.data.message_id,
                            status: "complete",
                            liveStatus: null,
                            confidence: event.data.confidence,
                            crossCheckedDocCount: event.data.cross_checked_doc_count,
                            conflictStatus: event.data.conflict_status,
                            conflictSummary: normalizeConflictSummary(event.data.conflict_summary),
                            abstained: event.data.abstained,
                            providerId: event.data.provider_id,
                            modelId: event.data.model_id,
                            latencyMs: event.data.latency_ms,
                            inputTokens: event.data.input_tokens,
                            outputTokens: event.data.output_tokens,
                            estimatedCostUsd: event.data.estimated_cost_usd,
                            citations: finalCitations,
                            isCachedDemo: event.data.is_cached_demo,
                          }
                        : msg,
                    ),
                  );
                  void queryClient.invalidateQueries({
                    queryKey: queryKeys.chat.conversations(workspaceId),
                  });
                  break;
                }
              }
            },
            onError: (apiErr, details) => {
              if (controller.signal.aborted || !isMountedRef.current) {
                return;
              }
              useUiStore.getState().setTraceStreaming(false);
              handleChatApiError(apiErr, assistantLocalId, details.partialSaved);
            },
          },
        );
      } catch (error) {
        if (controller.signal.aborted || !isMountedRef.current) {
          return;
        }
        useUiStore.getState().setTraceStreaming(false);
        if (error instanceof ApiError) {
          handleChatApiError(error, assistantLocalId, false);
        } else {
          setLocalMessages((prev) =>
            prev.map((msg) =>
              msg.id === assistantLocalId
                ? {
                    ...msg,
                    status: "error",
                    liveStatus: null,
                    errorMessage: "Connection interrupted while generating the answer. Try again.",
                  }
                : msg,
            ),
          );
        }
      } finally {
        if (abortControllerRef.current === controller) {
          abortControllerRef.current = null;
          activeStreamingServerMsgIdRef.current = null;
          activeStreamingLocalIdRef.current = null;
          if (isMountedRef.current) {
            setIsStreaming(false);
            useUiStore.getState().setTraceStreaming(false);
          }
        }
      }
    },
    [
      abortActiveStream,
      activeConversationId,
      handleChatApiError,
      isDemo,
      queryClient,
      scope,
      searchableDocuments.length,
      shellActions,
      workspaceId,
    ],
  );

  // Refinement #2: Pre-`meta` Stop Generation guard.
  const handleStop = useCallback(() => {
    const serverMsgId = activeStreamingServerMsgIdRef.current;
    const localId = activeStreamingLocalIdRef.current;

    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
    }
    activeStreamingServerMsgIdRef.current = null;
    activeStreamingLocalIdRef.current = null;

    setIsStreaming(false);
    useUiStore.getState().setTraceStreaming(false);

    if (localId) {
      setLocalMessages((prev) =>
        prev.map((msg) =>
          msg.id === localId && msg.status === "streaming"
            ? { ...msg, status: "stopped", liveStatus: null }
            : msg,
        ),
      );
    }

    if (serverMsgId) {
      void stopMessage(serverMsgId).catch(() => {});
    }
  }, []);

  const handleScopeChange = useCallback(
    (nextScope: ChatScopeSelection) => {
      setScope(nextScope);
      if (activeConversationId) {
        void updateConversation(activeConversationId, {
          scope_mode: nextScope.mode,
          scope_document_ids: nextScope.mode === "documents" ? nextScope.documentIds : [],
          scope_tags: nextScope.mode === "tags" ? nextScope.tags : [],
        })
          .then(() => {
            if (workspaceId) {
              void queryClient.invalidateQueries({
                queryKey: queryKeys.chat.conversations(workspaceId),
              });
            }
          })
          .catch(() => {});
      }
    },
    [activeConversationId, queryClient, workspaceId],
  );

  // Dual starter-prompt handoff from Screen 1 (`P23`).
  const starterParam = searchParams.get("starter");
  useEffect(() => {
    if (!starterParam || !workspaceId || documentsQuery.isPending) {
      return;
    }
    // Empty workspace guard: never create a conversation or fire AI requests.
    if (searchableDocuments.length === 0) {
      return;
    }
    if (handledStarterRef.current === starterParam) {
      return;
    }
    handledStarterRef.current = starterParam;

    const cleanHref = buildHrefWithWorkspace("/chat", workspaceId);
    let cancelled = false;

    const runStarter = async () => {
      const consumed = useUiStore.getState().consumePendingStarterPrompt();
      let promptText: string | null = null;
      if (
        consumed &&
        consumed.starterId === starterParam &&
        (!consumed.workspaceId || consumed.workspaceId === workspaceId)
      ) {
        promptText = consumed.promptText;
      } else {
        try {
          const demo = await queryClient.fetchQuery({
            queryKey: queryKeys.demo.overview(),
            queryFn: ({ signal }) => getDemoOverview(signal),
            staleTime: 30_000,
          });
          const match = demo.starter_prompts.find((item) => item.id === starterParam);
          promptText = match?.prompt ?? null;
        } catch {
          promptText = null;
        }
      }

      if (cancelled || !isMountedRef.current) {
        return;
      }
      router.replace(cleanHref);
      if (promptText) {
        void sendQuery({ prompt: promptText, starterPromptId: starterParam });
      }
    };

    void runStarter();

    return () => {
      cancelled = true;
    };
  }, [
    documentsQuery.isPending,
    queryClient,
    router,
    searchableDocuments.length,
    sendQuery,
    starterParam,
    workspaceId,
  ]);

  const showEmptyWorkspace =
    Boolean(workspaceId) &&
    !documentsQuery.isPending &&
    !documentsQuery.isError &&
    searchableDocuments.length === 0;
  const showReindexBanner = Boolean(workspace?.reindex_required || reindexTriggered);

  const inspectorProps: RightInspectorSlotProps = {
    open: inspectorOpen,
    tab: inspectorTab,
    activeCitation,
    activeTraceMessageId,
    streamingTraceMessageId,
    streamingTraceSteps,
    isTraceStreaming,
    workspaceId,
    onClose: closeInspector,
    onTabChange: setInspectorTab,
  };

  return (
    <div className="flex h-full min-h-0 w-full overflow-hidden">
      <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
        <div className="border-border bg-background shrink-0 border-b px-4 py-2.5 sm:px-6">
          <div className="mx-auto max-w-4xl">
            <ScopeSelector
              workspaceName={workspace?.name ?? "Chat Workbench"}
              documents={allDocuments}
              scope={scope}
              isLoading={
                shellState.isWorkspacesLoading || (Boolean(workspaceId) && documentsQuery.isPending)
              }
              onChange={handleScopeChange}
            />
          </div>
        </div>

        {showReindexBanner ? <ReindexRequiredBanner workspaceId={workspaceId} /> : null}
        {rateLimitBanner ? (
          <RateLimitBanner
            key={rateLimitBanner.expiresAtMs}
            banner={rateLimitBanner}
            workspaceId={workspaceId}
            onDismiss={() => setRateLimitBanner(null)}
          />
        ) : null}

        {showEmptyWorkspace && workspaceId ? (
          <EmptyWorkspaceCard workspaceId={workspaceId} totalDocumentCount={allDocuments.length} />
        ) : (
          <MessageStream
            messages={mergedMessages}
            isLoading={
              Boolean(activeConversationId) &&
              activeConversationId !== selfCreatedConvId &&
              messagesQuery.isPending &&
              !isStreaming
            }
            isError={Boolean(activeConversationId) && messagesQuery.isError && !isStreaming}
            errorMessage={
              messagesQuery.error instanceof ApiError ? messagesQuery.error.message : null
            }
            searchableDocCount={searchableDocuments.length}
            isStreaming={isStreaming}
            onRetry={() => void messagesQuery.refetch()}
            onExportMessage={(msgId) => setExportTarget({ open: true, messageId: msgId })}
          />
        )}

        <Composer
          isDemo={isDemo}
          maxPromptChars={isDemo ? demoMaxPromptChars : workspaceMaxPromptChars}
          isStreaming={isStreaming}
          disabled={
            !workspaceId ||
            showEmptyWorkspace ||
            shellState.isWorkspacesLoading ||
            documentsQuery.isPending
          }
          turnstileMode={turnstileMode}
          turnstileSiteKey={turnstileSiteKey}
          turnstileRequired={turnstile.required}
          turnstileToken={turnstile.token}
          turnstileError={turnstile.error}
          turnstileResetKey={turnstileResetKey}
          onTurnstileToken={setTurnstileToken}
          onTurnstileError={setTurnstileError}
          onSend={(prompt) => void sendQuery({ prompt })}
          onStop={handleStop}
        />
      </div>

      {renderInspector ? renderInspector(inspectorProps) : null}

      <ExportModal
        key={`${exportTarget.open}-${exportTarget.messageId ?? "conv"}`}
        open={exportTarget.open}
        onOpenChange={(open) => setExportTarget((prev) => ({ ...prev, open }))}
        conversationId={activeConversationId}
        messageId={exportTarget.messageId}
      />
    </div>
  );
}
