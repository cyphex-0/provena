"use client";

import { ShieldCheck } from "lucide-react";
import dynamic from "next/dynamic";
import { useTheme } from "next-themes";

import { getFrontendEnv, type TurnstileMode } from "@/lib/schemas/env";
import { cn } from "@/lib/utils";

const LazyTurnstileWidget = dynamic(
  () => import("@marsidev/react-turnstile").then((mod) => mod.Turnstile),
  { ssr: false },
);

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
  siteKey?: string;
  required: boolean;
  resetKey?: number;
  onToken?: (token: string | null) => void;
  onError?: (message: string) => void;
  className?: string;
}

/**
 * Lazy Cloudflare Turnstile wrapper for `/chat`.
 * Never renders or loads external verification scripts on Screen 1, when
 * `turnstile_mode === "off"`, or when `required === false`.
 * Preserves the `awaiting-widget` fallback region when no site key is configured.
 */
export function TurnstileGate({
  mode,
  siteKey,
  required,
  resetKey = 0,
  onToken,
  onError,
  className,
}: TurnstileGateProps) {
  const { resolvedTheme } = useTheme();
  const env = getFrontendEnv();
  const effectiveMode = mode ?? env.turnstileMode;
  const effectiveSiteKey = (siteKey ?? env.turnstileSiteKey).trim();

  if (effectiveMode !== "optional" || !required) {
    return null;
  }

  if (!effectiveSiteKey) {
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
        Verification is required before sending an uncached custom Demo query. Complete the
        challenge in Chat to continue.
      </div>
    );
  }

  return (
    <div
      role="region"
      aria-label="Bot verification"
      data-slot="turnstile-gate"
      data-turnstile-state="active"
      className={cn(
        "border-border bg-surface-subtle flex flex-col gap-2 rounded-lg border px-3.5 py-2.5",
        className,
      )}
    >
      <p className="text-muted-foreground flex items-center gap-1.5 text-xs font-medium">
        <ShieldCheck className="size-3.5 shrink-0" aria-hidden="true" />
        <span>Quick check required for uncached Demo queries</span>
      </p>
      <LazyTurnstileWidget
        key={resetKey}
        siteKey={effectiveSiteKey}
        onSuccess={(token) => onToken?.(token)}
        onExpire={() => {
          onToken?.(null);
          onError?.("Verification expired. Please complete the check again.");
        }}
        onError={() => {
          onToken?.(null);
          onError?.("Verification could not be completed. Please try again.");
        }}
        options={{
          theme: resolvedTheme === "dark" ? "dark" : "light",
          size: "flexible",
        }}
      />
    </div>
  );
}
