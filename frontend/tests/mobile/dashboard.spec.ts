import { test, expect, type Page } from "@playwright/test";
import { describeEscapees, findEscapees, visit } from "./helpers";

/**
 * The signed-in dashboard (2026-11-28; BACKLOG "the mobile suite loads
 * /dashboard signed out only"). The briefing card, the JMI index strip and
 * the mover chips were measured once, on 2026-11-24, by a scratch script
 * that is not in the repo; at 320px two index chips had run 8px past the
 * strip before they were made to wrap inside it.
 *
 * Read-only: the session is a stand-in and the briefing is answered here
 * with a fixed payload (the longest company name on the site, a card with
 * no close for the session, five indexes, movers both ways). Every other
 * GET goes to the server as a visitor, with no Authorization header;
 * nothing else leaves the browser.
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

const SESSION = "2026-11-27";

function company(
  id: number,
  name: string,
  ticker: string,
  price: object | null,
  extra: object = {},
) {
  return {
    company_id: id,
    name,
    ticker,
    price,
    news: [
      {
        title: `${name} Intersects 24.0 m of 3.03% Cu and 1.08 g/t Au from 190 m at the Cub East Discovery`,
        summary:
          "Drilling at the discovery continues to extend mineralization along strike and at depth.",
        date: "2026-11-25",
        type: "drill_results",
        release_type: "drill_results",
        url: "https://example.com/release",
        is_material: true,
      },
    ],
    financings: [
      {
        type: "private_placement",
        amount_usd: 12500000,
        status: "closed",
        date: "2026-11-20",
      },
    ],
    documents: [],
    activity_score: 3,
    has_activity: true,
    ...extra,
  };
}

const price = (
  latest: number,
  day: number | null,
  week: number | null,
  asOf = SESSION,
) => ({
  latest,
  currency: "CAD",
  as_of: asOf,
  change_pct: week,
  week_from: "2026-11-20",
  day_change_pct: day,
  previous_date: "2026-11-26",
  traded_in_session: asOf === SESSION,
});

const index = (
  code: string,
  name: string,
  short: string,
  level: number,
  day: number,
  week: number,
) => ({
  code,
  name,
  short_name: short,
  date: SESSION,
  level,
  day_change_pct: day,
  week_change_pct: week,
  since_base_pct: -18.7,
  base_label: "2026-03-02",
  members: 201,
  small_sample: false,
  status: "published",
  is_new: false,
});

const BRIEFING = {
  has_watchlist: true,
  date: "2026-11-28",
  last_visit: "2026-11-25T14:00:00Z",
  email_briefing_enabled: true,
  email_weekly_industry_report_enabled: true,
  window_days: 7,
  session_date: SESSION,
  watchlist_name: "My watchlist",
  company_count: 3,
  headline:
    "On Friday two of your three companies closed higher; over the past seven days Gladiator Metals led with a 14.2% gain while the JMI Gold index slipped 1.9%.",
  stats: {
    day_up: 2,
    day_down: 0,
    no_trade_count: 1,
    movers_up: 2,
    movers_down: 1,
    news_count: 3,
    financing_count: 3,
    document_count: 0,
    active_company_count: 3,
    top_gainer: {
      company_id: 2,
      ticker: "GDM",
      name: "Gladiator Metals Corp.",
      change_pct: 14.2,
    },
    top_loser: {
      company_id: 3,
      ticker: "AEMC",
      name: "Abitibi",
      change_pct: -6.4,
    },
  },
  companies: [
    company(
      1,
      "American Eagle Gold Corp. and Strategic Metals Exploration Holdings Ltd.",
      "AE",
      price(0.415, 3.75, 11.94),
      {
        index: {
          code: "jmi-gold",
          name: "JMI Gold",
          short_name: "JMI Gold",
          from: "2026-11-20",
          to: SESSION,
          company_pct: 11.94,
          index_pct: -1.9,
          small_sample: false,
        },
      },
    ),
    company(2, "Gladiator Metals Corp.", "GDM", price(0.73, 1.39, 14.2)),
    company(
      3,
      "Abitibi Metals Corp.",
      "AMQ",
      price(0.36, null, -6.4, "2026-11-25"),
    ),
  ],
  indexes: [
    index("jmi", "Junior Mining Index", "JMI", 1012.4, 0.41, -1.23),
    index("jmi-gold", "JMI Gold", "JMI Gold", 987.6, -0.22, -1.9),
    index("jmi-silver", "JMI Silver", "JMI Silver", 1143.9, 1.27, 3.48),
    index("jmi-copper", "JMI Copper", "JMI Copper", 902.1, -1.02, -4.66),
    index("jmi-lithium", "JMI Lithium", "JMI Lithium", 655.3, 2.31, -11.07),
  ],
  onboarding: {
    watch_count: 3,
    email_briefing_enabled: true,
    has_dialogue: true,
    briefing_emails_received: 3,
    account_age_days: 40,
    user_type: "investor",
    first_company: { id: 1, name: "American Eagle Gold Corp." },
  },
  announcements: [],
};

async function signedIn(page: Page) {
  await page.addInitScript((user) => {
    localStorage.setItem("accessToken", "test-token");
    localStorage.setItem("refreshToken", "test-refresh");
    localStorage.setItem("user", JSON.stringify(user));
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
    if (req.method() === "OPTIONS")
      return route.fulfill({ status: 204, headers: CORS });
    const url = req.url();
    if (url.includes("/auth/me/")) return json(READER);
    if (url.includes("/dashboard/daily-briefing/")) return json(BRIEFING);
    if (url.includes("/dashboard/since-last-visit/")) return json({ count: 0 });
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

test.describe("signed-in dashboard", () => {
  test.beforeEach(async ({ page }) => {
    await signedIn(page);
    await visit(page, "/dashboard");
    await expect(page.getByText(/Gladiator Metals led with/)).toBeVisible({
      timeout: 30_000,
    });
  });

  test("nothing escapes the viewport", async ({ page }) => {
    const escapees = await findEscapees(page);
    expect(
      escapees,
      describeEscapees("/dashboard (signed in)", escapees),
    ).toEqual([]);
  });

  test("every index chip stays inside its strip", async ({ page }) => {
    const chips = await page.evaluate(() => {
      const out: {
        href: string;
        right: number;
        strip: number;
        left: number;
        stripLeft: number;
      }[] = [];
      document
        .querySelectorAll<HTMLAnchorElement>('a[href^="/indexes/jmi"]')
        .forEach((a) => {
          const strip = a.closest("div.rounded-lg");
          if (!strip) return;
          const r = a.getBoundingClientRect();
          const s = strip.getBoundingClientRect();
          out.push({
            href: a.getAttribute("href") || "",
            right: r.right,
            strip: s.right,
            left: r.left,
            stripLeft: s.left,
          });
        });
      return out;
    });
    expect(chips.length).toBeGreaterThanOrEqual(5);
    for (const c of chips) {
      expect(c.right, `${c.href} right edge`).toBeLessThanOrEqual(
        c.strip + 0.5,
      );
      expect(c.left, `${c.href} left edge`).toBeGreaterThanOrEqual(
        c.stripLeft - 0.5,
      );
    }
  });

  test("the card with no close for the session says so", async ({ page }) => {
    await expect(
      page.getByText("No close", { exact: true }).first(),
    ).toBeVisible();
  });
});
