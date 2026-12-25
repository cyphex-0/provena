"use client";

import { AlertCircle, FileWarning, Loader2, Lock, Plus, UploadCloud, X } from "lucide-react";
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ChangeEvent,
  type DragEvent,
  type RefObject,
} from "react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { preflightDocuments, type DocumentUploadResponse } from "@/lib/api/endpoints/documents";
import { createWorkspace } from "@/lib/api/endpoints/workspaces";
import { ApiError, ERROR_COPY_MAP, isAbortError } from "@/lib/api/errors";
import { computeFileSha256, uploadDocument, type UploadResolution } from "@/lib/api/upload";
import { cn } from "@/lib/utils";
import { formatBytes } from "@/lib/utils/format";

import {
  ALLOWED_EXTENSIONS_ACCEPT,
  ALLOWED_TYPES_LABEL,
  DEFAULT_MAX_FILES_PER_BATCH,
  DEFAULT_MAX_UPLOAD_SIZE_MB,
  computeUploadPercent,
  extractConflictDetails,
  formatRejectionReason,
  makeLocalId,
  validateClientBatch,
  validateClientFile,
  type ActiveUploadItem,
  type RejectedUploadItem,
  type VersionConflictItem,
} from "./document-utils";
import { VersionConflictModal } from "./version-conflict-modal";

export interface UploadDropzoneProps {
  workspaceId: string;
  isDemoActive: boolean;
  maxUploadSizeMb?: number;
  maxFilesPerBatch?: number;
  enqueueRef?: RefObject<((files: File[]) => void) | null>;
  onUploadStarted?: () => void;
  onUploadSucceeded?: (response: DocumentUploadResponse) => void;
  onWorkspaceCreated?: (workspaceId: string) => void;
}

export function UploadDropzone({
  workspaceId,
  isDemoActive,
  maxUploadSizeMb = DEFAULT_MAX_UPLOAD_SIZE_MB,
  maxFilesPerBatch = DEFAULT_MAX_FILES_PER_BATCH,
  enqueueRef,
  onUploadStarted,
  onUploadSucceeded,
  onWorkspaceCreated,
}: UploadDropzoneProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const dragDepthRef = useRef(0);
  const controllersRef = useRef<Map<string, AbortController>>(new Map());
  const creatingWorkspaceRef = useRef(false);
  const resolvingConflictRef = useRef(false);

  const [isDragging, setIsDragging] = useState(false);
  const [effectiveMaxSizeMb, setEffectiveMaxSizeMb] = useState(maxUploadSizeMb);
  const [effectiveMaxFiles, setEffectiveMaxFiles] = useState(maxFilesPerBatch);
  const [batchError, setBatchError] = useState<string | null>(null);
  const [rejectedItems, setRejectedItems] = useState<RejectedUploadItem[]>([]);
  const [activeUploads, setActiveUploads] = useState<ActiveUploadItem[]>([]);
  const [conflictQueue, setConflictQueue] = useState<VersionConflictItem[]>([]);
  const [conflictTotalInWave, setConflictTotalInWave] = useState(0);
  const [isResolvingConflict, setIsResolvingConflict] = useState(false);
  const [isCreatingWorkspace, setIsCreatingWorkspace] = useState(false);
  const [workspaceCreateError, setWorkspaceCreateError] = useState<string | null>(null);

  useEffect(() => {
    const controllers = controllersRef.current;
    return () => {
      for (const controller of controllers.values()) {
        controller.abort();
      }
      controllers.clear();
    };
  }, []);

  const addRejection = useCallback((item: RejectedUploadItem) => {
    setRejectedItems((prev) => [...prev, item]);
  }, []);

  const removeRejection = useCallback((id: string) => {
    setRejectedItems((prev) => prev.filter((item) => item.id !== id));
  }, []);

  const enqueueConflict = useCallback((conflict: VersionConflictItem) => {
    setConflictQueue((prev) => {
      const next = [...prev, conflict];
      setConflictTotalInWave((total) =>
        prev.length === 0 ? next.length : Math.max(total, next.length),
      );
      return next;
    });
  }, []);

  const performSingleUpload = useCallback(
    async (params: {
      uploadId: string;
      file: File;
      contentSha256: string;
      resolution?: UploadResolution;
      matchedDocumentId?: string | null;
      tags?: string[];
    }) => {
      const controller = new AbortController();
      controllersRef.current.set(params.uploadId, controller);

      setActiveUploads((prev) => {
        const exists = prev.some((item) => item.id === params.uploadId);
        if (exists) {
          return prev.map((item) =>
            item.id === params.uploadId ? { ...item, phase: "uploading" } : item,
          );
        }
        return [
          ...prev,
          {
            id: params.uploadId,
            filename: params.file.name,
            loaded: 0,
            total: params.file.size,
            percent: 0,
            phase: "uploading",
          },
        ];
      });

      onUploadStarted?.();

      try {
        const response = await uploadDocument({
          workspaceId,
          file: params.file,
          contentSha256: params.contentSha256,
          resolution: params.resolution ?? null,
          matchedDocumentId: params.matchedDocumentId ?? null,
          tags: params.tags,
          signal: controller.signal,
          onProgress: (progress) => {
            setActiveUploads((prev) =>
              prev.map((item) =>
                item.id === params.uploadId
                  ? {
                      ...item,
                      loaded: progress.loaded,
                      total: progress.total,
                      percent: computeUploadPercent(progress.loaded, progress.total),
                      phase: "uploading",
                    }
                  : item,
              ),
            );
          },
        });
        toast.success(`Uploaded ${response.document.filename}`, {
          description: "Queued for smart page triage and indexing.",
        });
        onUploadSucceeded?.(response);
      } catch (error) {
        if (isAbortError(error)) {
          return;
        }
        if (error instanceof ApiError) {
          if (error.code === "DUPLICATE_SKIPPED") {
            toast.info(ERROR_COPY_MAP.DUPLICATE_SKIPPED.userMessage, {
              description: params.file.name,
            });
            return;
          }
          if (error.code === "VERSION_CONFLICT") {
            const details = extractConflictDetails(error);
            enqueueConflict({
              id: makeLocalId("conflict"),
              file: params.file,
              contentSha256: params.contentSha256,
              matchedDocumentId: details.matchedDocumentId,
              matchedFilename: details.matchedFilename ?? params.file.name,
              tags: params.tags,
            });
            return;
          }
          addRejection({
            id: makeLocalId("reject"),
            filename: params.file.name,
            code: error.code,
            reason: formatRejectionReason(error.code, error.serverMessage),
          });
          return;
        }
        addRejection({
          id: makeLocalId("reject"),
          filename: params.file.name,
          code: "INTERNAL_ERROR",
          reason: "Upload failed due to an unexpected network error.",
        });
      } finally {
        controllersRef.current.delete(params.uploadId);
        setActiveUploads((prev) => prev.filter((item) => item.id !== params.uploadId));
      }
    },
    [addRejection, enqueueConflict, onUploadStarted, onUploadSucceeded, workspaceId],
  );

  const handleFiles = useCallback(
    async (rawFiles: File[]) => {
      if (isDemoActive || rawFiles.length === 0) {
        return;
      }

      setBatchError(null);

      const batchValidationError = validateClientBatch(rawFiles.length, effectiveMaxFiles);
      if (batchValidationError) {
        setBatchError(batchValidationError);
        return;
      }

      const validFiles: Array<{ uploadId: string; file: File }> = [];
      const localRejections: RejectedUploadItem[] = [];

      for (const file of rawFiles) {
        const failure = validateClientFile(file, effectiveMaxSizeMb);
        if (failure) {
          localRejections.push({
            id: makeLocalId("reject"),
            filename: file.name,
            code: failure.code,
            reason: failure.message,
          });
        } else {
          validFiles.push({ uploadId: makeLocalId("upload"), file });
        }
      }

      if (localRejections.length > 0) {
        setRejectedItems((prev) => [...prev, ...localRejections]);
      }
      if (validFiles.length === 0) {
        return;
      }

      setActiveUploads((prev) => [
        ...prev,
        ...validFiles.map(({ uploadId, file }) => ({
          id: uploadId,
          filename: file.name,
          loaded: 0,
          total: file.size,
          percent: 0,
          phase: "hashing" as const,
        })),
      ]);

      const prepared: Array<{ uploadId: string; file: File; sha256: string }> = [];
      for (const entry of validFiles) {
        try {
          const sha256 = await computeFileSha256(entry.file);
          prepared.push({ ...entry, sha256 });
        } catch {
          setActiveUploads((prev) => prev.filter((item) => item.id !== entry.uploadId));
          addRejection({
            id: makeLocalId("reject"),
            filename: entry.file.name,
            code: "ENCRYPTED_OR_CORRUPTED_FILE",
            reason: formatRejectionReason("ENCRYPTED_OR_CORRUPTED_FILE"),
          });
        }
      }

      if (prepared.length === 0) {
        return;
      }

      setActiveUploads((prev) =>
        prev.map((item) =>
          prepared.some((p) => p.uploadId === item.id) ? { ...item, phase: "preflight" } : item,
        ),
      );

      let preflightResults;
      try {
        const preflight = await preflightDocuments(workspaceId, {
          files: prepared.map(({ file, sha256 }) => ({
            filename: file.name,
            content_type: file.type || null,
            size_bytes: file.size,
            content_sha256: sha256,
          })),
        });
        if (preflight.max_upload_size_mb > 0) {
          setEffectiveMaxSizeMb(preflight.max_upload_size_mb);
        }
        if (preflight.max_files_per_batch > 0) {
          setEffectiveMaxFiles(preflight.max_files_per_batch);
        }
        preflightResults = preflight.results;
      } catch (error) {
        const preparedIds = new Set(prepared.map((p) => p.uploadId));
        setActiveUploads((prev) => prev.filter((item) => !preparedIds.has(item.id)));
        const message =
          error instanceof ApiError
            ? error.message
            : "Could not validate files with the server. Please try again.";
        setBatchError(message);
        return;
      }

      const toUpload: Array<{ uploadId: string; file: File; sha256: string }> = [];
      const detectedConflicts: VersionConflictItem[] = [];

      for (let i = 0; i < prepared.length; i += 1) {
        const entry = prepared[i]!;
        const result = preflightResults[i];
        if (!result) {
          setActiveUploads((prev) => prev.filter((item) => item.id !== entry.uploadId));
          continue;
        }

        if (result.status === "duplicate_skip") {
          setActiveUploads((prev) => prev.filter((item) => item.id !== entry.uploadId));
          toast.info(ERROR_COPY_MAP.DUPLICATE_SKIPPED.userMessage, {
            description: entry.file.name,
          });
          continue;
        }

        if (result.status === "rejected") {
          setActiveUploads((prev) => prev.filter((item) => item.id !== entry.uploadId));
          addRejection({
            id: makeLocalId("reject"),
            filename: entry.file.name,
            code: result.error_code ?? "VALIDATION_ERROR",
            reason: formatRejectionReason(result.error_code, result.error_message),
          });
          continue;
        }

        if (result.status === "version_conflict") {
          setActiveUploads((prev) => prev.filter((item) => item.id !== entry.uploadId));
          detectedConflicts.push({
            id: makeLocalId("conflict"),
            file: entry.file,
            contentSha256: entry.sha256,
            matchedDocumentId: result.matched_document_id ?? null,
            matchedFilename: result.matched_filename ?? entry.file.name,
          });
          continue;
        }

        toUpload.push(entry);
      }

      if (detectedConflicts.length > 0) {
        setConflictQueue((prev) => {
          const next = [...prev, ...detectedConflicts];
          setConflictTotalInWave((total) =>
            prev.length === 0 ? next.length : Math.max(total, next.length),
          );
          return next;
        });
      }

      await Promise.all(
        toUpload.map((entry) =>
          performSingleUpload({
            uploadId: entry.uploadId,
            file: entry.file,
            contentSha256: entry.sha256,
          }),
        ),
      );
    },
    [
      addRejection,
      effectiveMaxFiles,
      effectiveMaxSizeMb,
      isDemoActive,
      performSingleUpload,
      workspaceId,
    ],
  );

  useEffect(() => {
    if (!enqueueRef) {
      return;
    }
    enqueueRef.current = (files: File[]) => {
      void handleFiles(files);
    };
    return () => {
      enqueueRef.current = null;
    };
  }, [enqueueRef, handleFiles]);

  const handleInputChange = (event: ChangeEvent<HTMLInputElement>) => {
    const selected = event.currentTarget.files ? Array.from(event.currentTarget.files) : [];
    // Always reset value so re-selecting the exact same file after removal fires onChange.
    event.currentTarget.value = "";
    if (selected.length > 0) {
      void handleFiles(selected);
    }
  };

  const handleDragEnter = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    event.stopPropagation();
    if (isDemoActive) {
      return;
    }
    dragDepthRef.current += 1;
    setIsDragging(true);
  };

  const handleDragOver = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    event.stopPropagation();
  };

  const handleDragLeave = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    event.stopPropagation();
    if (isDemoActive) {
      return;
    }
    dragDepthRef.current = Math.max(0, dragDepthRef.current - 1);
    if (dragDepthRef.current === 0) {
      setIsDragging(false);
    }
  };

  const handleDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    event.stopPropagation();
    dragDepthRef.current = 0;
    setIsDragging(false);
    if (isDemoActive) {
      return;
    }
    const dropped = Array.from(event.dataTransfer.files);
    if (dropped.length > 0) {
      void handleFiles(dropped);
    }
  };

  const handleCancelUpload = (uploadId: string) => {
    const controller = controllersRef.current.get(uploadId);
    controller?.abort();
  };

  const handleResolveConflict = async (
    conflict: VersionConflictItem,
    resolution: UploadResolution,
  ) => {
    if (resolvingConflictRef.current) {
      return;
    }
    resolvingConflictRef.current = true;
    setIsResolvingConflict(true);

    try {
      await performSingleUpload({
        uploadId: makeLocalId("upload"),
        file: conflict.file,
        contentSha256: conflict.contentSha256,
        resolution,
        matchedDocumentId: conflict.matchedDocumentId,
        tags: conflict.tags,
      });
    } finally {
      resolvingConflictRef.current = false;
      setIsResolvingConflict(false);
      setConflictQueue((prev) => {
        const next = prev.filter((item) => item.id !== conflict.id);
        if (next.length === 0) {
          setConflictTotalInWave(0);
        }
        return next;
      });
    }
  };

  const handleSkipConflict = (conflict: VersionConflictItem) => {
    if (resolvingConflictRef.current) {
      return;
    }
    setConflictQueue((prev) => {
      const next = prev.filter((item) => item.id !== conflict.id);
      if (next.length === 0) {
        setConflictTotalInWave(0);
      }
      return next;
    });
  };

  const handleCreatePersonalWorkspace = async () => {
    if (creatingWorkspaceRef.current) {
      return;
    }
    creatingWorkspaceRef.current = true;
    setIsCreatingWorkspace(true);
    setWorkspaceCreateError(null);
    try {
      const created = await createWorkspace({ name: "My Workspace" });
      toast.success("Personal workspace created.");
      onWorkspaceCreated?.(created.id);
    } catch (error) {
      const message =
        error instanceof ApiError
          ? error.message
          : "Could not create a personal workspace. Please try again.";
      setWorkspaceCreateError(message);
    } finally {
      creatingWorkspaceRef.current = false;
      setIsCreatingWorkspace(false);
    }
  };

  const activeConflict = conflictQueue[0] ?? null;
  const conflictQueueIndex =
    conflictTotalInWave > 0 ? Math.max(0, conflictTotalInWave - conflictQueue.length) : 0;

  if (isDemoActive) {
    return (
      <section
        aria-label="Upload documents (read-only demo)"
        className="border-border bg-surface-subtle/60 flex flex-col gap-3 rounded-xl border px-5 py-4 sm:flex-row sm:items-center sm:justify-between"
      >
        <div className="flex min-w-0 items-start gap-3">
          <Lock className="text-muted-foreground mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <p className="text-foreground text-sm font-medium">
                Uploads locked in Demo Workspace
              </p>
              <Badge variant="secondary">Read-Only</Badge>
            </div>
            <p className="text-muted-foreground text-xs leading-relaxed">
              The shared Demo Workspace protects sample evidence from edits. Create a personal
              workspace to upload, tag, and index your own documents.
            </p>
            {workspaceCreateError ? (
              <p role="alert" className="text-status-unresolved-fg text-xs font-medium">
                {workspaceCreateError}
              </p>
            ) : null}
          </div>
        </div>
        <Button
          type="button"
          size="sm"
          disabled={isCreatingWorkspace}
          onClick={() => void handleCreatePersonalWorkspace()}
          className="shrink-0"
        >
          {isCreatingWorkspace ? (
            <Loader2 className="animate-spin" aria-hidden="true" />
          ) : (
            <Plus aria-hidden="true" />
          )}
          <span>Create Your Own Workspace</span>
        </Button>
      </section>
    );
  }

  return (
    <section aria-label="Document upload" className="space-y-3">
      <div
        data-testid="upload-dropzone"
        data-dragging={isDragging ? "true" : "false"}
        onDragEnter={handleDragEnter}
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        onDrop={handleDrop}
        className={cn(
          "rounded-xl border border-dashed px-5 py-6 transition-[border-color,background-color] duration-150 ease-[var(--ease-out-expo)]",
          isDragging
            ? "border-primary bg-accent/50"
            : "border-border-strong bg-surface-subtle/50 hover:border-ring/70",
        )}
      >
        <input
          ref={fileInputRef}
          data-testid="upload-file-input"
          type="file"
          multiple
          accept={ALLOWED_EXTENSIONS_ACCEPT}
          onChange={handleInputChange}
          className="sr-only"
          aria-label="Choose documents to upload"
        />

        <div className="flex flex-col items-start justify-between gap-4 sm:flex-row sm:items-center">
          <div className="flex min-w-0 items-start gap-3">
            <UploadCloud
              className={cn(
                "mt-0.5 size-5 shrink-0 transition-colors",
                isDragging ? "text-primary" : "text-muted-foreground",
              )}
              aria-hidden="true"
            />
            <div className="min-w-0 space-y-1">
              <p className="text-foreground text-sm font-medium">
                {isDragging ? "Drop files to validate and upload" : "Drop files here or browse"}
              </p>
              <p className="text-muted-foreground text-xs leading-relaxed">
                {ALLOWED_TYPES_LABEL} · Up to {effectiveMaxSizeMb} MB per file · {effectiveMaxFiles}{" "}
                files per batch
              </p>
            </div>
          </div>

          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => fileInputRef.current?.click()}
            className="shrink-0"
          >
            Browse Files
          </Button>
        </div>
      </div>

      {batchError ? (
        <div
          role="alert"
          className="border-status-unresolved-border bg-status-unresolved-bg text-status-unresolved-fg flex items-start justify-between gap-3 rounded-xl border px-4 py-3 text-sm"
        >
          <div className="flex min-w-0 items-start gap-2.5">
            <AlertCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
            <p className="min-w-0 text-xs leading-relaxed font-medium">{batchError}</p>
          </div>
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            aria-label="Dismiss batch error"
            onClick={() => setBatchError(null)}
            className="text-status-unresolved-fg hover:bg-status-unresolved-border/30 shrink-0"
          >
            <X className="size-3.5" aria-hidden="true" />
          </Button>
        </div>
      ) : null}

      {rejectedItems.length > 0 ? (
        <ul
          aria-label="Rejected files"
          className="border-status-unresolved-border divide-status-unresolved-border/50 bg-status-unresolved-bg/60 divide-y rounded-xl border"
        >
          {rejectedItems.map((item) => (
            <li key={item.id} className="flex items-start justify-between gap-3 px-4 py-3">
              <div className="flex min-w-0 items-start gap-2.5">
                <FileWarning
                  className="text-status-unresolved-fg mt-0.5 size-4 shrink-0"
                  aria-hidden="true"
                />
                <div className="min-w-0 space-y-0.5">
                  <p className="text-foreground truncate text-sm font-medium" title={item.filename}>
                    {item.filename}
                  </p>
                  <p className="text-status-unresolved-fg text-xs leading-relaxed">{item.reason}</p>
                </div>
              </div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                aria-label={`Remove ${item.filename}`}
                onClick={() => removeRejection(item.id)}
                className="shrink-0"
              >
                Remove
              </Button>
            </li>
          ))}
        </ul>
      ) : null}

      {activeUploads.length > 0 ? (
        <ul
          aria-label="Active file uploads"
          className="border-border divide-border bg-card divide-y rounded-xl border"
        >
          {activeUploads.map((item) => (
            <li key={item.id} className="space-y-2 px-4 py-3">
              <div className="flex items-center justify-between gap-3">
                <div className="flex min-w-0 items-center gap-2">
                  <Loader2
                    className="text-primary size-3.5 shrink-0 animate-spin"
                    aria-hidden="true"
                  />
                  <span
                    className="text-foreground truncate text-sm font-medium"
                    title={item.filename}
                  >
                    {item.filename}
                  </span>
                </div>
                <div className="flex shrink-0 items-center gap-2.5">
                  <span className="text-muted-foreground text-xs tabular-nums">
                    {item.phase === "hashing"
                      ? "Checking hash..."
                      : item.phase === "preflight"
                        ? "Validating..."
                        : `${formatBytes(item.loaded)} / ${formatBytes(item.total)} (${item.percent}%)`}
                  </span>
                  {item.phase === "uploading" ? (
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon-sm"
                      aria-label={`Cancel upload ${item.filename}`}
                      onClick={() => handleCancelUpload(item.id)}
                    >
                      <X className="size-3.5" aria-hidden="true" />
                    </Button>
                  ) : null}
                </div>
              </div>
              <Progress
                value={item.phase === "uploading" ? item.percent : 0}
                aria-label={`Upload progress for ${item.filename}`}
                className="h-1.5"
              />
            </li>
          ))}
        </ul>
      ) : null}

      <VersionConflictModal
        conflict={activeConflict}
        queueIndex={conflictQueueIndex}
        queueTotal={conflictTotalInWave || conflictQueue.length}
        isResolving={isResolvingConflict}
        onResolve={(conflict, resolution) => {
          void handleResolveConflict(conflict, resolution);
        }}
        onSkip={handleSkipConflict}
      />
    </section>
  );
}
