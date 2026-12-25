import { z } from "./zod-config";

import { UuidSchema } from "./common";

const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

export const WorkspaceCreateSchema = z.strictObject({
  name: z
    .string()
    .transform((v) => v.normalize("NFC").trim())
    .refine((v) => v.length >= 1 && v.length <= 120, "Workspace name must be 1–120 characters."),
  description: z
    .string()
    .transform((v) => v.normalize("NFC").trim())
    .refine((v) => v.length <= 500, "Description must be at most 500 characters.")
    .nullable()
    .optional(),
});

export const WorkspaceUpdateSchema = z.strictObject({
  name: z
    .string()
    .transform((v) => v.normalize("NFC").trim())
    .refine((v) => v.length >= 1 && v.length <= 120, "Workspace name must be 1–120 characters.")
    .nullable()
    .optional(),
  description: z
    .string()
    .transform((v) => v.normalize("NFC").trim())
    .refine((v) => v.length <= 500, "Description must be at most 500 characters.")
    .nullable()
    .optional(),
});

export const DocumentPatchSchema = z.strictObject({
  tags: z
    .array(
      z
        .string()
        .transform((v) => v.normalize("NFC").trim())
        .refine((v) => v.length >= 1 && v.length <= 64, "Tags must be 1–64 characters."),
    )
    .nullable()
    .optional(),
  document_date: z
    .string()
    .regex(ISO_DATE_RE, "document_date must use YYYY-MM-DD format.")
    .nullable()
    .optional(),
  document_year: z.number().int().min(1900).max(2200).nullable().optional(),
  supersedes_document_ids: z.array(UuidSchema).nullable().optional(),
});

export const AuthRegisterSchema = z.strictObject({
  email: z
    .string()
    .transform((v) => v.trim().toLowerCase())
    .pipe(z.email("Enter a valid email address.").min(3).max(254)),
  password: z
    .string()
    .min(8, "Password must be at least 8 characters.")
    .max(1024, "Password must be at most 1,024 characters."),
});

export const AuthLoginSchema = z.strictObject({
  email: z
    .string()
    .transform((v) => v.trim().toLowerCase())
    .pipe(z.email("Enter a valid email address.").min(3).max(254)),
  password: z.string().min(1, "Password is required.").max(1024),
  merge_anonymous_workspaces: z.boolean().default(false),
});
