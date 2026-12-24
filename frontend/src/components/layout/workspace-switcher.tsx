"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  Check,
  ChevronsUpDown,
  FolderGit2,
  Loader2,
  Lock,
  Pencil,
  Plus,
  RefreshCw,
  Trash2,
  X,
} from "lucide-react";
import { useState, type FormEvent, type KeyboardEvent } from "react";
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
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import {
  createWorkspace,
  deleteWorkspace,
  updateWorkspace,
  type WorkspaceSummary,
} from "@/lib/api/endpoints/workspaces";
import { ApiError } from "@/lib/api/errors";
import { WorkspaceCreateSchema, WorkspaceUpdateSchema } from "@/lib/schemas/workspace";
import { queryKeys } from "@/lib/state/query-keys";
import { cn } from "@/lib/utils";

import { formatDocCount } from "./nav-items";
import { useWorkbenchShell } from "./workbench-context";

export interface WorkspaceSwitcherProps {
  collapsed?: boolean;
  onWorkspaceSelected?: () => void;
}

function getWorkspaceErrorCopy(error: unknown, fallback: string): string {
  if (error instanceof ApiError) {
    return error.message;
  }
  return fallback;
}

export function WorkspaceSwitcher({
  collapsed = false,
  onWorkspaceSelected,
}: WorkspaceSwitcherProps) {
  const queryClient = useQueryClient();
  const { state, actions } = useWorkbenchShell();

  const [popoverOpen, setPopoverOpen] = useState(false);
  const [newDialogOpen, setNewDialogOpen] = useState(false);
  const [newName, setNewName] = useState("");
  const [newDescription, setNewDescription] = useState("");
  const [newFormError, setNewFormError] = useState<string | null>(null);

  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameValue, setRenameValue] = useState("");
  const [renameError, setRenameError] = useState<string | null>(null);

  const [deletingWorkspace, setDeletingWorkspace] = useState<WorkspaceSummary | null>(null);

  const createMutation = useMutation({
    mutationFn: (payload: { name: string; description: string | null }) => createWorkspace(payload),
    onSuccess: (created) => {
      queryClient.setQueryData<{ items: WorkspaceSummary[] }>(
        queryKeys.workspaces.list(),
        (prev) => ({
          items: prev ? [...prev.items, created] : [created],
        }),
      );
      void queryClient.invalidateQueries({ queryKey: queryKeys.workspaces.list() });
      actions.selectWorkspace(created.id);
      setNewDialogOpen(false);
      setNewName("");
      setNewDescription("");
      setNewFormError(null);
      setPopoverOpen(false);
      onWorkspaceSelected?.();
      toast.success(`Created workspace "${created.name}".`);
    },
    onError: (error) => {
      setNewFormError(getWorkspaceErrorCopy(error, "Could not create workspace. Please retry."));
    },
  });

  const renameMutation = useMutation({
    mutationFn: ({ id, name }: { id: string; name: string }) => updateWorkspace(id, { name }),
    onSuccess: (updated) => {
      queryClient.setQueryData<{ items: WorkspaceSummary[] }>(
        queryKeys.workspaces.list(),
        (prev) => ({
          items: prev ? prev.items.map((ws) => (ws.id === updated.id ? updated : ws)) : [updated],
        }),
      );
      void queryClient.invalidateQueries({ queryKey: queryKeys.workspaces.list() });
      setRenamingId(null);
      setRenameValue("");
      setRenameError(null);
      toast.success(`Renamed workspace to "${updated.name}".`);
    },
    onError: (error) => {
      setRenameError(getWorkspaceErrorCopy(error, "Could not rename workspace. Please retry."));
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (workspaceId: string) => deleteWorkspace(workspaceId),
    onSuccess: (_res, workspaceId) => {
      const removedName = deletingWorkspace?.name ?? "Workspace";
      setDeletingWorkspace(null);
      actions.handleWorkspaceDeleted(workspaceId);
      toast.success(`Deleted "${removedName}".`);
    },
    onError: (error) => {
      toast.error(getWorkspaceErrorCopy(error, "Could not delete workspace. Please retry."));
    },
  });

  const startRename = (workspace: WorkspaceSummary) => {
    setRenamingId(workspace.id);
    setRenameValue(workspace.name);
    setRenameError(null);
  };

  const cancelRename = () => {
    setRenamingId(null);
    setRenameValue("");
    setRenameError(null);
  };

  const submitRename = (workspaceId: string) => {
    const parsed = WorkspaceUpdateSchema.safeParse({ name: renameValue });
    if (!parsed.success) {
      setRenameError(parsed.error.issues[0]?.message ?? "Enter a valid workspace name.");
      return;
    }
    const cleanName = parsed.data.name;
    if (!cleanName) {
      setRenameError("Workspace name must be 1–120 characters.");
      return;
    }
    setRenameError(null);
    renameMutation.mutate({ id: workspaceId, name: cleanName });
  };

  const handleRenameKeyDown = (event: KeyboardEvent<HTMLInputElement>, workspaceId: string) => {
    if (event.key === "Enter") {
      event.preventDefault();
      submitRename(workspaceId);
    } else if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      cancelRename();
    }
  };

  const handleCreateSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const parsed = WorkspaceCreateSchema.safeParse({
      name: newName,
      description: newDescription.trim() ? newDescription : null,
    });
    if (!parsed.success) {
      setNewFormError(parsed.error.issues[0]?.message ?? "Enter a valid workspace name.");
      return;
    }
    setNewFormError(null);
    createMutation.mutate({
      name: parsed.data.name,
      description: parsed.data.description ?? null,
    });
  };

  const openNewWorkspaceDialog = () => {
    setPopoverOpen(false);
    setNewName("");
    setNewDescription("");
    setNewFormError(null);
    setNewDialogOpen(true);
  };

  const openDeleteDialog = (workspace: WorkspaceSummary) => {
    setPopoverOpen(false);
    setDeletingWorkspace(workspace);
  };

  const handlePopoverOpenChange = (open: boolean) => {
    setPopoverOpen(open);
    if (!open) {
      cancelRename();
    }
  };

  const active = state.activeWorkspace;

  if (state.isWorkspacesLoading) {
    return (
      <div className="px-2">
        {collapsed ? (
          <Skeleton className="bg-surface-rail-accent/80 mx-auto size-9 rounded-lg" />
        ) : (
          <Skeleton className="bg-surface-rail-accent/80 h-14 w-full rounded-lg" />
        )}
      </div>
    );
  }

  const triggerButton = (
    <button
      type="button"
      aria-label={
        active
          ? `Switch workspace, current: ${active.name} (${formatDocCount(active.document_count)})`
          : "Switch workspace"
      }
      className={cn(
        "border-surface-rail-border bg-surface-rail-accent/55 hover:bg-surface-rail-accent text-surface-rail-foreground focus-visible:ring-ring flex w-full cursor-pointer items-center rounded-lg border transition-colors duration-150 ease-[var(--ease-out-expo)] outline-none focus-visible:ring-2",
        collapsed
          ? "h-9 justify-center px-0"
          : "min-h-13 justify-between gap-2 px-2.5 py-2 text-left",
      )}
    >
      {collapsed ? (
        <FolderGit2 className="size-4 shrink-0" aria-hidden="true" />
      ) : (
        <>
          <div className="min-w-0 flex-1">
            <div className="truncate text-sm leading-snug font-medium">
              {active ? active.name : "Select workspace"}
            </div>
            <div className="text-surface-rail-muted mt-0.5 flex flex-wrap items-center gap-1.5 text-xs">
              {active ? (
                <span className="tabular-nums">{formatDocCount(active.document_count)}</span>
              ) : (
                <span>{state.isWorkspacesError ? "Unavailable" : "No workspace"}</span>
              )}
              {active?.is_demo ? (
                <span className="border-surface-rail-border bg-surface-rail text-surface-rail-foreground inline-flex items-center gap-1 rounded-full border px-1.5 py-px text-[11px] leading-tight font-medium">
                  <Lock className="size-2.5 shrink-0" aria-hidden="true" />
                  Read-Only Sample
                </span>
              ) : null}
            </div>
          </div>
          <ChevronsUpDown className="text-surface-rail-muted size-4 shrink-0" aria-hidden="true" />
        </>
      )}
    </button>
  );

  return (
    <div className="px-2">
      <Popover open={popoverOpen} onOpenChange={handlePopoverOpenChange}>
        {collapsed ? (
          <Tooltip>
            <TooltipTrigger asChild>
              <PopoverTrigger asChild>{triggerButton}</PopoverTrigger>
            </TooltipTrigger>
            <TooltipContent side="right" sideOffset={10}>
              {active
                ? `${active.name} · ${formatDocCount(active.document_count)}`
                : "Switch workspace"}
            </TooltipContent>
          </Tooltip>
        ) : (
          <PopoverTrigger asChild>{triggerButton}</PopoverTrigger>
        )}

        <PopoverContent
          align="start"
          side={collapsed ? "right" : "bottom"}
          sideOffset={8}
          className="w-80 p-2"
          aria-label="Workspaces"
          onEscapeKeyDown={(event) => {
            if (renamingId !== null) {
              event.preventDefault();
              cancelRename();
            }
          }}
        >
          <div className="flex items-center justify-between px-2 py-1.5">
            <span className="text-muted-foreground text-xs font-semibold">Workspaces</span>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              onClick={openNewWorkspaceDialog}
              className="h-7 px-2 text-xs"
            >
              <Plus className="size-3.5" aria-hidden="true" />
              New Workspace
            </Button>
          </div>

          {state.isWorkspacesError ? (
            <div className="px-2 py-3 text-center">
              <p className="text-muted-foreground text-xs">
                {getWorkspaceErrorCopy(
                  state.workspacesError,
                  "Could not load workspaces. Check your connection and retry.",
                )}
              </p>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={actions.refetchWorkspaces}
                className="mt-2 h-7 px-2.5 text-xs"
              >
                <RefreshCw className="size-3" aria-hidden="true" />
                Retry
              </Button>
            </div>
          ) : state.workspaces.length === 0 ? (
            <p className="text-muted-foreground px-2 py-4 text-center text-xs">
              No workspaces available yet. Create one to start uploading documents.
            </p>
          ) : (
            <ul className="mt-1 max-h-72 space-y-1 overflow-y-auto" role="list">
              {state.workspaces.map((ws) => {
                const isActive = ws.id === state.activeWorkspaceId;
                const isEditing = renamingId === ws.id;

                return (
                  <li
                    key={ws.id}
                    className={cn(
                      "rounded-lg transition-colors",
                      isActive ? "bg-accent" : "hover:bg-surface-subtle",
                    )}
                  >
                    {isEditing ? (
                      <div className="space-y-1.5 p-2">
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
                            onKeyDown={(e) => handleRenameKeyDown(e, ws.id)}
                            aria-label={`Rename ${ws.name}`}
                            aria-invalid={Boolean(renameError)}
                            disabled={renameMutation.isPending}
                            className="h-8 text-xs"
                          />
                          <Button
                            type="button"
                            size="icon-sm"
                            variant="ghost"
                            aria-label="Save workspace name"
                            onClick={() => submitRename(ws.id)}
                            disabled={renameMutation.isPending}
                          >
                            {renameMutation.isPending ? (
                              <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
                            ) : (
                              <Check className="size-3.5" aria-hidden="true" />
                            )}
                          </Button>
                          <Button
                            type="button"
                            size="icon-sm"
                            variant="ghost"
                            aria-label="Cancel workspace rename"
                            onClick={cancelRename}
                            disabled={renameMutation.isPending}
                          >
                            <X className="size-3.5" aria-hidden="true" />
                          </Button>
                        </div>
                        {renameError ? (
                          <p role="alert" className="text-status-unresolved-fg text-xs">
                            {renameError}
                          </p>
                        ) : null}
                      </div>
                    ) : (
                      <div className="flex items-center gap-1 px-1.5 py-1.5">
                        <button
                          type="button"
                          onClick={() => {
                            actions.selectWorkspace(ws.id);
                            setPopoverOpen(false);
                            onWorkspaceSelected?.();
                          }}
                          className="focus-visible:ring-ring flex min-w-0 flex-1 cursor-pointer flex-col items-start rounded-md px-1.5 py-0.5 text-left outline-none focus-visible:ring-2"
                        >
                          <div className="flex w-full items-center gap-1.5">
                            <span className="truncate text-sm font-medium">{ws.name}</span>
                            {isActive ? (
                              <Check
                                className="text-primary size-3.5 shrink-0"
                                aria-hidden="true"
                              />
                            ) : null}
                          </div>
                          <div className="mt-0.5 flex flex-wrap items-center gap-1.5">
                            <span className="text-muted-foreground text-xs tabular-nums">
                              {formatDocCount(ws.document_count)}
                            </span>
                            {ws.is_demo ? (
                              <Badge variant="medium" className="px-1.5 py-0 text-[11px]">
                                Read-Only Sample
                              </Badge>
                            ) : null}
                          </div>
                        </button>

                        <div className="flex shrink-0 items-center gap-0.5">
                          {ws.is_demo ? (
                            <>
                              <Tooltip>
                                <TooltipTrigger asChild>
                                  <span tabIndex={0} className="inline-flex">
                                    <Button
                                      type="button"
                                      size="icon-sm"
                                      variant="ghost"
                                      disabled
                                      aria-label={`Rename ${ws.name} (disabled)`}
                                      className="size-7"
                                    >
                                      <Pencil className="size-3.5" aria-hidden="true" />
                                    </Button>
                                  </span>
                                </TooltipTrigger>
                                <TooltipContent>
                                  The shared Demo Workspace is read-only.
                                </TooltipContent>
                              </Tooltip>

                              <Tooltip>
                                <TooltipTrigger asChild>
                                  <span tabIndex={0} className="inline-flex">
                                    <Button
                                      type="button"
                                      size="icon-sm"
                                      variant="ghost"
                                      disabled
                                      aria-label={`Delete ${ws.name} (disabled)`}
                                      className="size-7"
                                    >
                                      <Trash2 className="size-3.5" aria-hidden="true" />
                                    </Button>
                                  </span>
                                </TooltipTrigger>
                                <TooltipContent>
                                  The shared Demo Workspace is read-only.
                                </TooltipContent>
                              </Tooltip>
                            </>
                          ) : (
                            <>
                              <Button
                                type="button"
                                size="icon-sm"
                                variant="ghost"
                                aria-label={`Rename ${ws.name}`}
                                onClick={() => startRename(ws)}
                                className="size-7"
                              >
                                <Pencil className="size-3.5" aria-hidden="true" />
                              </Button>
                              <Button
                                type="button"
                                size="icon-sm"
                                variant="ghost"
                                aria-label={`Delete ${ws.name}`}
                                onClick={() => openDeleteDialog(ws)}
                                className="text-muted-foreground hover:text-status-unresolved-fg size-7"
                              >
                                <Trash2 className="size-3.5" aria-hidden="true" />
                              </Button>
                            </>
                          )}
                        </div>
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
          )}

          <div className="border-border mt-2 border-t pt-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="w-full justify-start"
              onClick={openNewWorkspaceDialog}
            >
              <Plus className="size-4" aria-hidden="true" />+ New Workspace
            </Button>
          </div>
        </PopoverContent>
      </Popover>

      <Dialog open={newDialogOpen} onOpenChange={setNewDialogOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Create Workspace</DialogTitle>
            <DialogDescription>
              Create an isolated workspace for your own documents, evaluations, and conversations.
            </DialogDescription>
          </DialogHeader>

          <form onSubmit={handleCreateSubmit} className="space-y-4">
            <div className="space-y-1.5">
              <label htmlFor="new-workspace-name" className="text-sm font-medium">
                Workspace name
              </label>
              <Input
                id="new-workspace-name"
                value={newName}
                onChange={(e) => {
                  setNewName(e.target.value);
                  if (newFormError) {
                    setNewFormError(null);
                  }
                }}
                placeholder="e.g. SME Policy Review 2025"
                maxLength={120}
                aria-invalid={Boolean(newFormError)}
                autoFocus
              />
            </div>

            <div className="space-y-1.5">
              <label htmlFor="new-workspace-description" className="text-sm font-medium">
                Description <span className="text-muted-foreground font-normal">(optional)</span>
              </label>
              <Textarea
                id="new-workspace-description"
                value={newDescription}
                onChange={(e) => setNewDescription(e.target.value)}
                placeholder="Scope notes for this document set."
                maxLength={500}
                rows={3}
              />
            </div>

            {newFormError ? (
              <p role="alert" className="text-status-unresolved-fg text-xs">
                {newFormError}
              </p>
            ) : null}

            <DialogFooter>
              <Button
                type="button"
                variant="outline"
                onClick={() => setNewDialogOpen(false)}
                disabled={createMutation.isPending}
              >
                Cancel
              </Button>
              <Button type="submit" disabled={createMutation.isPending}>
                {createMutation.isPending ? (
                  <Loader2 className="size-4 animate-spin" aria-hidden="true" />
                ) : null}
                Create Workspace
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      <AlertDialog
        open={deletingWorkspace !== null}
        onOpenChange={(open) => {
          if (!open && !deleteMutation.isPending) {
            setDeletingWorkspace(null);
          }
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete workspace?</AlertDialogTitle>
            <AlertDialogDescription>
              This permanently removes{" "}
              <span className="text-foreground font-medium">
                {deletingWorkspace?.name ?? "this workspace"}
              </span>{" "}
              along with its documents, extracted pages, vector indexes, and conversations. This
              action cannot be undone.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={deleteMutation.isPending}>Cancel</AlertDialogCancel>
            <AlertDialogAction
              disabled={deleteMutation.isPending || !deletingWorkspace}
              onClick={(event) => {
                event.preventDefault();
                if (deletingWorkspace) {
                  deleteMutation.mutate(deletingWorkspace.id);
                }
              }}
              className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
            >
              {deleteMutation.isPending ? (
                <Loader2 className="size-4 animate-spin" aria-hidden="true" />
              ) : null}
              Delete Workspace
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
