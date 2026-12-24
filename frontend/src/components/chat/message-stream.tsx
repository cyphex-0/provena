"use client";

import { AlertCircle, RefreshCw } from "lucide-react";
import { useEffect, useRef } from "react";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";

import { MessageCard } from "./message-card";
import type { ChatMessageEntry } from "./types";

export interface MessageStreamProps {
  messages: readonly ChatMessageEntry[];
  isLoading: boolean;
  isError: boolean;
  errorMessage?: string | null;
  searchableDocCount: number;
  isStreaming: boolean;
  onRetry: () => void;
  onExportMessage: (messageId: string) => void;
}

export function MessageStream({
  messages,
  isLoading,
  isError,
  errorMessage,
  searchableDocCount,
  isStreaming,
  onRetry,
  onExportMessage,
}: MessageStreamProps) {
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const pinnedToBottomRef = useRef(true);

  const handleScroll = () => {
    const el = scrollContainerRef.current;
    if (!el) {
      return;
    }
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    pinnedToBottomRef.current = distanceFromBottom < 80;
  };

  const lastMessageContentLen = messages[messages.length - 1]?.contentMarkdown.length ?? 0;

  useEffect(() => {
    const el = scrollContainerRef.current;
    if (!el || !pinnedToBottomRef.current) {
      return;
    }
    el.scrollTop = el.scrollHeight;
  }, [messages.length, lastMessageContentLen, isStreaming]);

  if (isLoading) {
    return (
      <div
        role="status"
        aria-label="Loading conversation"
        className="mx-auto w-full max-w-4xl flex-1 space-y-6 px-4 py-8 sm:px-6"
      >
        <div className="flex justify-end">
          <Skeleton className="h-10 w-2/3 max-w-md rounded-2xl" />
        </div>
        <div className="space-y-3">
          <div className="flex gap-2">
            <Skeleton className="h-5 w-28 rounded-full" />
            <Skeleton className="h-5 w-40 rounded-full" />
          </div>
          <Skeleton className="h-4 w-full" />
          <Skeleton className="h-4 w-[92%]" />
          <Skeleton className="h-4 w-[78%]" />
        </div>
        <span className="sr-only">Loading conversation...</span>
      </div>
    );
  }

  if (isError) {
    return (
      <div className="mx-auto flex w-full max-w-lg flex-1 flex-col items-center justify-center px-6 py-12 text-center">
        <div
          role="alert"
          className="border-status-unresolved-border bg-status-unresolved-bg text-status-unresolved-fg w-full space-y-3 rounded-xl border p-6"
        >
          <AlertCircle className="mx-auto size-5" aria-hidden="true" />
          <p className="text-sm font-medium">
            {errorMessage || "Could not load messages for this conversation."}
          </p>
          <Button type="button" variant="outline" size="sm" onClick={onRetry}>
            <RefreshCw className="size-3.5" aria-hidden="true" />
            <span>Retry</span>
          </Button>
        </div>
      </div>
    );
  }

  if (messages.length === 0) {
    return (
      <div className="mx-auto flex w-full max-w-2xl flex-1 flex-col items-center justify-center px-6 py-12 text-center">
        <h2 className="text-foreground text-base font-semibold tracking-tight">
          Ask across {searchableDocCount}{" "}
          {searchableDocCount === 1 ? "searchable document" : "searchable documents"}
        </h2>
        <p className="text-muted-foreground mt-2 max-w-prose text-sm leading-relaxed">
          Request exact circular codes, compare clauses across files, check scanned tables, or ask
          in English or বাংলা. Every factual claim links back to its source page.
        </p>
      </div>
    );
  }

  return (
    <div
      ref={scrollContainerRef}
      onScroll={handleScroll}
      data-slot="message-stream"
      className="min-h-0 flex-1 overflow-y-auto px-4 py-4 sm:px-6"
    >
      <div className="mx-auto w-full max-w-4xl">
        {messages.map((message) => (
          <MessageCard key={message.id} message={message} onExportMessage={onExportMessage} />
        ))}
      </div>
    </div>
  );
}
