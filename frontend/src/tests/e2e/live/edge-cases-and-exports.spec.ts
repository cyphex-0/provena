import fs from "node:fs";

import { expect, test } from "@playwright/test";

import {
  assertNoUnexpectedDiagnostics,
  attachDiagnostics,
  cleanupWorkspaceIds,
  clearCooldowns,
  collectCspViolations,
  createWorkspaceViaApi,
  ensureFixturesGenerated,
  fixturePath,
  getMockStats,
  resetMockUpstream,
  runPsql,
  sendChatPrompt,
  setMockFaults,
  uploadFilesViaInput,
  waitForAssistantReplySettled,
  waitForDocumentsStatus,
} from "./live-helpers";

test.describe("P31 Live Error/Edge-Case Matrix (Rows 1–8) & MD/PDF Exports", () => {
  const createdWorkspaceIds: string[] = [];

  test.beforeAll(() => {
    ensureFixturesGenerated();
  });

  test.beforeEach(async () => {
    clearCooldowns();
    await resetMockUpstream();
  });

  test.afterEach(async ({ page }) => {
    await cleanupWorkspaceIds(page, createdWorkspaceIds);
  });

  test("Edge 1: Encrypted & corrupted PDFs rejected cleanly without crashing queue", async ({
    page,
  }) => {
    const diag = await attachDiagnostics(page);
    await page.goto("/", { waitUntil: "networkidle" });
    const ws = await createWorkspaceViaApi(page, "P31 Edge 1 Corrupt");
    createdWorkspaceIds.push(ws.id);

    await page.goto(`/documents?workspace=${ws.id}`, { waitUntil: "networkidle" });
    await uploadFilesViaInput(page, [
      fixturePath("encrypted_bad.pdf"),
      fixturePath("corrupted_bad.pdf"),
    ]);

    await expect(page.getByText("encrypted_bad.pdf")).toBeVisible();
    await expect(page.getByText("corrupted_bad.pdf")).toBeVisible();
    await expect(page.getByText(/Cannot read encrypted\/corrupted file/i)).toHaveCount(2);
    await page.getByRole("button", { name: /^Remove encrypted_bad\.pdf$/i }).click();
    await page.getByRole("button", { name: /^Remove corrupted_bad\.pdf$/i }).click();
    await expect(page.getByRole("list", { name: /Rejected files/i })).toHaveCount(0);

    await collectCspViolations(page, diag);
    assertNoUnexpectedDiagnostics(diag, [422]);
  });

  test("Edge 3: Blurry scan sets yellow Low OCR Confidence badge and caps chat confidence at Medium", async ({
    page,
  }) => {
    const diag = await attachDiagnostics(page);
    await page.goto("/", { waitUntil: "networkidle" });
    const ws = await createWorkspaceViaApi(page, "P31 Edge 3 Blurry OCR");
    createdWorkspaceIds.push(ws.id);

    await page.goto(`/documents?workspace=${ws.id}`, { waitUntil: "networkidle" });
    await uploadFilesViaInput(page, [fixturePath("mixed_52_pages.pdf")]);
    const docs = await waitForDocumentsStatus(
      page,
      ws.id,
      { "mixed_52_pages.pdf": ["ready"] },
      120_000,
    );
    const docId = docs[0].id;

    // Confirm Inspector shows yellow Low OCR Confidence warning on p.14.
    await page.goto(`/documents/${docId}?workspace=${ws.id}&page=14`, { waitUntil: "networkidle" });
    await expect(page.getByText(/Low OCR Confidence on p\.14/i).first()).toBeVisible();

    // Query specifically for p.14 blurry fact and assert confidence is capped at Medium (not High).
    await page.goto(`/chat?workspace=${ws.id}`, { waitUntil: "networkidle" });
    await sendChatPrompt(page, "What is the BLUR_SCAN_REF provisional collateral buffer estimate?");
    await waitForAssistantReplySettled(page, 0);

    const badgeStrip = page.locator('[data-slot="badge-strip"]').first();
    await expect(badgeStrip.getByText("Medium Confidence")).toBeVisible();
    await expect(badgeStrip.getByText("High Confidence")).toHaveCount(0);

    await collectCspViolations(page, diag);
    assertNoUnexpectedDiagnostics(diag);
  });

  test("Edge 5: Duplicate SHA-256 skip toast + same-filename Version Conflict modal (keep_separate & supersede)", async ({
    page,
  }) => {
    const diag = await attachDiagnostics(page);
    await page.goto("/", { waitUntil: "networkidle" });
    const ws = await createWorkspaceViaApi(page, "P31 Edge 5 Dedup & Conflict");
    createdWorkspaceIds.push(ws.id);

    await page.goto(`/documents?workspace=${ws.id}`, { waitUntil: "networkidle" });
    await uploadFilesViaInput(page, [
      fixturePath("bilingual_bijoy_notice.pdf"),
      fixturePath("payment_api_docs.md"),
    ]);
    await waitForDocumentsStatus(
      page,
      ws.id,
      { "bilingual_bijoy_notice.pdf": ["ready"], "payment_api_docs.md": ["ready"] },
      90_000,
    );

    // 1. Exact duplicate upload -> toast skipped.
    await uploadFilesViaInput(page, [fixturePath("duplicate_notice.pdf")]);
    await expect(page.getByText(/Already indexed.*skipped/i).first()).toBeVisible();

    // 2. Same filename, new content -> keep_separate.
    await uploadFilesViaInput(page, [fixturePath("conflict_v2", "payment_api_docs.md")]);
    await expect(page.getByRole("heading", { name: /Version Conflict Detected/i })).toBeVisible();
    await page.getByRole("button", { name: /Keep as Separate Version/i }).click();
    await expect(page.getByRole("heading", { name: /Version Conflict Detected/i })).toBeHidden();

    // 3. Same filename, third distinct content -> supersede.
    await uploadFilesViaInput(page, [fixturePath("conflict_v3", "payment_api_docs.md")]);
    await expect(page.getByRole("heading", { name: /Version Conflict Detected/i })).toBeVisible();
    await page.getByRole("button", { name: /Mark as Superseding Update/i }).click();
    await expect(page.getByRole("heading", { name: /Version Conflict Detected/i })).toBeHidden();

    await page.waitForTimeout(1500);
    const mdDocCount = Number(
      runPsql(
        `SELECT count(*) FROM documents WHERE workspace_id = '${ws.id}' AND filename = 'payment_api_docs.md';`,
      ),
    );
    expect(mdDocCount).toBe(3);

    const supersedesCount = Number(
      runPsql(
        `SELECT count(*) FROM document_relations WHERE workspace_id = '${ws.id}' AND relation_type = 'supersedes';`,
      ),
    );
    expect(supersedesCount).toBeGreaterThanOrEqual(1);

    await collectCspViolations(page, diag);
    assertNoUnexpectedDiagnostics(diag);
  });

  test("Edge 6, 7 & 8: Empty workspace (0 AI calls), empty/gibberish blocked, pure Bengali accepted, and all-429 Retry-After banner", async ({
    page,
  }) => {
    const diag = await attachDiagnostics(page);
    await page.goto("/", { waitUntil: "networkidle" });
    const ws = await createWorkspaceViaApi(page, "P31 Edge 6-8 Chat Guards");
    createdWorkspaceIds.push(ws.id);

    // Edge 8: Empty workspace card fires 0 AI calls.
    await resetMockUpstream();
    await page.goto(`/chat?workspace=${ws.id}`, { waitUntil: "networkidle" });
    await expect(
      page.getByRole("heading", { name: /Upload at least one document to start querying/i }),
    ).toBeVisible();
    expect((await getMockStats()).total_calls).toBe(0);

    // Upload Bijoy/Bangla doc for Edge 7 & Edge 6 checks.
    await page.goto(`/documents?workspace=${ws.id}`, { waitUntil: "networkidle" });
    await uploadFilesViaInput(page, [fixturePath("bilingual_bijoy_notice.pdf")]);
    await waitForDocumentsStatus(page, ws.id, { "bilingual_bijoy_notice.pdf": ["ready"] }, 60_000);

    await page.goto(`/chat?workspace=${ws.id}`, { waitUntil: "networkidle" });
    await resetMockUpstream();

    // Edge 7a: Empty / gibberish blocked client-side (0 upstream calls).
    await sendChatPrompt(page, "   ");
    await expect(page.getByText(/Please enter a clear question/i).first()).toBeVisible();
    await sendChatPrompt(page, "???!!!");
    await expect(page.getByText(/Please enter a clear question/i).first()).toBeVisible();
    expect((await getMockStats()).total_calls).toBe(0);

    // Edge 7b: Pure Bengali prompt accepted and answered.
    await sendChatPrompt(page, "নারী উদ্যোক্তাদের জন্য সর্বোচ্চ সুদের হার কত?");
    await waitForAssistantReplySettled(page, 0);
    await expect(page.getByText(/বাংলাদেশ ব্যাংক|৮\.৫০%|8\.50%/).first()).toBeVisible();

    // Exports Check: Single-answer & Full-conversation Markdown + PDF downloads.
    const checkDownload = async (
      scopeLabel: RegExp,
      formatLabel: RegExp,
      expectedKind: "md" | "pdf",
    ) => {
      await page
        .getByRole("button", { name: /Export Report/i })
        .first()
        .click();
      const dialog = page.getByRole("dialog", { name: /Export Report/i });
      await expect(dialog).toBeVisible();
      await dialog.getByRole("radio", { name: scopeLabel }).check();
      await dialog.getByRole("radio", { name: formatLabel }).check();
      const downloadPromise = page.waitForEvent("download");
      await dialog
        .getByRole("button", {
          name: expectedKind === "pdf" ? /^Export PDF$/i : /^Export Markdown$/i,
        })
        .click();
      const download = await downloadPromise;
      const savedPath = await download.path();
      expect(savedPath).toBeTruthy();
      const buf = fs.readFileSync(savedPath!);
      expect(buf.length).toBeGreaterThan(100);
      expect(buf.toString("latin1")).not.toContain("e2e-mock-");
      if (expectedKind === "md") {
        const text = buf.toString("utf8");
        expect(text).toContain("## Sources / Bibliography");
        expect(text).toContain("নারী উদ্যোক্তা");
      } else {
        expect(buf.subarray(0, 5).toString("ascii")).toBe("%PDF-");
      }
      await page.keyboard.press("Escape");
    };

    await checkDownload(/Single answer/i, /Markdown/i, "md");
    await checkDownload(/Full conversation/i, /Markdown/i, "md");
    await checkDownload(/Single answer/i, /PDF/i, "pdf");
    await checkDownload(/Full conversation/i, /PDF/i, "pdf");

    // Edge 6: All providers rate-limited banner + Retry-After countdown.
    clearCooldowns();
    await setMockFaults({ fail_all_429: true });
    await sendChatPrompt(page, "What is the loan ceiling in BRPD-14?");
    const rlBanner = page.locator('[data-slot="rate-limit-banner"]');
    await expect(rlBanner).toBeVisible({ timeout: 30_000 });
    await expect(rlBanner.getByText(/Retry in/i)).toBeVisible();
    await expect(rlBanner.getByRole("link", { name: /Add BYOK Key/i })).toBeVisible();

    await collectCspViolations(page, diag);
    assertNoUnexpectedDiagnostics(diag, [429]);
  });
});
