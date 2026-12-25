import { defineConfig, devices } from "@playwright/test";

/**
 * E2E tests run against the dev stack:
 *   backend  DATABASE_URL=$E2E_DATABASE_URL python -m sportlaunch.ui --port 8010
 *   frontend cd frontend && npm run dev -- --port 3100
 * The Next dev server proxies /api/* to the backend (SPORTLAUNCH_API_URL).
 * E2E_DATABASE_URL must point at a disposable database — global-setup
 * refuses to seed the application DATABASE_URL.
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
