import { defineConfig, devices } from "@playwright/test";

/**
 * E2E tests run against the dev stack:
 *   backend  python -m sportlaunch.ui --port 8010   (from repo root, .env loaded)
 *   frontend cd frontend && npm run dev -- --port 3100
 * The Next dev server proxies /api/* to the backend (SPORTLAUNCH_API_URL).
 */
export default defineConfig({
  testDir: "./e2e",
  timeout: 120_000,
  retries: 0,
  workers: 1,
  reporter: "list",
  expect: { timeout: 15_000 },
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:3100",
    trace: "retain-on-failure",
  },
  globalSetup: "./e2e/global-setup.ts",
  projects: [
    { name: "chromium", use: { ...devices["Desktop Chrome"] } },
    // Mobile smoke coverage: core workspace pages at phone viewport.
    { name: "mobile", testMatch: "smoke.spec.ts", use: { ...devices["Pixel 7"] } },
  ],
});
