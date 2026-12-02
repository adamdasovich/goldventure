import { test, expect, type Page } from "@playwright/test";
import { visit } from "./helpers";

/**
 * The phone header's "See what Socrates can do" (2026-12-01, ported from the
 * hand check `caps_check.mjs` of that day).
 *
 * Below lg the header shows the button beside the logo and the menu trigger
 * (two lines of 11px under 440px, one line from there). It opens the Ask
 * Socrates pop-up on his capabilities: shown, not asked, so nothing is sent
 * and none of a visitor's three questions is spent. The box is not focused,
 * or a phone's keyboard would cover the text. Ctrl/Cmd+K afterwards opens
 * the plain pop-up. Signed out only: chat requests are aborted and counted.
 */

const LABEL = "See what Socrates can do";

const headerButton = (page: Page) =>
  page
    .locator(`nav[aria-label="Main navigation"] button[aria-label="${LABEL}"]`)
    .filter({ visible: true })
    .first();

async function countChats(page: Page) {
  const sent: string[] = [];
  await page.route(/\/chat\//, (route) => {
    sent.push(route.request().url());
    return route.abort();
  });
  return sent;
}

test.describe("Header: See what Socrates can do", () => {
  test("fits beside the logo and the menu trigger", async ({
    page,
  }, testInfo) => {
    const vw = testInfo.project.use.viewport!.width;
    await visit(page, "/");

    const button = headerButton(page);
    await expect(button, "the phone header shows the button").toBeVisible();
    const b = (await button.boundingBox())!;
    const logo = (await page
      .locator('nav[aria-label="Main navigation"] a[href="/"]')
      .filter({ visible: true })
      .first()
      .boundingBox())!;
    const trigger = (await page
      .locator(
        'nav[aria-label="Main navigation"] button[aria-controls="site-menu"]',
      )
      .boundingBox())!;

    expect(b.width, "44px touch target, across").toBeGreaterThanOrEqual(44);
    expect(b.height, "44px touch target, down").toBeGreaterThanOrEqual(44);
    expect(
      b.x - (logo.x + logo.width),
      "clear of the logo",
    ).toBeGreaterThanOrEqual(4);
    expect(
      trigger.x - (b.x + b.width),
      "clear of the menu trigger",
    ).toBeGreaterThanOrEqual(0);
    expect(
      trigger.x + trigger.width,
      "the trigger is on screen",
    ).toBeLessThanOrEqual(vw + 1);
  });

  test("opens his capabilities and sends nothing", async ({ page }) => {
    const sent = await countChats(page);
    await visit(page, "/");

    await headerButton(page).tap();
    const caps = page.locator('[data-testid="socrates-capabilities"]');
    await expect(caps, "the pop-up opens on the capabilities").toBeVisible({
      timeout: 20_000,
    });
    const text = await caps.innerText();
    expect(text).toContain("Here's what I can do");
    expect(text).toContain("What I won't do");

    const focused = await page.evaluate(
      () => document.activeElement?.tagName ?? "",
    );
    expect(
      focused,
      "the box is not focused (no keyboard over the text)",
    ).not.toBe("TEXTAREA");
    expect(sent, "no question was sent").toEqual([]);

    await page.keyboard.press("Escape");
    await expect(caps).toHaveCount(0);
    await page.keyboard.press("Control+k");
    await expect(
      page.locator('[role="dialog"]'),
      "Ctrl+K afterwards opens the pop-up",
    ).toHaveCount(1);
    await expect(caps, "and not on the capabilities").toHaveCount(0);
    expect(sent, "still nothing sent").toEqual([]);
  });

  test("is not on /ask-socrates, which is the page itself", async ({
    page,
  }) => {
    await visit(page, "/ask-socrates");
    await expect(headerButton(page)).toHaveCount(0);
  });
});
