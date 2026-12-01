import { test, expect, type Page } from "@playwright/test";
import { visit } from "./helpers";

/**
 * One tap on a question chip by a visitor with no session (lib/chipAsk.ts):
 * the question is asked where the visitor is, which shows the account card,
 * and the card's button is on screen without scrolling.
 *
 * Until 2026-11-26 the same tap went to /ask-socrates with the box filled,
 * and the card came only after pressing Ask there. The button's place is
 * measured against the part of the pop-up that shows, not the pop-up's box:
 * the list between its header and its composer is what a visitor sees, and
 * on a 375x667 phone that is under 250px.
 *
 * Read-only: a signed-out "ask" calls nothing, and no account is created.
 */

const HERO_CHIP = "Who is buying their own stock?";
const HERO_QUESTION =
  "Which companies had the most net insider buying in the last 90 days?";

/** The card's button against what its scroll container shows. */
async function cardInView(page: Page) {
  const button = page
    .getByRole("button", { name: /Create free account|Start free trial/ })
    .last();
  await expect(button).toBeVisible({ timeout: 20_000 });
  // The pop-up's code arrives lazily and the list scrolls after it lays
  // out; let both settle.
  await page.waitForTimeout(900);
  return button.evaluate((b) => {
    // The conversation's list. In the pop-up and a company's dock it
    // scrolls; on the full page below lg it does not (the class is there
    // for lg), the window does, and the composer is stuck to the bottom of
    // the screen: what shows ends where it starts.
    let list: HTMLElement | null = b.parentElement;
    while (list && !/overflow-y-auto/.test(list.className)) {
      list = list.parentElement;
    }
    const listScrolls =
      !!list && getComputedStyle(list).overflowY !== "visible";
    const dialog = b.closest('[role="dialog"]');
    const scope: Element = dialog ?? document.body;
    const r = b.getBoundingClientRect();
    const sticky = document
      .querySelector('textarea[aria-label="Your question for Socrates"]')
      ?.closest(".sticky");
    const view =
      listScrolls && list
        ? list.getBoundingClientRect()
        : {
            top: 0,
            bottom: sticky
              ? sticky.getBoundingClientRect().top
              : window.innerHeight,
          };
    const wider = Array.from(scope.querySelectorAll("*")).filter((el) => {
      if (!dialog) return false;
      const e = el.getBoundingClientRect();
      return e.width > 0 && (e.right > window.innerWidth + 1 || e.left < -1);
    }).length;
    return {
      button: { top: r.top, bottom: r.bottom, left: r.left, right: r.right },
      view: { top: view.top, bottom: view.bottom },
      wider,
    };
  });
}

test.describe("a chip, signed out: one tap to the account card", () => {
  test("home: a hero chip asks in the pop-up, on the home page", async ({
    page,
  }, testInfo) => {
    const { width: vw } = testInfo.project.use.viewport!;
    await visit(page, "/");
    // Below sm (640px) the hero's chips are one dropdown (2026-12-01), and a
    // pick by a visitor with no session asks as the chip does.
    if (vw < 640) {
      await page
        .getByLabel("Example questions for Socrates")
        .selectOption({ label: HERO_CHIP });
    } else {
      await page.getByRole("link", { name: HERO_CHIP }).first().click();
    }

    const dialog = page.locator('[role="dialog"]');
    await expect(dialog).toBeVisible({ timeout: 20_000 });
    await expect(dialog.locator('[data-role="user"]')).toContainText(
      HERO_QUESTION,
    );
    await expect(dialog).toContainText("Your question is saved");
    expect(new URL(page.url()).pathname, "the visitor stays on the page").toBe(
      "/",
    );

    const m = await cardInView(page);
    expect(
      m.button.top,
      "the card's button starts inside the visible list",
    ).toBeGreaterThanOrEqual(m.view.top - 1);
    expect(
      m.button.bottom,
      `the card's button ends inside the visible list (button ${Math.round(m.button.top)}-${Math.round(m.button.bottom)}, list ${Math.round(m.view.top)}-${Math.round(m.view.bottom)})`,
    ).toBeLessThanOrEqual(m.view.bottom + 1);
    expect(m.button.left).toBeGreaterThanOrEqual(0);
    expect(m.button.right).toBeLessThanOrEqual(vw);
    expect(m.wider, "nothing in the pop-up is wider than the screen").toBe(0);

    // Kept for after sign-up, by the pop-up, on this page.
    const saved = await page.evaluate(() =>
      JSON.parse(sessionStorage.getItem("jmi_pending_action") || "null"),
    );
    expect(saved?.kind).toBe("socrates");
    expect(saved?.surface).toBe("modal");
    expect(saved?.path).toBe("/");
    expect(saved?.question).toBe(HERO_QUESTION);
  });

  test("/ask-socrates: an example chip asks on the page", async ({ page }) => {
    await visit(page, "/ask-socrates");
    await page.getByRole("button", { name: HERO_CHIP }).first().click();

    await expect(page.locator('[data-role="user"]')).toContainText(
      HERO_QUESTION,
    );
    await expect(page.getByText("Your question is saved")).toBeVisible();
    await expect(page.locator('[role="dialog"]')).toHaveCount(0);

    const m = await cardInView(page);
    expect(
      m.button.top,
      "the card's button is below the top of the screen",
    ).toBeGreaterThanOrEqual(m.view.top - 1);
    expect(
      m.button.bottom,
      `the card's button is above the composer (button ${Math.round(m.button.top)}-${Math.round(m.button.bottom)}, screen shows to ${Math.round(m.view.bottom)})`,
    ).toBeLessThanOrEqual(m.view.bottom + 1);

    const saved = await page.evaluate(() =>
      JSON.parse(sessionStorage.getItem("jmi_pending_action") || "null"),
    );
    expect(saved?.surface).toBe("page");
    expect(saved?.question).toBe(HERO_QUESTION);
  });

  /* The dock is not a chip of this change (its chips have asked at once
     since the box was built), but it shows the same card in the same list,
     and on production its button was cut even at 1366x900. */
  test("a company's profile: the box's chip asks in the dock, and the card's button shows", async ({
    page,
  }, testInfo) => {
    const { width: vw } = testInfo.project.use.viewport!;
    await visit(page, "/companies/38-new-found-gold-corp");
    const chip = page
      .locator('section[aria-labelledby="company-ask-heading"]')
      .getByRole("button", { name: "Latest releases" });
    await chip.scrollIntoViewIfNeeded();
    await chip.click();

    await expect(page.getByText("Your question is saved")).toBeVisible({
      timeout: 20_000,
    });
    const m = await cardInView(page);
    expect(
      m.button.top,
      "the card's button starts inside the dock's visible list",
    ).toBeGreaterThanOrEqual(m.view.top - 1);
    expect(
      m.button.bottom,
      `the card's button ends inside the dock's visible list (button ${Math.round(m.button.top)}-${Math.round(m.button.bottom)}, list ${Math.round(m.view.top)}-${Math.round(m.view.bottom)})`,
    ).toBeLessThanOrEqual(m.view.bottom + 1);
    expect(m.button.left).toBeGreaterThanOrEqual(0);
    expect(m.button.right).toBeLessThanOrEqual(vw);
  });
});
