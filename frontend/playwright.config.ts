import { defineConfig, devices } from "@playwright/test";

const isLiveRun =
  process.env.PLAYWRIGHT_LIVE === "1" ||
  process.argv.some((arg) => arg.includes("e2e/live") || arg.includes("e2e\\live"));
// Propagate to forked Playwright worker processes whose argv omits CLI path filters.
if (isLiveRun) {
  process.env.PLAYWRIGHT_LIVE = "1";
}

const port = process.env.PLAYWRIGHT_PORT ?? "3100";
const baseURL = isLiveRun
  ? (process.env.PLAYWRIGHT_BASE_URL ?? "http://localhost:3000")
  : (process.env.PLAYWRIGHT_BASE_URL ?? `http://127.0.0.1:${port}`);
const apiBaseUrl = process.env.NEXT_PUBLIC_API_BASE_URL ?? "";

export default defineConfig({
  testDir: "./src/tests",
  testMatch: isLiveRun ? ["e2e/live/**/*.spec.ts"] : ["e2e/**/*.spec.ts", "a11y/**/*.spec.ts"],
  testIgnore: isLiveRun ? [] : ["**/e2e/live/**"],
  fullyParallel: false,
  workers: 1,
  timeout: isLiveRun ? 180_000 : 30_000,
  expect: {
    timeout: isLiveRun ? 20_000 : 5_000,
  },
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: [["list"], ["html", { open: "never" }]],
  use: {
    baseURL,
    trace: isLiveRun ? "on" : "on-first-retry",
    screenshot: isLiveRun ? "only-on-failure" : "off",
    acceptDownloads: true,
  },
  webServer: isLiveRun
    ? undefined
    : {
        command: "node scripts/start-standalone.mjs",
        url: baseURL,
        reuseExistingServer: !process.env.CI,
        timeout: 60_000,
        env: {
          PLAYWRIGHT_PORT: port,
          NEXT_PUBLIC_API_BASE_URL: apiBaseUrl,
          NEXT_PUBLIC_AUTH_TRANSPORT: process.env.NEXT_PUBLIC_AUTH_TRANSPORT ?? "cookie",
          NEXT_PUBLIC_UPLOAD_STRATEGY: process.env.NEXT_PUBLIC_UPLOAD_STRATEGY ?? "direct_backend",
          NEXT_PUBLIC_TURNSTILE_MODE: process.env.NEXT_PUBLIC_TURNSTILE_MODE ?? "off",
        },
      },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"] },
    },
  ],
});
