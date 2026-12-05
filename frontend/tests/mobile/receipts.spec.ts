import { test, expect, type Page } from "@playwright/test";
import { visit } from "./helpers";

/**
 * Show me the receipts (the personality layer, 2026-12-04; backend
 * claude_integration/receipts.py, frontend lib/receipts.ts): a numbered
 * marker after each cited claim of an answer, and the receipt it opens.
 *
 * The server sends the markers' places as character offsets beside the
 * answer, never in its text; lib/receipts.ts sets them in just before the
 * answer is drawn, moved out of a link, a code span, a pair of asterisks and
 * the end of a table row. These cases hold that the markdown around a marker
 * still renders (a bold run, a list item, a table cell), that a tap opens the
 * receipt inside the screen and above the surface it came from, and that it
 * closes on its X, Escape and the backdrop without closing the surface under
 * it. Below 1024px every surface opens the receipt as a sheet; on the full
 * page from 1024px the Evidence panel shows it instead.
 *
 * Read-only: the session, the dialogue and the streamed answer are stand-ins
 * answered here, and nothing but public GETs (with no Authorization header)
 * reaches the server.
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

const QUESTION = "How has Legacy Gold Mines funded itself over the past year?";

// The shapes an answer takes around a cited claim: a bold run, a table, a
// list, a plain sentence. Production's answers to this question (2026-12-04)
// had the same parts.
const ANSWER = [
  "Legacy Gold Mines has funded itself through two non-brokered private placements over the past year, raising **C$16.0 million** combined.",
  "",
  "| Announced | Amount | Price/share |",
  "|---|---|---|",
  "| 2026-02-23 | C$10.0M | C$0.30 |",
  "| 2026-10-28 | C$6.0M | C$0.70 |",
  "",
  "- The first closed April 15, 2026, with the second option payment for the Baner property.",
  "- The second came with an update on the 2026 drill program at Baner, Idaho.",
  "",
  "On dilution, the two rounds total 41,904,761 shares, 68.3% of the 61,311,423 now outstanding.",
  "",
  "The study reports its Mineral Resources at a 0.25% Cu cut-off grade within a conceptual open-pit shell.",
].join("\n");

const RELEASE =
  "https://www.legacygoldmines.com/legacy-gold-completes-10-million-non-brokered-private-placement/";
const PFS =
  "https://astonbayholdings.com/news/announces-pre-feasibility-study-results-and-maiden-mineral-reserve-for-the-storm-copper-project/";

/** A receipt whose marker stands right after `needle` (as the server
 *  places it: the end of the cited span). */
function at(needle: string, refs: Array<Record<string, unknown>>) {
  const start = ANSWER.indexOf(needle);
  if (start < 0) throw new Error(`not in the answer: ${needle}`);
  return { start, at: start + needle.length, refs };
}

const RECORD = {
  kind: "record",
  label: "From the record",
  title: "Legacy Gold Mines: private placement",
  date: "2026-02-23",
  tool: "financial_list_financings",
  open_url: RELEASE,
  open_label: "Open the source",
};

const RECEIPTS = [
  // Inside the bold run (the span ends before its closing asterisks).
  at("C$16.0 million", [RECORD]),
  // The end of a table row: the marker has to go inside its last cell.
  at("| 2026-02-23 | C$10.0M | C$0.30 |", [RECORD]),
  at("with the second option payment for the Baner property.", [RECORD]),
  at("drill program at Baner, Idaho.", [
    {
      kind: "document",
      label: "From this document",
      title:
        "Legacy Gold Announces Non-Brokered Private Placement and Provides Update on 2026 Drill Program at Baner, Idaho",
      date: "2026-10-28",
      tool: "news_read_release",
      open_url: RELEASE,
      open_label: "Open the source",
    },
  ]),
  at("68.3% of the 61,311,423 now outstanding.", [
    {
      kind: "computed",
      label: "Computed",
      title: "Dilution Tracker: Legacy Gold Mines",
      tool: "insights_dilution_history",
      open_url: "/investor-tools/dilution-tracker?company_id=353&via=socrates",
      open_label: "Open the tool",
    },
  ]),
  at("within a conceptual open-pit shell.", [
    {
      kind: "passage",
      label: "",
      title:
        "Aston Bay Announces Pre-Feasibility Study Results and Maiden Mineral Reserve for the Storm Copper Project",
      date: "2026-11-10",
      tool: "news_read_release",
      quote:
        "Mineral Resources are reported at a 0.25% Cu cut-off grade within a conceptual open-pit shell.",
      before:
        "The Mineral Resource Estimate was prepared by an independent Qualified Person and has an effective date of October 26, 2026.",
      after:
        "Mineral Resources that are not Mineral Reserves do not have demonstrated economic viability.",
      matched: ["0.25"],
      open_url: `${PFS}#:~:text=Mineral%20Resources%20are%20reported`,
      open_label: "Open at this passage",
    },
  ]),
].map((r, i) => ({ n: i + 1, ...r }));

const USAGE = () => {
  const seconds = 4 * 3600;
  return {
    messages_today: 1,
    message_limit: 3,
    tokens_today: 0,
    token_limit: 0,
    resets_at: new Date(Date.now() + seconds * 1000).toISOString(),
    resets_in: seconds,
  };
};

/** A signed-in member with questions left. Every API call is answered here
 *  or passed on as a visitor's GET; `dialogue` is the saved one to serve. */
async function asReader(page: Page, dialogue?: Record<string, unknown>) {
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
    if (dialogue && url.includes(`/socrates/dialogues/${dialogue.id}/`)) {
      return json(dialogue);
    }
    if (/\/socrates\/dialogues\/(\?|$)/.test(url)) {
      return json({
        results: dialogue ? [{ ...dialogue, turns: undefined }] : [],
      });
    }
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

/** The member's next question is answered in the page as a real stream
 *  whose done event carries the receipts. Nothing is sent. */
async function withStreamedAnswer(page: Page, sources: unknown[] = []) {
  await asReader(page);
  await page.addInitScript(
    ([answer, receipts, usage, sources]) => {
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
        // Split on spaces only: a frame boundary inside the text is fine,
        // and the offsets are in the joined text.
        const words = answer.split(/(?<= )/);
        const body = new ReadableStream({
          async start(c) {
            const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));
            c.enqueue(
              frame({
                type: "status",
                text: "Reading the financings",
                tool: "financial_list_financings",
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
                follow_up: "Did insiders take up shares in the October round?",
                sources,
                receipts,
                tools_called: ["financial_list_financings"],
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
    [ANSWER, RECEIPTS, USAGE(), sources] as const,
  );
}

/** A saved dialogue whose answer carries the receipts on its turn. */
async function withDialogue(page: Page) {
  const now = new Date().toISOString();
  await asReader(page, {
    id: 56,
    title: QUESTION,
    company: null,
    listed_in_agora: false,
    publish_consent: false,
    is_public: false,
    public_slug: null,
    recurring_weekly: false,
    turn_count: 2,
    created_at: now,
    updated_at: now,
    saturday_email: false,
    turns: [
      {
        id: 1,
        role: "user",
        content: QUESTION,
        mode: "",
        sources: [],
        follow_up: null,
        tools_called: [],
        created_at: now,
      },
      {
        id: 2,
        role: "assistant",
        content: ANSWER,
        mode: "",
        sources: [],
        receipts: RECEIPTS,
        follow_up: "Did insiders take up shares in the October round?",
        tools_called: ["financial_list_financings"],
        created_at: now,
      },
    ],
  });
}

async function ask(page: Page) {
  const box = page
    .locator('textarea[aria-label="Your question for Socrates"]')
    .last();
  await expect(box).toBeVisible({ timeout: 20_000 });
  await box.fill(QUESTION);
  await box.press("Enter");
}

const marks = (page: Page) =>
  page.locator('[data-testid="receipt-mark"]:visible');

/** Every marker drawn, in order, in the markdown it belongs to; the table
 *  still a table, with no marker or pipe spilled out of it. */
async function checkMarkers(page: Page) {
  await expect(marks(page)).toHaveCount(RECEIPTS.length, { timeout: 20_000 });
  const shape = await page.evaluate(() => {
    const all = Array.from(
      document.querySelectorAll<HTMLElement>('[data-testid="receipt-mark"]'),
    ).filter((b) => b.getBoundingClientRect().height > 0);
    const answer = all[0].closest(".space-y-3") as HTMLElement;
    const table = answer.querySelector("table");
    return {
      numbers: all.map((b) => b.textContent),
      inBold: !!all[0].closest("strong"),
      inCell: all[1].closest("td")?.textContent ?? null,
      cellIsLast:
        all[1].closest("td") === all[1].closest("tr")?.lastElementChild,
      inItems: [all[2], all[3]].map((b) => !!b.closest("li")),
      rows: table ? table.querySelectorAll("tr").length : 0,
      pipes: Array.from(answer.querySelectorAll("p, li"))
        .map((el) => el.textContent ?? "")
        .filter((t) => t.includes("|")).length,
      // The marker sits in the line, about the height of the text.
      heights: all.map((b) => Math.round(b.getBoundingClientRect().height)),
    };
  });
  expect(shape.numbers).toEqual(RECEIPTS.map((r) => String(r.n)));
  expect(shape.inBold, "the first marker is inside the bold run").toBe(true);
  expect(shape.inCell, "the second marker is in the row's last cell").toBe(
    "C$0.302",
  );
  expect(shape.cellIsLast).toBe(true);
  expect(shape.inItems, "the list's markers are in their items").toEqual([
    true,
    true,
  ]);
  expect(shape.rows, "the table is still a table: head and two rows").toBe(3);
  expect(shape.pipes, "no table text spilled into a paragraph").toBe(0);
  for (const h of shape.heights) expect(h).toBeLessThanOrEqual(26);
}

async function sheetBox(page: Page) {
  const sheet = page.locator('[data-testid="receipt-sheet"]');
  await expect(sheet).toBeVisible();
  // The sheet slides in from the bottom on a phone; let it settle.
  await page.waitForTimeout(300);
  return sheet.evaluate((el) => {
    const r = el.getBoundingClientRect();
    const hit = document.elementFromPoint(
      r.left + r.width / 2,
      r.top + Math.min(r.height / 2, 40),
    );
    return {
      left: r.left,
      right: r.right,
      top: r.top,
      bottom: r.bottom,
      onTop: !!hit && el.contains(hit),
    };
  });
}

/** Open the last receipt (a passage) and the computed one, and close the
 *  sheet each of the three ways; `surface` is what must stay open. */
async function checkSheet(
  page: Page,
  vw: number,
  vh: number,
  surface?: () => Promise<void>,
) {
  const sheet = page.locator('[data-testid="receipt-sheet"]');

  await marks(page).last().click();
  const b = await sheetBox(page);
  expect(b.left, "sheet left edge").toBeGreaterThanOrEqual(-1);
  expect(b.right, "sheet right edge").toBeLessThanOrEqual(vw + 1);
  expect(b.top, "sheet top").toBeGreaterThanOrEqual(-1);
  expect(b.bottom, "sheet bottom").toBeLessThanOrEqual(vh + 1);
  expect(b.onTop, "the sheet is above the surface it came from").toBe(true);
  await expect(
    sheet.locator('[data-testid="receipt-passage"] mark'),
  ).toHaveText(RECEIPTS[5].refs[0].quote as string);
  await expect(
    sheet.getByRole("link", { name: "Open at this passage" }),
  ).toHaveAttribute("href", /#:~:text=/);
  if (process.env.RECEIPT_SHOTS) {
    await page.screenshot({
      path: `${process.env.RECEIPT_SHOTS}/${test.info().title.slice(0, 20).replace(/\W+/g, "_")}-${test.info().project.name}-sheet.png`,
    });
  }
  await sheet.getByRole("button", { name: "Close the receipt" }).click();
  await expect(sheet).toHaveCount(0);
  await surface?.();

  await marks(page).nth(4).click();
  await expect(sheet.locator('[data-testid="receipt-ref"]')).toHaveAttribute(
    "data-kind",
    "computed",
  );
  await expect(
    sheet.getByRole("link", { name: "Open the tool" }),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(sheet).toHaveCount(0);
  await surface?.();

  await marks(page).first().click();
  await expect(sheet).toBeVisible();
  // The backdrop: the strip above the sheet on a phone, around the card
  // from 640px.
  await page.mouse.click(Math.round(vw / 2), 4);
  await expect(sheet).toHaveCount(0);
  await surface?.();
}

async function shot(page: Page, name: string) {
  if (!process.env.RECEIPT_SHOTS) return;
  await page.screenshot({
    path: `${process.env.RECEIPT_SHOTS}/${name}-${test.info().project.name}.png`,
  });
}

test.describe("receipts in an answer", () => {
  test("pop-up: the markers in their markdown, a sheet above the pop-up", async ({
    page,
  }, testInfo) => {
    const { width: vw, height: vh } = testInfo.project.use.viewport!;
    await withStreamedAnswer(page);
    await visit(page, "/companies");
    await page.keyboard.press("Control+k");
    const popup = page.locator('[role="dialog"]').first();
    await expect(popup).toBeVisible({ timeout: 20_000 });
    await ask(page);
    await checkMarkers(page);
    await marks(page).first().scrollIntoViewIfNeeded();
    await shot(page, "popup");
    await checkSheet(page, vw, vh, () => expect(popup).toBeVisible());
  });

  test("a company's dock: a sheet above the dock", async ({
    page,
  }, testInfo) => {
    const { width: vw, height: vh } = testInfo.project.use.viewport!;
    await withStreamedAnswer(page);
    await visit(page, "/companies/418-visionary-copper-and-gold-mines-inc");
    await page
      .locator('button[aria-label^="Ask Socrates about"]')
      .first()
      .click();
    await ask(page);
    await checkMarkers(page);
    await shot(page, "dock");
    const box = page
      .locator('textarea[aria-label="Your question for Socrates"]')
      .last();
    await checkSheet(page, vw, vh, () => expect(box).toBeVisible());
  });

  test("full page: the markers, and a sheet below 1024px", async ({
    page,
  }, testInfo) => {
    const { width: vw, height: vh } = testInfo.project.use.viewport!;
    await withStreamedAnswer(page);
    await visit(page, "/ask-socrates");
    await ask(page);
    await checkMarkers(page);
    await shot(page, "page");
    await checkSheet(page, vw, vh);
  });

  test("a saved dialogue keeps its markers", async ({ page }) => {
    await withDialogue(page);
    await visit(page, "/ask-socrates?dialogue=56");
    await checkMarkers(page);
  });
});

test.describe("receipts on a desktop", () => {
  test.use({
    viewport: { width: 1366, height: 900 },
    isMobile: false,
    hasTouch: false,
    deviceScaleFactor: 1,
  });

  test("full page: the Evidence panel shows the receipt, no sheet", async ({
    page,
  }, testInfo) => {
    // One desktop width; the phone projects would only repeat it.
    test.skip(testInfo.project.name !== "820px", "one desktop run");
    // Enough sources that the panel scrolls, as a real answer's do.
    const sources = Array.from({ length: 24 }, (_, i) => ({
      kind: "release",
      title: `Legacy Gold Mines release ${i + 1}`,
      url: `${RELEASE}?n=${i + 1}`,
      date: "2026-10-28",
      subtitle: "Legacy Gold Mines",
    }));
    await withStreamedAnswer(page, sources);
    await visit(page, "/ask-socrates");
    await ask(page);
    await checkMarkers(page);
    // The reader has scrolled the panel down to the sources.
    const list = page.locator('aside[aria-label="Evidence"] .overflow-y-auto');
    await list.evaluate((el) => el.scrollTo({ top: el.scrollHeight }));
    expect(await list.evaluate((el) => el.scrollTop)).toBeGreaterThan(0);
    await marks(page).last().click();
    const card = page.locator('aside [data-testid="receipt-card"]');
    await expect(card).toBeVisible();
    await expect(page.locator('[data-testid="receipt-sheet"]')).toHaveCount(0);
    await expect
      .poll(() => list.evaluate((el) => el.scrollTop), {
        message: "the panel is back at its head, where the card is",
      })
      .toBe(0);
    const b = await card.boundingBox();
    expect(b!.y, "the card is in view").toBeGreaterThanOrEqual(0);
    expect(b!.y + 40, "the card is in view").toBeLessThanOrEqual(900);
    await expect(card.locator('[data-testid="receipt-passage"]')).toBeVisible();
    await shot(page, "desktop-panel");
    // Another marker replaces it; the X takes it away.
    await marks(page).nth(4).click();
    await expect(card.locator('[data-testid="receipt-ref"]')).toHaveAttribute(
      "data-kind",
      "computed",
    );
    await card.getByRole("button", { name: "Close the receipt" }).click();
    await expect(card).toHaveCount(0);
  });
});
