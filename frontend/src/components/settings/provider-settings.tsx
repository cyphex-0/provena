"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, Lock, RefreshCw } from "lucide-react";
import { useCallback, useMemo, useState } from "react";
import { toast } from "sonner";

import { useWorkbenchShell } from "@/components/layout/workbench-context";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import {
  deleteProviderCredential,
  getProviderCatalog,
  getProviderSettings,
  getProviderUsage,
  putFallbackOrder,
  putProviderCredential,
  putRoutingMatrix,
  testProviderConnection,
  type ProbeResponse,
  type RoutingUpdateResponse,
} from "@/lib/api/endpoints/providers";
import { reindexWorkspace } from "@/lib/api/endpoints/workspaces";
import { ApiError } from "@/lib/api/errors";
import type { FallbackRoleGroup, ProviderRole } from "@/lib/schemas/providers";
import { queryKeys } from "@/lib/state/query-keys";

import { FallbackPriorityList } from "./fallback-priority-list";
import {
  ProviderCardGrid,
  type SaveCredentialArgs,
  type TestCredentialArgs,
} from "./provider-card-grid";
import { ReindexWarningBanner } from "./reindex-warning-banner";
import { RoutingMatrix } from "./routing-matrix";
import type { UsageWindow } from "./settings-utils";
import { UsageQuotaPanel } from "./usage-quota-panel";

function addToSet(set: ReadonlySet<string>, value: string): Set<string> {
  const next = new Set(set);
  next.add(value);
  return next;
}

function removeFromSet(set: ReadonlySet<string>, value: string): Set<string> {
  const next = new Set(set);
  next.delete(value);
  return next;
}

function SettingsSkeleton() {
  return (
    <div
      className="mx-auto w-full max-w-6xl space-y-8 px-4 py-6 sm:px-6 lg:py-8"
      aria-busy="true"
      aria-label="Loading provider settings"
    >
      <div className="space-y-2">
        <Skeleton className="h-7 w-52" />
        <Skeleton className="h-4 w-96 max-w-full" />
      </div>
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
        <Skeleton className="h-64 w-full rounded-xl" />
        <Skeleton className="h-64 w-full rounded-xl" />
        <Skeleton className="h-64 w-full rounded-xl" />
      </div>
      <Skeleton className="h-80 w-full rounded-xl" />
      <Skeleton className="h-64 w-full rounded-xl" />
    </div>
  );
}

export function ProviderSettings() {
  const queryClient = useQueryClient();
  const { state, meta } = useWorkbenchShell();

  const [usageWindow, setUsageWindow] = useState<UsageWindow>("7d");
  const [savingProviders, setSavingProviders] = useState<Set<string>>(() => new Set());
  const [testingProviders, setTestingProviders] = useState<Set<string>>(() => new Set());
  const [removingProviders, setRemovingProviders] = useState<Set<string>>(() => new Set());
  const [isSavingRouting, setIsSavingRouting] = useState(false);
  const [isSavingFallback, setIsSavingFallback] = useState(false);
  const [reindexingIds, setReindexingIds] = useState<Set<string>>(() => new Set());
  const [routingReindexIds, setRoutingReindexIds] = useState<string[]>([]);
  const [justSwitchedEmbedding, setJustSwitchedEmbedding] = useState(false);

  const catalogQuery = useQuery({
    queryKey: queryKeys.providers.catalog(),
    queryFn: ({ signal }) => getProviderCatalog(signal),
    staleTime: 60_000,
  });

  const settingsQuery = useQuery({
    queryKey: queryKeys.providers.settings(),
    queryFn: ({ signal }) => getProviderSettings(signal),
    staleTime: 15_000,
  });

  const usageQuery = useQuery({
    queryKey: queryKeys.providers.usage({ window: usageWindow }),
    queryFn: ({ signal }) => getProviderUsage({ window: usageWindow }, signal),
    staleTime: 15_000,
  });

  const handleSaveCredential = useCallback(
    async (args: SaveCredentialArgs) => {
      setSavingProviders((prev) => addToSet(prev, args.providerId));
      try {
        await putProviderCredential(args.providerId, {
          api_key: args.api_key,
          custom_base_url: args.custom_base_url,
          is_active: args.is_active,
          data_collection_deny: args.data_collection_deny,
        });
        await queryClient.invalidateQueries({ queryKey: queryKeys.providers.settings() });
      } finally {
        setSavingProviders((prev) => removeFromSet(prev, args.providerId));
      }
    },
    [queryClient],
  );

  const handleTestConnection = useCallback(
    async (args: TestCredentialArgs): Promise<ProbeResponse> => {
      setTestingProviders((prev) => addToSet(prev, args.providerId));
      try {
        const result = await testProviderConnection(args.providerId, {
          api_key: args.api_key,
          custom_base_url: args.custom_base_url,
        });
        await queryClient.invalidateQueries({ queryKey: queryKeys.providers.settings() });
        return result;
      } finally {
        setTestingProviders((prev) => removeFromSet(prev, args.providerId));
      }
    },
    [queryClient],
  );

  const handleRemoveCredential = useCallback(
    async (providerId: string) => {
      setRemovingProviders((prev) => addToSet(prev, providerId));
      try {
        await deleteProviderCredential(providerId);
        await queryClient.invalidateQueries({ queryKey: queryKeys.providers.settings() });
      } finally {
        setRemovingProviders((prev) => removeFromSet(prev, providerId));
      }
    },
    [queryClient],
  );

  const handleSaveRouting = useCallback(
    async (
      assignments: Array<{
        role: ProviderRole;
        provider_id: string | null;
        model_id: string | null;
      }>,
    ): Promise<RoutingUpdateResponse> => {
      setIsSavingRouting(true);
      try {
        const res = await putRoutingMatrix({ assignments });
        if (res.reindex_required) {
          setJustSwitchedEmbedding(true);
          setRoutingReindexIds(res.affected_workspace_ids);
        } else {
          setJustSwitchedEmbedding(false);
          setRoutingReindexIds([]);
        }
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: queryKeys.providers.settings() }),
          queryClient.invalidateQueries({ queryKey: queryKeys.workspaces.list() }),
        ]);
        return res;
      } finally {
        setIsSavingRouting(false);
      }
    },
    [queryClient],
  );

  const handleSaveFallbackOrder = useCallback(
    async (
      roleGroup: FallbackRoleGroup,
      items: Array<{
        provider_id: string;
        model_id: string;
        priority_order: number;
        is_enabled: boolean;
      }>,
    ) => {
      setIsSavingFallback(true);
      try {
        await putFallbackOrder({ role_group: roleGroup, items });
        await queryClient.invalidateQueries({ queryKey: queryKeys.providers.settings() });
      } finally {
        setIsSavingFallback(false);
      }
    },
    [queryClient],
  );

  const handleReindexWorkspace = useCallback(
    async (workspaceId: string) => {
      setReindexingIds((prev) => addToSet(prev, workspaceId));
      try {
        await reindexWorkspace(workspaceId);
        toast.success("Workspace re-index queued. Track progress in the Document Library.");
        setRoutingReindexIds((prev) => prev.filter((id) => id !== workspaceId));
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: queryKeys.workspaces.list() }),
          queryClient.invalidateQueries({ queryKey: queryKeys.documents.lists(workspaceId) }),
        ]);
      } catch (error) {
        toast.error(
          error instanceof ApiError ? error.message : "Could not queue workspace re-index.",
        );
      } finally {
        setReindexingIds((prev) => removeFromSet(prev, workspaceId));
      }
    },
    [queryClient],
  );

  const affectedWorkspaces = useMemo(() => {
    const idSet = new Set(routingReindexIds);
    return state.workspaces.filter((ws) => ws.reindex_required || idSet.has(ws.id));
  }, [routingReindexIds, state.workspaces]);

  if (catalogQuery.isPending || settingsQuery.isPending) {
    return <SettingsSkeleton />;
  }

  if (catalogQuery.isError || settingsQuery.isError || !catalogQuery.data || !settingsQuery.data) {
    const err = catalogQuery.error ?? settingsQuery.error;
    return (
      <div className="mx-auto w-full max-w-6xl px-4 py-8 sm:px-6">
        <h1 className="text-foreground text-xl font-semibold tracking-tight">Provider Settings</h1>
        <Card className="border-status-unresolved-border bg-status-unresolved-bg text-status-unresolved-fg mt-5 flex flex-col items-start gap-3 p-5 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-start gap-2.5">
            <AlertCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
            <div className="space-y-1">
              <p className="text-sm font-semibold">Unable to load provider settings</p>
              <p className="text-xs opacity-95">
                {err instanceof ApiError
                  ? err.message
                  : "Check backend connectivity and retry loading provider catalog and credentials."}
              </p>
            </div>
          </div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => {
              void catalogQuery.refetch();
              void settingsQuery.refetch();
            }}
            className="border-status-unresolved-border bg-card text-foreground hover:bg-surface-subtle shrink-0"
          >
            <RefreshCw className="size-3.5" aria-hidden="true" />
            <span>Retry</span>
          </Button>
        </Card>
      </div>
    );
  }

  const catalog = catalogQuery.data;
  const settings = settingsQuery.data;

  return (
    <div className="mx-auto w-full max-w-6xl space-y-8 px-4 py-6 sm:px-6 lg:py-8">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0 space-y-1">
          <h1 className="text-foreground text-xl font-semibold tracking-tight">
            Provider Settings
          </h1>
          <p className="text-muted-foreground max-w-prose text-sm leading-relaxed">
            Manage encrypted Bring Your Own Key (BYOK) credentials, assign catalog models to
            pipeline roles, configure automatic rate-limit failover, and monitor usage.
          </p>
        </div>

        {meta.isDemoActive ? (
          <Badge variant="medium" className="shrink-0 self-start">
            <Lock className="size-3" aria-hidden="true" />
            Demo Corpus Read-Only
          </Badge>
        ) : null}
      </div>

      <ReindexWarningBanner
        affectedWorkspaces={affectedWorkspaces}
        justSwitched={justSwitchedEmbedding}
        reindexingIds={reindexingIds}
        onReindexWorkspace={(wsId) => {
          void handleReindexWorkspace(wsId);
        }}
      />

      <section aria-labelledby="providers-heading" className="space-y-3">
        <div className="space-y-0.5">
          <h2 id="providers-heading" className="text-foreground text-base font-semibold">
            API Keys &amp; Providers
          </h2>
          <p className="text-muted-foreground text-xs">
            Keys are write-only, encrypted server-side, and never stored in browser storage.
          </p>
        </div>

        <ProviderCardGrid
          catalog={catalog}
          credentials={settings.credentials}
          savingProviders={savingProviders}
          testingProviders={testingProviders}
          removingProviders={removingProviders}
          onSaveCredential={handleSaveCredential}
          onTestConnection={handleTestConnection}
          onRemoveCredential={handleRemoveCredential}
        />
      </section>

      <section aria-labelledby="routing-heading" className="space-y-3">
        <RoutingMatrix
          catalog={catalog}
          routingMatrix={settings.routing_matrix}
          isSaving={isSavingRouting}
          onSaveRouting={handleSaveRouting}
        />
      </section>

      <section aria-labelledby="fallback-heading" className="space-y-3">
        <FallbackPriorityList
          catalog={catalog}
          fallbackPriorities={settings.fallback_priorities}
          cooldowns={settings.cooldowns}
          isSaving={isSavingFallback}
          onSaveOrder={handleSaveFallbackOrder}
        />
      </section>

      <section aria-labelledby="usage-heading" className="space-y-3">
        <UsageQuotaPanel
          window={usageWindow}
          onWindowChange={setUsageWindow}
          usage={usageQuery.data ?? null}
          catalog={catalog}
          isLoading={usageQuery.isPending}
          isError={usageQuery.isError}
          onRetry={() => {
            void usageQuery.refetch();
          }}
        />
      </section>
    </div>
  );
}
