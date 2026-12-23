import { expect, test, type Locator, type Page } from "@playwright/test";

import { acceptCookieBanner } from "./support/auth";
import {
  gotoPopulatedRoute,
  POPULATED_ROUTES,
} from "./support/populated-player-harness";
import { installSmurfBoostMocks, PUUID } from "./support/smurf-boost-harness";

/**
 * The opened section list is as tall as the gold tab that opens it (LGA-109),
 * whatever number of entries the page gives it.
 */

const PAGES = [
  {
    name: "player overview",
    open: (page: Page) => gotoPopulatedRoute(page, POPULATED_ROUTES[0]),
  },
  {
    name: "rank manipulation",
    open: async (page: Page) => {
      await installSmurfBoostMocks(page);
      await page.goto(`/rank-manipulation?puuid=${PUUID}`);
      await acceptCookieBanner(page);
      await expect(page.locator("#smurf-boost-run")).toBeVisible();
    },
  },
];

async function box(locator: Locator) {
  const measured = await locator.boundingBox();
  expect(measured).not.toBeNull();
  return measured!;
}

for (const { name, open } of PAGES) {
  for (const viewport of [
    { width: 1920, height: 1080 },
    { width: 1366, height: 768 },
  ]) {
    test(`${name}: the open panel matches its tab at ${viewport.width}px`, async ({
      page,
    }) => {
      await page.setViewportSize(viewport);
      await open(page);

      const rail = page.getByTestId("section-quick-navigation");
      const tab = rail.getByTestId("section-quick-navigation-tab");
      const shut = await box(tab);
      await rail.hover();
      const panel = rail.getByTestId("section-quick-navigation-panel");
      // The panel slides open; its list is laid out at full width throughout.
      await expect
        .poll(async () => (await box(panel)).width)
        .toBe((await box(panel.getByRole("navigation"))).width);

      const tabBox = await box(tab);
      const panelBox = await box(panel);
      expect(panelBox.height).toBe(tabBox.height);
      expect(panelBox.y).toBe(tabBox.y);
      // The grab target keeps its size, and the panel starts where it ends.
      expect(tabBox.height).toBe(shut.height);
      expect(panelBox.x).toBe(tabBox.x + tabBox.width);

      const entries = panel.getByRole("button");
      const first = await box(entries.first());
      const last = await box(entries.last());
      const above = first.y - panelBox.y;
      const below = panelBox.y + panelBox.height - (last.y + last.height);
      expect(Math.abs(above - below)).toBeLessThanOrEqual(1);
    });
  }
}
