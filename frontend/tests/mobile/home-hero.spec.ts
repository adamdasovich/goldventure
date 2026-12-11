import { test, expect } from "@playwright/test";
import { visit } from "./helpers";

/**
 * The phone hero's Socrates pair (2026-12-01, ported from the hand check
 * `center_check.mjs` of that day).
 *
 * Below 640px the hero is a grid: Socrates in a column his own width, the
 * beta badge, its line and the headline beside him, with an empty flexible
 * column either side that centres the pair on the page. That only works
 * while the text's column is as wide as its longest line: a column of
 * wrapped text is as wide as its room, its lines ending short of it, and at
 * 440px the pair sat 17px from the left edge and 40px from the right (the
 * owner found it). So the space left of Socrates and the space right of the
 * pair's longest visible line must match, at every phone width.
 *
 * Measured from the text's own line boxes (a Range over each element), not
 * the elements' boxes, which are as wide as their cell.
 */

// Rounding, the italic headline's overhang and the pill's border: a few px.
// The fault this guards was 23px.
const MAX_OFF_CENTRE = 4;

test.describe("Home hero below 640px", () => {
  test("Socrates and the headline are centred as one pair", async ({
    page,
  }, testInfo) => {
    const vw = testInfo.project.use.viewport!.width;
    test.skip(vw >= 640, "from 640px the hero is a row, not the phone grid");

    await visit(page, "/");
    await page.addStyleTag({
      content:
        "*,*::before,*::after{animation:none!important;transition:none!important}",
    });

    const m = await page.evaluate(() => {
      const h1 = Array.from(document.querySelectorAll("h1")).find((h) =>
        /Junior mining/i.test(h.textContent || ""),
      );
      if (!h1) return null;
      const hero = h1.closest("section");
      const mascot = hero
        ?.querySelector('img[alt^="Socrates"]')
        ?.getBoundingClientRect();
      if (!hero || !mascot) return null;
      const lines = (el: Element | null | undefined) => {
        if (!el) return [] as DOMRect[];
        const range = document.createRange();
        range.selectNodeContents(el);
        return Array.from(range.getClientRects()).filter((r) => r.width > 1);
      };
      const visible = (el: Element) => el.getBoundingClientRect().width > 0;
      // The beta pill and its line render only with the beta flag on.
      const pill = Array.from(hero.querySelectorAll("span")).find(
        (s) =>
          /^Open Beta · 100% Free$/.test((s.textContent || "").trim()) &&
          visible(s),
      );
      const sub = Array.from(hero.querySelectorAll("p")).find(
        (p) =>
          /^Every Prospector tool/.test((p.textContent || "").trim()) &&
          visible(p),
      );
      const rects = [
        ...(pill ? [pill.getBoundingClientRect()] : []),
        ...lines(sub),
        ...lines(h1),
      ];
      const right = Math.max(...rects.map((r) => r.right));
      const past = Array.from(hero.querySelectorAll("*")).filter((e) => {
        const r = e.getBoundingClientRect();
        return (
          r.width > 0 && (r.right > window.innerWidth + 0.5 || r.left < -0.5)
        );
      }).length;
      return {
        spaceLeft: mascot.left,
        spaceRight: window.innerWidth - right,
        mascotRight: mascot.right,
        textLeft: Math.min(...rects.map((r) => r.left)),
        headlineLines: new Set(lines(h1).map((r) => Math.round(r.top))).size,
        past,
      };
    });

    expect(m, "hero, its headline and Socrates are on the page").not.toBeNull();
    const { spaceLeft, spaceRight, mascotRight, textLeft, headlineLines } = m!;
    expect(
      Math.abs(spaceLeft - spaceRight) / 2,
      `off centre: ${Math.round(spaceLeft)}px left of Socrates, ` +
        `${Math.round(spaceRight)}px right of the text`,
    ).toBeLessThanOrEqual(MAX_OFF_CENTRE);
    expect(spaceLeft, "Socrates is not in the gutter").toBeGreaterThan(0);
    expect(textLeft, "the text starts after Socrates").toBeGreaterThan(
      mascotRight,
    );
    expect(
      headlineLines,
      "the headline is two lines (three at 320px pushed the pair taller)",
    ).toBeLessThanOrEqual(2);
    expect(m!.past, "nothing in the hero runs past the screen").toBe(0);
  });
});

/**
 * One beta message at a time (the owner, 2026-12-11): the site's banner
 * until it is dismissed, then the hero's "Open Beta · 100% Free" pill. The
 * two read one value (lib/betaBanner.ts), so dismissing the banner brings
 * the pill back at once, and a visitor who dismissed it sees the pill only.
 * Runs only where the beta flag is on (the banner and the pill both need it).
 */
test.describe("Home hero beta message", () => {
  const BANNER = '[role="region"][aria-label="Beta announcement"]';
  const visiblePills = (page: import("@playwright/test").Page) =>
    page.evaluate(
      () =>
        Array.from(document.querySelectorAll("section span")).filter(
          (s) =>
            /^Open Beta · 100% Free$/.test((s.textContent || "").trim()) &&
            s.getBoundingClientRect().width > 0,
        ).length,
    );

  test("the banner until dismissed, then the pill", async ({ page }) => {
    await visit(page, "/");
    const banner = page.locator(BANNER);
    test.skip(
      (await banner.count()) === 0 &&
        (await page.getByTestId("beta-note-line").count()) === 0,
      "beta flag off: neither the banner nor the pill renders",
    );
    await expect(banner).toBeVisible();
    expect(await visiblePills(page), "no pill while the banner shows").toBe(0);

    await page
      .getByRole("button", { name: "Dismiss beta announcement" })
      .click();
    await expect(banner).toHaveCount(0);
    expect(await visiblePills(page), "the pill once it is dismissed").toBe(1);

    await page.reload({ waitUntil: "load" });
    await page.waitForTimeout(1200);
    await expect(banner).toHaveCount(0);
    expect(await visiblePills(page), "a dismissed visitor sees the pill").toBe(
      1,
    );
  });
});
