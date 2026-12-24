import { describe, expect, it } from "vitest";

import { parseFrontendEnv } from "@/lib/schemas/env";
import { parseEvalDatasetCsv, parseEvalDatasetJson } from "@/lib/schemas/evals";
import { ByokCredentialFormSchema } from "@/lib/schemas/providers";
import { ChatStreamEventSchema, IngestionStreamEventSchema } from "@/lib/schemas/sse";
import { WorkspaceCreateSchema } from "@/lib/schemas/workspace";
import { isValidPrompt, validatePrompt } from "@/lib/utils/prompt";

describe("validatePrompt", () => {
  it("accepts mixed Bengali/English, pure Bengali, English, and numeric prompts", () => {
    expect(validatePrompt("বাংলাদেশ ব্যাংক BRPD-14?")).toEqual({
      ok: true,
      value: "বাংলাদেশ ব্যাংক BRPD-14?",
    });
    expect(isValidPrompt("বাংলাদেশ ব্যাংক?")).toBe(true);
    expect(isValidPrompt("What is the CRR ratio?")).toBe(true);
    expect(isValidPrompt("2025")).toBe(true);
  });

  it("rejects empty, whitespace, and punctuation/symbol-only gibberish", () => {
    for (const bad of ["", "   ", "??!! ...", "— — —", "🎉🎉", "\n\t"]) {
      const res = validatePrompt(bad);
      expect(res.ok, `expected rejection for ${JSON.stringify(bad)}`).toBe(false);
    }
    expect(validatePrompt("abcdef", { maxChars: 4 }).ok).toBe(false);
  });
});

describe("parseFrontendEnv", () => {
  it("applies safe defaults and rejects wildcard or javascript: origins", () => {
    const parsed = parseFrontendEnv({});
    expect(parsed.authTransport).toBe("cookie");
    expect(parsed.uploadStrategy).toBe("direct_backend");
    expect(parsed.turnstileMode).toBe("off");

    expect(() => parseFrontendEnv({ NEXT_PUBLIC_API_BASE_URL: "https://*.example.com" })).toThrow();
    expect(() => parseFrontendEnv({ NEXT_PUBLIC_S3_ORIGIN: "javascript:alert(1)" })).toThrow();
  });
});

describe("SSE Zod schemas", () => {
  it("enforces strict additionalProperties: false on chat token and ingestion heartbeat", () => {
    expect(
      ChatStreamEventSchema.safeParse({
        event: "token",
        data: { delta: "ok" },
      }).success,
    ).toBe(true);

    expect(
      ChatStreamEventSchema.safeParse({
        event: "token",
        data: { delta: "ok", unexpected: true },
      }).success,
    ).toBe(false);

    expect(
      IngestionStreamEventSchema.safeParse({
        event: "heartbeat",
        data: { ts: "2026-12-25T00:00:00Z" },
      }).success,
    ).toBe(true);

    expect(
      IngestionStreamEventSchema.safeParse({
        event: "heartbeat",
        data: { ts: "not-a-timestamp" },
      }).success,
    ).toBe(false);
  });
});

describe("Eval CSV and JSON import parsers", () => {
  it("parses valid Bengali/English CSV with quoted commas and JSON expected_sources", () => {
    const csv = [
      "\uFEFFcase_code,category,question,expected_answer,expected_sources,should_abstain",
      'T-01,single_doc,"বাংলাদেশ ব্যাংক, BRPD-14 অনুযায়ী সীমা কত?","সীমা ৫ কোটি টাকা","[{""filename"":""BRPD_14.pdf"",""pages"":[2,1,2]}]",false',
    ].join("\n");

    const parsed = parseEvalDatasetCsv(csv);
    expect(parsed.ok).toBe(true);
    if (parsed.ok) {
      expect(parsed.cases).toHaveLength(1);
      expect(parsed.cases[0]?.expected_sources).toEqual([
        { filename: "BRPD_14.pdf", pages: [1, 2] },
      ]);
      expect(parsed.cases[0]?.should_abstain).toBe(false);
    }
  });

  it("reports 1-based row-level errors for bad CSV/JSON imports", () => {
    const badCsv = [
      "case_code,category,question,expected_answer,expected_sources,should_abstain",
      'T-01,invalid_cat,Q1,A1,"not-json",maybe',
      'T-01,single_doc,Q2,A2,"[]",true',
    ].join("\n");

    const csvRes = parseEvalDatasetCsv(badCsv);
    expect(csvRes.ok).toBe(false);
    if (!csvRes.ok) {
      expect(csvRes.errors.some((e) => e.row === 1 && e.field === "category")).toBe(true);
      expect(csvRes.errors.some((e) => e.row === 1 && e.field === "expected_sources")).toBe(true);
      expect(csvRes.errors.some((e) => e.row === 1 && e.field === "should_abstain")).toBe(true);
      expect(csvRes.errors.some((e) => e.row === 2 && e.field === "case_code")).toBe(true);
    }

    const jsonRes = parseEvalDatasetJson([
      {
        case_code: "J-01",
        category: "unanswerable",
        question: "Unknown?",
        expected_answer: "Not found",
        expected_sources: [{ filename: "", pages: [0] }],
        should_abstain: "true",
      },
    ]);
    expect(jsonRes.ok).toBe(false);
    if (!jsonRes.ok) {
      expect(jsonRes.errors.some((e) => e.row === 1 && e.field === "expected_sources")).toBe(true);
      expect(jsonRes.errors.some((e) => e.row === 1 && e.field === "should_abstain")).toBe(true);
    }
  });
});

describe("workspace and BYOK form schemas", () => {
  it("validates workspace names and rejects credential-bearing custom base URLs", () => {
    expect(WorkspaceCreateSchema.safeParse({ name: "  BRPD Policies  " }).success).toBe(true);
    expect(WorkspaceCreateSchema.safeParse({ name: "   " }).success).toBe(false);

    expect(
      ByokCredentialFormSchema.safeParse({
        api_key: "sk-test",
        custom_base_url: "https://user:pass@custom.example/v1",
        is_active: true,
        data_collection_deny: true,
      }).success,
    ).toBe(false);

    expect(
      ByokCredentialFormSchema.safeParse({
        api_key: "",
        custom_base_url: "https://custom.example/v1",
        is_active: true,
        data_collection_deny: false,
      }).success,
    ).toBe(true);
  });
});
