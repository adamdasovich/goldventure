import { test, expect, type TestInfo } from "@playwright/test";
import { NEWEST_ANSWER, NO_ANSWER, resolveRoute, visit } from "./helpers";

/**
 * Touch target sizes.
 *
 * Two different bars, deliberately:
 *
 *   HARD  24x24 — WCAG 2.5.8 Target Size (Minimum), Level AA. Non-negotiable.
 *   GOAL  44x44 — WCAG 2.5.5 Target Size (Enhanced), Level AAA, and Apple's
 *         Human Interface Guidelines. This is what the codebase aims for.
 *
 * (An earlier pass in this repo cited 2.5.8 for the 44px figure. That was
 * wrong — 2.5.8 is 24x24. The 44px goal stands on 2.5.5/HIG instead.)
 *
 * The GOAL bar is applied as 44x44 to things that render as controls — they
 * have a background or a border, so padding them out costs nothing. For plain
 * text links it is applied to height only: a link reading "Store" cannot be
 * 44px wide without boxing it, and in a list what prevents mis-taps is the
 * row height, not the word length. WCAG's own spacing exception makes the
 * same trade.
 *
 * components/ui/Button carries a `min-h-11 min-w-11 lg:min-h-0 lg:min-w-0`
 * floor (sm and md sizes) covering its ~291 call sites. This spec exists for everything that
 * bypasses the primitive — that is where the shortfall actually lived.
 */

const ROUTES = [
  "/",
  "/companies",
  "/properties",
  "/metals",
  "/pricing",
  "/store",
  "/investor-tools",
  // Pages built on components/ui/ChipGroup. Its pill and tab looks were
  // 26-32px on phones until 2026-11-04, unseen because no page here used them.
  "/insiders",
  "/investor-tools/insider-placements",
  "/data-exports",
  "/ask-socrates/answers",
  "/reports/weekly",
  // Tabs, window toggle, sort and a Join button on every row (2026-12-01).
  "/forums",
  // 2026-12-02: the sample briefing's cards, "What moved it" (one link per
  // member), and the tool pages' "Save this view" with the findings block.
  "/daily-briefing",
  "/indexes/jmi",
  // The card's page (2026-12-04): its share row and one link per member.
  "/indexes/jmi/moved",
  // A Weekly Snapshot report (2026-12-11): Download PDF, Print view, the
  // section chips, the copy buttons and "Show all".
  "/reports/weekly/2026-12-04",
  // A Dilution Receipt's page (2026-12-04): its share row and one link per
  // round to its release.
  "/investor-tools/dilution-tracker/receipt/1",
  "/investor-tools/liquidity-screener",
  // Phrase of the Week (2026-12-05): the earlier weeks' rows and the
  // figure links.
  "/phrase-of-the-week",
  // The terms of use (2026-12-09): a contents list of links to its sections.
  "/terms",
  // 2026-12-09: a commodity page (the figures' three lists, one company a
  // table row) and a project page (Read further, nearby projects).
  "/companies/commodity/gold",
  "/companies/176-honey-badger-silver/projects/515",
  // 2026-12-09: a monthly financing report: a release link per round, the
  // CSV button, the embed box and the weeks of the month.
  "/reports/financings/2026-11",
  // 2026-12-09: a company profile (the header's listing chips, the tab bar,
  // the Overview's question box and tool chips), in the overflow routes
  // since that morning and never measured here.
  "/companies/2-1911-gold-corporation",
  // 2026-12-09: a new guide with its record list (a company and a release
  // link per round) and the methods page's contents list.
  "/guides/life-offerings-explained",
  "/guides/how-canadian-mining-stocks-trade-in-the-us",
  "/methods",
  "/companies/commodity/gold/tsxv",
  // A published answer's page and its share row (2026-12-02): resolved at
  // run time, its slug changes as answers are published (helpers.ts).
  NEWEST_ANSWER,
];

const HARD_MIN = 24;
const GOAL = 44;

/**
 * The 44px goal and the 16px form-control floor are phone rules by design:
 * globals.css lifts form text to 16px under `max-width: 767px` only, and the
 * components that bypass ui/Button step their floor down at `md` (768px):
 * `md:min-h-0`, `md:h-9`, `md:min-h-9`. So those two checks run below 768px
 * and are skipped on the 820px tablet project. The 24px floor and the
 * overlap check are not phone rules and run everywhere.
 */
const PHONE_MAX_WIDTH = 767;
const isPhone = (info: TestInfo) =>
  (info.project.use.viewport?.width ?? 0) <= PHONE_MAX_WIDTH;
const PHONE_ONLY = `phone rule; the site steps it down from md (${PHONE_MAX_WIDTH + 1}px)`;

/**
 * Deliberate exceptions, each with a reason. Keep this list short and argued —
 * an entry here is a decision, not a snooze button.
 */
const ALLOWED = [
  {
    // ProductCard wraps the whole card in the link; this inner title link is a
    // 40px slice of a target that is ~300px tall in practice.
    match: /Specimen Collection|Starter/i,
    reason: "inner title link inside a fully clickable product card",
  },
];

interface Control {
  text: string;
  tag: string;
  h: number;
  w: number;
  cls: string;
  looksLikeControl: boolean;
}

async function collect(
  page: import("@playwright/test").Page,
): Promise<Control[]> {
  return page.evaluate(() => {
    const out: Control[] = [];
    for (const el of Array.from(document.querySelectorAll("button, a[href]"))) {
      const r = el.getBoundingClientRect();
      if (r.width === 0 || r.height === 0) continue;

      const cs = getComputedStyle(el);
      // Links rendered inline within a sentence are exempt (WCAG 2.5.8).
      if (cs.display === "inline") continue;

      const hasBg =
        cs.backgroundColor !== "rgba(0, 0, 0, 0)" &&
        cs.backgroundColor !== "transparent";
      const hasBorder =
        parseFloat(cs.borderTopWidth) > 0 ||
        parseFloat(cs.borderLeftWidth) > 0 ||
        parseFloat(cs.borderBottomWidth) > 0;

      out.push({
        text:
          (el.textContent || "").trim().slice(0, 40) ||
          `<${el.tagName.toLowerCase()}>`,
        tag: el.tagName.toLowerCase(),
        h: Math.round(r.height),
        w: Math.round(r.width),
        cls: (el.className || "").toString().slice(0, 70),
        looksLikeControl: el.tagName === "BUTTON" || hasBg || hasBorder,
      });
    }
    return out;
  });
}

const allowed = (c: Control) =>
  ALLOWED.some((a) => a.match.test(c.text) || a.match.test(c.cls));

const fmt = (list: Control[]) =>
  list
    .map(
      (v) => `  ${v.h}x${v.w}  <${v.tag}> "${v.text}"\n      class: ${v.cls}`,
    )
    .join("\n");

test.describe(`hard floor — ${HARD_MIN}x${HARD_MIN} (WCAG 2.5.8 AA)`, () => {
  for (const route of ROUTES) {
    test(`${route}`, async ({ page, request }) => {
      const path = await resolveRoute(route, request);
      test.skip(!path, NO_ANSWER);
      await visit(page, path!);
      const bad = (await collect(page)).filter(
        (c) => !allowed(c) && (c.h < HARD_MIN || c.w < HARD_MIN),
      );
      expect(
        bad,
        `${path}: ${bad.length} below the AA floor\n${fmt(bad)}`,
      ).toEqual([]);
    });
  }
});

test.describe(`goal — ${GOAL}x${GOAL} for controls, ${GOAL} tall for text links`, () => {
  for (const route of ROUTES) {
    test(`${route}`, async ({ page, request }, testInfo) => {
      test.skip(!isPhone(testInfo), PHONE_ONLY);
      const path = await resolveRoute(route, request);
      test.skip(!path, NO_ANSWER);
      await visit(page, path!);
      const bad = (await collect(page)).filter((c) => {
        if (allowed(c)) return false;
        return c.looksLikeControl ? c.h < GOAL || c.w < GOAL : c.h < GOAL;
      });
      expect(
        bad,
        `${path}: ${bad.length} below the ${GOAL}px goal\n${fmt(bad)}`,
      ).toEqual([]);
    });
  }
});

/**
 * No two targets overlap.
 *
 * The size checks measure each target alone, so two full-size targets drawn
 * over each other pass both: on 2026-11-03 the homepage hero's "Ask Socrates
 * →" label box ran 6px under the first question chip, and a tap on the seam
 * went to whichever paints on top.
 *
 * Same set as collect(): `button, a[href]` with a box, not inline. On top of
 * that, only what a finger can reach: not hidden, transparent or
 * pointer-events: none, and each box clipped to the ancestors that clip their
 * overflow (a collapsed panel, a horizontal scroller), so content clipped out
 * of view is not counted where it is not drawn. A target nested inside
 * another is not a pair. A `position: fixed` layer is compared only with
 * targets in the same layer: what a floating control passes over depends on
 * the scroll position (editor-launcher.spec.ts covers the launcher).
 */
const OVERLAP_TOLERANCE = 1;

interface Overlap {
  a: string;
  b: string;
  /** Overlap in px, horizontal x vertical. */
  ox: number;
  oy: number;
  at: string;
}

async function findOverlaps(
  page: import("@playwright/test").Page,
): Promise<Overlap[]> {
  return page.evaluate((tolerance) => {
    const visibleOpts = {
      checkOpacity: true,
      checkVisibilityCSS: true,
      opacityProperty: true,
      visibilityProperty: true,
    };
    const describe = (el: Element) =>
      `<${el.tagName.toLowerCase()}> "${
        (el.textContent || "").trim().replace(/\s+/g, " ").slice(0, 40) ||
        el.getAttribute("aria-label") ||
        ""
      }"`;

    interface Item {
      el: Element;
      layer: Element | null;
      left: number;
      top: number;
      right: number;
      bottom: number;
    }
    const items: Item[] = [];
    for (const el of Array.from(document.querySelectorAll("button, a[href]"))) {
      const r = el.getBoundingClientRect();
      if (r.width === 0 || r.height === 0) continue;
      const cs = getComputedStyle(el);
      if (cs.display === "inline") continue;
      if (cs.pointerEvents === "none") continue;
      if (el.closest("[inert]")) continue;
      if (!el.checkVisibility(visibleOpts)) continue;

      let { left, top, right, bottom } = r;
      let layer: Element | null = cs.position === "fixed" ? el : null;
      // A fixed box is not clipped by the ancestors above it.
      if (!layer) {
        for (let p = el.parentElement; p; p = p.parentElement) {
          const ps = getComputedStyle(p);
          if (ps.overflowX !== "visible" || ps.overflowY !== "visible") {
            const pr = p.getBoundingClientRect();
            if (ps.overflowX !== "visible") {
              left = Math.max(left, pr.left);
              right = Math.min(right, pr.right);
            }
            if (ps.overflowY !== "visible") {
              top = Math.max(top, pr.top);
              bottom = Math.min(bottom, pr.bottom);
            }
          }
          if (ps.position === "fixed") {
            layer = p;
            break;
          }
        }
      }
      if (right - left <= tolerance || bottom - top <= tolerance) continue;
      items.push({ el, layer, left, top, right, bottom });
    }

    const found: Overlap[] = [];
    for (let i = 0; i < items.length; i++) {
      for (let j = i + 1; j < items.length; j++) {
        const a = items[i];
        const b = items[j];
        if (a.layer !== b.layer) continue;
        if (a.el.contains(b.el) || b.el.contains(a.el)) continue;
        const ox = Math.min(a.right, b.right) - Math.max(a.left, b.left);
        const oy = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
        if (ox <= tolerance || oy <= tolerance) continue;
        found.push({
          a: describe(a.el),
          b: describe(b.el),
          ox: Math.round(ox * 10) / 10,
          oy: Math.round(oy * 10) / 10,
          at: `x=${Math.round(Math.max(a.left, b.left))} y=${Math.round(
            Math.max(a.top, b.top) + window.scrollY,
          )}`,
        });
      }
    }
    return found;
  }, OVERLAP_TOLERANCE);
}

test.describe(`no overlap between targets (> ${OVERLAP_TOLERANCE}px)`, () => {
  for (const route of ROUTES) {
    test(`${route}`, async ({ page, request }) => {
      const path = await resolveRoute(route, request);
      test.skip(!path, NO_ANSWER);
      await visit(page, path!);
      const overlaps = await findOverlaps(page);
      expect(
        overlaps,
        `${path}: ${overlaps.length} overlapping pair(s)\n` +
          overlaps
            .map(
              (o) =>
                `  ${o.ox}x${o.oy}px at ${o.at}\n      ${o.a}\n      ${o.b}`,
            )
            .join("\n"),
      ).toEqual([]);
    });
  }
});

test.describe("form controls", () => {
  // Safari on iOS auto-zooms a focused control whose font-size is under 16px,
  // and the zoom persists after blur — leaving the visitor on a magnified,
  // sideways-scrolling page for the rest of the session.
  for (const route of ["/companies", "/properties", "/store"]) {
    test(`${route} inputs are at least 16px so iOS does not zoom`, async ({
      page,
    }, testInfo) => {
      test.skip(!isPhone(testInfo), PHONE_ONLY);
      await visit(page, route);

      const tooSmall = await page.evaluate(() => {
        const out: { tag: string; size: string; name: string }[] = [];
        for (const el of Array.from(
          document.querySelectorAll("input, select, textarea"),
        )) {
          const r = el.getBoundingClientRect();
          if (r.width === 0 || r.height === 0) continue;
          const size = parseFloat(getComputedStyle(el).fontSize);
          if (size >= 16) continue;
          out.push({
            tag: el.tagName.toLowerCase(),
            size: `${size}px`,
            name:
              (el as HTMLInputElement).name ||
              (el as HTMLInputElement).placeholder ||
              "",
          });
        }
        return out;
      });

      expect(
        tooSmall,
        `${route}: ${tooSmall.length} control(s) under 16px — ${JSON.stringify(tooSmall)}`,
      ).toEqual([]);
    });
  }
});
