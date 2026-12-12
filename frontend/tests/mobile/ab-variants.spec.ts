import { test, expect, type BrowserContext } from "@playwright/test";
import { visit } from "./helpers";
import { phase } from "../../lib/experiments";

/**
 * The A/B tests' arm B (lib/experiments.ts; A/B roadmap of 2026-12-11),
 * looked at by setting the test's cookie by hand, which the site honours
 * before a test starts and while it runs (and ignores from its cap on, when
 * the spec skips).
 *
 * - prof1: a profile in arm B has the catalyst strip above the tabs, inside
 *   the screen, each card a 44px target on a phone; a card that names a tab
 *   opens it. Arm A ("a" in the cookie) has no strip.
 * - guide1: the NI 43-101, LIFE and flow-through guides in arm B show the
 *   record feed in their Socrates block; arm A does not.
 *
 * Reads production's data through the page (BASE_URL, or a local next dev
 * against the production API). Read-only.
 */

const PROFILE = "/companies/2-1911-gold-corporation";
const GUIDES = [
  "/guides/how-to-read-ni-43-101-report",
  "/guides/life-offerings-explained",
  "/guides/flow-through-shares-explained",
];

async function setArm(
  context: BrowserContext,
  baseURL: string,
  test: string,
  arm: "a" | "b",
) {
  await context.addCookies([
    { name: `jmi_ab_${test}`, value: arm, url: new URL(baseURL).origin },
  ]);
}

test.describe("profile test (prof1)", () => {
  // A profile is the heaviest page; a dev server renders it slowly.
  test.setTimeout(90_000);
  test.skip(
    phase("prof1", new Date()) === "ended",
    "the test has reached its cap",
  );

  test("arm B shows the strip inside the screen; a tab card opens its tab", async ({
    page,
    context,
  }, testInfo) => {
    const { width: vw } = testInfo.project.use.viewport!;
    await setArm(context, testInfo.project.use.baseURL!, "prof1", "b");
    await visit(page, PROFILE);
    const strip = page.locator('[data-testid="catalyst-strip"]');
    await expect(strip).toBeVisible({ timeout: 30_000 });
    // The address is the profile's: the route that answered is internal.
    expect(new URL(page.url()).pathname).toBe(PROFILE);

    const cards = strip.locator("li");
    const n = await cards.count();
    expect(n).toBeGreaterThan(0);
    for (let i = 0; i < n; i++) {
      const box = (await cards.nth(i).boundingBox())!;
      expect(box.x, `card ${i} left`).toBeGreaterThanOrEqual(-1);
      expect(box.x + box.width, `card ${i} right`).toBeLessThanOrEqual(vw + 1);
      const target = cards.nth(i).locator("a, button").first();
      if ((await target.count()) > 0) {
        const t = (await target.boundingBox())!;
        expect(t.height, `card ${i} is a 44px target`).toBeGreaterThanOrEqual(
          43,
        );
      }
    }

    const tabCard = strip.locator("li button[data-ab-goal]").first();
    if ((await tabCard.count()) > 0) {
      const key = await tabCard.evaluate(
        (el) => el.closest("li")?.getAttribute("data-card") ?? "",
      );
      await tabCard.click();
      const selected = page.locator('[role="tab"][aria-selected="true"]');
      await expect(selected).toHaveCount(1);
      const label = (await selected.innerText()).toLowerCase();
      expect(label).toContain(key === "insiders" ? "insider" : "financ");
    }
  });

  test("arm A has no strip", async ({ page, context }, testInfo) => {
    await setArm(context, testInfo.project.use.baseURL!, "prof1", "a");
    await visit(page, PROFILE);
    await expect(page.locator('[role="tablist"]').first()).toBeVisible({
      timeout: 30_000,
    });
    await expect(page.locator('[data-testid="catalyst-strip"]')).toHaveCount(0);
  });

  test("the arm's own route is not an address", async ({ page }) => {
    const res = await page.goto(`${PROFILE}/ab-b`);
    expect(res?.status()).toBe(404);
  });
});

test.describe("profile strip on a desktop", () => {
  test.use({
    viewport: { width: 1366, height: 900 },
    isMobile: false,
    hasTouch: false,
    deviceScaleFactor: 1,
  });
  test.skip(
    phase("prof1", new Date()) === "ended",
    "the test has reached its cap",
  );

  test("the cards stand in one row", async ({ page, context }, testInfo) => {
    test.skip(
      testInfo.project.name !== "390px",
      "one desktop run is enough (the viewport is fixed here)",
    );
    await setArm(context, testInfo.project.use.baseURL!, "prof1", "b");
    await visit(page, PROFILE);
    const cards = page.locator('[data-testid="catalyst-strip"] li');
    await expect(cards.first()).toBeVisible({ timeout: 30_000 });
    const tops = new Set<number>();
    for (let i = 0; i < (await cards.count()); i++) {
      tops.add(Math.round((await cards.nth(i).boundingBox())!.y));
    }
    expect(tops.size).toBe(1);
  });
});

test.describe("guides test (guide1)", () => {
  test.skip(
    phase("guide1", new Date()) === "ended",
    "the test has reached its cap",
  );

  for (const route of GUIDES) {
    test(`arm B shows the record feed: ${route}`, async ({
      page,
      context,
    }, testInfo) => {
      const { width: vw } = testInfo.project.use.viewport!;
      await setArm(context, testInfo.project.use.baseURL!, "guide1", "b");
      await visit(page, route);
      const feed = page.locator('[data-testid="guide-feed"]');
      await feed.scrollIntoViewIfNeeded({ timeout: 30_000 });
      await expect(feed).toBeVisible();
      const rows = feed.locator("li");
      expect(await rows.count()).toBeGreaterThan(0);
      for (let i = 0; i < (await rows.count()); i++) {
        const box = (await rows.nth(i).boundingBox())!;
        expect(box.x + box.width, `row ${i} right`).toBeLessThanOrEqual(vw + 1);
      }
    });
  }

  test("arm A has no feed", async ({ page, context }, testInfo) => {
    await setArm(context, testInfo.project.use.baseURL!, "guide1", "a");
    await visit(page, GUIDES[0]);
    await page.waitForTimeout(1500);
    await expect(page.locator('[data-testid="guide-feed"]')).toHaveCount(0);
  });
});
