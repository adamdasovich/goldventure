import { test, expect } from "@playwright/test";
import { visit } from "./helpers";

/**
 * Two things the tools say in a sentence (the personality layer,
 * 2026-12-04), on a phone:
 *
 * - The Liquidity Screener's note opens under a row, and the table it sits
 *   in is 720px wide: the note has to stay on screen wherever the table is
 *   scrolled, or a phone shows its first half.
 * - The Grade Ranker's "Without the Inferred" switch: the list gets
 *   shorter, the count says "N of M", the sentences on what left it are
 *   the API's fixed ones, and each row shows its move.
 *
 * Read-only, against the live data: a visitor's view (the screener's first
 * rows are open to everyone, the ranker to everyone).
 */

test.describe("the tools' fine print", () => {
  test("a liquidity note opens under its row and stays on screen", async ({
    page,
  }, testInfo) => {
    const { width: vw } = testInfo.project.use.viewport!;
    await visit(page, "/investor-tools/liquidity-screener");
    const toggle = page
      .locator('[data-testid="liquidity-note-toggle"]')
      .first();
    await expect(toggle).toBeVisible({ timeout: 30_000 });
    await toggle.scrollIntoViewIfNeeded();
    const tb = (await toggle.boundingBox())!;
    expect(tb.height, "a 44px target").toBeGreaterThanOrEqual(44);
    expect(tb.width, "a 44px target").toBeGreaterThanOrEqual(44);
    // A long list starts with its notes closed; a list of five rows or
    // fewer (a visitor's three open rows) starts with them open.
    const rowsWithNote = await page
      .locator('[data-testid="liquidity-note-toggle"]')
      .count();
    const startsOpen = (await toggle.getAttribute("aria-expanded")) === "true";
    expect(startsOpen, "open only in a short list").toBe(rowsWithNote <= 5);
    if (!startsOpen) await toggle.click();
    const noteRow = await toggle.getAttribute("aria-controls");
    const note = page.locator(`#${noteRow} [data-testid="liquidity-note"]`);
    await expect(note).toBeVisible();
    await expect(toggle).toHaveAttribute("aria-expanded", "true");
    const text = await note.innerText();
    // One of the five templates, in the listing's own currency, and the
    // small print every note carries.
    expect(text).toMatch(
      /(is under one day's sellable volume|sessions? to sell|sessions to exit|sessions, about \d+ weeks|longer than a quarter)/,
    );
    expect(text).toMatch(/(C|A|US)\$[\d,]+/);
    expect(text).toMatch(
      /Median of \d+ sessions with a trade(, of the last \d+)?\. Assumes 20% of each session's volume\./,
    );
    const inView = async () => {
      const b = (await note.boundingBox())!;
      return b.x >= -1 && b.x + b.width <= vw + 1;
    };
    expect(await inView(), "the note is inside the screen").toBe(true);
    // Scroll the table sideways, as a reader does to reach its last column.
    await note.evaluate((n) => {
      const scroller = n.closest(".overflow-x-auto") as HTMLElement;
      scroller.scrollLeft = scroller.scrollWidth;
    });
    await page.waitForTimeout(300);
    expect(await inView(), "and stays there when the table scrolls").toBe(true);
    await toggle.click();
    await expect(note).toHaveCount(0);
    await expect(toggle).toHaveAttribute("aria-expanded", "false");
  });

  test("without the Inferred: the lines count what left the list", async ({
    page,
  }, testInfo) => {
    const { width: vw } = testInfo.project.use.viewport!;
    await visit(page, "/investor-tools/grade-ranker");
    const sw = page.locator('[data-testid="without-inferred"]');
    await expect(sw).toBeVisible({ timeout: 30_000 });
    await expect(sw).toHaveAttribute("aria-checked", "false");
    const rows = page.locator("tbody tr");
    await expect(rows.first().locator("a")).toBeVisible({ timeout: 30_000 });
    const before = await rows.count();
    await expect(page.locator('[data-testid="rank-change"]')).toHaveCount(0);
    expect((await sw.boundingBox())!.height).toBeGreaterThanOrEqual(44);

    await sw.click();
    await expect(sw).toHaveAttribute("aria-checked", "true");
    const lines = page.locator('[data-testid="left-the-list"]');
    await expect(lines).toBeVisible({ timeout: 30_000 });
    expect(new URL(page.url()).searchParams.get("basis")).toBe("mi");
    const after = await rows.count();
    expect(after).toBeLessThan(before);
    const text = await lines.innerText();
    // The doc's sentence, or its singular, or the projects' one.
    expect(text).toMatch(
      /(compan(y|ies) left the list: every (ounce|tonne) (it reports|they report) is Inferred\.|projects? left it: no Measured or Indicated)/,
    );
    await expect(
      page.getByText(`${after} of ${before} projects`, { exact: false }),
    ).toBeVisible();
    await expect(
      page.locator('[data-testid="rank-change"]').first(),
    ).toBeVisible();
    const b = (await lines.boundingBox())!;
    expect(b.x).toBeGreaterThanOrEqual(-1);
    expect(b.x + b.width).toBeLessThanOrEqual(vw + 1);
    await expect(
      page.getByText("Cut-off: the figure each estimate states", {
        exact: false,
      }),
    ).toBeVisible();
  });
});
