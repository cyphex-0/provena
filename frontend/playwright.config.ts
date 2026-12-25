import { defineConfig, devices } from "@playwright/test";

const port = process.env.PLAYWRIGHT_PORT ?? "3100";
const baseURL = process.env.PLAYWRIGHT_BASE_URL ?? `http://127.0.0.1:${port}`;
const apiBaseUrl = process.env.NEXT_PUBLIC_API_BASE_URL ?? "";

export default defineConfig({
  testDir: "./src/tests",
  testMatch: ["e2e/**/*.spec.ts", "a11y/**/*.spec.ts"],
  fullyParallel: false,
  workers: 1,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: [["list"], ["html", { open: "never" }]],
  use: {
    baseURL,
    trace: "on-first-retry",
  },
  webServer: {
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
