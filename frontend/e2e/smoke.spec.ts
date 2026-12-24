import { expect, test, type Page } from "@playwright/test";

const EMAIL = "e2e@sportlaunch.local";
const PASSWORD = "e2e-password-123";

async function signIn(page: Page) {
  await page.goto("/login");
  await page.getByPlaceholder("Email").fill(EMAIL);
  await page.getByPlaceholder("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/programmes/, { timeout: 15_000 });
}

async function openProgramme(page: Page): Promise<string> {
  await page.locator('a[href*="/programmes/"][href$="/overview"]').first().click();
  await page.waitForURL(/\/programmes\/[^/]+\/overview/, { timeout: 15_000 });
  return /\/programmes\/[^/]+/.exec(page.url())![0];
}

test.describe("SportLaunch workspace", () => {
  test("member can sign in and explore the workspace", async ({ page }) => {
    await signIn(page);
    await expect(page.getByRole("heading", { name: "Programmes" })).toBeVisible();

    const base = await openProgramme(page);
    await expect(page.locator("main h1")).toBeVisible();
    await expect(page.getByText("Tasks done")).toBeVisible({ timeout: 15_000 });
    expect(base).toContain("programme-");
  });

  test("command centre pages render real data", async ({ page }) => {
    await signIn(page);
    const base = await openProgramme(page);

    for (const [path, heading] of [
      ["agents", /agents/i],
      ["tasks", /tasks/i],
      ["approvals", /approvals/i],
      ["activity", /activity/i],
      ["workforce", /workforce/i],
      ["tournament", /tournament/i],
      ["finance", /finance/i],
      ["communications", /communications/i],
    ] as const) {
      await page.goto(`${base}/${path}`);
      await expect(page.locator("main h1").first()).toBeVisible({ timeout: 15_000 });
      await expect(page.getByRole("heading", { name: heading }).first()).toBeVisible({ timeout: 15_000 });
    }
  });

  test("task dependency graph renders", async ({ page }) => {
    await signIn(page);
    const base = await openProgramme(page);

    await page.goto(`${base}/tasks`);
    await page.getByRole("button", { name: "Dependency graph" }).click();
    const graph = page.getByTestId("dependency-graph");
    await expect(graph).toBeVisible({ timeout: 15_000 });
    await expect(graph.locator("text").first()).toBeVisible();
  });
});
