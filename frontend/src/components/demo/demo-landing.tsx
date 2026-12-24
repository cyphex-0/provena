"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, ArrowRight, Info, Loader2, Moon, Plus, RefreshCw, Sun } from "lucide-react";
import { useTheme } from "next-themes";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { toast } from "sonner";

import {
  DEFAULT_FREE_TIER_PRIVACY_NOTICE,
  buildHrefWithWorkspace,
  formatDocCount,
  isConnectionError,
} from "@/components/layout/nav-items";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { bootstrapSession } from "@/lib/api/endpoints/auth";
import { getDemoOverview } from "@/lib/api/endpoints/demo";
import { createWorkspace } from "@/lib/api/endpoints/workspaces";
import { ApiError, isAbortError } from "@/lib/api/errors";
import { getFrontendEnv } from "@/lib/schemas/env";
import { authStore } from "@/lib/state/auth-store";
import { queryKeys } from "@/lib/state/query-keys";
import { useUiStore } from "@/lib/state/ui-store";

import { DocTypeBadge } from "./demo-badge";
import { StarterPromptCards } from "./starter-prompt-cards";
import { TurnstileNotice } from "./turnstile-gate";

const DEFAULT_WORKSPACE_NAME = "My Workspace";
const emptySubscribe = () => () => {};

function formatPageCount(pageCount: number): string {
  const safe = Number.isFinite(pageCount) && pageCount >= 0 ? Math.floor(pageCount) : 0;
  return safe === 1 ? "1 page" : `${safe} pages`;
}

function formatResetTimestamp(raw: string | null | undefined): string | null {
  if (!raw) {
    return null;
  }
  const parsed = new Date(raw);
  if (Number.isNaN(parsed.getTime())) {
    return null;
  }
  try {
    return new Intl.DateTimeFormat(undefined, {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      timeZoneName: "short",
    }).format(parsed);
  } catch {
    return null;
  }
}

function DemoPreviewSkeleton({
  isSlowWait,
  elapsedSec,
  onRetry,
}: {
  isSlowWait: boolean;
  elapsedSec: number;
  onRetry: () => void;
}) {
  return (
    <div className="space-y-5" aria-busy="true" aria-label="Loading Demo Workspace">
      <h2 id="demo-preview-heading" className="sr-only">
        Demo Workspace Preview
      </h2>
      {isSlowWait ? (
        <div
          role="status"
          aria-live="polite"
          className="bg-status-medium-bg border-status-medium-border text-status-medium-fg flex flex-wrap items-center justify-between gap-3 rounded-xl border px-4 py-3 text-xs leading-relaxed"
        >
          <div className="flex min-w-0 items-center gap-2">
            <Loader2 className="size-3.5 shrink-0 animate-spin" aria-hidden="true" />
            <span>
              Waking the Provena server… Free-tier hosting sleeps when idle and can take about 60
              seconds to respond.
              {elapsedSec > 0 ? (
                <span className="ml-1.5 font-mono tabular-nums">({elapsedSec}s elapsed)</span>
              ) : null}
            </span>
          </div>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={onRetry}
            className="h-7 px-2.5 text-xs"
          >
            <RefreshCw className="size-3" aria-hidden="true" />
            Retry now
          </Button>
        </div>
      ) : null}

      <div className="grid gap-8 lg:grid-cols-12">
        <div className="border-border bg-card rounded-xl border lg:col-span-5">
          <div className="space-y-2.5 p-5">
            <Skeleton className="h-5 w-44" />
            <div className="flex gap-2">
              <Skeleton className="h-5 w-28 rounded-full" />
              <Skeleton className="h-5 w-16 rounded-full" />
            </div>
          </div>
          <div className="border-border divide-border divide-y border-t">
            {["row-1", "row-2", "row-3", "row-4"].map((key) => (
              <div key={key} className="flex items-center justify-between gap-3 px-5 py-3.5">
                <div className="min-w-0 flex-1 space-y-1.5">
                  <Skeleton className="h-4 w-3/4" />
                  <Skeleton className="h-3 w-24" />
                </div>
                <Skeleton className="h-5 w-16 rounded-full" />
              </div>
            ))}
          </div>
        </div>

        <div className="space-y-3 lg:col-span-7">
          <Skeleton className="h-6 w-48" />
          {["starter-1", "starter-2", "starter-3"].map((key) => (
            <div key={key} className="border-border bg-card space-y-3 rounded-xl border p-5">
              <div className="flex items-center justify-between gap-2">
                <Skeleton className="h-5 w-40 rounded-full" />
                <Skeleton className="h-5 w-24 rounded-full" />
              </div>
              <Skeleton className="h-5 w-2/3" />
              <Skeleton className="h-4 w-full" />
              <Skeleton className="h-4 w-4/5" />
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

export interface DemoLandingProps {
  /** Threshold (ms) before an active initial `/api/v1/demo` fetch shows the cold-start hint. */
  slowRequestThresholdMs?: number;
}

export function DemoLanding({ slowRequestThresholdMs = 4000 }: DemoLandingProps) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const { resolvedTheme, setTheme } = useTheme();
  const mounted = useSyncExternalStore(
    emptySubscribe,
    () => true,
    () => false,
  );

  const [isCreating, setIsCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const creatingRef = useRef(false);

  const [slowWaitState, setSlowWaitState] = useState<{ isSlow: boolean; elapsedSec: number }>({
    isSlow: false,
    elapsedSec: 0,
  });
  const waitStartedAtRef = useRef<number | null>(null);

  const demoQuery = useQuery({
    queryKey: queryKeys.demo.overview(),
    queryFn: ({ signal }) => getDemoOverview(signal),
    staleTime: 30_000,
    retry: (failureCount, error) => {
      if (failureCount >= 2 || isAbortError(error)) {
        return false;
      }
      if (error instanceof ApiError) {
        return error.retryable && error.status >= 500;
      }
      return isConnectionError(error);
    },
  });

  const isInitialFetching = demoQuery.isPending && demoQuery.fetchStatus === "fetching";

  useEffect(() => {
    if (!isInitialFetching) {
      waitStartedAtRef.current = null;
      const resetTimer = window.setTimeout(() => {
        setSlowWaitState({ isSlow: false, elapsedSec: 0 });
      }, 0);
      return () => {
        window.clearTimeout(resetTimer);
      };
    }

    if (waitStartedAtRef.current === null) {
      waitStartedAtRef.current = Date.now();
    }
    const slowTimer = window.setTimeout(() => {
      const elapsed =
        waitStartedAtRef.current !== null
          ? Math.max(1, Math.floor((Date.now() - waitStartedAtRef.current) / 1000))
          : 1;
      setSlowWaitState({ isSlow: true, elapsedSec: elapsed });
    }, slowRequestThresholdMs);

    const tickTimer = window.setInterval(() => {
      if (waitStartedAtRef.current !== null) {
        const elapsed = Math.max(1, Math.floor((Date.now() - waitStartedAtRef.current) / 1000));
        setSlowWaitState((prev) => (prev.isSlow ? { isSlow: true, elapsedSec: elapsed } : prev));
      }
    }, 1000);

    return () => {
      window.clearTimeout(slowTimer);
      window.clearInterval(tickTimer);
    };
  }, [isInitialFetching, slowRequestThresholdMs]);

  const isSlowWait = isInitialFetching && slowWaitState.isSlow;
  const elapsedSec = isInitialFetching ? slowWaitState.elapsedSec : 0;

  const demoData = demoQuery.data ?? null;
  const demoChatHref = demoData ? buildHrefWithWorkspace("/chat", demoData.workspace_id) : "/chat";
  const effectiveTurnstileMode = demoData?.turnstile_mode ?? getFrontendEnv().turnstileMode;
  const privacyNotice = demoData?.privacy_notice.trim() || DEFAULT_FREE_TIER_PRIVACY_NOTICE;

  const handleToggleTheme = () => {
    setTheme(resolvedTheme === "dark" ? "light" : "dark");
  };

  const handleCreateWorkspace = async () => {
    if (creatingRef.current) {
      return;
    }
    creatingRef.current = true;
    setIsCreating(true);
    setCreateError(null);

    try {
      const currentAuth = authStore.getState();
      const env = getFrontendEnv();
      const needsBootstrap =
        currentAuth.status !== "authenticated" ||
        (env.authTransport === "bearer" && !currentAuth.token);

      if (needsBootstrap) {
        const session = await bootstrapSession();
        authStore.getState().setSessionToken(session.session_token ?? null);
        authStore.getState().setSessionInfo({
          sessionId: session.session_id,
          userId: session.user_id ?? null,
          email: session.email ?? null,
          isAnonymous: session.is_anonymous,
        });
      }

      const workspace = await createWorkspace({ name: DEFAULT_WORKSPACE_NAME });
      useUiStore.getState().setActiveWorkspaceId(workspace.id);
      useUiStore.getState().setActiveConversationId(null);
      void queryClient.invalidateQueries({ queryKey: queryKeys.workspaces.list() });
      router.push(buildHrefWithWorkspace("/documents", workspace.id));
    } catch (error) {
      const message =
        error instanceof ApiError
          ? `${error.message} ${error.actionHint}`
          : "Could not create a workspace right now. Check your connection and try again.";
      setCreateError(message);
      toast.error(message);
    } finally {
      creatingRef.current = false;
      setIsCreating(false);
    }
  };

  const demoErrorMessage =
    demoQuery.error instanceof ApiError
      ? demoQuery.error.message
      : "Could not reach the Provena server to load the Demo Workspace.";
  const demoErrorHint =
    demoQuery.error instanceof ApiError
      ? demoQuery.error.actionHint
      : "Free-tier hosting can take about 60 seconds to wake from sleep. Wait a moment and retry.";

  const resetFormatted = demoData
    ? formatResetTimestamp(demoData.rate_limit_snapshot.resets_at)
    : null;

  return (
    <div className="bg-background text-foreground flex min-h-screen flex-col">
      <a
        href="#demo-main"
        className="bg-primary text-primary-foreground focus-visible:ring-ring sr-only rounded-md px-3 py-2 text-sm font-medium focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-50 focus-visible:ring-2"
      >
        Skip to main content
      </a>

      <header className="border-border bg-background/95 sticky top-0 z-20 border-b">
        <div className="mx-auto flex h-14 max-w-6xl items-center justify-between gap-4 px-4 sm:px-6">
          <Link
            href="/"
            className="focus-visible:ring-ring/35 flex items-center gap-2.5 rounded-md outline-none focus-visible:ring-3"
          >
            <svg
              width="20"
              height="20"
              viewBox="0 0 20 20"
              fill="none"
              aria-hidden="true"
              className="text-primary shrink-0"
            >
              <rect
                x="2.5"
                y="2.5"
                width="15"
                height="15"
                rx="2.5"
                stroke="currentColor"
                strokeWidth="1.5"
              />
              <line
                x1="6"
                y1="7"
                x2="14"
                y2="7"
                stroke="currentColor"
                strokeWidth="1.5"
                strokeLinecap="round"
              />
              <line
                x1="6"
                y1="10.5"
                x2="11.5"
                y2="10.5"
                stroke="currentColor"
                strokeWidth="1.5"
                strokeLinecap="round"
              />
              <circle cx="13.5" cy="13.5" r="1.5" fill="currentColor" />
            </svg>
            <span className="text-foreground text-sm font-semibold tracking-tight" translate="no">
              Provena
            </span>
          </Link>

          <nav aria-label="Primary actions" className="flex items-center gap-2">
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              onClick={handleToggleTheme}
              aria-label={
                mounted && resolvedTheme === "dark" ? "Switch to light mode" : "Switch to dark mode"
              }
            >
              {mounted && resolvedTheme === "dark" ? (
                <Sun className="size-4" aria-hidden="true" />
              ) : (
                <Moon className="size-4" aria-hidden="true" />
              )}
            </Button>

            <Button asChild variant="outline" size="sm">
              <Link href={demoChatHref}>Open Workbench</Link>
            </Button>
          </nav>
        </div>
      </header>

      <main id="demo-main" className="mx-auto w-full max-w-6xl flex-1 px-4 py-10 sm:px-6 sm:py-14">
        <section aria-labelledby="hero-heading" className="space-y-8">
          <div className="max-w-3xl space-y-5">
            <h1
              id="hero-heading"
              className="text-foreground text-3xl leading-[1.12] font-semibold tracking-[-0.025em] sm:text-4xl lg:text-[2.65rem]"
            >
              Verify every claim against the source page.
            </h1>

            <p className="text-muted-foreground max-w-[64ch] text-base leading-relaxed sm:text-[1.0625rem]">
              Provena analyzes mixed digital, scanned, table-heavy, and bilingual English–Bengali
              documents, cross-checks linked files for dated amendments or contradictions, and
              refuses to guess when evidence is missing.
            </p>

            <div className="flex flex-wrap items-center gap-3 pt-1">
              <Button
                type="button"
                size="lg"
                onClick={() => void handleCreateWorkspace()}
                disabled={isCreating}
              >
                {isCreating ? (
                  <>
                    <Loader2 className="size-4 animate-spin" aria-hidden="true" />
                    <span>Creating…</span>
                  </>
                ) : (
                  <>
                    <Plus className="size-4" aria-hidden="true" />
                    <span>Create Your Own Workspace</span>
                  </>
                )}
              </Button>

              {demoData ? (
                <Button asChild variant="outline" size="lg">
                  <Link href={demoChatHref}>
                    <span>Explore Demo Chat</span>
                    <ArrowRight className="size-4" aria-hidden="true" />
                  </Link>
                </Button>
              ) : null}
            </div>

            {createError ? (
              <p
                role="alert"
                className="text-status-unresolved-fg flex max-w-[64ch] items-start gap-2 text-sm leading-relaxed"
              >
                <AlertCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                <span>{createError}</span>
              </p>
            ) : null}
          </div>

          <dl className="border-border grid gap-6 border-t pt-6 sm:grid-cols-3 sm:gap-8">
            <div className="space-y-1.5">
              <dt className="text-foreground text-sm font-semibold tracking-tight">Reliability</dt>
              <dd className="text-muted-foreground text-sm leading-relaxed">
                Exact-code and semantic hybrid retrieval, page-level scan triage, conflict flags,
                and strict abstention when evidence is absent.
              </dd>
            </div>
            <div className="space-y-1.5">
              <dt className="text-foreground text-sm font-semibold tracking-tight">Transparency</dt>
              <dd className="text-muted-foreground text-sm leading-relaxed">
                Clickable page citations, highlighted source excerpts, low-OCR confidence warnings,
                and millisecond decision traces.
              </dd>
            </div>
            <div className="space-y-1.5">
              <dt className="text-foreground text-sm font-semibold tracking-tight">
                Measurability
              </dt>
              <dd className="text-muted-foreground text-sm leading-relaxed">
                Built-in evaluation benchmarks tracking retrieval recall, faithfulness, correctness,
                and abstention against a baseline.
              </dd>
            </div>
          </dl>
        </section>

        <section
          aria-labelledby="demo-preview-heading"
          className="border-border mt-12 border-t pt-10"
        >
          {demoQuery.isPending ? (
            <DemoPreviewSkeleton
              isSlowWait={isSlowWait}
              elapsedSec={elapsedSec}
              onRetry={() => void demoQuery.refetch()}
            />
          ) : demoQuery.isError ? (
            <div
              role="alert"
              className="border-status-unresolved-border bg-status-unresolved-bg text-status-unresolved-fg flex flex-col gap-4 rounded-xl border p-6 sm:flex-row sm:items-center sm:justify-between"
            >
              <div className="flex min-w-0 items-start gap-3">
                <AlertCircle className="mt-0.5 size-5 shrink-0" aria-hidden="true" />
                <div className="min-w-0 space-y-1">
                  <h2 id="demo-preview-heading" className="text-sm font-semibold">
                    Unable to load the Demo Workspace
                  </h2>
                  <p className="text-sm leading-relaxed">{demoErrorMessage}</p>
                  <p className="text-xs leading-relaxed opacity-90">{demoErrorHint}</p>
                </div>
              </div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => void demoQuery.refetch()}
                className="shrink-0"
              >
                <RefreshCw className="size-3.5" aria-hidden="true" />
                <span>Retry</span>
              </Button>
            </div>
          ) : demoData ? (
            <div className="grid gap-8 lg:grid-cols-12">
              <div className="min-w-0 lg:col-span-5">
                <div className="border-border bg-card overflow-hidden rounded-xl border">
                  <div className="space-y-2.5 p-5">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <h2
                        id="demo-preview-heading"
                        className="text-foreground min-w-0 text-base leading-snug font-semibold tracking-tight break-words"
                      >
                        {demoData.workspace_name}
                      </h2>
                      <Badge variant="outline" className="shrink-0">
                        Read-Only Sample
                      </Badge>
                    </div>
                    <div className="text-muted-foreground flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
                      <span className="tabular-nums">
                        {formatDocCount(demoData.document_count)}
                      </span>
                      <span>No upload or API key required</span>
                    </div>
                  </div>

                  {demoData.documents.length === 0 ? (
                    <p className="border-border text-muted-foreground border-t px-5 py-6 text-sm">
                      No ready sample documents are available yet.
                    </p>
                  ) : (
                    <ul
                      aria-label="Pre-loaded Demo documents"
                      className="border-border divide-border divide-y border-t"
                    >
                      {demoData.documents.map((doc) => (
                        <li
                          key={`${doc.filename}-${doc.doc_type}-${doc.document_year ?? "na"}`}
                          className="flex items-start justify-between gap-3 px-5 py-3.5"
                        >
                          <div className="min-w-0 flex-1 space-y-1">
                            <p
                              title={doc.filename}
                              className="text-foreground min-w-0 truncate text-sm font-medium"
                              translate="no"
                            >
                              {doc.filename}
                            </p>
                            <div className="text-muted-foreground flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-xs tabular-nums">
                              <span>{doc.document_year !== null ? doc.document_year : "—"}</span>
                              <span aria-hidden="true">·</span>
                              <span>{formatPageCount(doc.page_count)}</span>
                            </div>
                          </div>
                          <DocTypeBadge docType={doc.doc_type} />
                        </li>
                      ))}
                    </ul>
                  )}

                  <div className="border-border bg-surface-subtle/50 text-muted-foreground flex flex-wrap items-center justify-between gap-x-4 gap-y-1 border-t px-5 py-3 text-xs">
                    <span className="tabular-nums">
                      {demoData.rate_limit_snapshot.remaining_global_daily} daily demo queries left
                    </span>
                    {demoData.rate_limit_snapshot.remaining_session !== null ? (
                      <span className="tabular-nums">
                        {demoData.rate_limit_snapshot.remaining_session} left this session
                      </span>
                    ) : null}
                    {resetFormatted ? (
                      <span className="tabular-nums">Resets {resetFormatted}</span>
                    ) : null}
                  </div>
                </div>
              </div>

              <div className="min-w-0 space-y-4 lg:col-span-7">
                <div className="space-y-1">
                  <h2 className="text-foreground text-base font-semibold tracking-tight">
                    One-Click Starter Prompts
                  </h2>
                  <p className="text-muted-foreground text-sm leading-relaxed">
                    Select any prompt to open the Chat Workbench and run it immediately against the
                    sample corpus.
                  </p>
                </div>

                <StarterPromptCards
                  workspaceId={demoData.workspace_id}
                  prompts={demoData.starter_prompts}
                />
              </div>
            </div>
          ) : null}
        </section>
      </main>

      <footer className="border-border bg-surface-subtle/40 border-t">
        <div className="mx-auto grid max-w-6xl gap-3 px-4 py-5 sm:px-6 md:grid-cols-2 md:gap-8">
          <p className="text-muted-foreground flex min-w-0 items-start gap-2 text-xs leading-relaxed">
            <Info className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
            <span className="min-w-0">
              <span>{privacyNotice}</span>{" "}
              <Link
                href="/settings"
                className="text-foreground hover:text-primary font-medium underline underline-offset-2"
              >
                Provider Settings
              </Link>
            </span>
          </p>

          <TurnstileNotice mode={effectiveTurnstileMode} />
        </div>
      </footer>
    </div>
  );
}
