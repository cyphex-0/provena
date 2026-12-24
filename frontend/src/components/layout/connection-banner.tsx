"use client";

import { Loader2, RefreshCw, ShieldAlert, WifiOff } from "lucide-react";

import { Button } from "@/components/ui/button";

import { useWorkbenchShell } from "./workbench-context";

/**
 * Surfaces offline status, Render Free cold-start wake-up (~60s) guidance with zero
 * background DB polling, and registered-account session expiry recovery.
 */
export function ConnectionBanner() {
  const { state, actions } = useWorkbenchShell();

  if (state.requiresReLogin) {
    return (
      <div
        role="alert"
        className="bg-status-unresolved-bg border-status-unresolved-border text-status-unresolved-fg flex flex-wrap items-center justify-between gap-2 border-b px-4 py-2 text-xs"
      >
        <div className="flex min-w-0 items-center gap-2">
          <ShieldAlert className="size-3.5 shrink-0" aria-hidden="true" />
          <span>Your account session expired. Sign in again to continue.</span>
        </div>
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() => actions.openAuthModal("login")}
          className="h-7 px-2.5 text-xs"
        >
          Sign In
        </Button>
      </div>
    );
  }

  if (state.isOffline) {
    return (
      <div
        role="status"
        aria-live="polite"
        className="bg-status-medium-bg border-status-medium-border text-status-medium-fg flex flex-wrap items-center justify-between gap-2 border-b px-4 py-2 text-xs"
      >
        <div className="flex min-w-0 items-center gap-2">
          <WifiOff className="size-3.5 shrink-0" aria-hidden="true" />
          <span>You appear to be offline. Reconnect to load workspaces and sync changes.</span>
        </div>
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={actions.retryConnection}
          className="h-7 px-2.5 text-xs"
        >
          <RefreshCw className="size-3" aria-hidden="true" />
          Retry
        </Button>
      </div>
    );
  }

  if (state.isColdStarting) {
    const hasError = Boolean(state.bootstrapError);
    return (
      <div
        role="status"
        aria-live="polite"
        className="bg-status-medium-bg border-status-medium-border text-status-medium-fg flex flex-wrap items-center justify-between gap-2 border-b px-4 py-2 text-xs"
      >
        <div className="flex min-w-0 items-center gap-2">
          <Loader2
            className={hasError ? "hidden" : "size-3.5 shrink-0 animate-spin"}
            aria-hidden="true"
          />
          {hasError ? <RefreshCw className="size-3.5 shrink-0" aria-hidden="true" /> : null}
          <span>
            {hasError
              ? "Server is unreachable right now. Free-tier hosting can take about 60 seconds to wake from sleep."
              : "Connecting to the Provena server. Free-tier hosting sleeps when idle and can take about 60 seconds to wake up."}
            {!hasError && state.coldStartElapsedSec > 0 ? (
              <span className="ml-1.5 font-mono tabular-nums">
                ({state.coldStartElapsedSec}s elapsed)
              </span>
            ) : null}
          </span>
        </div>
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={actions.retryConnection}
          className="h-7 px-2.5 text-xs"
        >
          <RefreshCw className="size-3" aria-hidden="true" />
          Retry now
        </Button>
      </div>
    );
  }

  return null;
}
