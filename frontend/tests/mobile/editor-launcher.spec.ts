import { test, expect, type Page } from "@playwright/test";
import { visit } from "./helpers";

/**
 * The Message the Editor launcher (components/AskEditorWidget.tsx).
 *
 * It floats bottom-right and is always shown (the owner, 2026-12-11). From
 * 2026-11-04 it hid while it met a block marked `data-editor-launcher-avoid`
 * (the homepage hero, the Core Shack card, the platform map, the footer), so
 * on a phone it did not appear until the map had scrolled past. While it is
 * mounted the site disclaimer, the last block of the page, gets room under
 * its links (globals.css, `html[data-editor-launcher]`).
 *
 * Assertions:
 *   - scrolled through in 40px steps, it is shown and inside the window at
 *     every step;
 *   - at the end of the page it covers no link, button or form control
 *     (elsewhere content passes under it, as under any floating button; what
 *     it covers at first paint and what it passed over are attached to the
 *     test as annotations);
 *   - no page errors;
 *   - turned sideways and back, it stays shown;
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
  /** Not hidden by style, and its whole box inside the window. */
  visible: boolean;
  /** Controls under the launcher's own box. */
  covered: string[];
  scrollY: number;
  maxScroll: number;
}

async function readState(page: Page): Promise<LauncherState> {
  return page.evaluate(
    ({ selector }) => {
      const b = document.querySelector(selector);
      if (!b)
        return {
          present: false,
          visible: false,
          covered: [],
          scrollY: 0,
          maxScroll: 0,
        };
      const l = b.getBoundingClientRect();
      const cs = getComputedStyle(b);
      const inWindow =
        l.width > 0 &&
        l.height > 0 &&
        l.top >= 0 &&
        l.left >= 0 &&
        l.bottom <= window.innerHeight + 0.5 &&
        l.right <= document.documentElement.clientWidth + 0.5;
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
        visible:
          cs.visibility === "visible" &&
          cs.display !== "none" &&
          Number(cs.opacity) > 0 &&
          inWindow,
        covered,
        scrollY: Math.round(window.scrollY),
        maxScroll: Math.round(
          document.documentElement.scrollHeight - window.innerHeight,
        ),
      };
    },
    { selector: LAUNCHER },
  );
}

/** Two animation frames: the scroll event and the paint after it. */
const frames = (page: Page) =>
  page.evaluate(
    () =>
      new Promise<void>((resolve) => {
        let n = 0;
        const tick = () => (++n >= 2 ? resolve() : requestAnimationFrame(tick));
        requestAnimationFrame(tick);
      }),
  );

async function settledAt(page: Page, y: number): Promise<LauncherState> {
  await page.evaluate((v) => window.scrollTo(0, v), y);
  await frames(page);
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
    return {
      failures: [`${label}: launcher missing`],
      atFirstPaint: [],
      passesUnder: [],
    };
  if (!atLoad.visible) failures.push(`${label}: not shown at first paint`);

  const steps: number[] = [];
  for (let y = 0; y <= atLoad.maxScroll + STEP; y += STEP)
    steps.push(Math.min(y, atLoad.maxScroll));
  steps.push(atLoad.maxScroll);

  const passesUnder = new Set<string>();
  for (const y of steps) {
    const s = await settledAt(page, y);
    if (!s.visible) failures.push(`${label} y=${s.scrollY}: not shown`);
    s.covered.forEach((c) => passesUnder.add(c));
  }

  const atEnd = await restAt(page, atLoad.maxScroll);
  if (atEnd.covered.length)
    failures.push(
      `${label}: covers ${atEnd.covered.join(", ")} at the end of the page`,
    );
  return {
    failures,
    atFirstPaint: atLoad.covered,
    passesUnder: [...passesUnder].slice(0, 12),
  };
}

async function sweepRoute(
  page: Page,
  route: string,
  label: string,
  annotate: (type: string, description: string) => void,
) {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  await visit(page, route);
  await expect(page.locator(LAUNCHER), "launcher is mounted").toHaveCount(1);

  const { failures, atFirstPaint, passesUnder } = await sweep(page, label);
  if (errors.length)
    failures.push(`${label}: page errors ${errors.join(" | ")}`);
  if (atFirstPaint.length)
    annotate("covers-at-first-paint", atFirstPaint.join(" · "));
  if (passesUnder.length) annotate("passes-under", passesUnder.join(" · "));
  expect(failures, failures.join("\n")).toEqual([]);
}

test.describe("Message the Editor launcher is always shown", () => {
  for (const route of ROUTES) {
    test(`${route} at the project viewport`, async ({ page }, testInfo) => {
      test.setTimeout(240_000);
      const { width, height } = testInfo.project.use.viewport!;
      await sweepRoute(
        page,
        route,
        `${route} ${width}x${height}`,
        (type, description) => testInfo.annotations.push({ type, description }),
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
          await sweepRoute(
            page,
            route,
            `${route} ${width}x${height}`,
            (type, description) =>
              testInfo.annotations.push({ type, description }),
          );
        });
      }
    });
  }

  test.describe("turned sideways", () => {
    test.use(sized(375, 812));
    test("portrait at the top, landscape, portrait: shown throughout", async ({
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
          portraitAgain: portraitAgain.visible,
        }),
      });
      expect(portrait.visible, "shown in portrait").toBe(true);
      expect(landscape.visible, "shown in landscape").toBe(true);
      expect(portraitAgain.visible, "shown back in portrait").toBe(true);
    });
  });
});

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
        expect((await restAt(page, 0)).visible, "shown at the top").toBe(true);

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

    // Checked alongside the launcher on 2026-11-04: hero focus rings whose
    // offsets only hold with Tailwind's `!` over the global ring. The
    // label's inset ring went on 2026-11-09, when it became a pill button
    // with room around it; the mascot's remains.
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
      // The hero's mascot: the homepage's one link by that name.
      const mascot = await ring('a[aria-label="Ask Socrates"]');
      expect(mascot.offset, `mascot ring ${JSON.stringify(mascot)}`).toBe(
        "4px",
      );
    });
  });
});
