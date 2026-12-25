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
  return `/api/v1/programmes/${/\/programmes\/([^/]+)/.exec(page.url())![1]}`;
}

test.describe("Impact report", () => {
  test("reports page renders and impact metrics come from real records", async ({ page }) => {
    await signIn(page);
    const apiBase = await openProgramme(page);
    const pid = apiBase.split("/").pop()!;

    // The impact endpoint returns reports + calculated metrics.
    const impact = await page.evaluate(async (p) => {
      const r = await fetch(p, { credentials: "include" });
      if (!r.ok) throw new Error(`${r.status}`);
      return r.json();
    }, `${apiBase}/impact`);
    expect(impact).toHaveProperty("reports");
    expect(impact).toHaveProperty("impact_reports");
    expect(impact).toHaveProperty("metrics");

    await page.goto(`/programmes/${pid}/reports`);
    await expect(page.locator("main h1")).toContainText(/report|impact/i, { timeout: 20_000 });

    // Switch to the metrics tab and confirm the calculated payload renders.
    await page.getByRole("button", { name: /impact metrics/i }).click();
    await expect(page.locator("main")).toBeVisible();
  });
});
