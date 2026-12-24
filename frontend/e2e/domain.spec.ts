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
  return /\/programmes\/[^/]+/.exec(page.url())![0];
}

test.describe("SportLaunch domain pages", () => {
  test("matchday, recovery, rehearsal, evidence and portal pages render", async ({ page }) => {
    await signIn(page);
    const base = await openProgramme(page);

    for (const [path, heading] of [
      ["matchday", /matchday/i],
      ["disruptions", /disruptions/i],
      ["rehearsal", /rehearsal/i],
      ["evidence", /evidence/i],
      ["portal", /portal/i],
      ["community", /community/i],
      ["sponsorship", /sponsor/i],
      ["venues", /venues/i],
      ["procurement", /procurement/i],
      ["safety", /safety/i],
      ["operations", /operations/i],
      ["reports", /impact|reports/i],
    ] as const) {
      await page.goto(`${base}/${path}`);
      await expect(page.locator("main h1").first()).toBeVisible({ timeout: 20_000 });
      await expect(page.getByRole("heading", { name: heading }).first()).toBeVisible({ timeout: 15_000 });
    }
  });

  test("participants page redacts safeguarding data for members", async ({ page }) => {
    await signIn(page);
    const base = await openProgramme(page);

    await page.goto(`${base}/participants`);
    await expect(page.locator("main h1").first()).toBeVisible({ timeout: 20_000 });
    // The E2E member has no 'safeguarding' capability: DOB/guardian details
    // must be restricted, never rendered.
    await expect(page.getByText(/safeguarding capability/i).first()).toBeVisible({ timeout: 15_000 });
    await expect(page.getByText("2015-")).toHaveCount(0);
  });
});
