"use client";

import { AlertCircle, ArrowUp, Square } from "lucide-react";
import { useState, type KeyboardEvent } from "react";

import { TurnstileGate } from "@/components/demo/turnstile-gate";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import type { TurnstileMode } from "@/lib/schemas/env";
import { validatePrompt } from "@/lib/utils/prompt";
import { cn } from "@/lib/utils";

export const DEFAULT_DEMO_MAX_PROMPT_CHARS = 1500;
export const DEFAULT_WORKSPACE_MAX_PROMPT_CHARS = 8000;

export interface ComposerProps {
  isDemo: boolean;
  maxPromptChars?: number;
  isStreaming: boolean;
  disabled: boolean;
  turnstileMode: TurnstileMode;
  turnstileSiteKey?: string;
  turnstileRequired: boolean;
  turnstileToken: string | null;
  turnstileError?: string | null;
  turnstileResetKey?: number;
  onTurnstileToken: (token: string | null) => void;
  onTurnstileError: (message: string) => void;
  onSend: (prompt: string) => void;
  onStop: () => void;
  className?: string;
}

export function Composer({
  isDemo,
  maxPromptChars,
  isStreaming,
  disabled,
  turnstileMode,
  turnstileSiteKey,
  turnstileRequired,
  turnstileToken,
  turnstileError = null,
  turnstileResetKey = 0,
  onTurnstileToken,
  onTurnstileError,
  onSend,
  onStop,
  className,
}: ComposerProps) {
  const [draft, setDraft] = useState("");
  const [validationError, setValidationError] = useState<string | null>(null);

  const ceiling =
    maxPromptChars ?? (isDemo ? DEFAULT_DEMO_MAX_PROMPT_CHARS : DEFAULT_WORKSPACE_MAX_PROMPT_CHARS);
  const charCount = draft.length;
  const isOverLimit = charCount > ceiling;
  const isNearLimit = !isOverLimit && charCount >= Math.floor(ceiling * 0.85);
  const awaitingTurnstile = turnstileMode === "optional" && turnstileRequired && !turnstileToken;

  const submitDraft = () => {
    if (disabled || isStreaming) {
      return;
    }
    const result = validatePrompt(draft, { maxChars: ceiling });
    if (!result.ok) {
      setValidationError(result.message);
      return;
    }
    if (awaitingTurnstile) {
      setValidationError("Complete the verification check above before sending.");
      return;
    }
    setValidationError(null);
    onSend(result.value);
    setDraft("");
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key !== "Enter" || event.shiftKey) {
      return;
    }
    // Preserve Bengali/Indic IME candidate commits cleanly.
    if (event.nativeEvent.isComposing) {
      return;
    }
    event.preventDefault();
    submitDraft();
  };

  const visibleError = validationError ?? turnstileError;

  return (
    <div className={cn("border-border bg-background border-t px-4 py-3 sm:px-6", className)}>
      <div className="mx-auto max-w-4xl space-y-2.5">
        <TurnstileGate
          mode={turnstileMode}
          siteKey={turnstileSiteKey}
          required={turnstileRequired}
          resetKey={turnstileResetKey}
          onToken={(token) => {
            onTurnstileToken(token);
            if (token) {
              setValidationError(null);
            }
          }}
          onError={onTurnstileError}
        />

        <div
          className={cn(
            "border-input bg-card focus-within:border-ring focus-within:ring-ring/25 rounded-xl border transition-[border-color,box-shadow] duration-150 ease-[var(--ease-out-expo)] focus-within:ring-3",
            (visibleError || isOverLimit) && "border-status-unresolved-border",
          )}
        >
          <Textarea
            value={draft}
            onChange={(event) => {
              setDraft(event.target.value);
              if (validationError) {
                setValidationError(null);
              }
            }}
            onKeyDown={handleKeyDown}
            disabled={disabled && !isStreaming}
            rows={2}
            placeholder="Ask a question in English or বাংলা about your documents…"
            aria-label="Ask a question about your documents"
            aria-invalid={Boolean(visibleError || isOverLimit)}
            aria-describedby={visibleError ? "chat-composer-error" : "chat-composer-hint"}
            className="max-h-48 min-h-14 resize-none rounded-xl border-0 bg-transparent px-3.5 pt-3 pb-2 shadow-none focus-visible:border-transparent focus-visible:ring-0"
          />

          <div className="flex flex-wrap items-center justify-between gap-2 px-3 pb-2.5">
            <div className="flex min-w-0 items-center gap-3 text-xs">
              <span id="chat-composer-hint" className="text-muted-foreground hidden sm:inline">
                Enter to send · Shift+Enter for newline
              </span>
              <span
                className={cn(
                  "font-mono text-[11px] tabular-nums",
                  isOverLimit
                    ? "text-status-unresolved-fg font-semibold"
                    : isNearLimit
                      ? "text-status-medium-fg font-medium"
                      : "text-muted-foreground",
                )}
              >
                {charCount.toLocaleString()} / {ceiling.toLocaleString()}
              </span>
            </div>

            {isStreaming ? (
              <Button
                type="button"
                variant="destructive"
                size="sm"
                onClick={onStop}
                className="h-8 gap-1.5 px-3 text-xs"
              >
                <Square className="size-3 fill-current" aria-hidden="true" />
                <span>Stop Generation</span>
              </Button>
            ) : (
              <Button
                type="button"
                size="sm"
                disabled={disabled || isOverLimit}
                onClick={submitDraft}
                className="h-8 gap-1.5 px-3 text-xs"
              >
                <ArrowUp className="size-3.5" aria-hidden="true" />
                <span>Send</span>
              </Button>
            )}
          </div>
        </div>

        {visibleError ? (
          <p
            id="chat-composer-error"
            role="alert"
            className="text-status-unresolved-fg flex items-start gap-1.5 text-xs leading-relaxed"
          >
            <AlertCircle className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
            <span>{visibleError}</span>
          </p>
        ) : null}
      </div>
    </div>
  );
}
