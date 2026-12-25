"use client";

import { AlertTriangle, Check, Loader2, RotateCcw } from "lucide-react";
import { useMemo, useState } from "react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader } from "@/components/ui/card";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import type {
  ProviderCatalogResponse,
  ProviderSettingsResponse,
  RoutingUpdateResponse,
} from "@/lib/api/endpoints/providers";
import { ApiError } from "@/lib/api/errors";
import { RoutingUpdateSchema, type ProviderRole } from "@/lib/schemas/providers";
import { cn } from "@/lib/utils";

import {
  DEFAULT_MODEL_SENTINEL,
  DISABLED_ROLE_SENTINEL,
  ROUTING_ROLE_META,
  decodeModelOption,
  encodeModelOption,
  findEmbeddingProfile,
  formatTokenBudget,
  getModelOptionsForRole,
  getVerificationBadgeMeta,
  isTightTpmModel,
  type RoleMeta,
  type RoleModelOption,
} from "./settings-utils";

export interface RoutingMatrixProps {
  catalog: ProviderCatalogResponse;
  routingMatrix: ProviderSettingsResponse["routing_matrix"];
  isSaving: boolean;
  onSaveRouting: (
    assignments: Array<{ role: ProviderRole; provider_id: string | null; model_id: string | null }>,
  ) => Promise<RoutingUpdateResponse>;
}

function resolveInitialSelection(
  role: ProviderRole,
  routingMatrix: ProviderSettingsResponse["routing_matrix"],
): string {
  const entry = routingMatrix[role];
  if (entry && entry.provider_id && entry.model_id) {
    return encodeModelOption(entry.provider_id, entry.model_id);
  }
  return DEFAULT_MODEL_SENTINEL;
}

function RoutingRoleRow({
  meta,
  options,
  selectedValue,
  savedValue,
  catalog,
  isSaving,
  onChange,
}: {
  meta: RoleMeta;
  options: RoleModelOption[];
  selectedValue: string;
  savedValue: string;
  catalog: ProviderCatalogResponse;
  isSaving: boolean;
  onChange: (value: string) => void;
}) {
  const selectedOption = options.find((opt) => opt.value === selectedValue) ?? null;
  const decodedSelected = decodeModelOption(selectedValue);
  const decodedSaved = decodeModelOption(savedValue);

  const selectedProfile =
    meta.role === "embedding"
      ? findEmbeddingProfile(catalog, decodedSelected.provider_id, decodedSelected.model_id)
      : null;
  const savedProfile =
    meta.role === "embedding"
      ? findEmbeddingProfile(catalog, decodedSaved.provider_id, decodedSaved.model_id)
      : null;

  const embeddingSpaceChanged =
    meta.role === "embedding" &&
    selectedValue !== savedValue &&
    (selectedProfile?.space_key ?? selectedValue) !== (savedProfile?.space_key ?? savedValue);

  const tightTpm = selectedOption ? isTightTpmModel(selectedOption.model) : false;
  const verificationMeta = selectedOption
    ? getVerificationBadgeMeta(selectedOption.model.verification_status)
    : null;
  const isDirty = selectedValue !== savedValue;
  const selectId = `routing-select-${meta.role}`;

  return (
    <div
      data-slot={`routing-row-${meta.role}`}
      className={cn(
        "border-border flex flex-col gap-3 border-b py-4 last:border-b-0 lg:grid lg:grid-cols-[minmax(0,1fr)_minmax(280px,360px)] lg:items-start lg:gap-6",
        isDirty && "bg-surface-subtle/40 -mx-4 px-4 lg:-mx-5 lg:px-5",
      )}
    >
      <div className="min-w-0 space-y-1.5">
        <div className="flex flex-wrap items-center gap-2">
          <label htmlFor={selectId} className="text-foreground text-sm font-semibold">
            {meta.label}
          </label>
          <Badge variant={meta.tier === "core" ? "secondary" : "outline"} className="text-[11px]">
            {meta.tier === "core" ? "Core" : "Optional"}
          </Badge>
          {isDirty ? (
            <Badge variant="crossChecked" className="text-[11px]">
              Unsaved
            </Badge>
          ) : null}
        </div>
        <p className="text-muted-foreground max-w-prose text-xs leading-relaxed">
          {meta.description}
        </p>

        {selectedOption ? (
          <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
            {verificationMeta ? (
              <Badge variant={verificationMeta.variant} className="px-2 py-0 text-[11px]">
                {verificationMeta.label}
              </Badge>
            ) : null}
            {selectedOption.model.is_free_tier ? (
              <Badge variant="outline" className="px-2 py-0 text-[11px]">
                Free tier
              </Badge>
            ) : null}
            {selectedOption.model.is_preview ? (
              <Badge variant="medium" className="px-2 py-0 text-[11px]">
                Preview
              </Badge>
            ) : null}
            {selectedOption.model.max_request_tokens > 0 ? (
              <span className="text-muted-foreground font-mono text-[11px] tabular-nums">
                {formatTokenBudget(selectedOption.model.max_request_tokens)} max req
              </span>
            ) : null}
            {selectedOption.model.tpm_limit !== null ? (
              <span className="text-muted-foreground font-mono text-[11px] tabular-nums">
                {formatTokenBudget(selectedOption.model.tpm_limit)} TPM
              </span>
            ) : null}
            {selectedProfile ? (
              <span className="text-muted-foreground font-mono text-[11px] tabular-nums">
                {selectedProfile.indexed_dims}-dim
                {selectedProfile.mrl_truncate_to !== null
                  ? ` (MRL ${selectedProfile.native_dims}→${selectedProfile.mrl_truncate_to})`
                  : ""}
              </span>
            ) : null}
          </div>
        ) : null}

        {tightTpm && selectedOption ? (
          <div className="border-status-medium-border bg-status-medium-bg text-status-medium-fg mt-1 inline-flex max-w-full items-center gap-1.5 rounded-lg border px-2.5 py-1 text-[11px] leading-snug">
            <AlertTriangle className="size-3.5 shrink-0" aria-hidden="true" />
            <span>
              Tight TPM limit ({formatTokenBudget(selectedOption.model.tpm_limit)} TPM) — suited for
              compact routing/grading prompts only.
            </span>
          </div>
        ) : null}

        {embeddingSpaceChanged ? (
          <div className="border-status-medium-border bg-status-medium-bg text-status-medium-fg mt-1 inline-flex max-w-full items-center gap-1.5 rounded-lg border px-2.5 py-1 text-[11px] leading-snug">
            <AlertTriangle className="size-3.5 shrink-0" aria-hidden="true" />
            <span>
              Switching embedding spaces requires re-indexing existing workspaces before vector
              queries resume.
            </span>
          </div>
        ) : null}
      </div>

      <div className="w-full min-w-0">
        <Select value={selectedValue} onValueChange={onChange} disabled={isSaving}>
          <SelectTrigger id={selectId} className="w-full max-w-full">
            <SelectValue placeholder="Select a catalog model…" />
          </SelectTrigger>
          <SelectContent className="max-w-[calc(100vw-2rem)]">
            {meta.allowDefault ? (
              <SelectItem value={DEFAULT_MODEL_SENTINEL}>Use catalog default</SelectItem>
            ) : null}
            {meta.allowDisable ? (
              <SelectItem value={DISABLED_ROLE_SENTINEL}>Disabled (RRF only)</SelectItem>
            ) : null}
            {options.map((opt) => {
              const isTight = isTightTpmModel(opt.model);
              return (
                <SelectItem key={opt.value} value={opt.value}>
                  <span className="flex min-w-0 items-center gap-2">
                    <span className="truncate">
                      {opt.providerName} · {opt.modelId}
                    </span>
                    {opt.embeddingProfile ? (
                      <span className="text-muted-foreground shrink-0 font-mono text-[11px] tabular-nums">
                        {opt.embeddingProfile.indexed_dims}d
                      </span>
                    ) : null}
                    {isTight ? (
                      <span className="text-status-medium-fg shrink-0 text-[11px]">Tight TPM</span>
                    ) : null}
                  </span>
                </SelectItem>
              );
            })}
          </SelectContent>
        </Select>
      </div>
    </div>
  );
}

export function RoutingMatrix({
  catalog,
  routingMatrix,
  isSaving,
  onSaveRouting,
}: RoutingMatrixProps) {
  const savedSelections = useMemo(() => {
    const map: Record<ProviderRole, string> = {
      vision_parser: resolveInitialSelection("vision_parser", routingMatrix),
      fast_router: resolveInitialSelection("fast_router", routingMatrix),
      final_synthesizer: resolveInitialSelection("final_synthesizer", routingMatrix),
      embedding: resolveInitialSelection("embedding", routingMatrix),
      reranker: resolveInitialSelection("reranker", routingMatrix),
      eval_judge: resolveInitialSelection("eval_judge", routingMatrix),
    };
    return map;
  }, [routingMatrix]);

  const [draftOverrides, setDraftOverrides] = useState<Partial<Record<ProviderRole, string>>>({});

  const optionsByRole = useMemo(() => {
    const map = {} as Record<ProviderRole, RoleModelOption[]>;
    for (const meta of ROUTING_ROLE_META) {
      map[meta.role] = getModelOptionsForRole(meta.role, catalog);
    }
    return map;
  }, [catalog]);

  const effectiveSelections = useMemo(() => {
    const map = { ...savedSelections };
    for (const meta of ROUTING_ROLE_META) {
      const override = draftOverrides[meta.role];
      if (override !== undefined) {
        map[meta.role] = override;
      }
    }
    return map;
  }, [draftOverrides, savedSelections]);

  const changedRoles = useMemo(
    () =>
      ROUTING_ROLE_META.filter(
        (meta) => effectiveSelections[meta.role] !== savedSelections[meta.role],
      ).map((meta) => meta.role),
    [effectiveSelections, savedSelections],
  );

  const isDirty = changedRoles.length > 0;
  const coreRoles = ROUTING_ROLE_META.filter((r) => r.tier === "core");
  const optionalRoles = ROUTING_ROLE_META.filter((r) => r.tier === "optional");

  const handleSave = async () => {
    if (!isDirty || isSaving) {
      return;
    }

    const assignments = changedRoles.map((role) => {
      const decoded = decodeModelOption(effectiveSelections[role]);
      return {
        role,
        provider_id: decoded.provider_id,
        model_id: decoded.model_id,
      };
    });

    const parsed = RoutingUpdateSchema.safeParse({ assignments });
    if (!parsed.success) {
      toast.error(parsed.error.issues[0]?.message ?? "Invalid routing configuration.");
      return;
    }

    try {
      const res = await onSaveRouting(assignments);
      setDraftOverrides({});
      if (res.reindex_required) {
        toast.warning(
          "Routing saved. Re-index affected workspaces to activate the new embedding space.",
        );
      } else {
        toast.success("Routing assignments saved.");
      }
    } catch (error) {
      toast.error(
        error instanceof ApiError ? error.message : "Could not save routing assignments.",
      );
    }
  };

  return (
    <Card data-slot="routing-matrix">
      <CardHeader className="gap-1.5">
        <h2 id="routing-heading" className="text-base leading-snug font-semibold tracking-tight">
          Task-Based Routing Matrix
        </h2>
        <CardDescription>
          Assign models dynamically from the loaded catalog across core pipeline roles and optional
          retrieval/evaluation overrides.
        </CardDescription>
      </CardHeader>

      <CardContent className="space-y-6">
        <div className="space-y-1">
          <h3 className="text-foreground text-xs font-semibold">Core Pipeline Roles</h3>
          <div>
            {coreRoles.map((meta) => (
              <RoutingRoleRow
                key={meta.role}
                meta={meta}
                options={optionsByRole[meta.role]}
                selectedValue={effectiveSelections[meta.role]}
                savedValue={savedSelections[meta.role]}
                catalog={catalog}
                isSaving={isSaving}
                onChange={(value) => {
                  setDraftOverrides((prev) => {
                    if (value === savedSelections[meta.role]) {
                      const next = { ...prev };
                      delete next[meta.role];
                      return next;
                    }
                    return { ...prev, [meta.role]: value };
                  });
                }}
              />
            ))}
          </div>
        </div>

        <div className="space-y-1">
          <h3 className="text-foreground text-xs font-semibold">Optional Roles</h3>
          <div>
            {optionalRoles.map((meta) => (
              <RoutingRoleRow
                key={meta.role}
                meta={meta}
                options={optionsByRole[meta.role]}
                selectedValue={effectiveSelections[meta.role]}
                savedValue={savedSelections[meta.role]}
                catalog={catalog}
                isSaving={isSaving}
                onChange={(value) => {
                  setDraftOverrides((prev) => {
                    if (value === savedSelections[meta.role]) {
                      const next = { ...prev };
                      delete next[meta.role];
                      return next;
                    }
                    return { ...prev, [meta.role]: value };
                  });
                }}
              />
            ))}
          </div>
        </div>

        <div className="border-border flex flex-wrap items-center justify-between gap-3 border-t pt-4">
          <p className="text-muted-foreground text-xs" role="status" aria-live="polite">
            {isDirty
              ? `${changedRoles.length} unsaved role ${changedRoles.length === 1 ? "change" : "changes"}.`
              : "All routing assignments match saved configuration."}
          </p>
          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={!isDirty || isSaving}
              onClick={() => setDraftOverrides({})}
            >
              <RotateCcw className="size-3.5" aria-hidden="true" />
              <span>Revert</span>
            </Button>
            <Button
              type="button"
              size="sm"
              disabled={!isDirty || isSaving}
              onClick={() => {
                void handleSave();
              }}
            >
              {isSaving ? (
                <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <Check className="size-3.5" aria-hidden="true" />
              )}
              <span>{isSaving ? "Saving…" : "Save Routing"}</span>
            </Button>
          </div>
        </div>
      </CardContent>
    </Card>
  );
}
