import type {
  CredentialCardResponse,
  ProviderCatalogResponse,
  ProviderSettingsResponse,
  UsageResponse,
} from "@/lib/api/endpoints/providers";
import type { components } from "@/lib/api/generated/schema";
import {
  ByokCredentialFormSchema,
  type FallbackRoleGroup,
  type ProviderRole,
} from "@/lib/schemas/providers";

export type CatalogProvider = ProviderCatalogResponse["providers"][number];
export type CatalogModel = ProviderCatalogResponse["models"][number];
export type EmbeddingProfileItem = ProviderCatalogResponse["embedding_profiles"][number];
export type CooldownEntry = ProviderSettingsResponse["cooldowns"][number];
export type FallbackGroupEntry = ProviderSettingsResponse["fallback_priorities"][number];
export type FallbackItemEntry = FallbackGroupEntry["items"][number];
export type RoutingEntry = NonNullable<ProviderSettingsResponse["routing_matrix"][string]>;
export type UsageWindow = UsageResponse["window"];
export type PrivacyTier = CatalogProvider["privacy_tier"];
export type VerificationStatus = components["schemas"]["ModelConfig"]["verification_status"];

/** Threshold (derived strictly from catalog TPM numbers, never model IDs) for compact-only warnings. */
export const TIGHT_TPM_THRESHOLD = 12_000;

export const DEFAULT_MODEL_SENTINEL = "__catalog_default__";
export const DISABLED_ROLE_SENTINEL = "__disabled__";
const MODEL_OPTION_DELIMITER = "::";

export interface RoleMeta {
  role: ProviderRole;
  label: string;
  description: string;
  tier: "core" | "optional";
  allowDefault: boolean;
  allowDisable: boolean;
}

export const ROUTING_ROLE_META: readonly RoleMeta[] = [
  {
    role: "vision_parser",
    label: "Vision / Scanned Parser",
    description: "Structured extraction for scanned PDFs, dense tables, charts, and Bijoy notices.",
    tier: "core",
    allowDefault: true,
    allowDisable: false,
  },
  {
    role: "fast_router",
    label: "Fast Agent Router & Grader",
    description: "Compact-prompt classification, decomposition, self-grading, and query rewrites.",
    tier: "core",
    allowDefault: true,
    allowDisable: false,
  },
  {
    role: "final_synthesizer",
    label: "Final Answer Synthesizer",
    description:
      "Multi-document cross-checking synthesis, conflict analysis, and inline citations.",
    tier: "core",
    allowDefault: true,
    allowDisable: false,
  },
  {
    role: "embedding",
    label: "Embedding Model",
    description:
      "Vector space used for semantic retrieval. Switching requires workspace re-indexing.",
    tier: "optional",
    allowDefault: true,
    allowDisable: false,
  },
  {
    role: "reranker",
    label: "Reranker",
    description:
      "Optional second-stage relevance filter. Falls back to RRF + diversity when unset.",
    tier: "optional",
    allowDefault: true,
    allowDisable: true,
  },
  {
    role: "eval_judge",
    label: "Eval Judge",
    description: "Optional distinct judge model for claim-level faithfulness and rubric grading.",
    tier: "optional",
    allowDefault: true,
    allowDisable: false,
  },
] as const;

export const FALLBACK_GROUP_META: ReadonlyArray<{
  group: FallbackRoleGroup;
  label: string;
  description: string;
}> = [
  {
    group: "llm",
    label: "LLM & Router",
    description: "Automatic failover order for routing, grading, synthesis, and eval judging.",
  },
  {
    group: "vision",
    label: "Vision Parser",
    description: "Automatic failover order for scanned and layout-heavy document pages.",
  },
  {
    group: "embedding",
    label: "Embeddings",
    description: "Ordered backup providers compatible with the configured embedding profile.",
  },
  {
    group: "reranker",
    label: "Reranker",
    description: "Optional reranking pool before degrading gracefully to weighted RRF.",
  },
] as const;

export const USAGE_WINDOW_OPTIONS: ReadonlyArray<{ value: UsageWindow; label: string }> = [
  { value: "24h", label: "24 hours" },
  { value: "7d", label: "7 days" },
  { value: "30d", label: "30 days" },
  { value: "all", label: "All time" },
] as const;

export function encodeModelOption(providerId: string, modelId: string): string {
  return `${providerId}${MODEL_OPTION_DELIMITER}${modelId}`;
}

export function decodeModelOption(encoded: string): {
  provider_id: string | null;
  model_id: string | null;
} {
  if (!encoded || encoded === DEFAULT_MODEL_SENTINEL || encoded === DISABLED_ROLE_SENTINEL) {
    return { provider_id: null, model_id: null };
  }
  const idx = encoded.indexOf(MODEL_OPTION_DELIMITER);
  if (idx <= 0) {
    return { provider_id: null, model_id: null };
  }
  const providerId = encoded.slice(0, idx).trim();
  const modelId = encoded.slice(idx + MODEL_OPTION_DELIMITER.length).trim();
  if (!providerId || !modelId) {
    return { provider_id: null, model_id: null };
  }
  return { provider_id: providerId, model_id: modelId };
}

export function isTightTpmModel(model: CatalogModel): boolean {
  return (
    model.model_kind === "chat" &&
    model.tpm_limit !== null &&
    Number.isFinite(model.tpm_limit) &&
    model.tpm_limit <= TIGHT_TPM_THRESHOLD
  );
}

export function formatInteger(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return "—";
  }
  return new Intl.NumberFormat(undefined, { maximumFractionDigits: 0 }).format(value);
}

export function formatTokenBudget(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return "—";
  }
  if (value >= 1_000_000) {
    const millions = value / 1_000_000;
    return `${Number.isInteger(millions) ? millions : millions.toFixed(1)}M`;
  }
  if (value >= 1_000) {
    const thousands = value / 1_000;
    return `${Number.isInteger(thousands) ? thousands : thousands.toFixed(1)}K`;
  }
  return String(Math.round(value));
}

export function getVerificationBadgeMeta(status: VerificationStatus): {
  label: string;
  variant: "high" | "crossChecked" | "medium";
} {
  switch (status) {
    case "account_verified":
      return { label: "Verified", variant: "high" };
    case "public_listed":
      return { label: "Public listed", variant: "crossChecked" };
    default:
      return { label: "Candidate", variant: "medium" };
  }
}

export function getPrivacyTierLabel(tier: string): string {
  switch (tier) {
    case "free_tier_logs_prompts":
      return "Free-tier logging";
    case "paid_byok_provider_terms":
      return "BYOK terms";
    case "custom_endpoint_user_managed":
      return "User-managed";
    default:
      return "Check terms";
  }
}

export interface RoleModelOption {
  value: string;
  providerId: string;
  modelId: string;
  providerName: string;
  model: CatalogModel;
  embeddingProfile: EmbeddingProfileItem | null;
}

export function getModelOptionsForRole(
  role: ProviderRole,
  catalog: ProviderCatalogResponse,
): RoleModelOption[] {
  const providerNameMap = new Map<string, string>();
  for (const provider of catalog.providers) {
    providerNameMap.set(provider.id, provider.display_name);
  }

  const profileByModel = new Map<string, EmbeddingProfileItem>();
  for (const profile of catalog.embedding_profiles) {
    if (profile.enabled) {
      profileByModel.set(encodeModelOption(profile.provider_id, profile.model_id), profile);
    }
  }

  return catalog.models
    .filter((model) => {
      if (!model.enabled) {
        return false;
      }
      if (role === "embedding") {
        return model.model_kind === "embedding";
      }
      if (role === "reranker") {
        return model.model_kind === "reranker";
      }
      if (role === "vision_parser") {
        return model.model_kind === "chat" && model.supports_vision;
      }
      return model.model_kind === "chat";
    })
    .map((model) => {
      const value = encodeModelOption(model.provider_id, model.model_id);
      return {
        value,
        providerId: model.provider_id,
        modelId: model.model_id,
        providerName: providerNameMap.get(model.provider_id) ?? model.provider_id,
        model,
        embeddingProfile: role === "embedding" ? (profileByModel.get(value) ?? null) : null,
      };
    });
}

export interface MergedProviderCardItem {
  provider: CatalogProvider;
  credential: CredentialCardResponse | null;
  categories: Array<"chat" | "vision" | "embedding" | "reranker">;
}

export function partitionProviderCards(
  catalog: ProviderCatalogResponse,
  credentials: readonly CredentialCardResponse[],
): {
  primaryProviders: MergedProviderCardItem[];
  retrievalProviders: MergedProviderCardItem[];
} {
  const credMap = new Map<string, CredentialCardResponse>();
  for (const cred of credentials) {
    credMap.set(cred.provider_id, cred);
  }

  const kindsByProvider = new Map<string, Set<"chat" | "vision" | "embedding" | "reranker">>();
  for (const model of catalog.models) {
    let set = kindsByProvider.get(model.provider_id);
    if (!set) {
      set = new Set();
      kindsByProvider.set(model.provider_id, set);
    }
    if (model.model_kind === "embedding") {
      set.add("embedding");
    } else if (model.model_kind === "reranker") {
      set.add("reranker");
    } else {
      set.add("chat");
      if (model.supports_vision) {
        set.add("vision");
      }
    }
  }

  const primaryProviders: MergedProviderCardItem[] = [];
  const retrievalProviders: MergedProviderCardItem[] = [];

  for (const provider of catalog.providers) {
    const kindSet = kindsByProvider.get(provider.id) ?? new Set();
    const categories = Array.from(kindSet);
    const item: MergedProviderCardItem = {
      provider,
      credential: credMap.get(provider.id) ?? null,
      categories,
    };

    const hasChatOrVision = kindSet.has("chat") || kindSet.has("vision");
    const isRetrievalOnly =
      !hasChatOrVision && (kindSet.has("embedding") || kindSet.has("reranker"));

    if (isRetrievalOnly) {
      retrievalProviders.push(item);
    } else {
      primaryProviders.push(item);
    }
  }

  return { primaryProviders, retrievalProviders };
}

export function findEmbeddingProfile(
  catalog: ProviderCatalogResponse,
  providerId: string | null | undefined,
  modelId: string | null | undefined,
): EmbeddingProfileItem | null {
  if (!providerId || !modelId) {
    return null;
  }
  return (
    catalog.embedding_profiles.find(
      (profile) => profile.provider_id === providerId && profile.model_id === modelId,
    ) ?? null
  );
}

export function computeRemainingCooldownSeconds(
  cooldownUntilIso: string | null | undefined,
  nowMs: number = Date.now(),
): number {
  if (!cooldownUntilIso) {
    return 0;
  }
  const targetMs = Date.parse(cooldownUntilIso);
  if (!Number.isFinite(targetMs)) {
    return 0;
  }
  const diff = targetMs - nowMs;
  if (diff <= 0) {
    return 0;
  }
  return Math.ceil(diff / 1000);
}

export function hasActiveCooldown(
  cooldowns: readonly CooldownEntry[],
  nowMs: number = Date.now(),
): boolean {
  for (const cd of cooldowns) {
    if (computeRemainingCooldownSeconds(cd.cooldown_until, nowMs) > 0) {
      return true;
    }
  }
  return false;
}

export function formatCooldownDuration(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) {
    return "0s";
  }
  const whole = Math.ceil(seconds);
  if (whole < 60) {
    return `${whole}s`;
  }
  const mins = Math.floor(whole / 60);
  const rem = whole % 60;
  if (mins >= 60) {
    const hrs = Math.floor(mins / 60);
    const remMins = mins % 60;
    return remMins === 0 ? `${hrs}h` : `${hrs}h ${remMins}m`;
  }
  return rem === 0 ? `${mins}m` : `${mins}m ${rem}s`;
}

export function getActiveCooldownForModel(
  cooldowns: readonly CooldownEntry[],
  providerId: string,
  modelId: string,
  nowMs: number,
): { entry: CooldownEntry; remainingSeconds: number } | null {
  let best: { entry: CooldownEntry; remainingSeconds: number } | null = null;
  for (const cd of cooldowns) {
    if (cd.provider_id !== providerId || cd.model_id !== modelId) {
      continue;
    }
    const remaining = computeRemainingCooldownSeconds(cd.cooldown_until, nowMs);
    if (remaining > 0 && (!best || remaining > best.remainingSeconds)) {
      best = { entry: cd, remainingSeconds: remaining };
    }
  }
  return best;
}

export function fallbackItemKey(item: Pick<FallbackItemEntry, "provider_id" | "model_id">): string {
  return encodeModelOption(item.provider_id, item.model_id);
}

export interface UsageJoinedRow {
  provider_id: string;
  display_name: string;
  requests: number;
  input_tokens: number;
  output_tokens: number;
  rate_limited_count: number;
  failover_count: number;
  error_count: number;
  estimated_cost_usd: number;
}

export function joinUsageWithProviders(
  usage: UsageResponse,
  catalog: ProviderCatalogResponse | null | undefined,
): UsageJoinedRow[] {
  const names = new Map<string, string>();
  if (catalog) {
    for (const p of catalog.providers) {
      names.set(p.id, p.display_name);
    }
  }

  return usage.by_provider.map((row) => ({
    provider_id: row.provider_id,
    display_name: names.get(row.provider_id) ?? row.provider_id,
    requests: row.requests,
    input_tokens: row.input_tokens,
    output_tokens: row.output_tokens,
    rate_limited_count: row.rate_limited_count,
    failover_count: row.failover_count,
    error_count: row.error_count,
    estimated_cost_usd: row.estimated_cost_usd,
  }));
}

export function validateCredentialDraft(input: {
  apiKey: string;
  customBaseUrl: string;
  requiresCustomBaseUrl: boolean;
  isActive: boolean;
  dataCollectionDeny: boolean;
}):
  | {
      ok: true;
      payload: {
        api_key: string | null;
        custom_base_url: string | null;
        is_active: boolean;
        data_collection_deny: boolean;
      };
    }
  | { ok: false; fieldError: string; field: "custom_base_url" | "api_key" } {
  const parsed = ByokCredentialFormSchema.safeParse({
    api_key: input.apiKey,
    custom_base_url: input.requiresCustomBaseUrl ? input.customBaseUrl : null,
    is_active: input.isActive,
    data_collection_deny: input.dataCollectionDeny,
  });

  if (!parsed.success) {
    const issue = parsed.error.issues[0];
    return {
      ok: false,
      field: issue?.path[0] === "custom_base_url" ? "custom_base_url" : "api_key",
      fieldError: issue?.message ?? "Invalid credential settings.",
    };
  }

  const trimmedUrl = parsed.data.custom_base_url ? parsed.data.custom_base_url : null;
  if (input.requiresCustomBaseUrl && !trimmedUrl && parsed.data.api_key) {
    return {
      ok: false,
      field: "custom_base_url",
      fieldError: "Enter a base URL for this custom endpoint.",
    };
  }

  return {
    ok: true,
    payload: {
      api_key: parsed.data.api_key ? parsed.data.api_key : null,
      custom_base_url: trimmedUrl,
      is_active: parsed.data.is_active,
      data_collection_deny: parsed.data.data_collection_deny,
    },
  };
}

export function formatMaskedPreview(credential: CredentialCardResponse | null): string | null {
  if (!credential || !credential.has_key) {
    return null;
  }
  if (credential.masked_preview && credential.masked_preview.trim().length > 0) {
    return credential.masked_preview;
  }
  if (credential.key_last4 && credential.key_last4.trim().length > 0) {
    return `••••${credential.key_last4}`;
  }
  return "••••configured";
}
