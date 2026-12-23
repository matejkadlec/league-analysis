import { expect, test, type Page } from "@playwright/test";

import { seedAuthenticatedSession } from "./support/auth";
import { blockUpstreamRequests } from "./support/offline";

/**
 * Who the consent dialog asks, and that it never blinks (LGA-136): only a
 * signed-in account without an answer on record, and only once that is known.
 */

const DIALOG_TITLE = "Cookie and Local Storage Preferences";
const WATCHED_MS = 2_000;

/** Note every dialog that enters the DOM, however briefly, from first paint. */
async function watchForDialogs(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const seen: string[] = [];
    Object.assign(window, { __dialogsSeen: seen });
    new MutationObserver(() => {
      const dialog = document.querySelector('[role="dialog"]');
      if (dialog) seen.push(`${location.pathname}: ${dialog.textContent}`);
    }).observe(document, { childList: true, subtree: true });
  });
}

/** What the watch caught, once the document has been up for its whole span. */
async function dialogsSeen(page: Page): Promise<string[]> {
  await page.waitForFunction((ms) => performance.now() > ms, WATCHED_MS);
  return page.evaluate(
    () => (window as unknown as { __dialogsSeen: string[] }).__dialogsSeen,
  );
}

function account(id: number) {
  return {
    id,
    email: `account-${id}@example.test`,
    display_name: `Account ${id}`,
    is_active: true,
    is_admin: false,
    email_verified: true,
    email_verified_at: null,
    last_login: null,
    created_at: "2026-08-01T00:00:00Z",
    updated_at: "2026-08-01T00:00:00Z",
  };
}

interface Backend {
  /** The account `/auth/me` answers with. */
  accountId: number;
  /** The level on that account's record, or `null` for no record. */
  storedLevel: "all" | "necessary" | null;
  consentReads: number;
}

async function installBackend(
  page: Page,
  initial: Pick<Backend, "accountId" | "storedLevel">,
): Promise<Backend> {
  const state: Backend = { ...initial, consentReads: 0 };
  await page.route("**/api/v1/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    const json = (body: unknown) =>
      route.fulfill({
        contentType: "application/json",
        body: JSON.stringify(body),
      });

    if (path.endsWith("/auth/login")) {
      await seedAuthenticatedSession(page);
      return json({});
    }
    if (path.endsWith("/auth/me")) return json(account(state.accountId));
    if (path.endsWith("/players/context")) {
      return json({ current_player: null, tracked_players: [] });
    }
    if (path.endsWith("/settings/user/cookie-consent")) {
      state.consentReads += 1;
      // Slow enough that a dialog opened before the answer is on screen for
      // a while, which is what the reader used to see blink.
      await new Promise((resolve) => setTimeout(resolve, 300));
      return json(
        state.storedLevel && {
          consent_level: state.storedLevel,
          consent_version: "v1",
          consent_source: "banner",
          consented_at: "2026-08-01T00:00:00Z",
          updated_at: "2026-08-01T00:00:00Z",
        },
      );
    }
    return route.fulfill({ status: 404, body: "Not found" });
  });
  return state;
}

test.beforeEach(async ({ page }) => {
  await blockUpstreamRequests(page);
  await watchForDialogs(page);
});

for (const viewport of [
  { width: 1920, height: 1080 },
  { width: 390, height: 844 },
]) {
  for (const path of ["/", "/sign-in"]) {
    test(`a visitor on ${path} is never asked at ${viewport.width}px`, async ({
      page,
    }) => {
      await page.setViewportSize(viewport);
      await page.goto(path);

      await expect(page.getByRole("button", { name: "Sign In" })).toBeVisible();
      expect(await dialogsSeen(page)).toEqual([]);
    });
  }
}

test("a first sign-in is asked, and stays asked until it answers", async ({
  page,
}) => {
  await installBackend(page, { accountId: 1, storedLevel: null });
  await page.goto("/sign-in");
  await page.getByLabel("Email").fill("account-1@example.test");
  await page.getByLabel("Password", { exact: true }).fill("a password");
  await page.getByRole("button", { name: "Sign In" }).click();

  const dialog = page.getByRole("dialog", { name: DIALOG_TITLE });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Close" })).toBeHidden();
  await page.keyboard.press("Escape");
  await page.mouse.click(5, 5);
  await expect(dialog).toHaveAttribute("data-state", "open");

  await dialog.getByRole("button", { name: "Accept necessary" }).click();
  await expect(dialog).toHaveCount(0);
});

test("an account with an answer on record is never asked, nor is the next one", async ({
  page,
}) => {
  const backend = await installBackend(page, {
    accountId: 1,
    storedLevel: "all",
  });
  await seedAuthenticatedSession(page);

  await page.goto("/");
  await expect.poll(() => backend.consentReads).toBe(1);
  expect(await dialogsSeen(page)).toEqual([]);

  // The same browser, now carrying the first account's cookie.
  backend.accountId = 2;
  backend.storedLevel = "necessary";
  await page.goto("/");
  await expect.poll(() => backend.consentReads).toBe(2);
  expect(await dialogsSeen(page)).toEqual([]);
});

test("a visitor opens the preferences from the footer and may leave them", async ({
  page,
}) => {
  await page.goto("/sign-in");
  await page.getByRole("button", { name: "Cookie settings" }).click();

  const dialog = page.getByRole("dialog", { name: DIALOG_TITLE });
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: "Close" }).click();
  await expect(dialog).toHaveCount(0);
});
