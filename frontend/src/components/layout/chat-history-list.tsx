"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Check,
  History,
  Loader2,
  MessageSquare,
  Pencil,
  Plus,
  RefreshCw,
  Trash2,
  X,
} from "lucide-react";
import { usePathname, useRouter } from "next/navigation";
import { useState, type KeyboardEvent } from "react";
import { toast } from "sonner";

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Skeleton } from "@/components/ui/skeleton";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import {
  createConversation,
  deleteConversation,
  listConversations,
  updateConversation,
  type ConversationListResponse,
  type ConversationResponse,
} from "@/lib/api/endpoints/chat";
import { ApiError } from "@/lib/api/errors";
import { queryKeys } from "@/lib/state/query-keys";
import { cn } from "@/lib/utils";

import { buildHrefWithWorkspace } from "./nav-items";
import { useWorkbenchShell } from "./workbench-context";

const MAX_CONVERSATION_TITLE_LEN = 200;

export interface ChatHistoryListProps {
  collapsed?: boolean;
  onNavigate?: () => void;
}

function getConversationErrorCopy(error: unknown, fallback: string): string {
  if (error instanceof ApiError) {
    return error.message;
  }
  return fallback;
}

export function ChatHistoryList({ collapsed = false, onNavigate }: ChatHistoryListProps) {
  const router = useRouter();
  const pathname = usePathname();
  const queryClient = useQueryClient();
  const { state, actions } = useWorkbenchShell();

  const workspaceId = state.activeWorkspaceId;
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameValue, setRenameValue] = useState("");
  const [renameError, setRenameError] = useState<string | null>(null);
  const [deletingConv, setDeletingConv] = useState<ConversationResponse | null>(null);

  const conversationsQueryKey = workspaceId ? queryKeys.chat.conversations(workspaceId) : null;

  const conversationsQuery = useQuery<ConversationListResponse>({
    queryKey: conversationsQueryKey ?? queryKeys.chat.all(),
    queryFn: ({ signal }) =>
      listConversations(workspaceId as string, { page: 1, page_size: 50 }, signal),
    enabled: Boolean(workspaceId) && !state.requiresReLogin && !state.isOffline,
    staleTime: 20_000,
  });

  const createMutation = useMutation({
    mutationFn: () => createConversation(workspaceId as string, { scope_mode: "all" }),
    onSuccess: (created) => {
      if (conversationsQueryKey) {
        void queryClient.invalidateQueries({ queryKey: conversationsQueryKey });
      }
      actions.selectConversation(created.id);
      onNavigate?.();
      if (pathname !== "/chat") {
        router.push(buildHrefWithWorkspace("/chat", workspaceId));
      }
    },
    onError: (error) => {
      toast.error(getConversationErrorCopy(error, "Could not start a new conversation."));
    },
  });

  const renameMutation = useMutation({
    mutationFn: ({ id, title }: { id: string; title: string }) => updateConversation(id, { title }),
    onSuccess: (updated) => {
      if (conversationsQueryKey) {
        queryClient.setQueryData<ConversationListResponse>(conversationsQueryKey, (prev) =>
          prev
            ? {
                ...prev,
                items: prev.items.map((item) => (item.id === updated.id ? updated : item)),
              }
            : prev,
        );
        void queryClient.invalidateQueries({ queryKey: conversationsQueryKey });
      }
      setRenamingId(null);
      setRenameValue("");
      setRenameError(null);
    },
    onError: (error) => {
      const msg = getConversationErrorCopy(error, "Could not rename conversation.");
      setRenameError(msg);
      if (error instanceof ApiError && error.code === "DEMO_READ_ONLY") {
        toast.error(msg);
      }
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (conversationId: string) => deleteConversation(conversationId),
    onSuccess: (_res, deletedId) => {
      if (conversationsQueryKey) {
        queryClient.setQueryData<ConversationListResponse>(conversationsQueryKey, (prev) =>
          prev
            ? {
                ...prev,
                items: prev.items.filter((item) => item.id !== deletedId),
                total: Math.max(0, prev.total - 1),
              }
            : prev,
        );
        queryClient.removeQueries({ queryKey: queryKeys.chat.messages(deletedId) });
        void queryClient.invalidateQueries({ queryKey: conversationsQueryKey });
      }
      if (state.activeConversationId === deletedId) {
        actions.selectConversation(null);
      }
      setDeletingConv(null);
      toast.success("Conversation deleted.");
    },
    onError: (error) => {
      toast.error(getConversationErrorCopy(error, "Could not delete conversation."));
    },
  });

  const startRename = (conversation: ConversationResponse) => {
    setRenamingId(conversation.id);
    setRenameValue(conversation.title);
    setRenameError(null);
  };

  const cancelRename = () => {
    setRenamingId(null);
    setRenameValue("");
    setRenameError(null);
  };

  const submitRename = (conversationId: string) => {
    const cleaned = renameValue.normalize("NFC").trim();
    if (!cleaned) {
      setRenameError("Title cannot be empty.");
      return;
    }
    if (cleaned.length > MAX_CONVERSATION_TITLE_LEN) {
      setRenameError(`Title must be at most ${MAX_CONVERSATION_TITLE_LEN} characters.`);
      return;
    }
    setRenameError(null);
    renameMutation.mutate({ id: conversationId, title: cleaned });
  };

  const handleRenameKeyDown = (event: KeyboardEvent<HTMLInputElement>, conversationId: string) => {
    if (event.key === "Enter") {
      event.preventDefault();
      submitRename(conversationId);
    } else if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      cancelRename();
    }
  };

  if (collapsed) {
    return (
      <div className="flex flex-col items-center gap-1 px-2">
        <Tooltip>
          <TooltipTrigger asChild>
            <button
              type="button"
              disabled={!workspaceId || createMutation.isPending}
              onClick={() => createMutation.mutate()}
              aria-label="New conversation"
              className="text-surface-rail-muted hover:bg-surface-rail-accent hover:text-surface-rail-foreground focus-visible:ring-ring flex size-9 cursor-pointer items-center justify-center rounded-lg transition-colors outline-none focus-visible:ring-2 disabled:opacity-50"
            >
              {createMutation.isPending ? (
                <Loader2 className="size-4 animate-spin" aria-hidden="true" />
              ) : (
                <Plus className="size-4" aria-hidden="true" />
              )}
            </button>
          </TooltipTrigger>
          <TooltipContent side="right" sideOffset={10}>
            New conversation
          </TooltipContent>
        </Tooltip>

        <Tooltip>
          <TooltipTrigger asChild>
            <button
              type="button"
              onClick={() => actions.setSidebarCollapsed(false)}
              aria-label="Expand sidebar to view chat history"
              className="text-surface-rail-muted hover:bg-surface-rail-accent hover:text-surface-rail-foreground focus-visible:ring-ring flex size-9 cursor-pointer items-center justify-center rounded-lg transition-colors outline-none focus-visible:ring-2"
            >
              <History className="size-4" aria-hidden="true" />
            </button>
          </TooltipTrigger>
          <TooltipContent side="right" sideOffset={10}>
            Chat history
          </TooltipContent>
        </Tooltip>
      </div>
    );
  }

  const isLoading =
    state.isWorkspacesLoading || (Boolean(workspaceId) && conversationsQuery.isPending);
  const items = conversationsQuery.data?.items ?? [];

  return (
    <section aria-label="Chat history" className="flex min-h-0 flex-1 flex-col">
      <div className="flex items-center justify-between px-3 pb-1.5">
        <h2 className="text-surface-rail-muted text-xs font-semibold tracking-normal">
          Conversations
        </h2>
        <button
          type="button"
          disabled={!workspaceId || createMutation.isPending}
          onClick={() => createMutation.mutate()}
          aria-label="New conversation"
          className="text-surface-rail-muted hover:bg-surface-rail-accent hover:text-surface-rail-foreground focus-visible:ring-ring inline-flex h-6 cursor-pointer items-center gap-1 rounded-md px-1.5 text-xs font-medium transition-colors outline-none focus-visible:ring-2 disabled:opacity-50"
        >
          {createMutation.isPending ? (
            <Loader2 className="size-3 animate-spin" aria-hidden="true" />
          ) : (
            <Plus className="size-3" aria-hidden="true" />
          )}
          <span>New</span>
        </button>
      </div>

      <ScrollArea className="min-h-0 flex-1 px-2">
        {isLoading ? (
          <div className="space-y-1.5 py-1" role="status" aria-label="Loading conversations">
            <Skeleton className="bg-surface-rail-accent/80 h-8 w-full rounded-lg" />
            <Skeleton className="bg-surface-rail-accent/70 h-8 w-[92%] rounded-lg" />
            <Skeleton className="bg-surface-rail-accent/60 h-8 w-[84%] rounded-lg" />
            <Skeleton className="bg-surface-rail-accent/50 h-8 w-[76%] rounded-lg" />
            <span className="sr-only">Loading conversations...</span>
          </div>
        ) : conversationsQuery.isError ? (
          <div
            role="alert"
            className="border-surface-rail-border bg-surface-rail-accent/40 mx-1 my-1 rounded-lg border p-3 text-center"
          >
            <p className="text-surface-rail-foreground text-xs leading-relaxed">
              {getConversationErrorCopy(conversationsQuery.error, "Could not load conversations.")}
            </p>
            <button
              type="button"
              onClick={() => void conversationsQuery.refetch()}
              className="border-surface-rail-border bg-surface-rail hover:bg-surface-rail-accent text-surface-rail-foreground focus-visible:ring-ring mt-2 inline-flex h-7 cursor-pointer items-center gap-1.5 rounded-md border px-2.5 text-xs font-medium transition-colors outline-none focus-visible:ring-2"
            >
              <RefreshCw className="size-3" aria-hidden="true" />
              Retry
            </button>
          </div>
        ) : items.length === 0 ? (
          <div className="px-2 py-6 text-center">
            <MessageSquare
              className="text-surface-rail-muted/75 mx-auto size-5"
              aria-hidden="true"
            />
            <p className="text-surface-rail-foreground mt-2 text-xs font-medium">
              No conversations yet
            </p>
            <p className="text-surface-rail-muted mt-0.5 text-xs leading-relaxed">
              Threads are auto-titled from your first prompt.
            </p>
          </div>
        ) : (
          <ul className="space-y-0.5 pb-2" role="list">
            {items.map((conv) => {
              const active = conv.id === state.activeConversationId;
              const isEditing = renamingId === conv.id;

              return (
                <li key={conv.id} className="group">
                  {isEditing ? (
                    <div className="space-y-1 px-1 py-1">
                      <div className="flex items-center gap-1">
                        <Input
                          autoFocus
                          value={renameValue}
                          onChange={(e) => {
                            setRenameValue(e.target.value);
                            if (renameError) {
                              setRenameError(null);
                            }
                          }}
                          onKeyDown={(e) => handleRenameKeyDown(e, conv.id)}
                          aria-label={`Rename conversation ${conv.title}`}
                          aria-invalid={Boolean(renameError)}
                          disabled={renameMutation.isPending}
                          className="bg-surface-rail text-surface-rail-foreground border-surface-rail-border placeholder:text-surface-rail-muted h-7 px-2 text-xs"
                        />
                        <button
                          type="button"
                          aria-label="Save conversation title"
                          disabled={renameMutation.isPending}
                          onClick={() => submitRename(conv.id)}
                          className="text-surface-rail-foreground hover:bg-surface-rail-accent focus-visible:ring-ring inline-flex size-7 shrink-0 cursor-pointer items-center justify-center rounded-md outline-none focus-visible:ring-2 disabled:opacity-50"
                        >
                          {renameMutation.isPending ? (
                            <Loader2 className="size-3 animate-spin" aria-hidden="true" />
                          ) : (
                            <Check className="size-3.5" aria-hidden="true" />
                          )}
                        </button>
                        <button
                          type="button"
                          aria-label="Cancel conversation rename"
                          disabled={renameMutation.isPending}
                          onClick={cancelRename}
                          className="text-surface-rail-muted hover:bg-surface-rail-accent hover:text-surface-rail-foreground focus-visible:ring-ring inline-flex size-7 shrink-0 cursor-pointer items-center justify-center rounded-md outline-none focus-visible:ring-2 disabled:opacity-50"
                        >
                          <X className="size-3.5" aria-hidden="true" />
                        </button>
                      </div>
                      {renameError ? (
                        <p role="alert" className="text-status-unresolved-fg px-1 text-xs">
                          {renameError}
                        </p>
                      ) : null}
                    </div>
                  ) : (
                    <div
                      className={cn(
                        "flex items-center gap-1 rounded-lg px-2 py-1.5 transition-colors duration-150 ease-[var(--ease-out-expo)]",
                        active
                          ? "bg-surface-rail-accent text-surface-rail-foreground"
                          : "text-surface-rail-muted hover:bg-surface-rail-accent/55 hover:text-surface-rail-foreground",
                      )}
                    >
                      <button
                        type="button"
                        onClick={() => {
                          actions.selectConversation(conv.id);
                          onNavigate?.();
                          if (pathname !== "/chat") {
                            router.push(buildHrefWithWorkspace("/chat", workspaceId));
                          }
                        }}
                        onDoubleClick={() => startRename(conv)}
                        className="focus-visible:ring-ring min-w-0 flex-1 cursor-pointer truncate rounded text-left text-xs leading-snug font-medium outline-none focus-visible:ring-2"
                        title={conv.title || "New conversation"}
                      >
                        {conv.title || "New conversation"}
                      </button>

                      <div
                        className={cn(
                          "flex shrink-0 items-center gap-0.5 transition-opacity",
                          active
                            ? "opacity-100"
                            : "opacity-0 group-focus-within:opacity-100 group-hover:opacity-100",
                        )}
                      >
                        <button
                          type="button"
                          aria-label={`Rename conversation ${conv.title}`}
                          onClick={() => startRename(conv)}
                          className="text-surface-rail-muted hover:text-surface-rail-foreground hover:bg-surface-rail focus-visible:ring-ring inline-flex size-6 cursor-pointer items-center justify-center rounded outline-none focus-visible:ring-2"
                        >
                          <Pencil className="size-3" aria-hidden="true" />
                        </button>
                        <button
                          type="button"
                          aria-label={`Delete conversation ${conv.title}`}
                          onClick={() => setDeletingConv(conv)}
                          className="text-surface-rail-muted hover:text-status-unresolved-fg hover:bg-surface-rail focus-visible:ring-ring inline-flex size-6 cursor-pointer items-center justify-center rounded outline-none focus-visible:ring-2"
                        >
                          <Trash2 className="size-3" aria-hidden="true" />
                        </button>
                      </div>
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </ScrollArea>

      <AlertDialog
        open={deletingConv !== null}
        onOpenChange={(open) => {
          if (!open && !deleteMutation.isPending) {
            setDeletingConv(null);
          }
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete conversation?</AlertDialogTitle>
            <AlertDialogDescription>
              This permanently removes{" "}
              <span className="text-foreground font-medium">
                {deletingConv?.title ?? "this conversation"}
              </span>{" "}
              and all messages, citations, and decision traces inside it.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={deleteMutation.isPending}>Cancel</AlertDialogCancel>
            <AlertDialogAction
              disabled={deleteMutation.isPending || !deletingConv}
              onClick={(event) => {
                event.preventDefault();
                if (deletingConv) {
                  deleteMutation.mutate(deletingConv.id);
                }
              }}
              className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
            >
              {deleteMutation.isPending ? (
                <Loader2 className="size-4 animate-spin" aria-hidden="true" />
              ) : null}
              Delete Conversation
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  );
}
