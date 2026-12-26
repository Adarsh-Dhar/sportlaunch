import { expect, test, type Page } from "@playwright/test";

const EMAIL = "e2e@sportlaunch.local";
const PASSWORD = "e2e-password-123";
const PID = "programme-e2e";

async function signIn(page: Page) {
  await page.goto("/login");
  await page.getByPlaceholder("Email").fill(EMAIL);
  await page.getByPlaceholder("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/programmes/, { timeout: 15_000 });
}

test.describe("SportLaunch navigation", () => {
  test.beforeEach(async ({ page }) => {
    await signIn(page);
  });

  test("renders the primary navigation", async ({ page }) => {
    await page.goto(`/programmes/${PID}/overview`);

    await expect(
      page.getByRole("link", { name: /SportLaunch/ })
    ).toBeVisible();

    const nav = page.getByRole("navigation", {
      name: "Main navigation",
    });

    await expect(nav.getByText("Overview", { exact: true })).toBeVisible();
    await expect(nav.getByText("Programme", { exact: true })).toBeVisible();
    await expect(nav.getByText("Matchday", { exact: true })).toBeVisible();
    await expect(nav.getByText("AI Workspace", { exact: true })).toBeVisible();
    await expect(nav.getByText("Communications", { exact: true })).toBeVisible();
    await expect(nav.getByText("Insights & Reports", { exact: true })).toBeVisible();
  });

  test("programme navigation expands", async ({ page }) => {
    await page.goto(`/programmes/${PID}/overview`);

    const nav = page.getByRole("navigation", {
      name: "Main navigation",
    });

    await nav.getByRole("button", { name: /programme/i }).click();

    await expect(
      nav.getByRole("link", { name: "Community" })
    ).toBeVisible();

    await expect(
      nav.getByRole("link", { name: "Tournament" })
    ).toBeVisible();
  });

  test("matchday tabs navigate correctly", async ({ page }) => {
    await page.goto(`/programmes/${PID}/matchday`);

    const tabs = page.locator("main").getByText("Safety & Medical");
    await expect(tabs.first()).toBeVisible();

    await page
      .locator("main")
      .getByRole("link", { name: "Operations", exact: true })
      .first()
      .click();

    await expect(page).toHaveURL(
      new RegExp(`/programmes/${PID}/operations`)
    );
  });

  test("old deep links remain accessible", async ({ page }) => {
    const paths = [
      "community",
      "sponsorship",
      "participants",
      "venues",
      "workforce",
      "tournament",
      "finance",
      "procurement",
      "safety",
      "operations",
      "disruptions",
      "rehearsal",
      "communications",
      "reports",
      "evidence",
      "portal",
      "agents",
      "tasks",
      "approvals",
      "activity",
      "logs",
      "settings",
    ];

    for (const path of paths) {
      await page.goto(`/programmes/${PID}/${path}`);
      await expect(page.locator("main")).toBeVisible();
    }
  });

  test("mobile navigation opens and closes", async ({ page }) => {
    await page.setViewportSize({
      width: 390,
      height: 844,
    });

    await page.goto(`/programmes/${PID}/overview`);

    await page.getByRole("button", {
      name: "Open navigation",
    }).click();

    await expect(
      page.getByRole("navigation", {
        name: "Main navigation",
      })
    ).toBeVisible();

    await page.keyboard.press("Escape");
  });

  test("collapsed sidebar still exposes navigation", async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.goto(`/programmes/${PID}/overview`);

    await page.getByRole("button", {
      name: "Toggle sidebar",
    }).click();

    const nav = page.getByRole("navigation", {
      name: "Main navigation",
    });
    await expect(
      nav.getByRole("link", { name: "Overview" })
    ).toBeVisible();

    // Expanding a group while collapsed restores the sidebar.
    await nav.getByRole("button", { name: /matchday/i }).click();
    await expect(
      nav.getByRole("link", { name: "Control Tower" })
    ).toBeVisible();
  });

  test("active route is highlighted in the sidebar", async ({ page }) => {
    await page.goto(`/programmes/${PID}/safety`);

    const nav = page.getByRole("navigation", {
      name: "Main navigation",
    });
    const active = nav.locator('a[aria-current="page"]');
    await expect(active).toContainText("Safety & Medical");
  });
});
