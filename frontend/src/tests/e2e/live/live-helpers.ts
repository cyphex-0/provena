import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

import { expect, type Page } from "@playwright/test";

export const REPO_ROOT = path.resolve(__dirname, "../../../../..");
export const FIXTURE_DIR = path.resolve(__dirname, "../../../../test-results/p31-fixtures");
export const BACKEND_ORIGIN = process.env.PLAYWRIGHT_BACKEND_ORIGIN ?? "http://localhost:8000";
export const FRONTEND_ORIGIN = process.env.PLAYWRIGHT_BASE_URL ?? "http://localhost:3000";
export const MOCK_CONTROL_ORIGIN = process.env.MOCK_CONTROL_ORIGIN ?? "http://127.0.0.1:9000";

export interface MockStats {
  total_calls: number;
  embedding_calls: number;
  chat_calls: number;
  vision_calls: number;
  by_provider: Record<string, number>;
  faults: Record<string, unknown>;
  call_log_tail: Array<{ provider: string; kind: string; detail: string }>;
}

export interface BrowserDiagnostics {
  consoleErrors: string[];
  pageErrors: string[];
  cspViolations: string[];
  redirects302: string[];
}

export function ensureFixturesGenerated(): string {
  const sentinel = path.join(FIXTURE_DIR, "mixed_52_pages.pdf");
  if (fs.existsSync(sentinel)) {
    return FIXTURE_DIR;
  }
  const winPy = path.join(REPO_ROOT, "backend", ".venv", "Scripts", "python.exe");
  const posixPy = path.join(REPO_ROOT, "backend", ".venv", "bin", "python");
  const pythonBin = fs.existsSync(winPy) ? winPy : posixPy;
  const builderScript = path.join(
    REPO_ROOT,
    "backend",
    "tests",
    "e2e_upstream",
    "build_fixtures.py",
  );
  execFileSync(pythonBin, [builderScript, FIXTURE_DIR], { stdio: "inherit" });
  return FIXTURE_DIR;
}

export function fixturePath(...segments: string[]): string {
  return path.join(FIXTURE_DIR, ...segments);
}

export function runPsql(sql: string): string {
  return execFileSync(
    "docker",
    [
      "compose",
      "--project-directory",
      ".",
      "--env-file",
      ".env.docker",
      "exec",
      "-T",
      "postgres",
      "psql",
      "-U",
      "provena",
      "-d",
      "provena",
      "-t",
      "-A",
      "-v",
      "ON_ERROR_STOP=1",
      "-c",
      sql,
    ],
    { cwd: REPO_ROOT, encoding: "utf8" },
  ).trim();
}

export function clearCooldowns(): void {
  runPsql("DELETE FROM provider_cooldowns;");
}

export function resetUsageEvents(): void {
  runPsql("DELETE FROM provider_usage_events;");
}

export async function resetMockUpstream(): Promise<void> {
  const res = await fetch(`${MOCK_CONTROL_ORIGIN}/__control__/reset`, { method: "POST" });
  expect(res.ok, "mock upstream reset").toBe(true);
}

export async function setMockFaults(faults: Record<string, unknown>): Promise<void> {
  const res = await fetch(`${MOCK_CONTROL_ORIGIN}/__control__/faults`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(faults),
  });
  expect(res.ok, "mock upstream fault config").toBe(true);
}

export async function getMockStats(): Promise<MockStats> {
  const res = await fetch(`${MOCK_CONTROL_ORIGIN}/__control__/stats`);
  expect(res.ok, "mock upstream stats").toBe(true);
  return (await res.json()) as MockStats;
}

export async function attachDiagnostics(page: Page): Promise<BrowserDiagnostics> {
  const diag: BrowserDiagnostics = {
    consoleErrors: [],
    pageErrors: [],
    cspViolations: [],
    redirects302: [],
  };
  page.on("console", (msg) => {
    if (msg.type() === "error") {
      diag.consoleErrors.push(msg.text());
    }
  });
  page.on("pageerror", (err) => {
    diag.pageErrors.push(err.message);
  });
  page.on("response", (res) => {
    if (res.status() === 302 && res.url().startsWith(BACKEND_ORIGIN)) {
      diag.redirects302.push(`${res.status()} ${res.url()}`);
    }
  });
  await page.addInitScript(() => {
    const win = window as unknown as { __p31Csp?: string[] };
    win.__p31Csp = [];
    document.addEventListener("securitypolicyviolation", (event) => {
      win.__p31Csp?.push(`${event.violatedDirective}: ${event.blockedURI}`);
    });
  });
  return diag;
}

export async function collectCspViolations(page: Page, diag: BrowserDiagnostics): Promise<void> {
  const list = await page.evaluate(() => {
    const win = window as unknown as { __p31Csp?: string[] };
    return win.__p31Csp ?? [];
  });
  diag.cspViolations.push(...list);
}

export async function ensureBrowserSession(page: Page): Promise<void> {
  await page.evaluate(async (backendOrigin: string) => {
    await fetch(`${backendOrigin}/api/v1/auth/session`, {
      method: "POST",
      credentials: "include",
    });
  }, BACKEND_ORIGIN);
}

export async function createWorkspaceViaApi(
  page: Page,
  name: string,
): Promise<{ id: string; name: string }> {
  await ensureBrowserSession(page);
  const created = await page.evaluate(
    async ({ backendOrigin, wsName }: { backendOrigin: string; wsName: string }) => {
      const res = await fetch(`${backendOrigin}/api/v1/workspaces`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: wsName }),
      });
      if (!res.ok) {
        throw new Error(`POST /workspaces failed: ${res.status} ${await res.text()}`);
      }
      return (await res.json()) as { id: string; name: string };
    },
    { backendOrigin: BACKEND_ORIGIN, wsName: name },
  );
  return created;
}

export async function deleteWorkspaceViaApi(page: Page, workspaceId: string): Promise<void> {
  await page.evaluate(
    async ({ backendOrigin, id }: { backendOrigin: string; id: string }) => {
      await fetch(`${backendOrigin}/api/v1/workspaces/${id}`, {
        method: "DELETE",
        credentials: "include",
      });
    },
    { backendOrigin: BACKEND_ORIGIN, id: workspaceId },
  );
}

export async function deleteDemoConversationsViaApi(page: Page): Promise<void> {
  await page.evaluate(async (backendOrigin: string) => {
    const wsRes = await fetch(`${backendOrigin}/api/v1/workspaces`, { credentials: "include" });
    if (!wsRes.ok) {
      return;
    }
    const wsBody = (await wsRes.json()) as { items?: Array<{ id: string; is_demo: boolean }> };
    const demoWs = (wsBody.items ?? []).find((w) => w.is_demo);
    if (!demoWs) {
      return;
    }
    const convRes = await fetch(`${backendOrigin}/api/v1/workspaces/${demoWs.id}/conversations`, {
      credentials: "include",
    });
    if (!convRes.ok) {
      return;
    }
    const convBody = (await convRes.json()) as { items?: Array<{ id: string }> };
    for (const conv of convBody.items ?? []) {
      await fetch(`${backendOrigin}/api/v1/conversations/${conv.id}`, {
        method: "DELETE",
        credentials: "include",
      });
    }
  }, BACKEND_ORIGIN);
}

export async function listDocumentsViaApi(
  page: Page,
  workspaceId: string,
): Promise<
  Array<{
    id: string;
    filename: string;
    status: string;
    page_count: number;
    doc_type: string;
    ready_pages: number;
    failed_pages: number;
    has_low_ocr_pages: boolean;
    supersedes_document_ids: string[];
  }>
> {
  return page.evaluate(
    async ({ backendOrigin, wsId }: { backendOrigin: string; wsId: string }) => {
      const res = await fetch(
        `${backendOrigin}/api/v1/workspaces/${wsId}/documents?page_size=100`,
        { credentials: "include" },
      );
      if (!res.ok) {
        throw new Error(`listDocuments failed: ${res.status}`);
      }
      const data = (await res.json()) as {
        items: Array<{
          id: string;
          filename: string;
          status: string;
          page_count: number;
          doc_type: string;
          ready_pages: number;
          failed_pages: number;
          has_low_ocr_pages: boolean;
          supersedes_document_ids: string[];
        }>;
      };
      return data.items;
    },
    { backendOrigin: BACKEND_ORIGIN, wsId: workspaceId },
  );
}

export async function waitForDocumentsStatus(
  page: Page,
  workspaceId: string,
  expected: Record<string, string[]>,
  timeoutMs = 90_000,
): Promise<
  Array<{
    id: string;
    filename: string;
    status: string;
    page_count: number;
    doc_type: string;
    ready_pages: number;
    failed_pages: number;
    has_low_ocr_pages: boolean;
    supersedes_document_ids: string[];
  }>
> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const docs = await listDocumentsViaApi(page, workspaceId);
    const allMatched = Object.entries(expected).every(([filename, allowedStatuses]) => {
      const found = docs.find((d) => d.filename === filename);
      return found !== undefined && allowedStatuses.includes(found.status);
    });
    if (allMatched) {
      return docs;
    }
    await page.waitForTimeout(750);
  }
  const last = await listDocumentsViaApi(page, workspaceId);
  throw new Error(
    `Timed out waiting for document statuses ${JSON.stringify(expected)}; got ${JSON.stringify(
      last.map((d) => ({ filename: d.filename, status: d.status, failed: d.failed_pages })),
    )}`,
  );
}

export async function uploadFilesViaInput(page: Page, files: string[]): Promise<void> {
  const input = page.locator('input[type="file"]').first();
  await input.setInputFiles(files);
}

export async function sendChatPrompt(page: Page, prompt: string): Promise<void> {
  const composer = page.locator("textarea").first();
  await composer.fill(prompt);
  await composer.press("Enter");
}

export async function waitForAssistantReplySettled(
  page: Page,
  previousCount: number,
): Promise<void> {
  const footers = page.locator('[data-slot="transparency-footer"]');
  await expect(footers).toHaveCount(previousCount + 1, { timeout: 60_000 });
}

export function formatErrorSummary(diag: BrowserDiagnostics): string {
  return JSON.stringify(diag, null, 2);
}

export function assertNoUnexpectedDiagnostics(
  diag: BrowserDiagnostics,
  allowedHttpErrorStatuses: number[] = [],
): void {
  const unexpectedConsole = diag.consoleErrors.filter((msg) => {
    if (!msg.startsWith("Failed to load resource: the server responded with a status of ")) {
      return true;
    }
    return !allowedHttpErrorStatuses.some((code) => msg.includes(`status of ${code} `));
  });
  expect(unexpectedConsole, formatErrorSummary(diag)).toEqual([]);
  expect(diag.pageErrors, formatErrorSummary(diag)).toEqual([]);
  expect(diag.cspViolations, formatErrorSummary(diag)).toEqual([]);
  expect(diag.redirects302, formatErrorSummary(diag)).toEqual([]);
}

export async function cleanupWorkspaceIds(page: Page, ids: string[]): Promise<void> {
  for (const id of ids) {
    await deleteWorkspaceViaApi(page, id);
  }
  ids.length = 0;
}
