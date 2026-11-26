import { test, expect, type Page } from "@playwright/test";
import { visit } from "./helpers";

/**
 * The first-question offer a new account gets on the page load after it
 * registers (components/socrates/FirstQuestionOffer.tsx): the Ask Socrates
 * pop-up opens by itself on "Your account is ready. Ask your first
 * question.", one question written out, one button.
 *
 * The button has to be on screen without scrolling. The first build put it
 * 46px below the pop-up's visible list on a 375x667 phone and out of sight
 * on a 320px one and on a phone held sideways: the list is only what the
 * pop-up's header and composer leave. A company's page is the worst case,
 * the dossier question running to five or six lines for a long name, so the
 * second route is the longest company name on the site (36 characters).
 *
 * Read-only: the session is a stand-in answered here, the button is never
 * tapped, and nothing but public GETs (with no Authorization header) reaches
 * the server.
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

/** A tab that has just registered: a session, and the mark register()
 *  leaves. Seeded once, so a reload finds what the first load left. */
async function asNewAccount(page: Page) {
  await page.addInitScript((user) => {
    if (localStorage.getItem("__seeded")) return;
    localStorage.setItem("__seeded", "1");
    localStorage.setItem("accessToken", "test-token");
    localStorage.setItem("refreshToken", "test-refresh");
    localStorage.setItem("user", JSON.stringify(user));
    sessionStorage.setItem("jmi_new_account", String(Date.now()));
  }, READER);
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
    if (req.url().includes("/auth/me/")) return json(READER);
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

const ROUTES = [
  "/companies",
  "/companies/418-visionary-copper-and-gold-mines-inc",
];

test.describe("first-question offer after sign-up", () => {
  for (const route of ROUTES) {
    test(`${route}: the offer's button is on screen without scrolling`, async ({
      page,
    }, testInfo) => {
      const { width: vw, height: vh } = testInfo.project.use.viewport!;
      await asNewAccount(page);
      await visit(page, route);

      const offer = page.locator('[data-testid="socrates-welcome"]');
      await expect(offer).toBeVisible({ timeout: 20_000 });
      // The pop-up's code arrives lazily; let its layout settle.
      await page.waitForTimeout(600);

      const m = await offer.evaluate((w) => {
        const list = w.parentElement!.getBoundingClientRect();
        const button = w.querySelector("button")!.getBoundingClientRect();
        const headline = w.querySelector("p")!.getBoundingClientRect();
        const dialog = w.closest('[role="dialog"]')!;
        const d = dialog.getBoundingClientRect();
        const wider = Array.from(dialog.querySelectorAll("*")).filter((el) => {
          const r = el.getBoundingClientRect();
          return (
            r.width > 0 && (r.right > window.innerWidth + 1 || r.left < -1)
          );
        }).length;
        return {
          list: { top: list.top, bottom: list.bottom },
          button: {
            top: button.top,
            bottom: button.bottom,
            left: button.left,
            right: button.right,
            height: button.height,
          },
          headlineTop: headline.top,
          dialog: {
            top: d.top,
            bottom: d.bottom,
            left: d.left,
            right: d.right,
          },
          wider,
        };
      });

      expect(m.dialog.top, "pop-up top is on screen").toBeGreaterThanOrEqual(
        -1,
      );
      expect(m.dialog.bottom, "pop-up bottom is on screen").toBeLessThanOrEqual(
        vh + 1,
      );
      expect(m.dialog.left).toBeGreaterThanOrEqual(-1);
      expect(m.dialog.right).toBeLessThanOrEqual(vw + 1);
      expect(m.wider, "nothing in the pop-up is wider than the screen").toBe(0);

      expect(
        m.headlineTop,
        "the headline is inside the visible list",
      ).toBeGreaterThanOrEqual(m.list.top - 1);
      expect(
        m.button.top,
        "the button starts inside the visible list",
      ).toBeGreaterThanOrEqual(m.list.top - 1);
      expect(
        m.button.bottom,
        `the button ends inside the visible list (button ${Math.round(m.button.top)}-${Math.round(m.button.bottom)}, list ends ${Math.round(m.list.bottom)})`,
      ).toBeLessThanOrEqual(m.list.bottom + 1);
      expect(m.button.left).toBeGreaterThanOrEqual(0);
      expect(m.button.right).toBeLessThanOrEqual(vw);

      // The question is the page's own: the directory's screen, or the
      // dossier on the company the page shows.
      const question = (
        await offer
          .locator('[data-testid="socrates-welcome-question"]')
          .innerText()
      ).trim();
      if (route === "/companies") {
        expect(question).toMatch(/^Which copper juniors in British Columbia/);
      } else {
        expect(question).toMatch(
          /^Give me the dossier on Visionary Copper and Gold Mines Inc\.: /,
        );
      }
    });
  }

  test("the offer is made once: a reload shows nothing", async ({ page }) => {
    await asNewAccount(page);
    await visit(page, "/companies");
    const offer = page.locator('[data-testid="socrates-welcome"]');
    await expect(offer).toBeVisible({ timeout: 20_000 });

    await page.reload({ waitUntil: "domcontentloaded" });
    await page.waitForLoadState("load").catch(() => {});
    await page.waitForTimeout(4000);
    await expect(offer).toHaveCount(0);
    await expect(page.locator('[role="dialog"]')).toHaveCount(0);
  });
});
