"use client";

import { ShieldCheck } from "lucide-react";

import { getFrontendEnv, type TurnstileMode } from "@/lib/schemas/env";
import { cn } from "@/lib/utils";

export interface TurnstileNoticeProps {
  mode?: TurnstileMode;
  className?: string;
}

/**
 * Compact informational notice rendered on Screen 1 without loading any
 * external Cloudflare Turnstile script.
 */
export function TurnstileNotice({ mode, className }: TurnstileNoticeProps) {
  const effectiveMode = mode ?? getFrontendEnv().turnstileMode;

  return (
    <p
      className={cn(
        "text-muted-foreground flex min-w-0 items-start gap-2 text-xs leading-relaxed",
        className,
      )}
    >
      <ShieldCheck className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
      <span className="min-w-0">
        {effectiveMode === "optional"
          ? "Bot verification loads lazily only inside Chat when submitting uncached custom Demo queries; cached starter prompts run immediately without a challenge."
          : "Bot verification is disabled in this environment. When enabled in production, it activates lazily only inside Chat for uncached custom Demo queries."}
      </span>
    </p>
  );
}

export interface TurnstileGateProps {
  mode?: TurnstileMode;
  required: boolean;
  onToken?: (token: string | null) => void;
  onError?: (message: string) => void;
  className?: string;
}

/**
 * Ready-for-`P24` wrapper slot for lazy Cloudflare Turnstile mounting inside `/chat`.
 * Never renders or loads external verification scripts on Screen 1 or when
 * `turnstile_mode === "off"` or `required === false`.
 */
export function TurnstileGate({ mode, required, className }: TurnstileGateProps) {
  const effectiveMode = mode ?? getFrontendEnv().turnstileMode;

  if (effectiveMode !== "optional" || !required) {
    return null;
  }

  return (
    <div
      role="region"
      aria-label="Bot verification"
      data-slot="turnstile-gate"
      data-turnstile-state="awaiting-widget"
      className={cn(
        "border-border bg-surface-subtle text-muted-foreground rounded-lg border px-3.5 py-2.5 text-xs leading-relaxed",
        className,
      )}
    >
      Verification is required before sending an uncached custom Demo query. Complete the challenge
      in Chat to continue.
    </div>
  );
}
