import { test, expect, type Page } from "@playwright/test";
import { visit } from "./helpers";

/**
 * The reader with no question left today (components/socrates/CapPanel.tsx).
 * Where the question box was: when the questions are back, the question
 * that is kept for then, and one button, "Email me when I can ask again".
 *
 * The count is asked for when a surface opens (socrates/usage/), so a
 * reader at the cap never gets an open box: until 2026-11-27 a reload, or
 * the pop-up after the page, opened one that read "3 questions a day", and
 * the next question came back as a red error.
 *
 * The panel has to be whole and its button on screen without scrolling, at
 * every width. Its first build was cut by 21px in the pop-up on a 320x568
 * phone: the pop-up's frame is 70dvh, and the panel is taller than the box
 * it stands in for. The kept question is the longest thing in it, so the
 * test keeps a long one.
 *
 * Read-only: the session is a stand-in and the count is answered here, the
 * button is never tapped, and nothing but public GETs (with no
 * Authorization header) reaches the server.
 */

const READER = {
  id: 9,
  username: "jane-doe",
  email: "jane@example.com",
  full_name: "Jane Doe",
  user_type: "investor",
  is_superuser: false,
  is_staff: false,
  subscription: {
    tier: "explorer",
    effective_tier: "prospector",
    features: {
      tier: "prospector",
      daily_chat_limit: 3,
      investor_tools: "all",
    },
  },
};

const CORS = {
  "access-control-allow-origin": "*",
  "access-control-allow-headers": "*",
  "access-control-allow-methods": "*",
};

const KEPT =
  "Which of the gold juniors that closed a flow-through placement in the past 30 days also had insiders buying in the 90 days before the closing?";

/** A member who has used the day's three, with a question kept for them. */
async function atTheCap(page: Page) {
  await page.addInitScript(
    ([user, question]) => {
      localStorage.setItem("accessToken", "test-token");
      localStorage.setItem("refreshToken", "test-refresh");
      localStorage.setItem("user", JSON.stringify(user));
      localStorage.setItem(
        "jmi_socrates_kept",
        JSON.stringify({
          question,
          source: "typed",
          userId: (user as { id: number }).id,
          savedAt: Date.now(),
        }),
      );
    },
    [READER, KEPT] as const,
  );
  await page.route("**/api/**", async (route) => {
    const req = route.request();
    const json = (body: unknown) =>
      route.fulfill({
        status: 200,
        headers: CORS,
        contentType: "application/json",
        body: JSON.stringify(body),
      });
    if (req.method() === "OPTIONS") {
      return route.fulfill({ status: 204, headers: CORS });
    }
    const url = req.url();
    if (url.includes("/auth/me/")) return json(READER);
    if (url.includes("/socrates/usage/")) {
      const seconds = 4 * 3600 + 20 * 60;
      return json({
        usage_remaining: {
          messages_today: 3,
          message_limit: 3,
          tokens_today: 0,
          token_limit: 0,
          resets_at: new Date(Date.now() + seconds * 1000).toISOString(),
          resets_in: seconds,
        },
        reminder: null,
        saturday_email: false,
      });
    }
    if (req.method() !== "GET") return route.abort();
    try {
      // The stand-in token must not reach the server: ask as a visitor.
      const headers = { ...req.headers() };
      delete headers.authorization;
      const resp = await route.fetch({ headers });
      if (resp.status() === 401 || resp.status() === 403) return json({});
      return route.fulfill({
        response: resp,
        headers: { ...resp.headers(), ...CORS },
      });
    } catch {
      return route.abort();
    }
  });
}

/** The panel's box, its button's, and the box that clips them: the pop-up
 *  or the dock when there is one, the window otherwise. */
async function measure(page: Page) {
  const panel = page.locator('[data-testid="cap-panel"]');
  await expect(panel).toBeVisible({ timeout: 20_000 });
  // The pop-up's code arrives lazily; let its layout settle.
  await page.waitForTimeout(600);
  return panel.evaluate((p) => {
    const box = (el: Element) => {
      const r = el.getBoundingClientRect();
      return {
        top: r.top,
        bottom: r.bottom,
        left: r.left,
        right: r.right,
        height: r.height,
      };
    };
    // The nearest ancestor that clips: the pop-up's or the dock's card.
    let clip = { top: 0, bottom: window.innerHeight };
    for (let a = p.parentElement; a; a = a.parentElement) {
      const s = getComputedStyle(a);
      if (/(hidden|auto|scroll|clip)/.test(s.overflowY)) {
        const r = a.getBoundingClientRect();
        clip = {
          top: Math.max(clip.top, r.top),
          bottom: Math.min(clip.bottom, r.bottom),
        };
      }
    }
    const wider = Array.from(p.querySelectorAll("*")).filter((el) => {
      const r = el.getBoundingClientRect();
      return r.width > 0 && (r.right > window.innerWidth + 1 || r.left < -1);
    }).length;
    const scope = p.closest('[role="dialog"]') ?? document.body;
    return {
      panel: box(p),
      button: box(p.querySelector('[data-testid="cap-remind"]')!),
      kept: p.querySelector('[data-testid="cap-kept"]')?.textContent ?? null,
      clip,
      wider,
      text: (p as HTMLElement).innerText,
      boxes: scope.querySelectorAll(
        'textarea[aria-label="Your question for Socrates"]',
      ).length,
      oldLines:
        /answered your three|said enough for today|handed the hemlock/.test(
          (scope as HTMLElement).innerText,
        ),
    };
  });
}

function check(m: Awaited<ReturnType<typeof measure>>, vw: number, vh: number) {
  expect(m.panel.top, "panel top is inside its frame").toBeGreaterThanOrEqual(
    m.clip.top - 1,
  );
  expect(
    m.panel.bottom,
    "panel bottom is inside its frame",
  ).toBeLessThanOrEqual(m.clip.bottom + 1);
  expect(m.panel.bottom, "panel bottom is on screen").toBeLessThanOrEqual(
    vh + 1,
  );
  expect(m.button.top, "button top is on screen").toBeGreaterThanOrEqual(-1);
  expect(
    m.button.bottom,
    "button bottom is inside its frame",
  ).toBeLessThanOrEqual(m.clip.bottom + 1);
  expect(m.button.left, "button left edge").toBeGreaterThanOrEqual(-1);
  expect(m.button.right, "button right edge").toBeLessThanOrEqual(vw + 1);
  expect(m.button.height, "button is a 44px target").toBeGreaterThanOrEqual(44);
  expect(m.wider, "nothing in the panel is wider than the screen").toBe(0);
  expect(m.text).toContain("That is your three for today.");
  expect(m.text).toMatch(/Three more at midnight.* in 4 h (19|20) min\./);
  expect(m.kept, "the kept question is shown").toContain("Kept for then:");
  expect(m.boxes, "no question box at the cap").toBe(0);
  expect(m.oldLines, "the old strip and the red error are gone").toBe(false);
}

test.describe("the reader at the daily cap", () => {
  test("pop-up: the panel is whole and its button on screen", async ({
    page,
  }, testInfo) => {
    const { width: vw, height: vh } = testInfo.project.use.viewport!;
    await atTheCap(page);
    await visit(page, "/companies");
    await page.keyboard.press("Control+k");
    await expect(page.locator('[role="dialog"]')).toBeVisible({
      timeout: 20_000,
    });
    check(await measure(page), vw, vh);
  });

  test("full page: the panel stands where the box was", async ({
    page,
  }, testInfo) => {
    const { width: vw, height: vh } = testInfo.project.use.viewport!;
    await atTheCap(page);
    await visit(page, "/ask-socrates");
    check(await measure(page), vw, vh);
  });

  test("a company's dock: the panel is whole and its button on screen", async ({
    page,
  }, testInfo) => {
    const { width: vw, height: vh } = testInfo.project.use.viewport!;
    await atTheCap(page);
    // The kept question shows in a dock only for that dock's company.
    await page.addInitScript(() => {
      const k = JSON.parse(localStorage.getItem("jmi_socrates_kept") || "{}");
      k.companyId = 418;
      localStorage.setItem("jmi_socrates_kept", JSON.stringify(k));
    });
    await visit(page, "/companies/418-visionary-copper-and-gold-mines-inc");
    await page
      .locator('button[aria-label^="Ask Socrates about"]')
      .first()
      .click();
    check(await measure(page), vw, vh);
  });
});
