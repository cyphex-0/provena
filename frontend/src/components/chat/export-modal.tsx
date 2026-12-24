"use client";

import { AlertTriangle, FileDown, FileText, Loader2 } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { exportConversation, exportMessage } from "@/lib/api/endpoints/chat";
import { ApiError } from "@/lib/api/errors";
import { triggerBlobDownload } from "@/lib/utils/download";
import { cn } from "@/lib/utils";

type ExportScope = "message" | "conversation";
type ExportFormat = "markdown" | "pdf";

export interface ExportModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  conversationId: string | null;
  messageId: string | null;
}

export function ExportModal({ open, onOpenChange, conversationId, messageId }: ExportModalProps) {
  const [scope, setScope] = useState<ExportScope>(messageId ? "message" : "conversation");
  const [format, setFormat] = useState<ExportFormat>("markdown");
  const [isExporting, setIsExporting] = useState(false);
  const [pdfFallbackActive, setPdfFallbackActive] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const effectiveScope: ExportScope = scope === "message" && !messageId ? "conversation" : scope;
  const canExport =
    (effectiveScope === "message" && Boolean(messageId)) ||
    (effectiveScope === "conversation" && Boolean(conversationId));

  const runExport = async (targetFormat: ExportFormat) => {
    if (!canExport) {
      return;
    }
    setIsExporting(true);
    setErrorMessage(null);
    if (targetFormat === "markdown") {
      setPdfFallbackActive(false);
    }

    try {
      const result =
        effectiveScope === "message"
          ? await exportMessage(messageId as string, { format: targetFormat })
          : await exportConversation(conversationId as string, { format: targetFormat });

      const ext = targetFormat === "pdf" ? "pdf" : "md";
      const fallbackFilename =
        effectiveScope === "message" ? `provena-answer.${ext}` : `provena-conversation.${ext}`;
      triggerBlobDownload(result.blob, result.filename ?? fallbackFilename);
      toast.success(
        targetFormat === "pdf" ? "PDF report downloaded." : "Markdown report downloaded.",
      );
      setPdfFallbackActive(false);
    } catch (error) {
      if (error instanceof ApiError && error.code === "EXPORT_PDF_FALLBACK_REQUIRED") {
        setPdfFallbackActive(true);
        setErrorMessage(null);
        return;
      }
      const message =
        error instanceof ApiError
          ? `${error.message} ${error.actionHint}`
          : "Could not export report right now. Please try again.";
      setErrorMessage(message);
    } finally {
      setIsExporting(false);
    }
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!isExporting) {
          if (!next) {
            setPdfFallbackActive(false);
            setErrorMessage(null);
          }
          onOpenChange(next);
        }
      }}
    >
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Export Report</DialogTitle>
          <DialogDescription>
            Download a secret-scrubbed report including confidence badges, inline citations, and
            source bibliography.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-5 py-1">
          <fieldset className="space-y-2">
            <legend className="text-foreground text-xs font-semibold">Scope</legend>
            <div className="grid grid-cols-2 gap-2">
              <label
                className={cn(
                  "flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-2.5 text-xs font-medium transition-colors",
                  !messageId && "cursor-not-allowed opacity-50",
                  effectiveScope === "message"
                    ? "border-primary bg-accent text-accent-foreground"
                    : "border-border bg-card text-foreground hover:bg-surface-subtle",
                )}
              >
                <input
                  type="radio"
                  name="export-scope"
                  value="message"
                  disabled={!messageId || isExporting}
                  checked={effectiveScope === "message"}
                  onChange={() => {
                    setScope("message");
                    setPdfFallbackActive(false);
                  }}
                  className="accent-primary"
                />
                <span>Single answer</span>
              </label>

              <label
                className={cn(
                  "flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-2.5 text-xs font-medium transition-colors",
                  !conversationId && "cursor-not-allowed opacity-50",
                  effectiveScope === "conversation"
                    ? "border-primary bg-accent text-accent-foreground"
                    : "border-border bg-card text-foreground hover:bg-surface-subtle",
                )}
              >
                <input
                  type="radio"
                  name="export-scope"
                  value="conversation"
                  disabled={!conversationId || isExporting}
                  checked={effectiveScope === "conversation"}
                  onChange={() => {
                    setScope("conversation");
                    setPdfFallbackActive(false);
                  }}
                  className="accent-primary"
                />
                <span>Full conversation</span>
              </label>
            </div>
          </fieldset>

          <fieldset className="space-y-2">
            <legend className="text-foreground text-xs font-semibold">Format</legend>
            <div className="grid grid-cols-2 gap-2">
              <label
                className={cn(
                  "flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-2.5 text-xs font-medium transition-colors",
                  format === "markdown"
                    ? "border-primary bg-accent text-accent-foreground"
                    : "border-border bg-card text-foreground hover:bg-surface-subtle",
                )}
              >
                <input
                  type="radio"
                  name="export-format"
                  value="markdown"
                  disabled={isExporting}
                  checked={format === "markdown"}
                  onChange={() => {
                    setFormat("markdown");
                    setPdfFallbackActive(false);
                  }}
                  className="accent-primary"
                />
                <FileText className="size-3.5 shrink-0" aria-hidden="true" />
                <span>Markdown</span>
              </label>

              <label
                className={cn(
                  "flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-2.5 text-xs font-medium transition-colors",
                  format === "pdf"
                    ? "border-primary bg-accent text-accent-foreground"
                    : "border-border bg-card text-foreground hover:bg-surface-subtle",
                )}
              >
                <input
                  type="radio"
                  name="export-format"
                  value="pdf"
                  disabled={isExporting}
                  checked={format === "pdf"}
                  onChange={() => setFormat("pdf")}
                  className="accent-primary"
                />
                <FileDown className="size-3.5 shrink-0" aria-hidden="true" />
                <span>PDF</span>
              </label>
            </div>
            <p className="text-muted-foreground text-[11px] leading-relaxed">
              PDF export renders mixed English and Bengali scripts via the server PDF engine.
            </p>
          </fieldset>

          {pdfFallbackActive ? (
            <div
              role="alert"
              className="border-status-medium-border bg-status-medium-bg text-status-medium-fg space-y-2.5 rounded-xl border p-3.5 text-xs leading-relaxed"
            >
              <div className="flex items-start gap-2">
                <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                <p>
                  PDF export timed out or is temporarily unavailable on this server. Download the
                  identical report in Markdown instead.
                </p>
              </div>
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={isExporting}
                onClick={() => void runExport("markdown")}
                className="h-8 gap-1.5 text-xs"
              >
                {isExporting ? (
                  <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
                ) : (
                  <FileText className="size-3.5" aria-hidden="true" />
                )}
                <span>Download Markdown Instead</span>
              </Button>
            </div>
          ) : null}

          {errorMessage ? (
            <p role="alert" className="text-status-unresolved-fg text-xs leading-relaxed">
              {errorMessage}
            </p>
          ) : null}
        </div>

        <DialogFooter>
          <Button
            type="button"
            variant="outline"
            disabled={isExporting}
            onClick={() => onOpenChange(false)}
          >
            Close
          </Button>
          <Button
            type="button"
            disabled={!canExport || isExporting}
            onClick={() => void runExport(format)}
          >
            {isExporting ? (
              <Loader2 className="size-4 animate-spin" aria-hidden="true" />
            ) : (
              <FileDown className="size-4" aria-hidden="true" />
            )}
            <span>{format === "pdf" ? "Export PDF" : "Export Markdown"}</span>
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
