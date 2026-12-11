import type { APIRequestContext, Page } from "@playwright/test";

/**
 * A route a spec lists that is only known at run time: the newest published
 * Socrates answer (2026-12-02, when its page gained the share row). Its
 * slug changes as the editor publishes and takes answers down, so it is read
 * from /ask-socrates/answers, whose server HTML lists the answers newest
 * first. A plain request: no script runs, so no analytics hit.
 */
export const NEWEST_ANSWER = "newest published answer";
export const NO_ANSWER = "no answer is published";

export async function resolveRoute(
  route: string,
  request: APIRequestContext,
): Promise<string | null> {
  if (route !== NEWEST_ANSWER) return route;
  const res = await request.get("/ask-socrates/answers");
  if (!res.ok()) return null;
  const m = /href="(\/ask-socrates\/q\/[a-z0-9-]+)"/.exec(await res.text());
  return m ? m[1] : null;
}

/** Routes a mobile visitor can actually reach without signing in. */
export const PUBLIC_ROUTES = [
  "/",
  "/companies",
  "/companies/commodity/gold",
  "/properties",
  "/metals",
  "/guides",
  "/guides/gold-grade-explained",
  "/guides/how-to-read-ni-43-101-report",
  // 2026-12-09: the provinces list and the newest flow-through rounds, one
  // row each with its company, prices and release.
  "/guides/flow-through-shares-explained",
  "/guides/data-exports",
  "/data-exports",
  "/about",
  "/pricing",
  "/dashboard",
  "/open-financings",
  "/closed-financings",
  "/glossary",
  "/financial-hub",
  "/financial-hub/education",
  "/store",
  "/store/cart",
  "/reports/weekly",
  "/reports/financings",
  "/investor-tools",
  "/investor-tools/warrant-radar",
  "/investor-tools/grade-ranker",
  "/investor-tools/liquidity-screener",
  "/investor-tools/dilution-tracker",
  // The forums' index (2026-12-01): its search box, tabs, window and sort
  // controls and rows with a Join button each.
  "/forums",
  // 2026-12-02: the live sample briefing's cards, an index page's "What
  // moved it" lists, and a published answer's share row.
  "/daily-briefing",
  "/indexes/jmi",
  "/ask-socrates/answers",
  // 2026-12-04: the "What moved the JMI" card's page (the picture, its
  // share row, the figures as text, the embed box).
  "/indexes/jmi/moved",
  // 2026-12-04: a company's Dilution Receipt (the picture, its share row,
  // each round as text with its release, the embed box). Aston Bay: two
  // closed rounds on file.
  "/investor-tools/dilution-tracker/receipt/1",
  // 2026-12-05: Phrase of the Week, the latest entry and the column's rules
  // (an entry's own page, with its rows, once one is published).
  "/phrase-of-the-week",
  // 2026-12-05: The Release and the Record's index (each card's page, once
  // the editor publishes one).
  "/release-record",
  // 2026-12-09: the terms of use, in force that day and never measured at
  // 320 / 375 / 390 or held sideways.
  "/terms",
  // 2026-12-11: a Weekly Snapshot report: its "Filed this week" table, the
  // section chips and the "Use these figures" block.
  "/reports/weekly/2026-12-04",
  // 2026-12-09: a project page (Honey Badger's Plata): the h1 with its
  // subline, the "Read further" grid and the nearby-projects list.
  "/companies/176-honey-badger-silver/projects/515",
  // 2026-12-09: a company profile, never in these routes: its header (the
  // home listing and the US symbol side by side) and the stat strip with
  // the market cap in two currencies.
  "/companies/2-1911-gold-corporation",
  // 2026-12-09: a monthly financing report (its chart, six tables, the
  // method box, the CSV button and the embed box).
  "/reports/financings/2026-11",
  // 2026-12-09: three new guides (a wide comparison table in each, the
  // record lists) and the data sources and methods page (a definition grid
  // per dataset).
  "/guides/life-offerings-explained",
  "/guides/jorc-vs-ni-43-101",
  "/guides/how-canadian-mining-stocks-trade-in-the-us",
  "/methods",
  // 2026-12-09: a commodity x exchange page (its market-value list, the
  // exchange's figures and the company table).
  "/companies/commodity/gold/tsxv",
];

/**
 * `networkidle` never fires on /properties — it holds a WebSocket open — so
 * wait on DOM readiness and give client-side data a moment to land instead.
 */
/**
 * Analytics hosts this suite must never reach.
 *
 * The suite is designed to run against production (see README), and every
 * visit() loads the real page with the real Google tag on it. On 2026-08-24-25
 * a run put ~1,000 sessions into GA4 from one IP: mobile Safari, ~4 second
 * sessions, 0% engagement, walking PUBLIC_ROUTES in order. That is 94% of the
 * week and it landed in the middle of a paid-ads test, so conversion rate and
 * channel mix were both unreadable.
 *
 * Blocking at the network layer rather than filtering in GA4 afterwards: a
 * filter is retroactive, per-property and easy to forget, whereas a run that
 * cannot reach the collector cannot pollute anything.
 */
const ANALYTICS_HOSTS = [
  "**://www.googletagmanager.com/**",
  "**://www.google-analytics.com/**",
  "**://analytics.google.com/**",
  "**://*.analytics.google.com/**",
  "**://googleads.g.doubleclick.net/**",
  "**://www.googleadservices.com/**",
];

/** Call once per page before navigating. Idempotent. */
export async function blockAnalytics(page: Page) {
  for (const pattern of ANALYTICS_HOSTS) {
    await page.route(pattern, (route) => route.abort());
  }
}

export async function visit(page: Page, route: string) {
  // Registered before goto, so the tag never loads on the first navigation.
  await blockAnalytics(page);
  await page.goto(route, { waitUntil: "domcontentloaded" });
  await page.waitForLoadState("load").catch(() => {});
  await page.waitForTimeout(1200);
}

export interface Escapee {
  tag: string;
  cls: string;
  text: string;
  width: number;
  left: number;
  right: number;
}

/**
 * Find elements sticking out past the viewport.
 *
 * NOT scrollWidth. `body { overflow-x: clip }` in globals.css suppresses
 * scrollWidth growth, so the document reports a tidy 375px while an element
 * sits hundreds of pixels off-screen — that is exactly how the /metals metal
 * selector (660px wide, ten buttons in a non-wrapping row) survived a full
 * static review and three deploys. Measure geometry per element, and ignore
 * anything inside a container that scrolls or clips horizontally on purpose.
 */
export async function findEscapees(page: Page): Promise<Escapee[]> {
  return page.evaluate(() => {
    const innerW = window.innerWidth;
    const found: Escapee[] = [];

    for (const el of Array.from(document.querySelectorAll("body *"))) {
      const r = el.getBoundingClientRect();
      if (r.width === 0 || r.height === 0) continue;
      if (r.right <= innerW + 2 && r.left >= -2) continue;

      const cs = getComputedStyle(el);
      // Overlays are anchored to the viewport and handled by modals.spec.ts.
      if (cs.position === "fixed") continue;

      let inScroller = false;
      for (let p = el.parentElement; p; p = p.parentElement) {
        if (p === document.body || p === document.documentElement) break;
        const ps = getComputedStyle(p);
        if (["auto", "scroll", "hidden", "clip"].includes(ps.overflowX)) {
          inScroller = true;
          break;
        }
      }
      if (inScroller) continue;

      found.push({
        tag: el.tagName.toLowerCase(),
        cls: (el.className || "").toString().slice(0, 90),
        text: (el.textContent || "").trim().slice(0, 40),
        width: Math.round(r.width),
        left: Math.round(r.left),
        right: Math.round(r.right),
      });
    }

    // widest first, one row per distinct tag+class
    const seen = new Set<string>();
    return found
      .sort((a, b) => b.width - a.width)
      .filter((e) => {
        const k = e.tag + e.cls;
        if (seen.has(k)) return false;
        seen.add(k);
        return true;
      })
      .slice(0, 6);
  });
}

export function describeEscapees(route: string, escapees: Escapee[]) {
  return [
    `${route} has ${escapees.length} element(s) outside the viewport:`,
    ...escapees.map(
      (e) =>
        `  <${e.tag}> w=${e.width} left=${e.left} right=${e.right}` +
        `\n      class: ${e.cls}` +
        `\n      text:  ${e.text}`,
    ),
  ].join("\n");
}
