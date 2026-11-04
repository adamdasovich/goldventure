import { test, expect, type Page } from "@playwright/test";
import { visit } from "./helpers";

/**
 * The Message the Editor launcher (components/AskEditorWidget.tsx).
 *
 * It floats bottom-right and hides while its box, grown by
 * AVOID_CLEARANCE_PX on the top and left, meets a block a page marks with
 * `data-editor-launcher-avoid` (the homepage hero, the Core Shack card, the
 * platform map, the footer; /platform's own sections). A fixed scroll
 * threshold did this before and put the launcher on the hero's chips at three
 * phone sizes and never hid it on a phone held sideways.
 *
 * Ported from the scratch checks of 2026-11-04 (verify-launcher.cjs and
 * verify-focus.cjs). Same assertions:
 *   - scrolled through in 40px steps, it is never visible while it meets a
 *     marked block, and never hidden when nothing marked is under it;
 *   - wherever it is shown at first paint, back at the top and at the end of
 *     the page, it covers no link, button or form control (between those it
 *     may pass over unmarked content, as any floating button does; what it
 *     passed over is attached to the test as a `passes-under` annotation);
 *   - no page errors;
 *   - turned sideways at the top of the page, it does not appear over a
 *     marked block;
 *   - keyboard open puts focus in the panel, Escape returns it to the
 *     launcher, and a used launcher stays shown at the top (it carries the
 *     reply badge); opened from the platform map's card, closing returns
 *     focus to the card; "Sign in to ask" leaves focus to the login dialog;
 *   - the hero focus rings that needed `!` keep their offsets.
 *
 * The sweep runs at every project's viewport. The sizes no project has, the
 * rotation and the focus checks set their own viewport with test.use, so they
 * would be the same run in every project: they run in the ONCE project only
 * and are skipped in the others.
 */

const LAUNCHER =
  'button[aria-label="Message the editor a question about this site"]';
/** AVOID_CLEARANCE_PX in AskEditorWidget.tsx. */
const CLEARANCE = 16;
const STEP = 40;
const ROUTES = ["/", "/platform"];
const ONCE = "375px";

/** The 2026-11-04 sizes that are not a project's viewport. */
const EXTRA_SIZES: [number, number][] = [
  [360, 740],
  [375, 812],
  [430, 932],
  [844, 390],
  [1024, 768],
  [1280, 800],
  [1280, 900],
];

/** The scripts' contexts: a phone below 768, touch below 1024. */
const sized = (width: number, height: number) => ({
  viewport: { width, height },
  isMobile: width < 768,
  hasTouch: width < 1024,
});

const onceOnly = (projectName: string) =>
  test.skip(
    projectName !== ONCE,
    `sets its own viewport; runs in the ${ONCE} project only`,
  );

interface LauncherState {
  present: boolean;
  visible: boolean;
  /** Marked blocks the launcher's grown box meets (AskEditorWidget's test). */
  meets: string[];
  /** Controls under the launcher's own box. */
  covered: string[];
  scrollY: number;
  maxScroll: number;
}

async function readState(page: Page): Promise<LauncherState> {
  return page.evaluate(
    ({ selector, clearance }) => {
      const b = document.querySelector(selector);
      if (!b)
        return {
          present: false,
          visible: false,
          meets: [],
          covered: [],
          scrollY: 0,
          maxScroll: 0,
        };
      const l = b.getBoundingClientRect();
      const label = (el: Element) =>
        el.tagName.toLowerCase() +
        (el.id ? `#${el.id}` : "") +
        (el.getAttribute("aria-label")
          ? `[${el.getAttribute("aria-label")}]`
          : "");
      const meets = Array.from(
        document.querySelectorAll("[data-editor-launcher-avoid]"),
      )
        .filter((el) => {
          const r = el.getBoundingClientRect();
          return (
            r.bottom > l.top - clearance &&
            r.top < l.bottom &&
            r.right > l.left - clearance &&
            r.left < l.right
          );
        })
        .map(label);
      const covered = Array.from(
        document.querySelectorAll("a[href], button, input, textarea, select"),
      )
        .filter((el) => el !== b && !b.contains(el))
        .filter((el) => {
          const r = el.getBoundingClientRect();
          if (!r.width || !r.height) return false;
          return (
            r.bottom > l.top &&
            r.top < l.bottom &&
            r.right > l.left &&
            r.left < l.right
          );
        })
        .map((el) =>
          (el.textContent || el.getAttribute("aria-label") || el.tagName)
            .trim()
            .slice(0, 40),
        );
      return {
        present: true,
        visible: getComputedStyle(b).visibility === "visible",
        meets,
        covered,
        scrollY: Math.round(window.scrollY),
        maxScroll: Math.round(
          document.documentElement.scrollHeight - window.innerHeight,
        ),
      };
    },
    { selector: LAUNCHER, clearance: CLEARANCE },
  );
}

/** Three animation frames: the scroll event, the widget's rAF check, React's commit. */
const frames = (page: Page) =>
  page.evaluate(
    () =>
      new Promise<void>((resolve) => {
        let n = 0;
        const tick = () => (++n >= 3 ? resolve() : requestAnimationFrame(tick));
        requestAnimationFrame(tick);
      }),
  );

/**
 * Hidden and shown disagree with what is under it. A hide runs a 200ms
 * opacity/visibility transition, during which the computed visibility is
 * still `visible`, so a disagreement is re-read after the transition
 * (the scripts waited 350ms on every step instead) and counts only if it
 * holds.
 */
const disagrees = (s: LauncherState) =>
  (s.visible && s.meets.length > 0) || (!s.visible && s.meets.length === 0);

async function settledAt(page: Page, y: number): Promise<LauncherState> {
  await page.evaluate((v) => window.scrollTo(0, v), y);
  await frames(page);
  const s = await readState(page);
  if (!disagrees(s)) return s;
  await page.waitForTimeout(400);
  return readState(page);
}

/** Scroll and wait as the scripts did, for the reads that are not per step. */
async function restAt(page: Page, y: number): Promise<LauncherState> {
  await page.evaluate((v) => window.scrollTo(0, v), y);
  await page.waitForTimeout(400);
  return readState(page);
}

async function sweep(page: Page, label: string) {
  const failures: string[] = [];
  const atLoad = await readState(page);
  if (!atLoad.present)
    return { failures: [`${label}: launcher missing`], passesUnder: [] };

  const steps: number[] = [];
  for (let y = 0; y <= atLoad.maxScroll + STEP; y += STEP)
    steps.push(Math.min(y, atLoad.maxScroll));
  steps.push(atLoad.maxScroll);

  const passesUnder = new Set<string>();
  for (const y of steps) {
    const s = await settledAt(page, y);
    if (s.visible && s.meets.length)
      failures.push(
        `${label} y=${s.scrollY}: visible while meeting ${s.meets.join(", ")}`,
      );
    if (!s.visible && !s.meets.length)
      failures.push(
        `${label} y=${s.scrollY}: hidden with nothing marked under it`,
      );
    if (s.visible) s.covered.forEach((c) => passesUnder.add(c));
  }

  const atTop = await restAt(page, 0);
  const atEnd = await restAt(page, atLoad.maxScroll);
  for (const [where, s] of [
    ["at first paint", atLoad],
    ["back at the top", atTop],
    ["at the end of the page", atEnd],
  ] as const) {
    if (s.visible && s.covered.length)
      failures.push(`${label}: covers ${s.covered.join(", ")} ${where}`);
  }
  return { failures, passesUnder: [...passesUnder].slice(0, 12) };
}

async function sweepRoute(
  page: Page,
  route: string,
  label: string,
  annotate: (description: string) => void,
) {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  await visit(page, route);
  await expect(page.locator(LAUNCHER), "launcher is mounted").toHaveCount(1);

  const { failures, passesUnder } = await sweep(page, label);
  if (errors.length)
    failures.push(`${label}: page errors ${errors.join(" | ")}`);
  if (passesUnder.length) annotate(passesUnder.join(" · "));
  expect(failures, failures.join("\n")).toEqual([]);
}

test.describe("Message the Editor launcher avoids marked blocks", () => {
  for (const route of ROUTES) {
    test(`${route} at the project viewport`, async ({ page }, testInfo) => {
      test.setTimeout(240_000);
      const { width, height } = testInfo.project.use.viewport!;
      await sweepRoute(page, route, `${route} ${width}x${height}`, (d) =>
        testInfo.annotations.push({ type: "passes-under", description: d }),
      );
    });
  }

  for (const [width, height] of EXTRA_SIZES) {
    test.describe(`${width}x${height}`, () => {
      test.use(sized(width, height));
      for (const route of ROUTES) {
        test(`${route}`, async ({ page }, testInfo) => {
          onceOnly(testInfo.project.name);
          test.setTimeout(240_000);
          await sweepRoute(page, route, `${route} ${width}x${height}`, (d) =>
            testInfo.annotations.push({ type: "passes-under", description: d }),
          );
        });
      }
    });
  }

  test.describe("turned sideways", () => {
    test.use(sized(375, 812));
    test("portrait at the top, landscape, portrait: never shown over a marked block", async ({
      page,
    }, testInfo) => {
      onceOnly(testInfo.project.name);
      await visit(page, "/");
      const portrait = await restAt(page, 0);
      await page.setViewportSize({ width: 812, height: 375 });
      await page.waitForTimeout(500);
      const landscape = await readState(page);
      await page.setViewportSize({ width: 375, height: 812 });
      await page.waitForTimeout(500);
      const portraitAgain = await readState(page);
      testInfo.annotations.push({
        type: "rotation",
        description: JSON.stringify({
          portrait: portrait.visible,
          landscape: landscape.visible,
          landscapeMeets: landscape.meets,
          portraitAgain: portraitAgain.visible,
        }),
      });
      expect(
        landscape.visible && landscape.meets.length > 0,
        `landscape: visible over ${landscape.meets.join(", ")}`,
      ).toBe(false);
    });
  });
});

/** verify-focus.cjs: 200px steps from the top until the launcher shows. */
async function scrollUntilShown(page: Page): Promise<number> {
  for (let y = 0; y <= 6000; y += 200) {
    const s = await restAt(page, y);
    if (s.visible) return s.scrollY;
    if (y >= s.maxScroll) break;
  }
  throw new Error("the launcher never showed while scrolling down the page");
}

const focusIsOn = (page: Page, selector: string) =>
  page.evaluate(
    (sel) => document.activeElement === document.querySelector(sel),
    selector,
  );

test.describe("Message the Editor focus", () => {
  for (const [width, height] of [
    [1280, 900],
    [390, 844],
  ] as const) {
    test.describe(`${width}x${height}`, () => {
      test.use(sized(width, height));
      test("keyboard open moves focus into the panel; Escape returns it; a used launcher stays at the top", async ({
        page,
      }, testInfo) => {
        onceOnly(testInfo.project.name);
        await visit(page, "/");
        await scrollUntilShown(page);

        await page.focus(LAUNCHER);
        await page.keyboard.press("Enter");
        await page.waitForTimeout(300);
        const inPanel = await page.evaluate(() => ({
          text: (document.activeElement?.textContent || "").trim().slice(0, 30),
          inDialog: !!document.activeElement?.closest('[role="dialog"]'),
        }));
        expect(
          inPanel.inDialog,
          `opening moved focus into the panel (focus on "${inPanel.text}")`,
        ).toBe(true);

        await page.keyboard.press("Escape");
        await page.waitForTimeout(300);
        expect(
          await focusIsOn(page, LAUNCHER),
          "Escape returned focus to the launcher",
        ).toBe(true);

        const atTop = await restAt(page, 0);
        expect(atTop.visible, "a used launcher stays shown at the top").toBe(
          true,
        );
      });
    });
  }

  test.describe("1280x900", () => {
    test.use(sized(1280, 900));

    test("closing a panel opened from the map card returns focus to the card", async ({
      page,
    }, testInfo) => {
      onceOnly(testInfo.project.name);
      await visit(page, "/");
      const card = page
        .locator("#features button", { hasText: "Message the Editor" })
        .first();
      await expect(
        card,
        "the platform map's Message the Editor card",
      ).toBeVisible();

      await card.focus();
      await page.keyboard.press("Enter");
      await page.waitForTimeout(300);
      await expect(
        page.locator('[role="dialog"][aria-labelledby="ask-editor-title"]'),
        "the card opened the panel",
      ).toBeVisible();
      await page.keyboard.press("Escape");
      await page.waitForTimeout(300);
      expect(
        await card.evaluate((el) => el === document.activeElement),
        "closing returned focus to the map card",
      ).toBe(true);
    });

    test("Sign in to ask hands focus to the login dialog, not back to the launcher", async ({
      page,
    }, testInfo) => {
      onceOnly(testInfo.project.name);
      await visit(page, "/");
      await scrollUntilShown(page);
      await page.click(LAUNCHER);
      await page.waitForTimeout(300);
      await page.click('[role="dialog"] button:has-text("Sign in to ask")');
      await page.waitForTimeout(600);
      const after = await page.evaluate(
        (sel) => ({
          onLauncher: document.activeElement === document.querySelector(sel),
          active:
            document.activeElement?.tagName +
            ":" +
            (document.activeElement?.getAttribute("name") ||
              document.activeElement?.getAttribute("type") ||
              ""),
        }),
        LAUNCHER,
      );
      expect(
        after.onLauncher,
        `focus was pulled back to the launcher (active ${after.active})`,
      ).toBe(false);
    });

    // Checked alongside the launcher on 2026-11-04: two hero focus rings
    // whose offsets only hold with Tailwind's `!` over the global ring.
    test("hero focus rings keep their offsets", async ({ page }, testInfo) => {
      onceOnly(testInfo.project.name);
      await visit(page, "/");
      const ring = async (selector: string) => {
        await page.focus(selector);
        return page.evaluate(() => {
          const el = document.activeElement;
          const cs = el ? getComputedStyle(el) : null;
          return {
            offset: cs?.outlineOffset,
            color: cs?.outlineColor,
            style: cs?.outlineStyle,
          };
        });
      };
      // Keyboard modality, so :focus-visible applies to the mascot. On the
      // homepage it is a link (2026-11-04); a button only where it focuses
      // the composer (/ask-socrates).
      await page.keyboard.press("Tab");
      const label = await ring(
        'a[href="/ask-socrates"][class*="-outline-offset-4"]',
      );
      const mascot = await ring(
        'section[data-editor-launcher-avoid] a[aria-label="Ask Socrates"]',
      );
      expect(label.offset, `label ring ${JSON.stringify(label)}`).toBe("-4px");
      expect(mascot.offset, `mascot ring ${JSON.stringify(mascot)}`).toBe(
        "4px",
      );
    });
  });
});
