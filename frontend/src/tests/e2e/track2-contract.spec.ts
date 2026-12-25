import { expect, test } from "@playwright/test";

import { DOC_POLICY_ID, USER_WORKSPACE_ID, installMockApi } from "./mock-api";

const ALL_ROUTES = [
  { name: "Landing / Demo", path: "/" },
  { name: "Chat Workbench", path: `/chat?workspace=${USER_WORKSPACE_ID}` },
  { name: "Document Library", path: `/documents?workspace=${USER_WORKSPACE_ID}` },
  {
    name: "Document Inspector",
    path: `/documents/${DOC_POLICY_ID}?workspace=${USER_WORKSPACE_ID}&page=1`,
  },
  { name: "Eval Dashboard", path: `/evals?workspace=${USER_WORKSPACE_ID}` },
  { name: "Provider Settings", path: `/settings?workspace=${USER_WORKSPACE_ID}` },
];

const VIEWPORTS = [
  { width: 375, height: 812 },
  { width: 768, height: 1024 },
  { width: 1280, height: 800 },
  { width: 1440, height: 900 },
];

test.describe("Track 2 mock-contract, CSP, XSS, keyboard & responsive suite", () => {
  test("verifies CSP headers, zero console/CSP errors, and pdf.worker.min.mjs across all 6 screens", async ({
    page,
    request,
  }) => {
    await installMockApi(page);

    const consoleErrors: string[] = [];
    const pageErrors: string[] = [];
    const cspViolations: string[] = [];

    page.on("console", (msg) => {
      if (msg.type() === "error") {
        consoleErrors.push(msg.text());
      }
    });
    page.on("pageerror", (err) => {
      pageErrors.push(err.message);
    });

    await page.addInitScript(() => {
      const store: string[] = [];
      (window as unknown as { __cspViolations: string[] }).__cspViolations = store;
      document.addEventListener("securitypolicyviolation", (event) => {
        store.push(`${event.violatedDirective}: ${event.blockedURI}`);
      });
    });

    const workerRes = await request.get("/pdf.worker.min.mjs");
    expect(workerRes.status()).toBe(200);

    for (const route of ALL_ROUTES) {
      const beforePageErrors = pageErrors.length;
      const res = await page.goto(route.path, { waitUntil: "networkidle" });
      expect(res, `response for ${route.name}`).not.toBeNull();
      const csp = res?.headers()["content-security-policy"] ?? "";
      expect(csp, `CSP header for ${route.name}`).toContain("'nonce-");
      expect(csp).toContain("'strict-dynamic'");
      expect(csp).toContain("'wasm-unsafe-eval'");
      expect(csp).toContain("worker-src 'self' blob:");
      expect(csp).toContain("https://challenges.cloudflare.com");

      for (let i = beforePageErrors; i < pageErrors.length; i += 1) {
        pageErrors[i] = `[${route.name}] ${pageErrors[i]}`;
      }

      const pageViolations = await page.evaluate(() => {
        return (window as unknown as { __cspViolations?: string[] }).__cspViolations ?? [];
      });
      cspViolations.push(...pageViolations.map((v) => `[${route.name}] ${v}`));
    }

    expect(consoleErrors, "console errors").toEqual([]);
    expect(pageErrors, "page errors").toEqual([]);
    expect(cspViolations, "CSP violations").toEqual([]);
  });

  test("renders provena-asset:<id> while stripping external <img src='https://evil.test/...'> on Screen 4", async ({
    page,
  }) => {
    const api = await installMockApi(page);

    await page.goto(`/documents/${DOC_POLICY_ID}?workspace=${USER_WORKSPACE_ID}&page=1`, {
      waitUntil: "networkidle",
    });

    // Verified inlined asset crop renders cleanly with real pixels.
    const cropImg = page.locator('img[src="/mock-assets/chart.png"]').first();
    await expect(cropImg).toBeVisible();
    const naturalWidth = await cropImg.evaluate((el: HTMLImageElement) => el.naturalWidth);
    expect(naturalWidth).toBeGreaterThan(0);

    // Untrusted external and raw HTML <img> tags are completely stripped with zero egress.
    await expect(page.locator('img[src*="evil.test"]')).toHaveCount(0);
    expect(api.blockedEvilRequests).toEqual([]);
  });

  test("supports keyboard shortcuts (Ctrl+B, Enter/Shift+Enter, Esc, Arrow keys) and BYOK localStorage safety", async ({
    page,
  }) => {
    await installMockApi(page);

    // Screen 2: select saved conversation, Ctrl+B sidebar toggle, Shift+Enter newline, Enter send, blob download, Esc closes Export modal.
    await page.goto(`/chat?workspace=${USER_WORKSPACE_ID}`, { waitUntil: "networkidle" });
    await page.getByRole("button", { name: "BRPD-14 rate comparison", exact: true }).click();
    await expect(page.getByText(/বাংলাদেশ ব্যাংক/).first()).toBeVisible();
    const sidebar = page.locator('aside[aria-label="Workspace sidebar"]');
    await expect(sidebar).toHaveAttribute("data-collapsed", "false");

    await page.keyboard.press("Control+b");
    await expect(sidebar).toHaveAttribute("data-collapsed", "true");
    await page.keyboard.press("Control+b");
    await expect(sidebar).toHaveAttribute("data-collapsed", "false");

    const composer = page.locator("textarea").first();
    await composer.click();
    await page.keyboard.press("Control+b");
    await expect(sidebar).toHaveAttribute("data-collapsed", "false");

    await composer.fill("Line 1");
    await page.keyboard.press("Shift+Enter");
    await page.keyboard.type("Line 2");
    await expect(composer).toHaveValue("Line 1\nLine 2");

    await page.keyboard.press("Enter");
    await expect(page.getByText(/Confirmed under/i)).toBeVisible();

    const exportBtn = page.getByRole("button", { name: /Export Report/i }).first();
    await exportBtn.click();
    const exportDialog = page.getByRole("dialog");
    await expect(exportDialog).toBeVisible();
    const downloadPromise = page.waitForEvent("download");
    await exportDialog.getByRole("button", { name: /^Export Markdown$/i }).click();
    const download = await downloadPromise;
    expect(download.suggestedFilename()).toContain("provena-");

    // Verify Escape closes the modal cleanly.
    await page.keyboard.press("Escape");
    await expect(exportDialog).toBeHidden();

    // Screen 4: ArrowRight advances page from 1 to 2.
    await page.goto(`/documents/${DOC_POLICY_ID}?workspace=${USER_WORKSPACE_ID}&page=1`, {
      waitUntil: "networkidle",
    });
    await page.keyboard.press("ArrowRight");
    await expect(page).toHaveURL(/page=2/);

    // Screen 6: save BYOK key, toggle dark/light theme, verify zero BYOK leaks in storage.
    await page.goto(`/settings?workspace=${USER_WORKSPACE_ID}`, { waitUntil: "networkidle" });
    const canaryKey = "fake-byok-canary-key-5678";
    const openaiKeyInput = page.locator("#provider-key-openai");
    await openaiKeyInput.fill(canaryKey);
    await page
      .locator('[data-slot="provider-card-openai"]')
      .getByRole("button", { name: "Save Key" })
      .click();
    await expect(openaiKeyInput).toHaveValue("");
    await expect(page.getByText("••••5678")).toBeVisible();

    // Reorder fallback priority via keyboard-accessible button.
    await page.getByRole("button", { name: "Move test-fast/router-compact up" }).click();
    await expect(
      page.getByText(/Moved test-fast\/router-compact to position 1 of 2/i),
    ).toBeVisible();

    const themeBtn = page.getByRole("button", {
      name: /Switch to dark mode|Switch to light mode/i,
    });
    await themeBtn.click();

    const storageAudit = await page.evaluate((secret) => {
      const localKeys: string[] = [];
      let leaked = false;
      for (let i = 0; i < window.localStorage.length; i += 1) {
        const key = window.localStorage.key(i);
        if (key) {
          localKeys.push(key);
          const val = window.localStorage.getItem(key) ?? "";
          if (val.includes(secret) || key.includes(secret)) {
            leaked = true;
          }
        }
      }
      for (let i = 0; i < window.sessionStorage.length; i += 1) {
        const key = window.sessionStorage.key(i);
        if (key) {
          const val = window.sessionStorage.getItem(key) ?? "";
          if (val.includes(secret) || key.includes(secret)) {
            leaked = true;
          }
        }
      }
      return { localKeys, leaked };
    }, canaryKey);

    expect(storageAudit.leaked, "BYOK key leaked to browser storage").toBe(false);
    const allowedLocalKeys = new Set(["provena:bearer-session:v1", "theme"]);
    for (const key of storageAudit.localKeys) {
      expect(allowedLocalKeys.has(key), `Unexpected localStorage key "${key}" found`).toBe(true);
    }
  });

  test("passes multi-viewport horizontal overflow sweep (375, 768, 1280, 1440) across all 6 screens", async ({
    page,
  }) => {
    await installMockApi(page);

    for (const viewport of VIEWPORTS) {
      await page.setViewportSize(viewport);
      for (const route of ALL_ROUTES) {
        await page.goto(route.path, { waitUntil: "networkidle" });
        const overflow = await page.evaluate(() => {
          return {
            scrollWidth: document.documentElement.scrollWidth,
            innerWidth: window.innerWidth,
          };
        });
        expect(
          overflow.scrollWidth,
          `Horizontal overflow on ${route.name} at ${viewport.width}x${viewport.height}`,
        ).toBeLessThanOrEqual(overflow.innerWidth + 1);
      }
    }
  });
});
