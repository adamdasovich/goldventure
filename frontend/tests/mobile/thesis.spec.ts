import { test, expect, type Page } from "@playwright/test";
import { visit } from "./helpers";

/**
 * Cross-Examine My Thesis (the personality layer, 2026-12-05; backend
 * core/socrates_thesis.py). The profile's "Cross-examine my thesis" opens the
 * company's dock with "I'm looking at {company} because " in its box and the
 * caret after it; the reader writes their reasons and sends; the server
 * answers in mode "thesis" and says so on the done event. These cases hold
 * that the button is a full touch target inside the screen, that the dock
 * opens with the sentence begun and nothing sent, and that the answer shows
 * the reader's message labelled as a thesis, the chip as "One question back"
 * with its question whole, no Cross-examine button, the not-advice line
 * under the answer, and the box still inside the dock.
 *
 * Read-only: the session and the streamed answer are stand-ins answered
 * here; nothing but public GETs (no Authorization header) reaches the
 * server.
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

const PROFILE = "/companies/38-new-found-gold-corp";
const REASONS = "the Queensway grades are high and insiders keep buying.";
const ANSWER = [
  "**What the filings add to your reasons:**",
  "",
  "1. **Your reason: Queensway grades high.** The November 24, 2026 release reported 110.47 g/t Au over 2.60 m (NFGC-26-GC-143).",
  "",
  "2. **Your reason: insiders keep buying.** SEDI shows 3 buyers and 0 sellers in 90 days, net C$136,333.",
  "",
  "3. **Not in your reasons: the Inferred share.** The December 4, 2026 technical report puts 606 koz of 2,526 koz in the Inferred category.",
].join("\n");
const QUESTION_BACK =
  "How is New Found Gold funding Phase 1 at Queensway, and what does the latest MD&A show for cash against planned spend?";

const USAGE = () => ({
  messages_today: 1,
  message_limit: 3,
  tokens_today: 0,
  token_limit: 0,
  resets_at: new Date(Date.now() + 4 * 3600 * 1000).toISOString(),
  resets_in: 4 * 3600,
});

async function asReaderWithThesisAnswer(page: Page) {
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
    if (req.method() === "OPTIONS") {
      return route.fulfill({ status: 204, headers: CORS });
    }
    const url = req.url();
    if (url.includes("/auth/me/")) return json(READER);
    if (url.includes("/socrates/usage/")) {
      return json({
        usage_remaining: USAGE(),
        reminder: null,
        saturday_email: false,
      });
    }
    if (/\/socrates\/dialogues\/(\?|$)/.test(url)) return json({ results: [] });
    if (req.method() !== "GET") return route.abort();
    try {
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
  // The answer as a real stream (a fulfilled body does not scroll the list
  // as a stream does), its done event saying "thesis".
  await page.addInitScript(
    ([answer, follow, usage]) => {
      const real = window.fetch.bind(window);
      window.fetch = async (input, init) => {
        const url =
          typeof input === "string"
            ? input
            : input instanceof URL
              ? input.href
              : input.url;
        if (!/\/chat\/stream\/$/.test(new URL(url, location.href).pathname)) {
          return real(input, init);
        }
        const enc = new TextEncoder();
        const frame = (o: unknown) =>
          enc.encode(`data: ${JSON.stringify(o)}\n\n`);
        const words = answer.split(/(?<= )/);
        const body = new ReadableStream({
          async start(c) {
            const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));
            c.enqueue(
              frame({
                type: "status",
                text: "Reading the dossier",
                tool: "company_dossier",
              }),
            );
            await wait(150);
            for (let i = 0; i < words.length; i += 6) {
              c.enqueue(
                frame({ type: "text", text: words.slice(i, i + 6).join("") }),
              );
              await wait(15);
            }
            c.enqueue(
              frame({
                type: "done",
                mode: "thesis",
                follow_up: follow,
                sources: [],
                receipts: [],
                tools_called: ["company_dossier", "insiders_company_summary"],
                counted: true,
                dialogue_id: null,
                usage_remaining: usage,
              }),
            );
            c.close();
          },
        });
        return new Response(body, {
          status: 200,
          headers: { "content-type": "text/event-stream" },
        });
      };
    },
    [ANSWER, QUESTION_BACK, USAGE()] as const,
  );
}

test.describe("Cross-examine my thesis", () => {
  test("the profile's button, the dock's begun sentence, the thesis answer", async ({
    page,
  }, testInfo) => {
    const { width: vw, height: vh } = testInfo.project.use.viewport!;
    await asReaderWithThesisAnswer(page);
    await visit(page, PROFILE);

    const button = page.locator('[data-testid="thesis-button"]');
    await button.scrollIntoViewIfNeeded();
    await expect(button).toBeVisible({ timeout: 20_000 });
    const bb = (await button.boundingBox())!;
    expect(bb.height, "touch target").toBeGreaterThanOrEqual(44);
    expect(bb.x, "button left edge").toBeGreaterThanOrEqual(0);
    expect(bb.x + bb.width, "button right edge").toBeLessThanOrEqual(vw + 1);

    await button.click();
    const box = page
      .locator('textarea[aria-label="Your question for Socrates"]')
      .last();
    await expect(box).toBeVisible({ timeout: 15_000 });
    await expect(box).toHaveValue(
      "I'm looking at New Found Gold Corp because ",
    );
    // Nothing sent: no message in the dock yet.
    await expect(page.locator('[data-role="user"]')).toHaveCount(0);
    await expect
      .poll(() =>
        box.evaluate(
          (el: HTMLTextAreaElement) =>
            document.activeElement === el &&
            el.selectionStart === el.value.length,
        ),
      )
      .toBe(true);

    await box.press("End");
    await box.pressSequentially(REASONS);
    await box.press("Enter");

    await expect(page.locator('[data-testid="thesis-label"]')).toBeVisible({
      timeout: 20_000,
    });
    await expect(page.locator('[data-testid="thesis-not-advice"]')).toHaveCount(
      1,
    );
    await expect(
      page.getByRole("button", { name: "Cross-examine", exact: true }),
    ).toHaveCount(0);
    const chip = page.locator('[data-testid="follow-up-chip"]:visible');
    await expect(chip).toHaveCount(1, { timeout: 10_000 });
    await expect(chip).toContainText("One question back", { ignoreCase: true });
    await expect(chip).toContainText(QUESTION_BACK);
    // The question whole, never cut at one line.
    const truncated = await chip
      .locator("span")
      .nth(1)
      .evaluate((el) => el.scrollWidth > el.clientWidth + 1);
    expect(truncated, "the question back is shown whole").toBe(false);
    // The numbered facts keep their numbers (each is its own list).
    const ols = page.locator('[data-role="assistant"] ol, .glass ol');
    const starts = await ols.evaluateAll((els) =>
      els.map((el) => (el as HTMLOListElement).start),
    );
    expect(starts.slice(-3)).toEqual([1, 2, 3]);

    const composer = (await box.boundingBox())!;
    expect(
      composer.y + composer.height,
      "the box inside the screen",
    ).toBeLessThanOrEqual(vh + 1);
    expect(
      composer.x + composer.width,
      "the box inside the screen",
    ).toBeLessThanOrEqual(vw + 1);
  });
});
