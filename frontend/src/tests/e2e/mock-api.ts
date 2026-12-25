import type { Page, Route } from "@playwright/test";

import type { CredentialCardResponse } from "@/lib/api/endpoints/providers";

export const DEMO_WORKSPACE_ID = "11111111-1111-4111-8111-111111111111";
export const USER_WORKSPACE_ID = "22222222-2222-4222-8222-222222222222";
export const DOC_POLICY_ID = "33333333-3333-4333-8333-333333333333";
export const DOC_ANNEXURE_ID = "44444444-4444-4444-8444-444444444444";
export const DOC_CIRCULAR_ID = "55555555-5555-4555-8555-555555555555";
export const DOC_BANGLA_ID = "66666666-6666-4666-8666-666666666666";
export const CONVERSATION_ID = "77777777-7777-4777-8777-777777777777";
export const MESSAGE_ID = "88888888-8888-4888-8888-888888888888";
export const DATASET_ID = "99999999-9999-4999-8999-999999999999";
export const RUN_BASE_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
export const RUN_PROVENA_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
export const RESULT_ID = "cccccccc-cccc-4ccc-8ccc-cccccccccccc";
export const ASSET_CHART_ID = "asset-chart-1";

// Valid 1x1 PNG (transparent teal pixel) so `naturalWidth > 0` works cleanly offline.
const TINY_PNG_BUFFER = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
  "base64",
);

// Minimal valid 2-page PDF so `pdfjs-dist` worker + WASM parse cleanly with zero CSP errors.
const MINIMAL_PDF_BUFFER = Buffer.from(
  `%PDF-1.4
1 0 obj
<< /Type /Catalog /Pages 2 0 R >>
endobj
2 0 obj
<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>
endobj
3 0 obj
<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 5 0 R >>
endobj
4 0 obj
<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 6 0 R >>
endobj
5 0 obj
<< /Length 0 >>
stream
endstream
endobj
6 0 obj
<< /Length 0 >>
stream
endstream
endobj
xref
0 7
0000000000 65535 f 
0000000009 00000 n 
0000000058 00000 n 
0000000121 00000 n 
0000000208 00000 n 
0000000295 00000 n 
0000000344 00000 n 
trailer
<< /Size 7 /Root 1 0 R >>
startxref
393
%%EOF`,
  "utf-8",
);

export interface MockApiHandle {
  blockedEvilRequests: string[];
  lastSavedKey: string | null;
}

function buildSseBody(events: Array<{ event: string; data: unknown }>): string {
  return events.map((ev) => `event: ${ev.event}\ndata: ${JSON.stringify(ev.data)}\n\n`).join("");
}

function jsonResponse(route: Route, body: unknown, status = 200) {
  return route.fulfill({
    status,
    contentType: "application/json",
    body: JSON.stringify(body),
  });
}

export async function installMockApi(page: Page): Promise<MockApiHandle> {
  const handle: MockApiHandle = {
    blockedEvilRequests: [],
    lastSavedKey: null,
  };

  let routingMatrix: Record<
    string,
    { provider_id: string; model_id: string; is_override: boolean } | null
  > = {
    vision_parser: {
      provider_id: "google",
      model_id: "test-vision/alpha-vl",
      is_override: false,
    },
    fast_router: {
      provider_id: "groq",
      model_id: "test-fast/router-compact",
      is_override: false,
    },
    final_synthesizer: {
      provider_id: "openrouter",
      model_id: "test-synth/long-context:free",
      is_override: false,
    },
    embedding: {
      provider_id: "embed_cloud",
      model_id: "test-embed/multilingual-1024",
      is_override: false,
    },
    reranker: null,
    eval_judge: null,
  };

  const credentials: CredentialCardResponse[] = [
    {
      provider_id: "openrouter",
      display_name: "OpenRouter",
      has_key: true,
      masked_preview: "••••98ab",
      key_last4: "98ab",
      custom_base_url: null,
      is_active: true,
      data_collection_deny: false,
      supports_data_collection_deny: true,
      requires_custom_base_url: false,
      has_system_key: true,
      privacy_tier: "free_tier_logs_prompts",
      privacy_notice:
        "Free-tier requests may be logged by upstream providers for abuse monitoring.",
      last_test_status: "ok",
      last_test_latency_ms: 280,
      last_test_error: null,
      last_tested_at: "2026-12-25T08:00:00Z",
    },
    {
      provider_id: "google",
      display_name: "Google Studio",
      has_key: false,
      masked_preview: null,
      key_last4: null,
      custom_base_url: null,
      is_active: true,
      data_collection_deny: false,
      supports_data_collection_deny: false,
      requires_custom_base_url: false,
      has_system_key: true,
      privacy_tier: "free_tier_logs_prompts",
      privacy_notice: "Free-tier traffic may be reviewed under provider terms.",
      last_test_status: null,
      last_test_latency_ms: null,
      last_test_error: null,
      last_tested_at: null,
    },
  ];

  const fallbackGroups = [
    {
      role_group: "llm",
      is_override: false,
      items: [
        {
          provider_id: "openrouter",
          model_id: "test-synth/long-context:free",
          priority_order: 0,
          is_enabled: true,
        },
        {
          provider_id: "groq",
          model_id: "test-fast/router-compact",
          priority_order: 1,
          is_enabled: true,
        },
      ],
    },
    {
      role_group: "vision",
      is_override: false,
      items: [
        {
          provider_id: "google",
          model_id: "test-vision/alpha-vl",
          priority_order: 0,
          is_enabled: true,
        },
      ],
    },
    { role_group: "embedding", is_override: false, items: [] },
    { role_group: "reranker", is_override: false, items: [] },
  ];

  const catalog = {
    providers: [
      {
        id: "openrouter",
        display_name: "OpenRouter",
        adapter_kind: "openai_compat",
        base_url: "https://openrouter.example/api/v1",
        supports_byok: true,
        supports_system_key: true,
        has_system_key: true,
        supports_data_collection_deny: true,
        requires_custom_base_url: false,
        privacy_tier: "free_tier_logs_prompts",
        privacy_notice:
          "Free-tier requests may be logged by upstream providers for abuse monitoring.",
      },
      {
        id: "google",
        display_name: "Google Studio",
        adapter_kind: "google_studio",
        base_url: "https://studio.example/v1beta",
        supports_byok: true,
        supports_system_key: true,
        has_system_key: true,
        supports_data_collection_deny: false,
        requires_custom_base_url: false,
        privacy_tier: "free_tier_logs_prompts",
        privacy_notice: "Free-tier traffic may be reviewed under provider terms.",
      },
      {
        id: "openai",
        display_name: "OpenAI",
        adapter_kind: "openai_compat",
        base_url: "https://oa.example/v1",
        supports_byok: true,
        supports_system_key: false,
        has_system_key: false,
        supports_data_collection_deny: false,
        requires_custom_base_url: false,
        privacy_tier: "paid_byok_provider_terms",
        privacy_notice: "Governed by your BYOK API account terms.",
      },
      {
        id: "anthropic",
        display_name: "Anthropic",
        adapter_kind: "anthropic",
        base_url: "https://ant.example/v1",
        supports_byok: true,
        supports_system_key: false,
        has_system_key: false,
        supports_data_collection_deny: false,
        requires_custom_base_url: false,
        privacy_tier: "paid_byok_provider_terms",
        privacy_notice: "Governed by your BYOK API account terms.",
      },
      {
        id: "groq",
        display_name: "Groq",
        adapter_kind: "openai_compat",
        base_url: "https://gq.example/openai/v1",
        supports_byok: true,
        supports_system_key: true,
        has_system_key: true,
        supports_data_collection_deny: false,
        requires_custom_base_url: false,
        privacy_tier: "free_tier_logs_prompts",
        privacy_notice: "Free-tier rate limits apply; prompts may be retained for review.",
      },
      {
        id: "custom_openai",
        display_name: "Custom OpenAI-Compatible",
        adapter_kind: "openai_compat",
        base_url: null,
        supports_byok: true,
        supports_system_key: false,
        has_system_key: false,
        supports_data_collection_deny: false,
        requires_custom_base_url: true,
        privacy_tier: "custom_endpoint_user_managed",
        privacy_notice: "Data handling is controlled by the endpoint operator you configure.",
      },
      {
        id: "embed_cloud",
        display_name: "Cloud Vector Pool",
        adapter_kind: "cf_embed",
        base_url: "https://embed.example/v1",
        supports_byok: true,
        supports_system_key: true,
        has_system_key: true,
        supports_data_collection_deny: false,
        requires_custom_base_url: false,
        privacy_tier: "free_tier_logs_prompts",
        privacy_notice: "Shared trial neurons apply on the free tier.",
      },
      {
        id: "rerank_trial",
        display_name: "Rerank Studio",
        adapter_kind: "jina_rerank",
        base_url: "https://rerank.example/v1",
        supports_byok: true,
        supports_system_key: true,
        has_system_key: false,
        supports_data_collection_deny: false,
        requires_custom_base_url: false,
        privacy_tier: "paid_byok_provider_terms",
        privacy_notice: "Trial token pool shared across embedding and reranking calls.",
      },
    ],
    models: [
      {
        provider_id: "google",
        model_id: "test-vision/alpha-vl",
        model_kind: "chat",
        enabled: true,
        is_free_tier: true,
        is_preview: false,
        supports_vision: true,
        supports_tools: true,
        supports_structured_output: true,
        supports_thought_signature: false,
        thinking_param_mode: "none",
        max_request_tokens: 1_000_000,
        tpm_limit: 250_000,
        privacy_tier: "free_tier_logs_prompts",
        privacy_notice: "Free-tier terms.",
        verification_status: "account_verified",
        verified_at: "2026-12-20T00:00:00Z",
      },
      {
        provider_id: "groq",
        model_id: "test-fast/router-compact",
        model_kind: "chat",
        enabled: true,
        is_free_tier: true,
        is_preview: false,
        supports_vision: false,
        supports_tools: true,
        supports_structured_output: true,
        supports_thought_signature: false,
        thinking_param_mode: "none",
        max_request_tokens: 8_000,
        tpm_limit: 8_000,
        privacy_tier: "free_tier_logs_prompts",
        privacy_notice: "Compact TPM cap.",
        verification_status: "public_listed",
        verified_at: "2026-12-20T00:00:00Z",
      },
      {
        provider_id: "openrouter",
        model_id: "test-synth/long-context:free",
        model_kind: "chat",
        enabled: true,
        is_free_tier: true,
        is_preview: false,
        supports_vision: false,
        supports_tools: true,
        supports_structured_output: true,
        supports_thought_signature: false,
        thinking_param_mode: "none",
        max_request_tokens: 1_000_000,
        tpm_limit: null,
        privacy_tier: "free_tier_logs_prompts",
        privacy_notice: "Free-tier logging.",
        verification_status: "public_listed",
        verified_at: "2026-12-20T00:00:00Z",
      },
      {
        provider_id: "embed_cloud",
        model_id: "test-embed/multilingual-1024",
        model_kind: "embedding",
        enabled: true,
        is_free_tier: true,
        is_preview: false,
        supports_vision: false,
        supports_tools: false,
        supports_structured_output: false,
        supports_thought_signature: false,
        thinking_param_mode: "none",
        max_request_tokens: 512,
        tpm_limit: null,
        privacy_tier: "free_tier_logs_prompts",
        privacy_notice: "Trial neurons.",
        verification_status: "public_listed",
        verified_at: "2026-12-20T00:00:00Z",
      },
      {
        provider_id: "rerank_trial",
        model_id: "test-rerank/cross-v1",
        model_kind: "reranker",
        enabled: true,
        is_free_tier: true,
        is_preview: false,
        supports_vision: false,
        supports_tools: false,
        supports_structured_output: false,
        supports_thought_signature: false,
        thinking_param_mode: "none",
        max_request_tokens: 2_048,
        tpm_limit: null,
        privacy_tier: "paid_byok_provider_terms",
        privacy_notice: "Trial pool.",
        verification_status: "public_listed",
        verified_at: "2026-12-20T00:00:00Z",
      },
    ],
    embedding_profiles: [
      {
        provider_id: "embed_cloud",
        model_id: "test-embed/multilingual-1024",
        space_key: "embed_cloud:multilingual:1024:native",
        native_dims: 1024,
        indexed_dims: 1024,
        mrl_truncate_to: null,
        normalization_mode: "native",
        batch_size: 16,
        enabled: true,
        is_active_default: true,
        verification_status: "public_listed",
        verified_at: "2026-12-20T00:00:00Z",
      },
    ],
    supported_indexed_embedding_dims: [768, 1024, 1536],
    pricing_summary: {
      currency: "USD",
      snapshot_date: "2026-12-20",
      model_rates: {},
      vision_page_rates: {},
    },
  };

  const documents = [
    {
      id: DOC_POLICY_ID,
      workspace_id: USER_WORKSPACE_ID,
      filename: "SME_Loan_Policy_2023.pdf",
      sanitized_filename: "SME_Loan_Policy_2023.pdf",
      mime_type: "application/pdf",
      doc_type: "digital",
      size_bytes: 245_000,
      page_count: 2,
      status: "ready",
      tags: ["policy", "2023"],
      document_date: "2023-03-15",
      document_year: 2023,
      date_source: "auto",
      version_label: null,
      error_code: null,
      error_message: null,
      ready_pages: 2,
      failed_pages: 0,
      pending_vision_pages: 0,
      has_low_ocr: false,
      supersedes_document_ids: [],
      created_at: "2026-12-20T00:00:00Z",
      updated_at: "2026-12-20T00:00:00Z",
    },
    {
      id: DOC_ANNEXURE_ID,
      workspace_id: USER_WORKSPACE_ID,
      filename: "Annexure_B_Interest_Rates_2024.pdf",
      sanitized_filename: "Annexure_B_Interest_Rates_2024.pdf",
      mime_type: "application/pdf",
      doc_type: "scanned",
      size_bytes: 512_000,
      page_count: 2,
      status: "ready",
      tags: ["annexure", "rates"],
      document_date: "2024-01-10",
      document_year: 2024,
      date_source: "auto",
      version_label: null,
      error_code: null,
      error_message: null,
      ready_pages: 2,
      failed_pages: 0,
      pending_vision_pages: 0,
      has_low_ocr: true,
      supersedes_document_ids: [],
      created_at: "2026-12-20T00:00:00Z",
      updated_at: "2026-12-20T00:00:00Z",
    },
    {
      id: DOC_CIRCULAR_ID,
      workspace_id: USER_WORKSPACE_ID,
      filename: "BRPD_Circular_14_2025.pdf",
      sanitized_filename: "BRPD_Circular_14_2025.pdf",
      mime_type: "application/pdf",
      doc_type: "digital",
      size_bytes: 184_000,
      page_count: 2,
      status: "ready",
      tags: ["circular", "2025"],
      document_date: "2025-02-01",
      document_year: 2025,
      date_source: "user",
      version_label: "v2",
      error_code: null,
      error_message: null,
      ready_pages: 2,
      failed_pages: 0,
      pending_vision_pages: 0,
      has_low_ocr: false,
      supersedes_document_ids: [DOC_POLICY_ID],
      created_at: "2026-12-20T00:00:00Z",
      updated_at: "2026-12-20T00:00:00Z",
    },
    {
      id: DOC_BANGLA_ID,
      workspace_id: USER_WORKSPACE_ID,
      filename: "BRPD_Notice_Bangla_2025.pdf",
      sanitized_filename: "BRPD_Notice_Bangla_2025.pdf",
      mime_type: "application/pdf",
      doc_type: "mixed",
      size_bytes: 196_000,
      page_count: 1,
      status: "ready",
      tags: ["bangla", "2025"],
      document_date: "2025-02-05",
      document_year: 2025,
      date_source: "auto",
      version_label: null,
      error_code: null,
      error_message: null,
      ready_pages: 1,
      failed_pages: 0,
      pending_vision_pages: 0,
      has_low_ocr: false,
      supersedes_document_ids: [],
      created_at: "2026-12-20T00:00:00Z",
      updated_at: "2026-12-20T00:00:00Z",
    },
  ];

  // Block and track any request to evil.test so XSS/sanitize assertions prove zero network egress.
  await page.route("https://evil.test/**", async (route) => {
    handle.blockedEvilRequests.push(route.request().url());
    await route.abort();
  });

  await page.route("**/mock-assets/chart.png", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "image/png",
      body: TINY_PNG_BUFFER,
    });
  });

  await page.route("**/mock-assets/sample.pdf", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/pdf",
      body: MINIMAL_PDF_BUFFER,
    });
  });

  await page.route("**/api/v1/**", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const pathname = url.pathname;
    const method = req.method();

    if (pathname === "/api/v1/auth/session" && method === "POST") {
      return jsonResponse(route, {
        session_id: "sess-mock-1",
        user_id: null,
        email: null,
        is_anonymous: true,
        auth_transport: "cookie",
        session_token: null,
      });
    }

    if (pathname === "/api/v1/auth/me" && method === "GET") {
      return jsonResponse(route, {
        session_id: "sess-mock-1",
        user_id: null,
        email: null,
        is_anonymous: true,
        auth_transport: "cookie",
        turnstile_mode: "off",
        privacy_notices: ["Free-tier AI providers may log prompts for abuse monitoring."],
      });
    }

    if (pathname === "/api/v1/auth/logout" && method === "POST") {
      return jsonResponse(route, { ok: true });
    }

    if (pathname === "/api/v1/demo" && method === "GET") {
      return jsonResponse(route, {
        workspace_id: DEMO_WORKSPACE_ID,
        workspace_name: "SME Regulatory Demo",
        demo_corpus_hash: "demo-hash-v1",
        document_count: 4,
        privacy_notice:
          "Free-tier AI providers may log uncached prompts for abuse monitoring or improvement.",
        documents: documents.map((d) => ({
          filename: d.filename,
          doc_type: d.doc_type,
          page_count: d.page_count,
          document_year: d.document_year,
        })),
        starter_prompts: [
          {
            id: "exact_lookup_table",
            badge_type: "exact_lookup_table",
            title: "Exact Lookup & Table Query",
            prompt: "What rate does Annexure B show for 40 lakh BDT manufacturing loans?",
            is_cached: true,
          },
          {
            id: "multi_doc_conflict",
            badge_type: "multi_doc_conflict",
            title: "Multi-Doc Cross-Check & Conflict Query",
            prompt: "Did BRPD-14 (2025) revise the SME policy rules from 2023?",
            is_cached: true,
          },
          {
            id: "unanswerable_trap",
            badge_type: "unanswerable_trap",
            title: "Unanswerable Hallucination Trap Query",
            prompt: "What is the cryptocurrency lending interest rate for 2027?",
            is_cached: true,
          },
        ],
        rate_limit_snapshot: {
          remaining_global_daily: 200,
          remaining_session: 15,
          resets_at: "2026-12-26T00:00:00Z",
        },
        turnstile_mode: "off",
      });
    }

    if (pathname === "/api/v1/workspaces" && method === "GET") {
      return jsonResponse(route, {
        items: [
          {
            id: USER_WORKSPACE_ID,
            name: "Banking Compliance Audit",
            description: "Personal audit workspace",
            is_demo: false,
            document_count: documents.length,
            ready_document_count: documents.length,
            embedding_profile_id: "emb-1",
            reindex_required: false,
            created_at: "2026-12-20T00:00:00Z",
            updated_at: "2026-12-20T00:00:00Z",
          },
          {
            id: DEMO_WORKSPACE_ID,
            name: "SME Regulatory Demo",
            description: "Read-only canonical sample",
            is_demo: true,
            document_count: documents.length,
            ready_document_count: documents.length,
            embedding_profile_id: "emb-1",
            reindex_required: false,
            created_at: "2026-12-20T00:00:00Z",
            updated_at: "2026-12-20T00:00:00Z",
          },
        ],
      });
    }

    if (pathname === "/api/v1/workspaces" && method === "POST") {
      return jsonResponse(
        route,
        {
          id: USER_WORKSPACE_ID,
          name: "My Workspace",
          description: null,
          is_demo: false,
          document_count: 0,
          ready_document_count: 0,
          embedding_profile_id: "emb-1",
          reindex_required: false,
          created_at: "2026-12-25T08:00:00Z",
          updated_at: "2026-12-25T08:00:00Z",
        },
        201,
      );
    }

    if (pathname.endsWith("/documents/events") && method === "GET") {
      return route.fulfill({
        status: 200,
        contentType: "text/event-stream",
        body: buildSseBody([{ event: "heartbeat", data: { ts: "2026-12-25T08:00:00Z" } }]),
      });
    }

    if (/^\/api\/v1\/workspaces\/[^/]+\/documents$/.test(pathname) && method === "GET") {
      return jsonResponse(route, {
        items: documents,
        total: documents.length,
        page: 1,
        page_size: 20,
        has_more: false,
        facets: {
          status: { ready: documents.length },
          doc_type: { digital: 2, scanned: 1, mixed: 1 },
          tags: { "2025": 2, policy: 1, bangla: 1 },
        },
      });
    }

    if (/^\/api\/v1\/documents\/[^/]+\/pages$/.test(pathname) && method === "GET") {
      return jsonResponse(route, {
        document_id: DOC_POLICY_ID,
        page_count: 2,
        items: [
          {
            page_number: 1,
            extraction_mode: "vision",
            triage_reason: "bijoy_broken_cmap",
            status: "ready",
            low_ocr_confidence: true,
            has_tables: true,
            has_charts: true,
          },
          {
            page_number: 2,
            extraction_mode: "digital",
            triage_reason: "clean_digital",
            status: "ready",
            low_ocr_confidence: false,
            has_tables: false,
            has_charts: false,
          },
        ],
      });
    }

    if (/^\/api\/v1\/documents\/[^/]+\/pages\/\d+$/.test(pathname) && method === "GET") {
      const pageNum = Number(pathname.split("/").pop());
      return jsonResponse(route, {
        document_id: DOC_POLICY_ID,
        page_number: pageNum,
        extraction_mode: pageNum === 1 ? "vision" : "digital",
        triage_reason: pageNum === 1 ? "bijoy_broken_cmap" : "clean_digital",
        status: "ready",
        low_ocr_confidence: pageNum === 1,
        ocr_confidence: pageNum === 1 ? 0.62 : 0.99,
        has_tables: pageNum === 1,
        has_charts: pageNum === 1,
        markdown_content:
          pageNum === 1
            ? [
                "### বাংলাদেশ ব্যাংক বিজ্ঞপ্তি — BRPD-14",
                "",
                "Women-owned SME rate ceiling updated to **9.0%** under `BRPD-14`.",
                "",
                "![Rate Trend Chart](provena-asset:asset-chart-1)",
                "",
                "![External Attack](https://evil.test/x.png)",
                "",
                '<img src="https://evil.test/raw.png" alt="raw" />',
              ].join("\n")
            : "### Page 2 — Follow-Up Clause\n\nAll prior clauses from `SME_Loan_Policy_2023.pdf` are superseded.",
        assets:
          pageNum === 1
            ? [
                {
                  id: ASSET_CHART_ID,
                  asset_type: "chart_crop",
                  caption: "Interest rate trend chart",
                  url: "/mock-assets/chart.png",
                  expires_in: 900,
                  content_type: "image/png",
                },
              ]
            : [],
        page_render: {
          url: "/mock-assets/chart.png",
          expires_in: 900,
          content_type: "image/png",
        },
      });
    }

    if (/^\/api\/v1\/documents\/[^/]+\/original-url$/.test(pathname) && method === "GET") {
      return jsonResponse(route, {
        url: "/mock-assets/sample.pdf",
        expires_in: 900,
        content_type: "application/pdf",
      });
    }

    if (/^\/api\/v1\/workspaces\/[^/]+\/conversations$/.test(pathname) && method === "POST") {
      return jsonResponse(
        route,
        {
          id: CONVERSATION_ID,
          workspace_id: USER_WORKSPACE_ID,
          title: "New conversation",
          title_source: "auto",
          scope_mode: "all",
          scope_document_ids: [],
          scope_tags: [],
          created_at: "2026-12-25T08:00:00Z",
          updated_at: "2026-12-25T08:05:00Z",
        },
        201,
      );
    }

    if (/^\/api\/v1\/workspaces\/[^/]+\/conversations$/.test(pathname) && method === "GET") {
      return jsonResponse(route, {
        items: [
          {
            id: CONVERSATION_ID,
            workspace_id: USER_WORKSPACE_ID,
            title: "BRPD-14 rate comparison",
            title_source: "auto",
            scope_mode: "all",
            scope_document_ids: [],
            scope_tags: [],
            created_at: "2026-12-25T08:00:00Z",
            updated_at: "2026-12-25T08:05:00Z",
          },
        ],
        total: 1,
        page: 1,
        page_size: 20,
        has_more: false,
      });
    }

    if (/^\/api\/v1\/conversations\/[^/]+\/messages$/.test(pathname) && method === "GET") {
      return jsonResponse(route, {
        items: [
          {
            id: "88888888-8888-4888-8888-888888888887",
            conversation_id: CONVERSATION_ID,
            role: "user",
            content_markdown: "Compare BRPD-14 (2025) and বাংলাদেশ ব্যাংক notice rates.",
            status: "complete",
            confidence: null,
            cross_checked_doc_count: 0,
            conflict_status: "none",
            conflict_summary: null,
            abstained: false,
            is_cached_demo: false,
            pipeline_mode: "provena",
            provider_id: null,
            model_id: null,
            latency_ms: null,
            input_tokens: 0,
            output_tokens: 0,
            estimated_cost_usd: null,
            failover_events: [],
            error_code: null,
            citations: [],
            trace_step_count: 0,
            created_at: "2026-12-25T08:01:00Z",
          },
          {
            id: MESSAGE_ID,
            conversation_id: CONVERSATION_ID,
            role: "assistant",
            content_markdown:
              "Under `BRPD-14` (বাংলাদেশ ব্যাংক), the updated women-owned SME cap is **9.0%** [[c1]], superseding the 2023 rule [[c2]].",
            status: "complete",
            confidence: "high",
            cross_checked_doc_count: 2,
            conflict_status: "update_detected",
            conflict_summary: {
              headline: "2025 amendment supersedes 2023 policy cap",
              items: [
                {
                  source: "SME_Loan_Policy_2023.pdf",
                  value: "11.5%",
                  date: "2023-03-15",
                },
                {
                  source: "BRPD_Circular_14_2025.pdf",
                  value: "9.0%",
                  date: "2025-02-01",
                },
              ],
            },
            abstained: false,
            is_cached_demo: false,
            pipeline_mode: "provena",
            provider_id: "openrouter",
            model_id: "test-synth/long-context:free",
            latency_ms: 1420,
            input_tokens: 900,
            output_tokens: 180,
            estimated_cost_usd: 0,
            failover_events: [],
            error_code: null,
            citations: [
              {
                citation_key: "c1",
                document_id: DOC_CIRCULAR_ID,
                document_filename: "BRPD_Circular_14_2025.pdf",
                primary_page: 1,
                page_numbers: [1],
                section_heading: "Rate Revision",
                excerpt: "Updated cap for women-owned SME loans is 9.0%.",
                low_ocr_confidence: false,
                verified: true,
              },
              {
                citation_key: "c2",
                document_id: DOC_POLICY_ID,
                document_filename: "SME_Loan_Policy_2023.pdf",
                primary_page: 2,
                page_numbers: [2],
                section_heading: "Prior Ceiling",
                excerpt: "Legacy ceiling was 11.5% pending circular update.",
                low_ocr_confidence: false,
                verified: true,
              },
            ],
            trace_step_count: 2,
            created_at: "2026-12-25T08:01:02Z",
          },
        ],
        total: 2,
        page: 1,
        page_size: 20,
        has_more: false,
      });
    }

    if (/^\/api\/v1\/conversations\/[^/]+\/query$/.test(pathname) && method === "POST") {
      return route.fulfill({
        status: 200,
        contentType: "text/event-stream",
        body: buildSseBody([
          {
            event: "meta",
            data: {
              message_id: "88888888-8888-4888-8888-888888888899",
              conversation_id: CONVERSATION_ID,
              pipeline_mode: "provena",
              is_cached_demo: false,
            },
          },
          {
            event: "status",
            data: {
              stage: "search",
              label: "Searching documents…",
              doc_count: 2,
              referenced_files: ["BRPD_Circular_14_2025.pdf"],
            },
          },
          {
            event: "token",
            data: { delta: "Confirmed under `BRPD-14` (বাংলাদেশ ব্যাংক)." },
          },
          {
            event: "done",
            data: {
              message_id: "88888888-8888-4888-8888-888888888899",
              confidence: "high",
              cross_checked_doc_count: 1,
              conflict_status: "none",
              abstained: false,
              provider_id: "openrouter",
              model_id: "test-synth/long-context:free",
              latency_ms: 420,
              input_tokens: 120,
              output_tokens: 30,
              estimated_cost_usd: 0,
              citations: [],
              is_cached_demo: false,
            },
          },
        ]),
      });
    }

    if (/^\/api\/v1\/messages\/[^/]+\/export$/.test(pathname) && method === "POST") {
      return route.fulfill({
        status: 200,
        contentType: "text/markdown; charset=utf-8",
        headers: { "Content-Disposition": 'attachment; filename="provena-report.md"' },
        body: "# Provena Report\n\nVerified claim under `BRPD-14`.",
      });
    }

    if (/^\/api\/v1\/conversations\/[^/]+\/export$/.test(pathname) && method === "POST") {
      return route.fulfill({
        status: 200,
        contentType: "text/markdown; charset=utf-8",
        headers: { "Content-Disposition": 'attachment; filename="provena-conversation.md"' },
        body: "# Provena Conversation\n\nVerified claim under `BRPD-14`.",
      });
    }

    if (/^\/api\/v1\/messages\/[^/]+\/trace$/.test(pathname) && method === "GET") {
      return jsonResponse(route, {
        message_id: MESSAGE_ID,
        steps: [
          {
            step_order: 1,
            step_type: "search_hop",
            label: "Hybrid search BRPD-14",
            referenced_files: ["BRPD_Circular_14_2025.pdf"],
            retrieved_count: 6,
            kept_count: 3,
            duration_ms: 210,
            status: "ok",
            summary: {},
          },
          {
            step_order: 2,
            step_type: "verify_citations",
            label: "Verified 2 inline citations",
            referenced_files: ["BRPD_Circular_14_2025.pdf", "SME_Loan_Policy_2023.pdf"],
            retrieved_count: 3,
            kept_count: 2,
            duration_ms: 22,
            status: "ok",
            summary: {},
          },
        ],
      });
    }

    if (/^\/api\/v1\/workspaces\/[^/]+\/eval\/datasets$/.test(pathname) && method === "GET") {
      return jsonResponse(route, {
        items: [
          {
            id: DATASET_ID,
            workspace_id: USER_WORKSPACE_ID,
            name: "Golden Banking Set",
            description: "Bilingual compliance benchmark",
            is_seeded_demo: false,
            case_count: 4,
            run_count: 2,
            created_at: "2026-12-20T00:00:00Z",
            updated_at: "2026-12-20T00:00:00Z",
          },
        ],
      });
    }

    if (/^\/api\/v1\/eval\/datasets\/[^/]+\/runs$/.test(pathname) && method === "GET") {
      return jsonResponse(route, {
        items: [
          {
            id: RUN_PROVENA_ID,
            dataset_id: DATASET_ID,
            workspace_id: USER_WORKSPACE_ID,
            pipeline_mode: "provena",
            status: "completed",
            pacing_delay_ms: 1500,
            judge_provider_id: null,
            judge_model_id: null,
            total_cases: 4,
            completed_cases: 4,
            avg_retrieval_recall: 0.92,
            avg_document_recall: 0.95,
            avg_page_recall: 0.89,
            avg_citation_hit_rate: 0.96,
            avg_faithfulness: 0.97,
            avg_answer_correctness: 0.9,
            abstain_accuracy: 1.0,
            abstain_precision: 1.0,
            abstain_recall: 1.0,
            avg_inference_latency_ms: 1850,
            avg_pacing_delay_ms: 1500,
            avg_judge_latency_ms: 420,
            total_cost_usd: 0,
            started_at: "2026-12-24T10:00:00Z",
            completed_at: "2026-12-24T10:01:00Z",
            error_summary: null,
          },
          {
            id: RUN_BASE_ID,
            dataset_id: DATASET_ID,
            workspace_id: USER_WORKSPACE_ID,
            pipeline_mode: "basic_baseline",
            status: "completed",
            pacing_delay_ms: 1500,
            judge_provider_id: null,
            judge_model_id: null,
            total_cases: 4,
            completed_cases: 4,
            avg_retrieval_recall: 0.65,
            avg_document_recall: 0.7,
            avg_page_recall: 0.6,
            avg_citation_hit_rate: 0.72,
            avg_faithfulness: 0.74,
            avg_answer_correctness: 0.68,
            abstain_accuracy: 0.5,
            abstain_precision: 0.5,
            abstain_recall: 0.5,
            avg_inference_latency_ms: 1120,
            avg_pacing_delay_ms: 1500,
            avg_judge_latency_ms: 390,
            total_cost_usd: 0,
            started_at: "2026-12-24T09:00:00Z",
            completed_at: "2026-12-24T09:01:00Z",
            error_summary: null,
          },
        ],
      });
    }

    if (/^\/api\/v1\/eval\/runs\/[^/]+$/.test(pathname) && method === "GET") {
      return jsonResponse(route, {
        run: {
          id: RUN_PROVENA_ID,
          dataset_id: DATASET_ID,
          workspace_id: USER_WORKSPACE_ID,
          pipeline_mode: "provena",
          status: "completed",
          pacing_delay_ms: 1500,
          judge_provider_id: null,
          judge_model_id: null,
          total_cases: 4,
          completed_cases: 4,
          avg_retrieval_recall: 0.92,
          avg_document_recall: 0.95,
          avg_page_recall: 0.89,
          avg_citation_hit_rate: 0.96,
          avg_faithfulness: 0.97,
          avg_answer_correctness: 0.9,
          abstain_accuracy: 1.0,
          abstain_precision: 1.0,
          abstain_recall: 1.0,
          avg_inference_latency_ms: 1850,
          avg_pacing_delay_ms: 1500,
          avg_judge_latency_ms: 420,
          total_cost_usd: 0,
          started_at: "2026-12-24T10:00:00Z",
          completed_at: "2026-12-24T10:01:00Z",
          error_summary: null,
        },
        items: [
          {
            id: RESULT_ID,
            run_id: RUN_PROVENA_ID,
            case_id: "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
            case_code: "T-01",
            category: "multi_doc_cross_check",
            question: "Did BRPD-14 revise the 2023 SME cap?",
            expected_answer: "Yes, revised from 11.5% to 9.0%.",
            expected_sources: [{ filename: "BRPD_Circular_14_2025.pdf", pages: [1] }],
            should_abstain: false,
            status: "passed",
            actual_answer: "Yes, BRPD-14 updated the cap to 9.0%.",
            abstained: false,
            confidence: "high",
            retrieved_sources: [{ filename: "BRPD_Circular_14_2025.pdf", pages: [1] }],
            trace_snapshot: [],
            retrieval_recall: 1,
            document_recall: 1,
            page_recall: 1,
            citation_hit_rate: 1,
            faithfulness: 1,
            answer_correctness: 0.95,
            abstain_correct: true,
            inference_latency_ms: 1850,
            pacing_delay_ms: 1500,
            judge_latency_ms: 420,
            estimated_cost_usd: 0,
            judge_rationale: "Directly grounded in BRPD-14 p.1.",
            root_cause_tag: "none",
            root_cause_note: null,
            attempt_count: 1,
            updated_at: "2026-12-24T10:01:00Z",
          },
        ],
        total: 1,
        page: 1,
        page_size: 20,
        has_more: false,
      });
    }

    if (pathname === "/api/v1/eval/compare" && method === "GET") {
      return jsonResponse(route, {
        baseline: {
          id: RUN_BASE_ID,
          dataset_id: DATASET_ID,
          pipeline_mode: "basic_baseline",
          status: "completed",
          completed_cases: 4,
          total_cases: 4,
          retrieval_recall: 0.65,
          avg_retrieval_recall: 0.65,
          document_recall: 0.7,
          page_recall: 0.6,
          citation_hit_rate: 0.72,
          faithfulness: 0.74,
          avg_faithfulness: 0.74,
          answer_correctness: 0.68,
          avg_answer_correctness: 0.68,
          abstain_accuracy: 0.5,
          abstain_precision: 0.5,
          abstain_recall: 0.5,
          avg_inference_latency_ms: 1120,
          avg_pacing_delay_ms: 1500,
          avg_judge_latency_ms: 390,
          total_cost_usd: 0,
          started_at: "2026-12-24T09:00:00Z",
          completed_at: "2026-12-24T09:01:00Z",
        },
        candidate: {
          id: RUN_PROVENA_ID,
          dataset_id: DATASET_ID,
          pipeline_mode: "provena",
          status: "completed",
          completed_cases: 4,
          total_cases: 4,
          retrieval_recall: 0.92,
          avg_retrieval_recall: 0.92,
          document_recall: 0.95,
          page_recall: 0.89,
          citation_hit_rate: 0.96,
          faithfulness: 0.97,
          avg_faithfulness: 0.97,
          answer_correctness: 0.9,
          avg_answer_correctness: 0.9,
          abstain_accuracy: 1,
          abstain_precision: 1,
          abstain_recall: 1,
          avg_inference_latency_ms: 1850,
          avg_pacing_delay_ms: 1500,
          avg_judge_latency_ms: 420,
          total_cost_usd: 0,
          started_at: "2026-12-24T10:00:00Z",
          completed_at: "2026-12-24T10:01:00Z",
        },
        deltas: {
          retrieval_recall: 0.27,
          faithfulness: 0.23,
          answer_correctness: 0.22,
          abstain_accuracy: 0.5,
          avg_inference_latency_ms: 730,
          total_cost_usd: 0,
        },
        by_category: {},
      });
    }

    if (pathname === "/api/v1/providers/catalog" && method === "GET") {
      return jsonResponse(route, catalog);
    }

    if (pathname === "/api/v1/providers/settings" && method === "GET") {
      return jsonResponse(route, {
        credentials,
        routing_matrix: routingMatrix,
        fallback_priorities: fallbackGroups,
        cooldowns: [],
      });
    }

    if (pathname === "/api/v1/providers/usage" && method === "GET") {
      return jsonResponse(route, {
        window: url.searchParams.get("window") ?? "7d",
        totals: {
          requests: 28,
          input_tokens: 12_400,
          output_tokens: 3_600,
          failover_count: 2,
          estimated_cost_usd: 0,
        },
        by_provider: [
          {
            provider_id: "openrouter",
            requests: 20,
            input_tokens: 9_000,
            output_tokens: 2_600,
            failover_count: 1,
            rate_limited_count: 1,
            error_count: 0,
            estimated_cost_usd: 0,
          },
          {
            provider_id: "groq",
            requests: 8,
            input_tokens: 3_400,
            output_tokens: 1_000,
            failover_count: 1,
            rate_limited_count: 1,
            error_count: 0,
            estimated_cost_usd: 0,
          },
        ],
      });
    }

    if (/^\/api\/v1\/providers\/[^/]+\/credential$/.test(pathname) && method === "PUT") {
      const providerId = pathname.split("/")[4] ?? "unknown";
      const body = req.postDataJSON() as {
        api_key?: string | null;
        custom_base_url?: string | null;
        is_active: boolean;
        data_collection_deny: boolean;
      };
      if (body.api_key) {
        handle.lastSavedKey = body.api_key;
      }
      const last4 = body.api_key ? body.api_key.slice(-4) : "5678";
      const existingIdx = credentials.findIndex((c) => c.provider_id === providerId);
      const updated = {
        provider_id: providerId,
        display_name:
          catalog.providers.find((p) => p.id === providerId)?.display_name ?? providerId,
        has_key: true,
        masked_preview: `••••${last4}`,
        key_last4: last4,
        custom_base_url: body.custom_base_url ?? null,
        is_active: body.is_active,
        data_collection_deny: body.data_collection_deny,
        supports_data_collection_deny: providerId === "openrouter",
        requires_custom_base_url: providerId === "custom_openai",
        has_system_key: false,
        privacy_tier: "paid_byok_provider_terms",
        privacy_notice: "Governed by your BYOK API account terms.",
        last_test_status: null,
        last_test_latency_ms: null,
        last_test_error: null,
        last_tested_at: null,
      };
      if (existingIdx >= 0) {
        credentials[existingIdx] = updated;
      } else {
        credentials.push(updated);
      }
      return jsonResponse(route, updated);
    }

    if (/^\/api\/v1\/providers\/[^/]+\/test$/.test(pathname) && method === "POST") {
      return jsonResponse(route, {
        ok: true,
        latency_ms: 192,
        error_code: null,
        error_message: null,
      });
    }

    if (pathname === "/api/v1/providers/routing" && method === "PUT") {
      const body = req.postDataJSON() as {
        assignments: Array<{ role: string; provider_id: string | null; model_id: string | null }>;
      };
      for (const a of body.assignments) {
        routingMatrix = {
          ...routingMatrix,
          [a.role]:
            a.provider_id && a.model_id
              ? { provider_id: a.provider_id, model_id: a.model_id, is_override: true }
              : null,
        };
      }
      return jsonResponse(route, {
        routing_matrix: routingMatrix,
        reindex_required: false,
        affected_workspace_ids: [],
      });
    }

    if (pathname === "/api/v1/providers/fallback-order" && method === "PUT") {
      const body = req.postDataJSON() as {
        role_group: string;
        items: Array<{
          provider_id: string;
          model_id: string;
          priority_order: number;
          is_enabled: boolean;
        }>;
      };
      const idx = fallbackGroups.findIndex((g) => g.role_group === body.role_group);
      const updated = { role_group: body.role_group, is_override: true, items: body.items };
      if (idx >= 0) {
        fallbackGroups[idx] = updated;
      }
      return jsonResponse(route, updated);
    }

    return jsonResponse(
      route,
      {
        code: "NOT_FOUND",
        message: `Unmocked endpoint: ${method} ${pathname}`,
        details: null,
        request_id: "mock-req-404",
        retry_after_seconds: null,
      },
      404,
    );
  });

  return handle;
}
