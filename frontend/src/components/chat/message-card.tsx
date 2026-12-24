"use client";

import { AlertCircle, StopCircle } from "lucide-react";

import { cn } from "@/lib/utils";

import { BadgeStrip } from "./badge-strip";
import { ConflictBanner } from "./conflict-banner";
import { MarkdownWithCitations } from "./markdown-with-citations";
import { StatusPills } from "./status-pills";
import { TransparencyFooter } from "./transparency-footer";
import type { ChatMessageEntry } from "./types";

export interface MessageCardProps {
  message: ChatMessageEntry;
  onExportMessage: (messageId: string) => void;
  className?: string;
}

export function MessageCard({ message, onExportMessage, className }: MessageCardProps) {
  if (message.role === "user") {
    return (
      <article data-slot="message-user" className={cn("flex justify-end py-2", className)}>
        <div className="bg-surface-subtle text-foreground border-border max-w-[min(85%,42rem)] rounded-2xl border px-4 py-2.5 text-sm leading-relaxed whitespace-pre-wrap break-words">
          {message.contentMarkdown}
        </div>
      </article>
    );
  }

  const isStreaming = message.status === "streaming";
  const hasContent = message.contentMarkdown.trim().length > 0;
  const exportableId = message.serverMessageId;

  return (
    <article
      data-slot="message-assistant"
      aria-busy={isStreaming}
      className={cn("border-border space-y-3 border-b py-5 last:border-b-0", className)}
    >
      <BadgeStrip
        confidence={message.confidence}
        crossCheckedDocCount={message.crossCheckedDocCount}
        isCachedDemo={message.isCachedDemo}
      />

      <ConflictBanner
        status={message.conflictStatus}
        summary={message.conflictSummary}
        citations={message.citations}
      />

      {isStreaming ? <StatusPills status={message.liveStatus} /> : null}

      {hasContent ? (
        <MarkdownWithCitations
          content={message.contentMarkdown}
          citations={message.citations}
          isStreaming={isStreaming}
        />
      ) : isStreaming ? (
        <p className="text-muted-foreground text-xs">Preparing grounded response…</p>
      ) : null}

      {message.status === "stopped" ? (
        <p className="text-muted-foreground flex items-center gap-1.5 text-xs">
          <StopCircle className="size-3.5 shrink-0" aria-hidden="true" />
          <span>Generation stopped.</span>
        </p>
      ) : null}

      {message.status === "error" && message.errorMessage ? (
        <p
          role="alert"
          className="text-status-unresolved-fg flex items-start gap-1.5 text-xs leading-relaxed"
        >
          <AlertCircle className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
          <span>{message.errorMessage}</span>
        </p>
      ) : null}

      {!isStreaming && exportableId ? (
        <TransparencyFooter
          messageId={exportableId}
          contentMarkdown={message.contentMarkdown}
          latencyMs={message.latencyMs}
          modelId={message.modelId}
          providerId={message.providerId}
          inputTokens={message.inputTokens}
          outputTokens={message.outputTokens}
          estimatedCostUsd={message.estimatedCostUsd}
          exportDisabled={!exportableId}
          onExport={onExportMessage}
        />
      ) : null}
    </article>
  );
}
