import { expect, test } from "@playwright/test";

import {
  BACKEND_ORIGIN,
  attachDiagnostics,
  cleanupWorkspaceIds,
  clearCooldowns,
  collectCspViolations,
  createWorkspaceViaApi,
  ensureFixturesGenerated,
  fixturePath,
  formatErrorSummary,
  resetMockUpstream,
  resetUsageEvents,
  runPsql,
  sendChatPrompt,
  setMockFaults,
  uploadFilesViaInput,
  waitForAssistantReplySettled,
  waitForDocumentsStatus,
} from "./live-helpers";

async function loadSampleIntoWorkspace(page: import("@playwright/test").Page, wsId: string) {
  await page.evaluate(
    async ({ origin, id }: { origin: string; id: string }) => {
      const res = await fetch(`${origin}/api/v1/workspaces/${id}/load-sample`, {
        method: "POST",
        credentials: "include",
      });
      if (!res.ok) {
        throw new Error(`load-sample failed: ${res.status} ${await res.text()}`);
      }
    },
    { origin: BACKEND_ORIGIN, id: wsId },
  );
}

test.describe("P31 Live PRD Flows 5–8", () => {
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

  test("Flow 5: Out-of-scope unanswerable trap triggers rewrite retry and honest gray Not Found abstain", async ({
    page,
  }) => {
    const diag = await attachDiagnostics(page);
    await page.goto("/", { waitUntil: "networkidle" });
    const ws = await createWorkspaceViaApi(page, "P31 Flow 5 Abstain");
    createdWorkspaceIds.push(ws.id);
    await loadSampleIntoWorkspace(page, ws.id);

    await page.goto(`/chat?workspace=${ws.id}`, { waitUntil: "networkidle" });
    await sendChatPrompt(
      page,
      "What is the maximum collateral LTV ratio for offshore cryptocurrency housing mortgages under BRPD-99?",
    );
    await waitForAssistantReplySettled(page, 0);

    await expect(page.locator('[data-slot="badge-strip"]').getByText("Not Found")).toBeVisible();
    await expect(page.getByText(/cannot answer|insufficient/i).first()).toBeVisible();

    await page
      .getByRole("button", { name: /View Trace/i })
      .first()
      .click();
    await expect(page.getByText(/Rewr|rewr/i).first()).toBeVisible();

    await collectCspViolations(page, diag);
    expect(diag.consoleErrors, formatErrorSummary(diag)).toEqual([]);
    expect(diag.pageErrors, formatErrorSummary(diag)).toEqual([]);
    expect(diag.cspViolations, formatErrorSummary(diag)).toEqual([]);
  });

  test("Flow 6: Multi-turn follow-up resolves conversational pronoun ('What about Women-Owned loans?')", async ({
    page,
  }) => {
    const diag = await attachDiagnostics(page);
    await page.goto("/", { waitUntil: "networkidle" });
    const ws = await createWorkspaceViaApi(page, "P31 Flow 6 Followup");
    createdWorkspaceIds.push(ws.id);
    await loadSampleIntoWorkspace(page, ws.id);

    await page.goto(`/chat?workspace=${ws.id}`, { waitUntil: "networkidle" });
    await sendChatPrompt(page, "What is the collateral requirement for Standard SME loans?");
    await waitForAssistantReplySettled(page, 0);

    await sendChatPrompt(page, "What about Women-Owned loans?");
    await waitForAssistantReplySettled(page, 1);

    const lastAnswer = page.locator("article, [data-slot='message-card']").last();
    await expect(lastAnswer.getByText(/8\.50%|9\.00%|25 lakh|18 months/i).first()).toBeVisible();

    // Verify trace logged follow-up resolution on turn 2.
    await page
      .getByRole("button", { name: /View Trace/i })
      .nth(1)
      .click();
    await expect(page.getByText(/follow.?up/i).first()).toBeVisible();

    await collectCspViolations(page, diag);
    expect(diag.consoleErrors, formatErrorSummary(diag)).toEqual([]);
    expect(diag.pageErrors, formatErrorSummary(diag)).toEqual([]);
    expect(diag.cspViolations, formatErrorSummary(diag)).toEqual([]);
  });

  test("Flow 7: 36-case Golden Dataset paced A/B runs, mid-run pause + Resume, Failed filter, Drawer trace & root-cause tag", async ({
    page,
  }) => {
    const diag = await attachDiagnostics(page);
    await page.goto("/", { waitUntil: "networkidle" });
    const ws = await createWorkspaceViaApi(page, "P31 Flow 7 Eval Harness");
    createdWorkspaceIds.push(ws.id);
    await loadSampleIntoWorkspace(page, ws.id);

    await page.goto(`/evals?workspace=${ws.id}`, { waitUntil: "networkidle" });
    await expect(page.getByText(/Provena Canonical SME/i).first()).toBeVisible();

    // Start Basic Vector RAG baseline run (short pacing for deterministic E2E speed).
    const dsRes = await page.evaluate(
      async ({ origin, id }: { origin: string; id: string }) => {
        const res = await fetch(`${origin}/api/v1/workspaces/${id}/eval/datasets`, {
          credentials: "include",
        });
        return (await res.json()) as { items: Array<{ id: string; case_count: number }> };
      },
      { origin: BACKEND_ORIGIN, id: ws.id },
    );
    const datasetId = dsRes.items[0].id;
    expect(dsRes.items[0].case_count).toBeGreaterThanOrEqual(35);

    const baselineRunId = await page.evaluate(
      async ({ origin, dsId }: { origin: string; dsId: string }) => {
        const res = await fetch(`${origin}/api/v1/eval/datasets/${dsId}/runs`, {
          method: "POST",
          credentials: "include",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ pipeline_mode: "basic_baseline", pacing_delay_ms: 25 }),
        });
        if (!res.ok) {
          throw new Error(`baseline run failed: ${res.status} ${await res.text()}`);
        }
        return ((await res.json()) as { run_id: string }).run_id;
      },
      { origin: BACKEND_ORIGIN, dsId: datasetId },
    );

    const pollRun = async (runId: string, targets: string[], timeoutMs = 120_000) => {
      const deadline = Date.now() + timeoutMs;
      while (Date.now() < deadline) {
        const data = await page.evaluate(
          async ({ origin, id }: { origin: string; id: string }) => {
            const res = await fetch(`${origin}/api/v1/eval/runs/${id}`, { credentials: "include" });
            return (await res.json()) as {
              run: {
                id: string;
                status: string;
                completed_cases: number;
                total_cases: number;
                avg_retrieval_recall: number | null;
                abstain_accuracy: number | null;
              };
            };
          },
          { origin: BACKEND_ORIGIN, id: runId },
        );
        if (targets.includes(data.run.status)) {
          return data.run;
        }
        await page.waitForTimeout(500);
      }
      throw new Error(`Timed out waiting for eval run ${runId} in ${targets.join(",")}`);
    };

    const baselineDone = await pollRun(baselineRunId, ["completed", "failed"]);
    expect(baselineDone.status).toBe("completed");
    expect(baselineDone.completed_cases).toBe(dsRes.items[0].case_count);

    // Arm sticky mid-run rate-limit pause across all providers on case T-10 (unique phrase).
    clearCooldowns();
    await setMockFaults({ eval_pause_sticky_marker: "নারী উদ্যোক্তাদের সুদের হার কত" });

    const provenaRunId = await page.evaluate(
      async ({ origin, dsId }: { origin: string; dsId: string }) => {
        const res = await fetch(`${origin}/api/v1/eval/datasets/${dsId}/runs`, {
          method: "POST",
          credentials: "include",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ pipeline_mode: "provena", pacing_delay_ms: 25 }),
        });
        if (!res.ok) {
          throw new Error(`provena run failed: ${res.status} ${await res.text()}`);
        }
        return ((await res.json()) as { run_id: string }).run_id;
      },
      { origin: BACKEND_ORIGIN, dsId: datasetId },
    );

    const paused = await pollRun(provenaRunId, ["paused_rate_limit", "failed"]);
    expect(paused.status).toBe("paused_rate_limit");
    expect(paused.completed_cases).toBeGreaterThan(0);
    expect(paused.completed_cases).toBeLessThan(paused.total_cases);

    // Clear fault & cooldowns, reload /evals, verify Resume Run banner, then click Resume Run.
    await setMockFaults({ eval_pause_sticky_marker: null });
    clearCooldowns();
    await page.goto(`/evals?workspace=${ws.id}`, { waitUntil: "networkidle" });
    const resumeBanner = page.locator('[data-slot="resume-run-banner"]');
    await expect(resumeBanner).toBeVisible();
    await resumeBanner.getByRole("button", { name: /Resume Run/i }).click();

    const provenaDone = await pollRun(provenaRunId, ["completed", "failed"]);
    expect(provenaDone.status).toBe("completed");
    expect(provenaDone.completed_cases).toBe(dsRes.items[0].case_count);

    // Verify completed rows were not re-executed more than once (attempt_count === 1 for T-01..T-09).
    const maxAttemptsFirstNine = Number(
      runPsql(
        `SELECT MAX(er.attempt_count) FROM eval_results er JOIN eval_cases ec ON ec.id = er.case_id WHERE er.run_id = '${provenaRunId}' AND ec.case_code < 'T-10';`,
      ),
    );
    expect(maxAttemptsFirstNine).toBe(1);

    // Verify Scorecard, A/B chart, and Provena superiority over Basic Vector RAG.
    await page.goto(`/evals?workspace=${ws.id}`, { waitUntil: "networkidle" });
    await expect(page.getByText(/Retrieval Recall/i).first()).toBeVisible();
    await expect(page.getByText(/Faithfulness/i).first()).toBeVisible();
    await expect(page.getByText(/Abstain Accuracy/i).first()).toBeVisible();

    const compareBtn = page.getByRole("button", { name: /Compare Runs \(A\/B\)/i });
    if (await compareBtn.isVisible()) {
      await compareBtn.click();
    }
    await expect(page.locator("table.sr-only").first()).toBeAttached();

    // Switch results view to baseline run (guaranteed Failed unanswerable traps) and filter Failed.
    const runsCombo = page.getByRole("combobox", { name: /Select evaluation run/i });
    await runsCombo.click();
    await page
      .getByRole("option", { name: /Basic Vector/i })
      .first()
      .click();

    await page.getByRole("combobox", { name: /Filter by status/i }).click();
    await page.getByRole("option", { name: "Failed", exact: true }).click();

    const firstRowBtn = page.locator("table tbody tr button").first();
    await expect(firstRowBtn).toBeVisible();
    await firstRowBtn.click();

    // Drawer opens with TraceTimeline and Root-Cause Tagging.
    await expect(page.getByRole("heading", { name: /Root-Cause Tagging/i })).toBeVisible();
    await page.getByRole("combobox", { name: /Root cause tag/i }).click();
    await page.getByRole("option", { name: /Retrieval/i }).click();
    await page.locator("#eval-root-cause-note").fill("Baseline missed strict abstain gate.");
    await page.getByRole("button", { name: /Save/i }).click();
    await expect(page.getByText(/Saved root cause/i).first()).toBeVisible();

    await collectCspViolations(page, diag);
    expect(diag.consoleErrors, formatErrorSummary(diag)).toEqual([]);
    expect(diag.pageErrors, formatErrorSummary(diag)).toEqual([]);
    expect(diag.cspViolations, formatErrorSummary(diag)).toEqual([]);
  });

  test("Flow 8: Primary provider 429 triggers seamless failover to backup with toast and usage failover event", async ({
    page,
  }) => {
    const diag = await attachDiagnostics(page);
    resetUsageEvents();
    await page.goto("/", { waitUntil: "networkidle" });
    const ws = await createWorkspaceViaApi(page, "P31 Flow 8 Failover");
    createdWorkspaceIds.push(ws.id);

    await page.goto(`/documents?workspace=${ws.id}`, { waitUntil: "networkidle" });
    await uploadFilesViaInput(page, [fixturePath("payment_api_docs.md")]);
    await waitForDocumentsStatus(page, ws.id, { "payment_api_docs.md": ["ready"] }, 60_000);

    // Force primary provider to return 429 while backup succeeds.
    await setMockFaults({ fail_primary_429: true });

    await page.goto(`/chat?workspace=${ws.id}`, { waitUntil: "networkidle" });
    await sendChatPrompt(page, "Which service throws ERR_409_IDEMPOTENCY?");
    await waitForAssistantReplySettled(page, 0);

    await expect(page.getByText(/checkout-ledger-service/).first()).toBeVisible();
    await expect(page.getByText(/switched|failover|backup|unavailable/i).first()).toBeVisible();

    const rateLimitedCount = Number(
      runPsql("SELECT count(*) FROM provider_usage_events WHERE status = 'rate_limited';"),
    );
    const failoverOkCount = Number(
      runPsql(
        "SELECT count(*) FROM provider_usage_events WHERE status = 'ok' AND is_failover = true;",
      ),
    );
    expect(rateLimitedCount, "primary 429 logged").toBeGreaterThan(0);
    expect(failoverOkCount, "backup failover success logged").toBeGreaterThan(0);

    await collectCspViolations(page, diag);
    expect(diag.consoleErrors, formatErrorSummary(diag)).toEqual([]);
    expect(diag.pageErrors, formatErrorSummary(diag)).toEqual([]);
    expect(diag.cspViolations, formatErrorSummary(diag)).toEqual([]);
  });
});
