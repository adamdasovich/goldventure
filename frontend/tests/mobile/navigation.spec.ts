import { test, expect } from "@playwright/test";
import { visit } from "./helpers";

// One SiteHeader for every page; the last three are the server-rendered
// SEO/report routes that used to carry a JS-free chip strip instead.
const HEADER_ROUTES = [
  "/",
  "/companies",
  "/properties",
  "/metals",
  "/dashboard",
  "/guides",
  "/about",
  "/reports/weekly",
];

test.describe("SiteHeader mobile menu", () => {
  for (const route of HEADER_ROUTES) {
    test(`${route} exposes the full nav behind the trigger`, async ({
      page,
    }, testInfo) => {
      await visit(page, route);

      const trigger = page.locator('button[aria-controls="site-menu"]');
      await expect(trigger, "mobile nav trigger is rendered").toBeVisible();

      const tb = (await trigger.boundingBox())!;
      expect(
        tb.width,
        "trigger width meets the 44px touch floor",
      ).toBeGreaterThanOrEqual(44);
      expect(
        tb.height,
        "trigger height meets the 44px touch floor",
      ).toBeGreaterThanOrEqual(44);
      expect(
        tb.x + tb.width,
        "trigger is inside the viewport",
      ).toBeLessThanOrEqual(testInfo.project.use.viewport!.width + 1);

      await trigger.tap();
      const menu = page.locator("#site-menu");
      await expect(menu).toBeVisible();

      // Every top-level destination, not just a lone "Home" escape hatch.
      const links = menu.locator("a");
      expect(
        await links.count(),
        "menu lists the full destination set",
      ).toBeGreaterThanOrEqual(8);

      const vw = testInfo.project.use.viewport!.width;
      for (let i = 0; i < (await links.count()); i++) {
        const b = (await links.nth(i).boundingBox())!;
        expect(
          b.x,
          `menu link ${i} starts inside the viewport`,
        ).toBeGreaterThanOrEqual(-1);
        expect(
          b.x + b.width,
          `menu link ${i} ends inside the viewport`,
        ).toBeLessThanOrEqual(vw + 1);
      }

      // The page behind must not scroll while the panel is open.
      expect(
        await page.evaluate(() => getComputedStyle(document.body).overflow),
      ).toBe("hidden");

      await trigger.tap();
      await expect(menu).toBeHidden();
      expect(
        await page.evaluate(() => getComputedStyle(document.body).overflow),
      ).not.toBe("hidden");
    });
  }
});
