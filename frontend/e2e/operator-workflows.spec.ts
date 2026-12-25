import { expect, test, type Page } from "@playwright/test";

const EMAIL = "e2e@sportlaunch.local";
const PASSWORD = "e2e-password-123";

async function signIn(page: Page) {
  await page.goto("/login");
  await page.getByPlaceholder("Email").fill(EMAIL);
  await page.getByPlaceholder("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/programmes/, { timeout: 20_000 });
}

async function openProgramme(page: Page): Promise<string> {
  await page.locator('a[href*="/programmes/"][href$="/overview"]').first().click();
  await page.waitForURL(/\/programmes\/[^/]+\/overview/, { timeout: 20_000 });
  return `/programmes/${/\/programmes\/([^/]+)/.exec(page.url())![1]}`;
}

/** Every operator workflow page renders its header and real content region. */
const PAGES = [
  "overview", "matchday", "agents", "tasks", "approvals", "activity",
  "community", "sponsorship", "participants", "venues", "workforce",
  "tournament", "finance", "procurement", "safety", "operations",
  "disruptions", "rehearsal", "communications", "reports", "evidence",
  "settings",
];

test.describe("Operator workflow coverage", () => {
  test("all operator pages render for an authenticated member", async ({ page }) => {
    test.setTimeout(300_000);
    await signIn(page);
    const base = await openProgramme(page);

    for (const p of PAGES) {
      await page.goto(`${base}/${p}`);
      const h1 = page.locator("main h1").first();
      await expect(h1, `page ${p}`).toBeVisible({ timeout: 20_000 });
      await expect(h1, `page ${p}`).toHaveText(/\S/);
      // No error boundary / API failure state.
      await expect(page.getByText(/something went wrong|failed to load/i), `page ${p}`)
        .toHaveCount(0);
    }
  });
});
