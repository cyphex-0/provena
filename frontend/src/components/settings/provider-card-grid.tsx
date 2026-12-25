"use client";

import { Eye, EyeOff, KeyRound, Loader2, ShieldAlert, Trash2, Zap } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import type {
  CredentialCardResponse,
  ProbeResponse,
  ProviderCatalogResponse,
} from "@/lib/api/endpoints/providers";
import { ApiError } from "@/lib/api/errors";
import { subscribeSessionReset } from "@/lib/state/auth-store";
import { cn } from "@/lib/utils";

import {
  formatMaskedPreview,
  getPrivacyTierLabel,
  partitionProviderCards,
  validateCredentialDraft,
  type MergedProviderCardItem,
} from "./settings-utils";
import { TestConnectionBadge } from "./test-connection-badge";

export interface SaveCredentialArgs {
  providerId: string;
  api_key: string | null;
  custom_base_url: string | null;
  is_active: boolean;
  data_collection_deny: boolean;
}

export interface TestCredentialArgs {
  providerId: string;
  api_key: string | null;
  custom_base_url: string | null;
}

export interface ProviderCardGridProps {
  catalog: ProviderCatalogResponse;
  credentials: readonly CredentialCardResponse[];
  savingProviders: ReadonlySet<string>;
  testingProviders: ReadonlySet<string>;
  removingProviders: ReadonlySet<string>;
  onSaveCredential: (args: SaveCredentialArgs) => Promise<void>;
  onTestConnection: (args: TestCredentialArgs) => Promise<ProbeResponse>;
  onRemoveCredential: (providerId: string) => Promise<void>;
}

const CATEGORY_LABELS: Record<"chat" | "vision" | "embedding" | "reranker", string> = {
  chat: "Chat",
  vision: "Vision",
  embedding: "Embedding",
  reranker: "Reranker",
};

interface ProviderCardItemProps {
  item: MergedProviderCardItem;
  isSaving: boolean;
  isTesting: boolean;
  isRemoving: boolean;
  onSaveCredential: (args: SaveCredentialArgs) => Promise<void>;
  onTestConnection: (args: TestCredentialArgs) => Promise<ProbeResponse>;
  onRemoveCredential: (providerId: string) => Promise<void>;
}

function ProviderCardItem({
  item,
  isSaving,
  isTesting,
  isRemoving,
  onSaveCredential,
  onTestConnection,
  onRemoveCredential,
}: ProviderCardItemProps) {
  const { provider, credential, categories } = item;
  const providerId = provider.id;

  const isActive = credential?.is_active ?? true;
  const dataCollectionDeny = credential?.data_collection_deny ?? false;
  const serverCustomUrl = credential?.custom_base_url ?? "";
  const maskedPreview = formatMaskedPreview(credential);
  const hasSavedKey = Boolean(credential?.has_key);

  const [draftKey, setDraftKey] = useState("");
  const [revealDraft, setRevealDraft] = useState(false);
  const [draftCustomUrl, setDraftCustomUrl] = useState<string | null>(null);
  const [fieldError, setFieldError] = useState<{
    field: "api_key" | "custom_base_url";
    message: string;
  } | null>(null);
  const [localProbe, setLocalProbe] = useState<ProbeResponse | null>(null);
  const [removeDialogOpen, setRemoveDialogOpen] = useState(false);

  const isMountedRef = useRef(true);
  const effectiveCustomUrl = draftCustomUrl ?? serverCustomUrl;

  const clearDraftKey = useCallback(() => {
    setDraftKey("");
    setRevealDraft(false);
  }, []);

  // Wipe unsaved in-memory API key drafts on session reset and unmount.
  useEffect(() => {
    isMountedRef.current = true;
    const unsubscribe = subscribeSessionReset(() => {
      setDraftKey("");
      setRevealDraft(false);
      setDraftCustomUrl(null);
      setFieldError(null);
      setLocalProbe(null);
    });
    return () => {
      isMountedRef.current = false;
      unsubscribe();
    };
  }, []);

  const isAnyPending = isSaving || isTesting || isRemoving;

  const handleSave = async (overrides?: { isActive?: boolean; dataCollectionDeny?: boolean }) => {
    setFieldError(null);
    const nextIsActive = overrides?.isActive ?? isActive;
    const nextDeny = overrides?.dataCollectionDeny ?? dataCollectionDeny;

    const validated = validateCredentialDraft({
      apiKey: overrides ? "" : draftKey,
      customBaseUrl: effectiveCustomUrl,
      requiresCustomBaseUrl: provider.requires_custom_base_url,
      isActive: nextIsActive,
      dataCollectionDeny: nextDeny,
    });

    if (!validated.ok) {
      setFieldError({ field: validated.field, message: validated.fieldError });
      return;
    }

    try {
      await onSaveCredential({
        providerId,
        ...validated.payload,
      });
      if (isMountedRef.current) {
        if (!overrides) {
          clearDraftKey();
          setDraftCustomUrl(null);
        }
        toast.success(
          overrides
            ? `${provider.display_name} preferences updated.`
            : `${provider.display_name} credentials saved.`,
        );
      }
    } catch (error) {
      if (isMountedRef.current) {
        const message =
          error instanceof ApiError ? error.message : "Could not save provider settings.";
        toast.error(message);
      }
    }
  };

  const handleTest = async () => {
    setFieldError(null);
    const trimmedUrl = effectiveCustomUrl.trim();
    if (provider.requires_custom_base_url && trimmedUrl) {
      const check = validateCredentialDraft({
        apiKey: "",
        customBaseUrl: trimmedUrl,
        requiresCustomBaseUrl: true,
        isActive,
        dataCollectionDeny,
      });
      if (!check.ok && check.field === "custom_base_url") {
        setFieldError({ field: "custom_base_url", message: check.fieldError });
        return;
      }
    }

    try {
      const result = await onTestConnection({
        providerId,
        api_key: draftKey.trim() ? draftKey.trim() : null,
        custom_base_url: provider.requires_custom_base_url ? trimmedUrl || null : null,
      });
      if (isMountedRef.current) {
        setLocalProbe(result);
      }
    } catch (error) {
      if (isMountedRef.current) {
        const message =
          error instanceof ApiError ? error.message : "Connection probe failed. Please retry.";
        setLocalProbe({
          ok: false,
          latency_ms: 0,
          error_code: error instanceof ApiError ? error.code : "PROBE_ERROR",
          error_message: message,
        });
      }
    }
  };

  const handleRemove = async () => {
    try {
      await onRemoveCredential(providerId);
      if (isMountedRef.current) {
        clearDraftKey();
        setDraftCustomUrl(null);
        setLocalProbe(null);
        setRemoveDialogOpen(false);
        toast.success(`${provider.display_name} key removed.`);
      }
    } catch (error) {
      if (isMountedRef.current) {
        const message = error instanceof ApiError ? error.message : "Could not remove API key.";
        toast.error(message);
      }
    }
  };

  const probeStatus = localProbe
    ? localProbe.ok
      ? "ok"
      : "error"
    : (credential?.last_test_status ?? null);
  const probeLatency = localProbe
    ? localProbe.latency_ms
    : (credential?.last_test_latency_ms ?? null);
  const probeErrorCode = localProbe ? localProbe.error_code : null;
  const probeErrorMessage = localProbe
    ? localProbe.error_message
    : (credential?.last_test_error ?? null);

  const keyInputId = `provider-key-${providerId}`;
  const urlInputId = `provider-url-${providerId}`;
  const activeSwitchId = `provider-active-${providerId}`;
  const denySwitchId = `provider-deny-${providerId}`;
  const isFreeTierLogging = provider.privacy_tier === "free_tier_logs_prompts";

  const canSave =
    !isAnyPending &&
    (draftKey.trim().length > 0 || (provider.requires_custom_base_url && draftCustomUrl !== null));

  return (
    <Card data-slot={`provider-card-${providerId}`} className="flex h-full flex-col gap-4 py-4">
      <CardHeader className="gap-2 px-4">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0 space-y-1">
            <CardTitle className="truncate text-sm font-semibold">
              {provider.display_name}
            </CardTitle>
            <div className="flex flex-wrap items-center gap-1.5">
              {categories.map((cat) => (
                <Badge key={cat} variant="secondary" className="px-2 py-0 text-[11px]">
                  {CATEGORY_LABELS[cat]}
                </Badge>
              ))}
              {provider.has_system_key ? (
                <Badge variant="crossChecked" className="px-2 py-0 text-[11px]">
                  System pool
                </Badge>
              ) : null}
              <Badge
                variant={isFreeTierLogging ? "medium" : "outline"}
                className="px-2 py-0 text-[11px]"
              >
                {getPrivacyTierLabel(provider.privacy_tier)}
              </Badge>
            </div>
          </div>

          <div className="flex shrink-0 items-center gap-2 pt-0.5">
            <label
              htmlFor={activeSwitchId}
              className="text-muted-foreground cursor-pointer text-xs font-medium select-none"
            >
              {isActive ? "Active" : "Paused"}
            </label>
            <Switch
              id={activeSwitchId}
              checked={isActive}
              disabled={isAnyPending}
              aria-label={`Enable ${provider.display_name}`}
              onCheckedChange={(checked) => {
                void handleSave({ isActive: checked });
              }}
            />
          </div>
        </div>

        <CardDescription className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <span className="inline-flex min-w-0 items-center gap-1.5">
            <KeyRound className="size-3.5 shrink-0" aria-hidden="true" />
            {maskedPreview ? (
              <span className="text-foreground font-mono tabular-nums" translate="no">
                {maskedPreview}
              </span>
            ) : provider.has_system_key ? (
              <span>Using system free-tier key</span>
            ) : (
              <span>No BYOK key saved</span>
            )}
          </span>
        </CardDescription>
      </CardHeader>

      <CardContent className="flex flex-1 flex-col gap-3 px-4">
        <div className="space-y-1.5">
          <label htmlFor={keyInputId} className="text-foreground block text-xs font-medium">
            {hasSavedKey ? "Replace API Key (write-only)" : "API Key (write-only)"}
          </label>
          <div className="flex items-center gap-1.5">
            <Input
              id={keyInputId}
              name={`api_key_${providerId}`}
              type={revealDraft ? "text" : "password"}
              value={draftKey}
              onChange={(event) => {
                setDraftKey(event.target.value);
                if (fieldError?.field === "api_key") {
                  setFieldError(null);
                }
              }}
              placeholder={hasSavedKey ? "Paste a new key to replace…" : "Paste provider API key…"}
              autoComplete="new-password"
              spellCheck={false}
              disabled={isAnyPending}
              aria-invalid={fieldError?.field === "api_key" ? true : undefined}
              className="h-8 font-mono text-xs"
            />
            <Button
              type="button"
              variant="outline"
              size="icon-sm"
              disabled={!draftKey || isAnyPending}
              onClick={() => setRevealDraft((prev) => !prev)}
              aria-label={revealDraft ? "Hide typed API key" : "Show typed API key"}
              title={revealDraft ? "Hide unsaved input" : "Show unsaved input"}
            >
              {revealDraft ? (
                <EyeOff className="size-3.5" aria-hidden="true" />
              ) : (
                <Eye className="size-3.5" aria-hidden="true" />
              )}
            </Button>
          </div>
          {fieldError?.field === "api_key" ? (
            <p className="text-status-unresolved-fg text-xs">{fieldError.message}</p>
          ) : (
            <p className="text-muted-foreground text-[11px] leading-relaxed">
              Encrypted server-side with envelope encryption. Never stored in browser storage.
            </p>
          )}
        </div>

        {provider.requires_custom_base_url ? (
          <div className="space-y-1.5">
            <label htmlFor={urlInputId} className="text-foreground block text-xs font-medium">
              Base URL
            </label>
            <Input
              id={urlInputId}
              name={`custom_base_url_${providerId}`}
              type="url"
              value={effectiveCustomUrl}
              onChange={(event) => {
                setDraftCustomUrl(event.target.value);
                if (fieldError?.field === "custom_base_url") {
                  setFieldError(null);
                }
              }}
              placeholder="https://api.example.com/v1…"
              autoComplete="off"
              spellCheck={false}
              disabled={isAnyPending}
              aria-invalid={fieldError?.field === "custom_base_url" ? true : undefined}
              className="h-8 font-mono text-xs"
            />
            {fieldError?.field === "custom_base_url" ? (
              <p className="text-status-unresolved-fg text-xs">{fieldError.message}</p>
            ) : (
              <p className="text-muted-foreground text-[11px] leading-relaxed">
                HTTPS enforced in production; private, loopback, and metadata IPs are blocked.
              </p>
            )}
          </div>
        ) : null}

        {provider.supports_data_collection_deny ? (
          <div className="border-border bg-surface-subtle/60 flex items-start justify-between gap-3 rounded-lg border px-3 py-2.5">
            <div className="min-w-0 space-y-0.5">
              <label
                htmlFor={denySwitchId}
                className="text-foreground block cursor-pointer text-xs font-medium"
              >
                Deny data collection (<code className="text-[11px]">data_collection: deny</code>)
              </label>
              <p className="text-muted-foreground text-[11px] leading-relaxed">
                Restricts routing to providers that do not retain prompts; narrows eligible
                free-tier pools.
              </p>
            </div>
            <Switch
              id={denySwitchId}
              checked={dataCollectionDeny}
              disabled={isAnyPending}
              aria-label={`Deny data collection for ${provider.display_name}`}
              onCheckedChange={(checked) => {
                void handleSave({ dataCollectionDeny: checked });
              }}
              className="mt-0.5"
            />
          </div>
        ) : null}

        <div
          className={cn(
            "flex items-start gap-2 rounded-lg border px-3 py-2 text-[11px] leading-relaxed",
            isFreeTierLogging
              ? "border-status-medium-border bg-status-medium-bg text-status-medium-fg"
              : "border-border bg-surface-subtle/40 text-muted-foreground",
          )}
        >
          <ShieldAlert className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
          <p className="min-w-0 break-words">{provider.privacy_notice}</p>
        </div>

        <TestConnectionBadge
          status={probeStatus}
          latencyMs={probeLatency}
          errorCode={probeErrorCode}
          errorMessage={probeErrorMessage}
          isTesting={isTesting}
        />
      </CardContent>

      <CardFooter className="border-border mt-auto flex flex-wrap items-center justify-between gap-2 border-t px-4 pt-3">
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            size="sm"
            disabled={!canSave}
            onClick={() => {
              void handleSave();
            }}
          >
            {isSaving ? <Loader2 className="size-3.5 animate-spin" aria-hidden="true" /> : null}
            <span>
              {isSaving
                ? "Saving…"
                : hasSavedKey && draftKey.trim().length === 0
                  ? "Save Settings"
                  : "Save Key"}
            </span>
          </Button>

          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={
              isAnyPending || (!hasSavedKey && !provider.has_system_key && !draftKey.trim())
            }
            onClick={() => {
              void handleTest();
            }}
          >
            {isTesting ? (
              <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
            ) : (
              <Zap className="size-3.5" aria-hidden="true" />
            )}
            <span>{isTesting ? "Testing…" : "Test Connection"}</span>
          </Button>
        </div>

        {hasSavedKey ? (
          <AlertDialog open={removeDialogOpen} onOpenChange={setRemoveDialogOpen}>
            <AlertDialogTrigger asChild>
              <Button
                type="button"
                size="sm"
                variant="ghost"
                disabled={isAnyPending}
                className="text-status-unresolved-fg hover:bg-status-unresolved-bg hover:text-status-unresolved-fg"
              >
                <Trash2 className="size-3.5" aria-hidden="true" />
                <span>Remove Key</span>
              </Button>
            </AlertDialogTrigger>
            <AlertDialogContent>
              <AlertDialogHeader>
                <AlertDialogTitle>Remove {provider.display_name} API key?</AlertDialogTitle>
                <AlertDialogDescription>
                  This permanently deletes the encrypted key stored for{" "}
                  <span className="text-foreground font-medium">{provider.display_name}</span>.{" "}
                  {provider.has_system_key
                    ? "Requests will revert to the system free-tier pool where eligible."
                    : "Models requiring this provider will be skipped until a new key is added."}
                </AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter>
                <AlertDialogCancel disabled={isRemoving}>Cancel</AlertDialogCancel>
                <AlertDialogAction
                  disabled={isRemoving}
                  onClick={(event) => {
                    event.preventDefault();
                    void handleRemove();
                  }}
                >
                  {isRemoving ? "Removing…" : "Remove Key"}
                </AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>
        ) : null}
      </CardFooter>
    </Card>
  );
}

export function ProviderCardGrid({
  catalog,
  credentials,
  savingProviders,
  testingProviders,
  removingProviders,
  onSaveCredential,
  onTestConnection,
  onRemoveCredential,
}: ProviderCardGridProps) {
  const { primaryProviders, retrievalProviders } = partitionProviderCards(catalog, credentials);

  if (catalog.providers.length === 0) {
    return (
      <Card className="p-6 text-center">
        <p className="text-foreground text-sm font-medium">No providers configured in catalog</p>
        <p className="text-muted-foreground mt-1 text-xs">
          Populate the backend provider catalog to configure BYOK keys and test connections.
        </p>
      </Card>
    );
  }

  return (
    <div className="space-y-6" data-slot="provider-card-grid">
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
        {primaryProviders.map((item) => (
          <ProviderCardItem
            key={item.provider.id}
            item={item}
            isSaving={savingProviders.has(item.provider.id)}
            isTesting={testingProviders.has(item.provider.id)}
            isRemoving={removingProviders.has(item.provider.id)}
            onSaveCredential={onSaveCredential}
            onTestConnection={onTestConnection}
            onRemoveCredential={onRemoveCredential}
          />
        ))}
      </div>

      {retrievalProviders.length > 0 ? (
        <div className="space-y-3">
          <div className="space-y-0.5">
            <h3 className="text-foreground text-sm font-semibold tracking-tight">
              Embedding &amp; Reranker Providers
            </h3>
            <p className="text-muted-foreground text-xs">
              Configure dedicated keys for vector indexing and optional second-stage reranking.
            </p>
          </div>
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
            {retrievalProviders.map((item) => (
              <ProviderCardItem
                key={item.provider.id}
                item={item}
                isSaving={savingProviders.has(item.provider.id)}
                isTesting={testingProviders.has(item.provider.id)}
                isRemoving={removingProviders.has(item.provider.id)}
                onSaveCredential={onSaveCredential}
                onTestConnection={onTestConnection}
                onRemoveCredential={onRemoveCredential}
              />
            ))}
          </div>
        </div>
      ) : null}
    </div>
  );
}
