import { test, expect } from "@playwright/test";
import { visit } from "./helpers";

/**
 * The Adjective Assay on /news (the personality layer, doc section 5;
 * backend core/adjective_assay.py, components/news/AssayBar.tsx): a bar on
 * each scored release, and a tap opens what was counted.
 *
 * /news is rendered on the server from the live API, so this runs against
 * a deploy (BASE_URL) and reads production's scores. Read-only: GETs only.
 */

test.describe("the Adjective Assay on /news", () => {
  test("a bar on a scored release opens what was counted, inside the screen", async ({
    page,
  }, testInfo) => {
    const { width: vw, height: vh } = testInfo.project.use.viewport!;
    await visit(page, "/news");
    const bars = page.locator('[data-testid="assay-bar"]');
    // Every scored release in the week carries one; a week with none is a
    // fault of the sweep, not of the page.
    await expect(bars.first()).toBeVisible({ timeout: 20_000 });

    const bar = await bars.first().boundingBox();
    expect(bar!.x, "bar left edge").toBeGreaterThanOrEqual(-1);
    expect(bar!.x + bar!.width, "bar right edge").toBeLessThanOrEqual(vw + 1);
    expect(bar!.height, "a 44px target on a phone").toBeGreaterThanOrEqual(
      vw < 768 ? 43 : 35,
    );
    // The band's word is one of the four.
    await expect(bars.first()).toHaveText(
      /Assay:\s*(Below detection limit|Trace|Anomalous|Ore grade)/,
    );

    await bars.first().click();
    const sheet = page.locator('[data-testid="assay-sheet"]');
    await expect(sheet).toBeVisible();
    await expect(sheet).toContainText("Promotion counted");
    await expect(sheet).toContainText("Evidence counted");
    await expect(sheet).toContainText(
      /Promotion [\d.]+ against evidence [\d.]+/,
      {
        timeout: 15_000,
      },
    );
    await page.waitForTimeout(300);
    const b = await sheet.boundingBox();
    expect(b!.x).toBeGreaterThanOrEqual(-1);
    expect(b!.x + b!.width).toBeLessThanOrEqual(vw + 1);
    expect(b!.y).toBeGreaterThanOrEqual(-1);
    expect(b!.y + b!.height).toBeLessThanOrEqual(vh + 1);
    // Each promotional hit is marked in its sentence.
    const hits = sheet.locator('[data-testid="assay-hits"] li');
    if ((await hits.count()) > 0) {
      await expect(hits.first().locator("mark")).toHaveCount(1);
    }
    await page.keyboard.press("Escape");
    await expect(sheet).toHaveCount(0);
  });
});
