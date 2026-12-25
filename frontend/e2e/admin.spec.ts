import { createHmac } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";

const MEMBER_EMAIL = "e2e@sportlaunch.local";
const MEMBER_PASSWORD = "e2e-password-123";
const ADMIN_EMAIL = "e2e-admin@sportlaunch.local";
const ADMIN_PASSWORD = "e2e-admin-123";
// Test-only TOTP seed set by e2e/seed_e2e.py — never a real credential.
const ADMIN_TOTP_SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP";

const B32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
function base32Decode(input: string): Buffer {
  const clean = input.toUpperCase().replace(/=+$/, "");
  let bits = 0;
  let value = 0;
  const out: number[] = [];
  for (const ch of clean) {
    value = (value << 5) | B32.indexOf(ch);
    bits += 5;
    if (bits >= 8) {
      out.push((value >>> (bits - 8)) & 0xff);
      bits -= 8;
    }
  }
  return Buffer.from(out);
}

function totp(secret: string): string {
  const counter = Math.floor(Date.now() / 1000 / 30);
  const buf = Buffer.alloc(8);
  buf.writeBigUInt64BE(BigInt(counter));
  const digest = createHmac("sha1", base32Decode(secret)).update(buf).digest();
  const offset = digest[digest.length - 1] & 0x0f;
  const code = digest.readUInt32BE(offset) & 0x7fffffff;
  return String(code % 1_000_000).padStart(6, "0");
}

async function signInMember(page: Page) {
  await page.goto("/login");
  await page.getByPlaceholder("Email").fill(MEMBER_EMAIL);
  await page.getByPlaceholder("Password").fill(MEMBER_PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/programmes/, { timeout: 20_000 });
}

async function signInAdmin(page: Page) {
  await page.goto("/login");
  await page.getByPlaceholder("Email").fill(ADMIN_EMAIL);
  await page.getByPlaceholder("Password").fill(ADMIN_PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  // Admin login requires TOTP MFA.
  await page.getByPlaceholder("6-digit code").fill(totp(ADMIN_TOTP_SECRET));
  await page.getByRole("button", { name: "Verify" }).click();
  await expect(page).toHaveURL(/\/programmes/, { timeout: 20_000 });
}

test.describe("Administration", () => {
  test("member without admin role is denied the admin page", async ({ page }) => {
    await signInMember(page);
    await page.goto("/admin");
    await expect(page.getByText(/platform admin only/i)).toBeVisible({ timeout: 20_000 });
  });

  test("admin can create an organisation and a user with capabilities", async ({ page }) => {
    test.setTimeout(120_000);
    await signInAdmin(page);
    await page.goto("/admin");
    await expect(page.locator("main h1, h1").first()).toContainText(/administration/i, { timeout: 20_000 });

    // Capability matrix is loaded and displayed.
    await expect(page.getByText("safeguarding").first()).toBeVisible({ timeout: 15_000 });

    // Create an organisation.
    const orgName = `E2E Org ${Date.now()}`;
    await page.getByPlaceholder("e.g. Mumbai United Sports Club").fill(orgName);
    await page.getByRole("button", { name: "Create organisation" }).click();
    await expect(page.getByText("Organisation created.")).toBeVisible({ timeout: 15_000 });

    // Create a user in that organisation with a capability grant.
    const email = `e2e-user-${Date.now()}@sportlaunch.local`;
    await page.locator('input[type="email"]').first().fill(email);
    await page.locator('input[type="password"]').first().fill("e2e-user-pass-1");
    await page.getByPlaceholder("Display name").first().fill("E2E Member");
    // Role defaults to member; select the organisation we just created. The
    // tenant <select> is the sibling of the "Organisation" label.
    await page.locator("xpath=//label[contains(.,'Organisation')]/following-sibling::select")
      .first().selectOption({ label: orgName });
    // Grant the 'finance' capability via its checkbox (exact id, not
    // 'finance_approvals').
    await page.locator("label", { has: page.getByText("finance", { exact: true }) })
      .locator('input[type="checkbox"]').first().check();
    await page.getByRole("button", { name: "Create user" }).click();
    await expect(page.getByText("User created.")).toBeVisible({ timeout: 15_000 });

    // The new user appears in the table with role, org and MFA status columns.
    const row = page.locator("tr", { hasText: email });
    await expect(row).toBeVisible({ timeout: 15_000 });
    await expect(row).toContainText("member");
    await expect(row).toContainText(orgName);
    await expect(row).toContainText("off"); // MFA not enrolled yet

    // Edit the user: grant safeguarding via the quick action, then Save
    // changes. The save must carry the updated capability set atomically —
    // this is the regression test for the stale-local-state bug where a
    // subsequent save could silently drop the grant.
    await row.getByRole("button", { name: "Edit" }).click();
    await expect(page.getByText(`Edit user — ${email}`)).toBeVisible({ timeout: 10_000 });
    await page.getByRole("button", { name: "Grant safeguarding" }).click();
    await expect(page.getByRole("button", { name: "Revoke safeguarding" })).toBeVisible({ timeout: 10_000 });
    await page.getByRole("button", { name: "Save changes" }).click();
    await expect(page.getByText("User updated.")).toBeVisible({ timeout: 15_000 });
    await page.getByRole("button", { name: "Close" }).click();

    // Reload and confirm the capability persisted — it must appear in the
    // user's capability cell, not just in the editor's local state.
    await page.reload();
    const rowAfter = page.locator("tr", { hasText: email });
    await expect(rowAfter).toBeVisible({ timeout: 15_000 });
    await expect(rowAfter).toContainText("safeguarding");
  });
});
