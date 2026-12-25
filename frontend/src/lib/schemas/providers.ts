import { z } from "./zod-config";

export const ProviderRoleSchema = z.enum([
  "vision_parser",
  "fast_router",
  "final_synthesizer",
  "embedding",
  "reranker",
  "eval_judge",
]);
export type ProviderRole = z.infer<typeof ProviderRoleSchema>;

export const FallbackRoleGroupSchema = z.enum(["llm", "vision", "embedding", "reranker"]);
export type FallbackRoleGroup = z.infer<typeof FallbackRoleGroupSchema>;

function isSafeCustomBaseUrl(value: string): boolean {
  try {
    const parsed = new URL(value);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      return false;
    }
    if (parsed.username || parsed.password || parsed.hash) {
      return false;
    }
    return true;
  } catch {
    return false;
  }
}

/** In-memory BYOK form validator only — validated values must NEVER enter browser storage. */
export const ByokCredentialFormSchema = z.strictObject({
  api_key: z
    .string()
    .transform((v) => v.trim())
    .optional(),
  custom_base_url: z
    .string()
    .transform((v) => v.trim())
    .refine(
      (v) => v === "" || isSafeCustomBaseUrl(v),
      "Enter a valid http(s) endpoint URL without embedded credentials or fragments.",
    )
    .nullable()
    .optional(),
  is_active: z.boolean().default(true),
  data_collection_deny: z.boolean().default(false),
});

export const RoutingAssignmentSchema = z.strictObject({
  role: ProviderRoleSchema,
  provider_id: z.string().trim().min(1).nullable().optional(),
  model_id: z.string().trim().min(1).nullable().optional(),
});

export const RoutingUpdateSchema = z.strictObject({
  assignments: z.array(RoutingAssignmentSchema).min(1),
});

export const FallbackItemSchema = z.strictObject({
  provider_id: z.string().trim().min(1),
  model_id: z.string().trim().min(1),
  priority_order: z.number().int().min(0),
  is_enabled: z.boolean().default(true),
});

export const FallbackOrderUpdateSchema = z.strictObject({
  role_group: FallbackRoleGroupSchema,
  items: z.array(FallbackItemSchema),
});
