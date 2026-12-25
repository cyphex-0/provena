import { expect, test } from "@playwright/test";

import {
  attachDiagnostics,
  cleanupWorkspaceIds,
  clearCooldowns,
  collectCspViolations,
  createWorkspaceViaApi,
  deleteDemoConversationsViaApi,
  ensureFixturesGenerated,
  fixturePath,
  formatErrorSummary,
  getMockStats,
  resetMockUpstream,
  runPsql,
  sendChatPrompt,
  setMockFaults,
  uploadFilesViaInput,
  waitForAssistantReplySettled,
  waitForDocumentsStatus,
} from "./live-helpers";

test.describe("P31 Live PRD Flows 1–4", () => {
  const createdWorkspaceIds: string[] = [];

  test.beforeAll(() => {
    ensureFixturesGenerated();
  });

  test.beforeEach(async () => {
    clearCooldowns();
    await resetMockUpstream();
  });

  test.afterEach(async ({ page }) => {
    await deleteDemoConversationsViaApi(page);
    await cleanupWorkspaceIds(page, createdWorkspaceIds);
  });

  test("Flow 1: Demo onboarding (<60s), cached cross-check starter, citation -> Source Inspector, 0 AI calls", async ({
    page,
  }) => {
    const startMs = Date.now();
    const diag = await attachDiagnostics(page);

    await page.goto("/", { waitUntil: "networkidle" });
    await expect(page.getByText("SME_Loan_Policy_2023.pdf").first()).toBeVisible();
    await expect(page.getByText("Annexure_B_Interest_Rates_2024.pdf").first()).toBeVisible();
    await expect(page.getByText("BRPD_Circular_14_2025.pdf").first()).toBeVisible();
    await expect(page.getByText("BRPD_Notice_Bangla_2025.pdf").first()).toBeVisible();

    await page.getByRole("link", { name: /2023 Policy vs BRPD-14 \(2025\) Override/i }).click();
    await page.waitForURL("**/chat**");
    await waitForAssistantReplySettled(page, 0);

    const badgeStrip = page.locator('[data-slot="badge-strip"]').first();
    await expect(badgeStrip.getByText(/Cross-Checked across 3 Docs/i)).toBeVisible();
    await expect(
      page.getByText(/Conflict \/ Update Detected|Update Detected/i).first(),
    ).toBeVisible();

    // Open inline citation -> Right Source Inspector Tab 1 highlight.
    const citationBtn = page.getByRole("button", { name: /Inspect citation /i }).first();
    await citationBtn.click();
    await expect(page.getByRole("tab", { name: /Source Inspector/i })).toHaveAttribute(
      "data-state",
      "active",
    );
    await expect(
      page.getByRole("link", { name: /Open Full Side-by-Side Inspector/i }),
    ).toBeVisible();

    // Confirm cached playback fired 0 upstream AI calls and completed well under 60s.
    const stats = await getMockStats();
    expect(stats.total_calls, "Demo cached starter must fire 0 AI calls").toBe(0);
    expect(Date.now() - startMs, "Flow 1 onboarding duration < 60s").toBeLessThan(60_000);

    await collectCspViolations(page, diag);
    expect(diag.consoleErrors, formatErrorSummary(diag)).toEqual([]);
    expect(diag.pageErrors, formatErrorSummary(diag)).toEqual([]);
    expect(diag.cspViolations, formatErrorSummary(diag)).toEqual([]);
    expect(diag.redirects302, formatErrorSummary(diag)).toEqual([]);
  });

  test("Flow 2: Upload 4 mixed files incl. 52-page PDF, p.18 failure -> Partial -> Retry Failed Pages (1) -> Ready + Inspector crops/blank/low-OCR/Bijoy", async ({
    page,
  }) => {
    const diag = await attachDiagnostics(page);
    await page.goto("/", { waitUntil: "networkidle" });
    const ws = await createWorkspaceViaApi(page, "P31 Flow 2 Mixed 52p");
    createdWorkspaceIds.push(ws.id);

    // Inject transient 500 across all providers strictly on page 18 until retry.
    await setMockFaults({ fail_vision_page_sticky: 18 });

    await page.goto(`/documents?workspace=${ws.id}`, { waitUntil: "networkidle" });
    await uploadFilesViaInput(page, [
      fixturePath("mixed_52_pages.pdf"),
      fixturePath("payment_api_docs.md"),
      fixturePath("rates_table.csv"),
      fixturePath("bilingual_bijoy_notice.pdf"),
    ]);

    const firstPassDocs = await waitForDocumentsStatus(
      page,
      ws.id,
      {
        "mixed_52_pages.pdf": ["partial"],
        "payment_api_docs.md": ["ready"],
        "rates_table.csv": ["ready"],
        "bilingual_bijoy_notice.pdf": ["ready"],
      },
      120_000,
    );

    const mixedDoc = firstPassDocs.find((d) => d.filename === "mixed_52_pages.pdf");
    expect(mixedDoc).toBeDefined();
    expect(mixedDoc!.page_count).toBe(52);
    expect(mixedDoc!.failed_pages).toBe(1);

    // Clear transient fault & cooldowns before clicking Retry Failed Pages (1).
    await setMockFaults({ fail_vision_page_sticky: null });
    clearCooldowns();

    // Reload to ensure persisted Retry Failed Pages (1) button renders cleanly.
    await page.goto(`/documents?workspace=${ws.id}`, { waitUntil: "networkidle" });
    const retryBtn = page.getByRole("button", { name: /Retry Failed Pages \(1\)/i });
    await expect(retryBtn).toBeVisible();
    await retryBtn.click();

    await waitForDocumentsStatus(page, ws.id, { "mixed_52_pages.pdf": ["ready"] }, 90_000);

    // Verify DB provenance: blank p.5, low-OCR p.14, Bijoy p.52, multi-page table chunk [3, 4].
    const p5Mode = runPsql(
      `SELECT extraction_mode || ':' || status FROM document_pages WHERE document_id = '${mixedDoc!.id}' AND page_number = 5;`,
    );
    expect(p5Mode).toBe("skipped_blank:skipped");

    const p14LowOcr = runPsql(
      `SELECT low_ocr_confidence FROM document_pages WHERE document_id = '${mixedDoc!.id}' AND page_number = 14;`,
    );
    expect(p14LowOcr).toBe("t");

    const p52Reason = runPsql(
      `SELECT extraction_mode || ':' || triage_reason FROM document_pages WHERE document_id = '${mixedDoc!.id}' AND page_number = 52;`,
    );
    expect(p52Reason).toBe("vision:bijoy_broken_cmap");

    const stitchedCount = Number(
      runPsql(
        `SELECT count(*) FROM document_chunks WHERE document_id = '${mixedDoc!.id}' AND page_numbers @> ARRAY[3,4]::int[];`,
      ),
    );
    expect(stitchedCount, "multi-page table chunk carries page_numbers [3,4]").toBeGreaterThan(0);

    // Verify Side-by-Side Inspector page 2 chart crop, page 5 Skipped (Blank), page 14 Low OCR.
    await page.goto(`/documents/${mixedDoc!.id}?workspace=${ws.id}&page=2`, {
      waitUntil: "networkidle",
    });
    await expect(page.getByText(/Vision Parsing/i).first()).toBeVisible();
    const cropImg = page.locator("img").first();
    await expect(cropImg).toBeVisible();
    const cropWidth = await cropImg.evaluate((el: HTMLImageElement) => el.naturalWidth);
    expect(cropWidth, "chart crop renders real pixels").toBeGreaterThan(0);

    await page.goto(`/documents/${mixedDoc!.id}?workspace=${ws.id}&page=5`, {
      waitUntil: "networkidle",
    });
    await expect(page.getByText(/Skipped \(Blank\)/i).first()).toBeVisible();

    await page.goto(`/documents/${mixedDoc!.id}?workspace=${ws.id}&page=14`, {
      waitUntil: "networkidle",
    });
    await expect(page.getByText(/Low OCR Confidence on p\.14/i).first()).toBeVisible();

    await collectCspViolations(page, diag);
    expect(diag.consoleErrors, formatErrorSummary(diag)).toEqual([]);
    expect(diag.pageErrors, formatErrorSummary(diag)).toEqual([]);
    expect(diag.cspViolations, formatErrorSummary(diag)).toEqual([]);
    expect(diag.redirects302, formatErrorSummary(diag)).toEqual([]);
  });

  test("Flow 3: Exact code lookup (ERR_409_IDEMPOTENCY & BRPD-14), scanned table figure, and Bijoy PDF -> Vision Unicode Bengali", async ({
    page,
  }) => {
    const diag = await attachDiagnostics(page);
    await page.goto("/", { waitUntil: "networkidle" });
    const ws = await createWorkspaceViaApi(page, "P31 Flow 3 Exact & Bijoy");
    createdWorkspaceIds.push(ws.id);

    await page.goto(`/documents?workspace=${ws.id}`, { waitUntil: "networkidle" });
    await uploadFilesViaInput(page, [
      fixturePath("payment_api_docs.md"),
      fixturePath("bilingual_bijoy_notice.pdf"),
      fixturePath("three_doc_pack", "Annexure_B_Interest_Rates_2024.pdf"),
    ]);

    const docs = await waitForDocumentsStatus(
      page,
      ws.id,
      {
        "payment_api_docs.md": ["ready"],
        "bilingual_bijoy_notice.pdf": ["ready"],
        "Annexure_B_Interest_Rates_2024.pdf": ["ready"],
      },
      90_000,
    );

    const bijoyDoc = docs.find((d) => d.filename === "bilingual_bijoy_notice.pdf");
    expect(bijoyDoc).toBeDefined();
    const bijoyRoute = runPsql(
      `SELECT extraction_mode || ':' || triage_reason FROM document_pages WHERE document_id = '${bijoyDoc!.id}' AND page_number = 1;`,
    );
    expect(bijoyRoute).toBe("vision:bijoy_broken_cmap");

    const bijoyMarkdown = runPsql(
      `SELECT markdown_content FROM document_pages WHERE document_id = '${bijoyDoc!.id}' AND page_number = 1;`,
    );
    expect(bijoyMarkdown).toContain("বাংলাদেশ ব্যাংক");
    expect(bijoyMarkdown).not.toContain("evsjv");

    await page.goto(`/chat?workspace=${ws.id}`, { waitUntil: "networkidle" });
    await sendChatPrompt(
      page,
      "Which service throws ERR_409_IDEMPOTENCY and what rollback mitigation applies?",
    );
    await waitForAssistantReplySettled(page, 0);
    await expect(page.getByText(/ERR_409_IDEMPOTENCY/).first()).toBeVisible();
    await expect(page.getByText(/checkout-ledger-service/).first()).toBeVisible();

    await sendChatPrompt(page, "BRPD-14 অনুযায়ী নারী উদ্যোক্তাদের সুদের হার কত?");
    await waitForAssistantReplySettled(page, 1);
    await expect(page.getByText(/বাংলাদেশ ব্যাংক|৮\.৫০%|8\.50%/).first()).toBeVisible();

    // Open citation pill and confirm Source Inspector opens.
    await page
      .getByRole("button", { name: /Inspect citation bilingual_bijoy_notice\.pdf/i })
      .first()
      .click();
    await expect(page.getByRole("tab", { name: /Source Inspector/i })).toHaveAttribute(
      "data-state",
      "active",
    );

    await collectCspViolations(page, diag);
    expect(diag.consoleErrors, formatErrorSummary(diag)).toEqual([]);
    expect(diag.pageErrors, formatErrorSummary(diag)).toEqual([]);
    expect(diag.cspViolations, formatErrorSummary(diag)).toEqual([]);
  });

  test("Flow 4: 3-doc Policy + Annexure + Amendment multi-hop cross-check with supersedes conflict banner", async ({
    page,
  }) => {
    const diag = await attachDiagnostics(page);
    await page.goto("/", { waitUntil: "networkidle" });
    const ws = await createWorkspaceViaApi(page, "P31 Flow 4 Cross-Check");
    createdWorkspaceIds.push(ws.id);

    await page.goto(`/documents?workspace=${ws.id}`, { waitUntil: "networkidle" });
    await uploadFilesViaInput(page, [
      fixturePath("three_doc_pack", "SME_Loan_Policy_2023.pdf"),
      fixturePath("three_doc_pack", "Annexure_B_Interest_Rates_2024.pdf"),
      fixturePath("three_doc_pack", "BRPD_Circular_14_2025.pdf"),
    ]);

    const docs = await waitForDocumentsStatus(
      page,
      ws.id,
      {
        "SME_Loan_Policy_2023.pdf": ["ready"],
        "Annexure_B_Interest_Rates_2024.pdf": ["ready"],
        "BRPD_Circular_14_2025.pdf": ["ready"],
      },
      90_000,
    );
    const circularDoc = docs.find((d) => d.filename === "BRPD_Circular_14_2025.pdf")!;
    const policyDoc = docs.find((d) => d.filename === "SME_Loan_Policy_2023.pdf")!;

    // Link explicit supersedes relation via API (also verified via UI modal in Edge Case 5).
    await page.evaluate(
      async ({ circId, polId }: { circId: string; polId: string }) => {
        const res = await fetch(`http://localhost:8000/api/v1/documents/${circId}`, {
          method: "PATCH",
          credentials: "include",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ supersedes_document_ids: [polId] }),
        });
        if (!res.ok) {
          throw new Error(`PATCH supersedes failed: ${res.status}`);
        }
      },
      { circId: circularDoc.id, polId: policyDoc.id },
    );

    await page.goto(`/chat?workspace=${ws.id}`, { waitUntil: "networkidle" });
    await sendChatPrompt(
      page,
      "For a women-owned SME loan of 40 lakh BDT, compare SME_Loan_Policy_2023, Annexure-B, and how BRPD-14 (2025) changed the ceiling and rate.",
    );
    await waitForAssistantReplySettled(page, 0);

    await expect(
      page.locator('[data-slot="badge-strip"]').getByText(/Cross-Checked across 3 Docs/i),
    ).toBeVisible();
    await expect(
      page.getByText(/Conflict \/ Update Detected|Update Detected/i).first(),
    ).toBeVisible();

    // Open Decision Trace tab and verify multi-hop/conflict steps rendered.
    await page
      .getByRole("button", { name: /View Trace/i })
      .first()
      .click();
    await expect(page.getByRole("tab", { name: /Decision Trace/i })).toHaveAttribute(
      "data-state",
      "active",
    );
    await expect(
      page.locator('[data-slot="trace-timeline"], [aria-label*="trace" i]').first(),
    ).toBeVisible();

    await collectCspViolations(page, diag);
    expect(diag.consoleErrors, formatErrorSummary(diag)).toEqual([]);
    expect(diag.pageErrors, formatErrorSummary(diag)).toEqual([]);
    expect(diag.cspViolations, formatErrorSummary(diag)).toEqual([]);
  });
});
