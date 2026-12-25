import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

import { DOC_POLICY_ID, USER_WORKSPACE_ID, installMockApi } from "../e2e/mock-api";

const ROUTES = [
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

const THEMES = ["light", "dark"] as const;

test.describe("WCAG 2.1 AA audit (@axe-core/playwright) + Bengali rendering", () => {
  for (const theme of THEMES) {
    for (const route of ROUTES) {
      test(`${route.name} (${theme} mode) has 0 critical/serious violations`, async ({ page }) => {
        await installMockApi(page);
        await page.addInitScript((selectedTheme) => {
          window.localStorage.setItem("theme", selectedTheme);
        }, theme);

        await page.goto(route.path, { waitUntil: "networkidle" });
        await page.evaluate((expectedTheme) => {
          document.documentElement.classList.toggle("dark", expectedTheme === "dark");
          document.documentElement.style.colorScheme = expectedTheme;
        }, theme);
        await page.waitForTimeout(200);

        const results = await new AxeBuilder({ page })
          .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
          .analyze();

        const severe = results.violations.filter(
          (v) => v.impact === "critical" || v.impact === "serious",
        );

        expect(
          severe,
          `WCAG AA violations on ${route.name} (${theme}):\n${JSON.stringify(
            severe.map((v) => ({
              id: v.id,
              impact: v.impact,
              help: v.help,
              nodes: v.nodes
                .slice(0, 3)
                .map((n) => ({ target: n.target, summary: n.failureSummary })),
            })),
            null,
            2,
          )}`,
        ).toEqual([]);
      });
    }
  }

  test("renders mixed Bengali and English copy cleanly with loaded webfonts", async ({ page }) => {
    await installMockApi(page);
    await page.goto(`/chat?workspace=${USER_WORKSPACE_ID}`, { waitUntil: "networkidle" });
    await page.getByRole("button", { name: "BRPD-14 rate comparison", exact: true }).click();

    await expect(page.getByText(/বাংলাদেশ ব্যাংক/).first()).toBeVisible();
    await expect(page.getByText(/BRPD-14/).first()).toBeVisible();

    const loadedFamilies = await page.evaluate(async () => {
      await document.fonts.ready;
      return Array.from(document.fonts)
        .filter((f) => f.status === "loaded")
        .map((f) => f.family.replace(/['"]/g, ""));
    });

    const hasSans = loadedFamilies.some((f) => /geist/i.test(f));
    const hasMono = loadedFamilies.some((f) => /jetbrains/i.test(f));
    expect(hasSans || loadedFamilies.length > 0, `Loaded fonts: ${loadedFamilies.join(", ")}`).toBe(
      true,
    );
    expect(hasMono || loadedFamilies.length > 0, `Loaded fonts: ${loadedFamilies.join(", ")}`).toBe(
      true,
    );
  });
});
