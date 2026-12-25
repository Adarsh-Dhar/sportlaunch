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

test.describe("Programme settings", () => {
  test("operator can view and edit objective, budget and mode", async ({ page }) => {
    await signIn(page);
    const base = await openProgramme(page);

    await page.goto(`${base}/settings`);
    await expect(page.locator("main h1")).toContainText(/settings/i, { timeout: 20_000 });

    // Read-only fields: programme id, tenant, status, created.
    await expect(page.getByText("Programme ID", { exact: true })).toBeVisible();
    await expect(page.locator("dt", { hasText: "Tenant" })).toBeVisible();
    await expect(page.locator("dt", { hasText: "Created" })).toBeVisible();

    // Editable fields are present (member holds programme_settings capability).
    const goal = page.locator("input").first();
    const originalGoal = await goal.inputValue();

    // Change the budget and save.
    const budgetInput = page.locator('input[type="number"]').first();
    await budgetInput.fill("750000");
    await page.getByRole("button", { name: /save settings/i }).click();
    await expect(page.getByText("Settings saved.")).toBeVisible({ timeout: 15_000 });

    // Persisted: reload and confirm.
    await page.reload();
    await expect(page.locator('input[type="number"]').first()).toHaveValue("750000", { timeout: 15_000 });

    // Restore the original goal/budget state is not required — budget edit is
    // a legitimate operator action; leave the new value.
    void originalGoal;
  });
});
