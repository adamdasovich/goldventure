import { test, expect } from "@playwright/test";
import { visit } from "./helpers";

/**
 * The Unimpressed mark on a company's financing page (the personality
 * layer, doc section 1; backend core/terms_mark.py,
 * components/financing/TermsMark.tsx): a grey face on the selected round's
 * terms, the doc's tooltip on hover, a tap opens the facts that fired, the
 * release and the method.
 *
 * Reads production's marks, so it runs against a deploy (BASE_URL). Which
 * company shows one moves with the data: the page selects a company's open
 * round, else its newest, so the test asks the API which of the companies
 * marked on 2026-12-05 still has its mark on the round the page selects.
 * Read-only: GETs only.
 */

const CANDIDATES = [110, 119, 49, 176, 281, 353, 229, 407, 297];

interface Row {
  id: number;
  status: string;
  terms_mark: { tooltip: string; triggers: { text: string }[] } | null;
}

test.describe("the Unimpressed mark on a financing's terms", () => {
  test("the selected round's mark opens its facts inside the screen", async ({
    page,
  }, testInfo) => {
    const { width: vw, height: vh } = testInfo.project.use.viewport!;
    const origin = new URL(testInfo.project.use.baseURL!).origin;
    let companyId: number | null = null;
    let tooltip = "";
    for (const id of CANDIDATES) {
      const res = await page.request.get(
        `${origin}/api/financings/?company=${id}`,
      );
      if (!res.ok()) continue;
      const body = await res.json();
      const rows: Row[] = body.results ?? body;
      const selected =
        rows.find((r) => r.status === "announced" || r.status === "closing") ??
        rows[0];
      if (selected?.terms_mark) {
        companyId = id;
        tooltip = selected.terms_mark.tooltip;
        break;
      }
    }
    test.skip(
      companyId === null,
      "no candidate has a mark on the round its page selects",
    );

    await visit(page, `/companies/${companyId}/financing`);
    // The page asks a visitor to sign in on arrival; the round is behind it.
    const login = page.getByRole("heading", { name: "Login" });
    if (await login.isVisible().catch(() => false)) {
      await page.keyboard.press("Escape");
      if (await login.isVisible().catch(() => false)) {
        await page.locator('button[aria-label="Close"]').first().click();
      }
      await expect(login).toHaveCount(0);
    }
    const mark = page.locator('[data-testid="terms-mark"]');
    await expect(mark).toBeVisible({ timeout: 20_000 });
    await expect(mark).toHaveAttribute("title", tooltip);
    expect(tooltip.startsWith("Socrates has read these terms before.")).toBe(
      true,
    );

    const box = await mark.boundingBox();
    expect(box!.x).toBeGreaterThanOrEqual(-1);
    expect(box!.x + box!.width).toBeLessThanOrEqual(vw + 1);
    expect(box!.height, "a 44px target on a phone").toBeGreaterThanOrEqual(
      vw < 768 ? 43 : 31,
    );
    // Grey, never red: the chip's own colour is a slate.
    const color = await mark.evaluate((el) => getComputedStyle(el).color);
    const [r, g, b] = color.match(/\d+/g)!.map(Number);
    expect(r - b, `not a warm colour: ${color}`).toBeLessThan(20);
    expect(Math.abs(r - g), `grey: ${color}`).toBeLessThan(30);

    await mark.click();
    const sheet = page.locator('[data-testid="terms-mark-sheet"]');
    await expect(sheet).toBeVisible();
    await expect(sheet).toContainText("Socrates has read these terms before.");
    await expect(sheet).toContainText("How the mark works");
    await expect(sheet).toContainText("same triggers apply to every company");
    expect(
      await sheet.locator('[data-testid="terms-mark-triggers"] li').count(),
    ).toBeGreaterThanOrEqual(2);
    await page.waitForTimeout(300);
    const s = await sheet.boundingBox();
    expect(s!.x).toBeGreaterThanOrEqual(-1);
    expect(s!.x + s!.width).toBeLessThanOrEqual(vw + 1);
    expect(s!.y).toBeGreaterThanOrEqual(-1);
    expect(s!.y + s!.height).toBeLessThanOrEqual(vh + 1);
    await page.keyboard.press("Escape");
    await expect(sheet).toHaveCount(0);
  });
});
