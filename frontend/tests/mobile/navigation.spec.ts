import { test, expect, type Page } from "@playwright/test";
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

      // The page behind must not scroll while the panel is open. The lock is
      // on the root element and must never be on <body>: <html> has
      // overflow-x: hidden, so a body with overflow: hidden is a scroll
      // container of its own and the sticky header sticks to it, at the top
      // of the document (see the part-way-down test below).
      const overflowY = (of: "root" | "body") =>
        page.evaluate(
          (which) =>
            getComputedStyle(
              which === "root" ? document.documentElement : document.body,
            ).overflowY,
          of,
        );
      expect(await overflowY("root"), "the root is locked").toBe("hidden");
      expect(
        await overflowY("body"),
        "body is not made a scroll container",
      ).toBe("visible");

      await trigger.tap();
      await expect(menu).toBeHidden();
      expect(await overflowY("root"), "the root is released").not.toBe(
        "hidden",
      );
    });
  }

  // Login and Register are pinned under the list of links, on screen the
  // moment the menu opens and wherever the list is scrolled. Until
  // 2026-11-26 they were the list's last row, and the panel took the
  // header's height off the screen's but not the beta ribbon's above it
  // (44px, every page at its top): its end was 45px below the screen and the
  // two buttons showed 15px of their 44 however far the menu was scrolled.
  // The owner found it on a phone; the widths measured above never see it.
  // A fresh visit, as here, has the ribbon up.
  //
  // The second pass opens the menu 600px down the page. From 2026-08-24 to
  // 2026-11-26 that put the header and the whole menu off screen above: the
  // scroll lock was `overflow: hidden` on <body>, which made body a scroll
  // container and the sticky header stuck to it, back at the top of the
  // document (Chrome then moved the page by the panel's height as well). No
  // test opened the menu anywhere but at the top of a page.
  for (const route of ["/", "/companies"]) {
    for (const down of [0, 600]) {
      test(`${route} menu keeps Login and Register on screen${down ? ", opened part-way down the page" : ""}`, async ({
        page,
      }, testInfo) => {
        await visit(page, route);
        const scrollY = () => page.evaluate(() => Math.round(window.scrollY));
        if (down) {
          await page.evaluate(
            (top) => window.scrollTo({ top, behavior: "instant" }),
            down,
          );
          await page.waitForTimeout(250);
          expect(await scrollY(), "the page is scrolled").toBe(down);
        }

        const trigger = page.locator('button[aria-controls="site-menu"]');
        await trigger.tap();
        const menu = page.locator("#site-menu");
        await expect(menu).toBeVisible();
        // The panel slides in over 20px; measure it at rest.
        await page.waitForTimeout(400);

        const vh = testInfo.project.use.viewport!.height;

        // The header is where it was, the panel starts under it and ends at
        // the bottom of the screen, and the page has not moved.
        expect(await scrollY(), "opening the menu does not move the page").toBe(
          down,
        );
        const nav = (await page
          .locator('nav[aria-label="Main navigation"]')
          .boundingBox())!;
        if (down) {
          expect(
            Math.abs(nav.y),
            `the header stays at the top of the screen (top ${nav.y})`,
          ).toBeLessThanOrEqual(1);
        } else {
          expect(nav.y, "the header is on screen").toBeGreaterThanOrEqual(0);
        }
        const mb = (await menu.boundingBox())!;
        // The header's own height: 56px below 640px since 2026-12-01, 64px
        // from there (this read 60 while every phone header was 64).
        expect(
          mb.y,
          `the panel starts under the header (top ${mb.y}, header ${nav.y}+${nav.height})`,
        ).toBeGreaterThanOrEqual(nav.y + nav.height - 1);
        expect(
          mb.y + mb.height,
          `the panel does not run past the bottom of the screen (${mb.y + mb.height} of ${vh})`,
        ).toBeLessThanOrEqual(vh + 1);
        const listOverflows = await menu
          .locator("> div")
          .first()
          .evaluate((el) => el.scrollHeight > el.clientHeight + 1);
        if (listOverflows) {
          expect(
            mb.y + mb.height,
            `a panel with more links than fit reaches the bottom of the screen (${mb.y + mb.height} of ${vh})`,
          ).toBeGreaterThanOrEqual(vh - 1);
        }

        // The page behind stays put under a wheel turn over the header row,
        // which has nothing of its own to scroll.
        const tb = (await trigger.boundingBox())!;
        await page.mouse.move(tb.x + tb.width / 2, tb.y + tb.height / 2);
        await page.mouse.wheel(0, 300);
        await page.waitForTimeout(300);
        expect(await scrollY(), "the page behind does not scroll").toBe(down);

        await assertAuthButtonsStay(page, vh);

        // Closing it leaves the page where it was, header still in place.
        await trigger.tap();
        await expect(menu).toBeHidden();
        expect(await scrollY(), "closing the menu does not move the page").toBe(
          down,
        );
        const closed = (await trigger.boundingBox())!;
        expect(
          closed.y,
          "the menu trigger is still on screen",
        ).toBeGreaterThanOrEqual(0);
        expect(closed.y + closed.height).toBeLessThanOrEqual(vh);
      });
    }
  }
});

/** With the menu open: Login and Register are whole on screen as it opens
 *  and with the list of links scrolled to its end, and the list's last link
 *  clears them. */
async function assertAuthButtonsStay(page: Page, vh: number) {
  const menu = page.locator("#site-menu");
  const onScreen = async (when: string) => {
    for (const name of ["Login", "Register"]) {
      const b = (await menu
        .getByRole("button", { name, exact: true })
        .boundingBox())!;
      expect(b.y, `${name} starts on screen ${when}`).toBeGreaterThan(0);
      expect(
        b.y + b.height,
        `${name} ends on screen ${when}`,
      ).toBeLessThanOrEqual(vh + 1);
      expect(
        b.height,
        `${name} keeps the 44px touch floor ${when}`,
      ).toBeGreaterThanOrEqual(44);
    }
  };
  await onScreen("as the menu opens");

  // The list above them still scrolls to its end.
  const list = menu.locator("> div").first();
  await list.evaluate((el) => {
    el.scrollTop = el.scrollHeight;
  });
  await page.waitForTimeout(250);
  await onScreen("with the list scrolled to its end");
  const lastLink = menu.locator("a").last();
  const lb = (await lastLink.boundingBox())!;
  const rb = (await menu
    .getByRole("button", { name: "Register", exact: true })
    .boundingBox())!;
  expect(
    lb.y + lb.height,
    "the list's last link clears the pinned row",
  ).toBeLessThanOrEqual(rb.y + 1);
}
