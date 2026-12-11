import { test, expect } from "@playwright/test";
import { visit } from "./helpers";

/**
 * A click on a link to these routes opens them at the top.
 *
 * Each route's page wraps SiteHeader in a `display: contents` element so the
 * sticky header stays on screen past the server content rendered after it
 * (8fe518b4). That element has no box, and on a client-side navigation Next
 * scrolls to the topmost box of the route's top-level elements when it is
 * off screen: /companies opened on its A-Z index, a profile on its facts,
 * /open-financings on its explanation, a glossary term or category page near
 * its bottom (2026-12-11). `components/RouteScrollTarget.tsx` is the empty
 * block each of them renders first. A route that adds such a wrapper goes
 * into CASES.
 *
 * Every case starts at least 300px down the page the link is on, so Next has
 * to scroll for the new page to open at 0; a start under the beta banner's
 * 44px leaves the page where it was, as on every route. A flag set on
 * `window` before the click must survive it: a full page load would also
 * open at 0 and prove nothing.
 *
 * The page is read once an <h1> that was not there before the click is in
 * (an h1 in a header or layout that stays would not do). A profile shows its loading
 * skeleton (`app/companies/[id]/loading.tsx`, no h1) first when it is slow,
 * and Next scrolls only when the page replaces it: until then the old
 * offset holds, clamped to the skeleton's height (`next dev` showed 125 and
 * 282 that way after 1.5 s).
 *
 * The cause is not width-dependent, so this runs in two projects: a phone
 * (375px) and the portrait tablet (820px), whose layouts differ.
 */

interface Case {
  name: string;
  from: string;
  /** The link's pathname. */
  href: RegExp;
  /** Words the link must contain, when the page has more than one. */
  text?: RegExp;
}

const CASES: Case[] = [
  {
    name: "the home page's Company Directory card to /companies",
    from: "/",
    href: /^\/companies$/,
    text: /Company Directory/,
  },
  { name: "the home page to /properties", from: "/", href: /^\/properties$/ },
  {
    name: "a /companies card to a profile",
    from: "/companies",
    href: /^\/companies\/\d+-[^/]+$/,
  },
  {
    name: "the home page to /open-financings",
    from: "/",
    href: /^\/open-financings$/,
  },
  {
    name: "the home page to /closed-financings",
    from: "/",
    href: /^\/closed-financings$/,
  },
  { name: "the home page to /glossary", from: "/", href: /^\/glossary$/ },
  {
    name: "/glossary to a term page",
    from: "/glossary",
    href: /^\/glossary\/(?!category\/)[^/]+$/,
  },
  {
    name: "a category page to another category",
    from: "/glossary/category/geology",
    href: /^\/glossary\/category\/mining-finance$/,
  },
  {
    name: "/open-financings to a glossary category",
    from: "/open-financings",
    href: /^\/glossary\/category\/mining-finance$/,
  },
  {
    // The term page's own "All resource reporting terms →", not the glossary
    // layout's list of categories under it, which links every category.
    name: "a term page to its category",
    from: "/glossary/copper-equivalent-cueq",
    href: /^\/glossary\/category\/[^/]+$/,
    text: /All .+ terms/,
  },
];

const PROJECTS = ["375px", "820px"];
const MIN_START = 300;

for (const c of CASES) {
  test(`${c.name} opens at the top`, async ({ page }, testInfo) => {
    test.skip(
      !PROJECTS.includes(testInfo.project.name),
      `runs in ${PROJECTS.join(" and ")} only`,
    );
    // Two page loads, the click and up to 25 s for the new page's h1: more
    // than the default 30 s, so a slow profile fails at its own wait.
    test.setTimeout(60_000);

    await visit(page, c.from);

    // Mark the first visible link to the route outside the header and its
    // menu, scroll it into view, then go at least MIN_START down. Mark the
    // h1s on the page too: the wait below wants one that was not there.
    const href = await page.evaluate(
      ({ href, text, minStart }) => {
        const hrefRe = new RegExp(href);
        const textRe = text ? new RegExp(text) : null;
        const links = Array.from(
          document.querySelectorAll<HTMLAnchorElement>("a[href]"),
        ).filter(
          (a) =>
            a.origin === location.origin &&
            !a.hash &&
            hrefRe.test(a.pathname) &&
            (!textRe || textRe.test(a.textContent || "")) &&
            !a.closest("header, nav, #site-menu") &&
            a.getClientRects().length > 0,
        );
        const link = links[0];
        if (!link) return null;
        link.setAttribute("data-landing-link", "");
        document
          .querySelectorAll("h1")
          .forEach((h) => h.setAttribute("data-landing-old", ""));
        link.scrollIntoView({ block: "center" });
        window.scrollTo(0, Math.max(window.scrollY, minStart));
        (window as unknown as { __landingSpa?: boolean }).__landingSpa = true;
        return link.pathname;
      },
      {
        href: c.href.source,
        text: c.text?.source ?? null,
        minStart: MIN_START,
      },
    );
    expect(href, `a link matching ${c.href} on ${c.from}`).not.toBeNull();

    const start = await page.evaluate(() => Math.round(window.scrollY));
    expect(
      start,
      `${c.from} scrolled at least ${MIN_START}px`,
    ).toBeGreaterThanOrEqual(MIN_START);

    // element.click(): Playwright's own click would scroll the link first.
    await page
      .locator("[data-landing-link]")
      .evaluate((a) => (a as HTMLAnchorElement).click());
    await page.waitForURL((u) => u.pathname === href);
    await page
      .locator("h1:not([data-landing-old])")
      .first()
      .waitFor({ state: "attached", timeout: 25_000 });
    await page.waitForTimeout(1000);

    const after = await page.evaluate(() => ({
      spa: !!(window as unknown as { __landingSpa?: boolean }).__landingSpa,
      y: Math.round(window.scrollY),
    }));
    expect(after.spa, "the click was a client-side navigation").toBe(true);
    expect(after.y, `${href} opened from ${start}px down ${c.from}`).toBe(0);
  });
}
