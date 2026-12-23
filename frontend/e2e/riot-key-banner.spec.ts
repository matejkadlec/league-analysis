import { expect, test, type Page } from "@playwright/test";

import { installAdminPagesMocks } from "./support/admin-pages-harness";
import { acceptCookieBanner } from "./support/auth";

/**
 * The Riot key banner across two tabs of one browser: the admin fixes the key
 * in one and must not read "invalid" in the other until its next poll.
 */

const NOW = "2026-08-14T10:00:00.000Z";
const NEW_KEY = "RGAPI-replacement";

/** One backend for both tabs, so a save in either changes what both read. */
async function shareKeyState(page: Page, backend: { keyIsValid: boolean }) {
  await page.route("**/api/v1/settings/service-status", (route) =>
    route.fulfill({
      json: {
        is_under_maintenance: !backend.keyIsValid,
        reason: backend.keyIsValid ? "ok" : "api_key_invalid",
        credential_status: backend.keyIsValid ? "valid" : "invalid",
        health_revision: backend.keyIsValid ? 5 : 4,
        observed_at: NOW,
        has_recent_recovery: false,
        recovery_notice_key: null,
      },
    }),
  );
  await page.route("**/api/v1/settings/riot_api_key", async (route) => {
    if (route.request().method() !== "PUT") {
      return route.fallback();
    }
    backend.keyIsValid = true;
    return route.fulfill({
      json: {
        key: "riot_api_key",
        masked_value: "RGAPI-****-****-0000",
        category: "riot",
        is_sensitive: true,
        created_at: NOW,
        updated_at: NOW,
      },
    });
  });
}

test("saving a key in one tab clears the banner in the other within a second", async ({
  context,
  page: tabA,
}) => {
  const backend = { keyIsValid: false };
  const tabB = await context.newPage();
  for (const tab of [tabA, tabB]) {
    await installAdminPagesMocks(tab);
    await shareKeyState(tab, backend);
  }

  await tabA.goto("/jobs");
  await acceptCookieBanner(tabA);
  await tabB.goto("/jobs");

  const bannerIn = (tab: Page) =>
    tab.getByText("Riot API Key is invalid or expired");
  await expect(bannerIn(tabB)).toBeVisible();

  await tabA.getByRole("link", { name: "settings", exact: true }).click();
  await expect(tabA).toHaveURL(/\/settings$/);
  await expect(bannerIn(tabA)).toBeVisible();
  await tabA.getByLabel("New Riot API Key").fill(NEW_KEY);
  await tabA.getByRole("button", { name: "Save & Apply" }).click();

  await expect(bannerIn(tabB)).toBeHidden({ timeout: 1_000 });
  await expect(bannerIn(tabA)).toBeHidden({ timeout: 1_000 });
});
