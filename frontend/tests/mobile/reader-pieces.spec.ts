import { test, expect, type Page } from "@playwright/test";
import { visit } from "./helpers";

/**
 * The three pieces readers see from the reader-questions work of 2026-12-07
 * (backend core/company_requests.py, core/reader_questions.py):
 *
 * - NotOnFileNotice: under an answer whose tools could not find a company
 *   the question named (`not_on_file` on the final event), "X and N more are
 *   not on file yet. The editor has been told." and "Email me when it is
 *   added", which becomes a line and a Cancel.
 * - RelatedAnswerLine: under the box while a question is typed, "He has
 *   answered this: <title>" when a published answer is on its subject
 *   (socrates/related/). Not in the pop-up on a screen 600px tall or less.
 * - The publish-request banner on /ask-socrates: the editor asked to publish
 *   the open dialogue; Allow turns it into a line of thanks.
 *
 * Until this spec they had been type-checked only. Each is held inside the
 * screen at every width, with its buttons on screen and doing what they say.
 *
 * Read-only: the session, the dialogue, the streamed answer and every write
 * are answered here; only public GETs (with no Authorization header) reach
 * the server.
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

// The longest name the trial of 2026-12-07 recorded, with its ticker.
const NAMES = ["Mineral Road Discoveries Inc", "MRD"];
const QUESTION = "What is Mineral Road Discoveries Inc working on?";
const ANSWER =
  "No company named Mineral Road Discoveries Inc is on file, so there is nothing on its projects to report.";
const RELATED = {
  slug: "how-did-athena-gold-fund-itself-2",
  title:
    "How did Athena Gold fund its Excelsior Springs program, and did insiders take part in the raise?",
  asked_at: "2026-11-22T15:00:00Z",
};

// socrates/company-match/ (2026-12-08): two companies for "Aston" (the
// second the longest name on file of its kind, to load the row), the closest
// name for "lucas mining".
const ASTON = {
  id: 1,
  name: "Aston Bay Holdings Inc.",
  slug: "aston-bay-holdings-inc",
  ticker: "BAY",
  exchange: "tsxv",
};
const ASTON_TWO = {
  id: 9001,
  name: "Aston Minerals and Exploration Holdings Corporation",
  slug: "aston-minerals",
  ticker: "ASTN",
  exchange: "cse",
};
const LUCA = {
  id: 128,
  name: "Luca Mining",
  slug: "luca-mining",
  ticker: "LUCA",
  exchange: "tsxv",
};

const USAGE = () => ({
  messages_today: 1,
  message_limit: 3,
  tokens_today: 0,
  token_limit: 0,
  resets_at: new Date(Date.now() + 4 * 3600 * 1000).toISOString(),
  resets_in: 4 * 3600,
});

type Writes = { method: string; url: string; body: string }[];

/** A signed-in member. Every API call is answered here or passed on as a
 *  visitor's GET; the writes are recorded in `writes`. */
async function asReader(
  page: Page,
  writes: Writes,
  dialogue?: Record<string, unknown>,
) {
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
    if (req.method() !== "GET") {
      writes.push({ method: req.method(), url, body: req.postData() ?? "" });
    }
    if (url.includes("/auth/me/")) return json(READER);
    if (url.includes("/socrates/usage/")) {
      return json({
        usage_remaining: USAGE(),
        reminder: null,
        saturday_email: false,
      });
    }
    if (url.includes("/socrates/related/")) {
      const q = new URL(url).searchParams.get("q") || "";
      return json({ results: /athena/i.test(q) ? [RELATED] : [] });
    }
    if (url.includes("/socrates/company-match/")) {
      const q = new URL(url).searchParams.get("q") || "";
      if (/^aston/i.test(q)) {
        return json({
          matches: [ASTON, ASTON_TWO],
          not_covered: false,
          closest: null,
        });
      }
      if (/^lucas mining$/i.test(q)) {
        return json({ matches: [], not_covered: true, closest: LUCA });
      }
      return json({ matches: [], not_covered: false, closest: null });
    }
    if (url.includes("/socrates/company-request/watch/")) {
      return json(
        req.method() === "POST"
          ? { watching: true, label: NAMES[0] }
          : { watching: false },
      );
    }
    if (dialogue && url.includes(`/socrates/dialogues/${dialogue.id}/`)) {
      if (req.method() === "PATCH") {
        Object.assign(dialogue, JSON.parse(req.postData() || "{}"), {
          publish_requested: false,
        });
      }
      return json(dialogue);
    }
    if (/\/socrates\/dialogues\/(\?|$)/.test(url)) {
      return json({
        results: dialogue ? [{ ...dialogue, turns: undefined }] : [],
      });
    }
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
}

/** The next question is answered in the page as a stream whose final event
 *  names the companies not on file. Nothing is sent. */
async function withNotOnFileAnswer(page: Page, writes: Writes) {
  await asReader(page, writes);
  await page.addInitScript(
    ([answer, names, usage]) => {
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
        const body = new ReadableStream({
          async start(c) {
            c.enqueue(
              frame({
                type: "status",
                text: "Looking up the company",
                tool: "company_dossier",
              }),
            );
            await new Promise((r) => setTimeout(r, 100));
            c.enqueue(frame({ type: "text", text: answer }));
            c.enqueue(
              frame({
                type: "done",
                follow_up: "",
                sources: [],
                tools_called: ["company_dossier"],
                not_on_file: names,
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
    [ANSWER, NAMES, USAGE()] as const,
  );
}

const box = (page: Page) =>
  page.locator('textarea[aria-label="Your question for Socrates"]').last();

/** The element's box, and whether it is the top element at its middle. */
async function boxOf(page: Page, testid: string) {
  return page.locator(`[data-testid="${testid}"]`).evaluate((el) => {
    const r = el.getBoundingClientRect();
    const hit = document.elementFromPoint(
      r.left + r.width / 2,
      r.top + Math.min(r.height / 2, 12),
    );
    return {
      left: r.left,
      right: r.right,
      width: r.width,
      scrollOverflow: el.scrollWidth > el.clientWidth + 1,
      onTop: !!hit && el.contains(hit),
    };
  });
}

function inside(b: { left: number; right: number }, vw: number, what: string) {
  expect(b.left, `${what}: left edge`).toBeGreaterThanOrEqual(-1);
  expect(b.right, `${what}: right edge`).toBeLessThanOrEqual(vw + 1);
}

async function checkNotOnFile(page: Page, vw: number, writes: Writes) {
  const notice = page.locator('[data-testid="not-on-file"]');
  await expect(notice).toBeVisible({ timeout: 20_000 });
  await expect(notice).toContainText(
    `${NAMES[0]} and 1 more are not on file yet.`,
  );
  await notice.scrollIntoViewIfNeeded();
  const b = await boxOf(page, "not-on-file");
  inside(b, vw, "notice");
  expect(b.scrollOverflow, "nothing in the notice runs past it").toBe(false);
  const watch = page.locator('[data-testid="not-on-file-watch"]');
  const wb = await watch.boundingBox();
  expect(wb, "the button is drawn").not.toBeNull();
  inside({ left: wb!.x, right: wb!.x + wb!.width }, vw, "Email me button");
  await watch.click();
  const watching = page.locator('[data-testid="not-on-file-watching"]');
  await expect(watching).toContainText(
    `You will get one email when ${NAMES[0]} is added`,
  );
  expect(
    writes.some(
      (w) =>
        w.method === "POST" &&
        w.url.includes("/company-request/watch/") &&
        JSON.parse(w.body).name === NAMES[0],
    ),
  ).toBe(true);
  inside(await boxOf(page, "not-on-file"), vw, "notice while watching");
  await notice.getByRole("button", { name: "Cancel" }).click();
  await expect(watch).toBeVisible();
  expect(
    writes.some(
      (w) => w.method === "DELETE" && w.url.includes("/company-request/watch/"),
    ),
  ).toBe(true);
}

async function shot(page: Page, name: string) {
  if (!process.env.READER_PIECE_SHOTS) return;
  await page.screenshot({
    path: `${process.env.READER_PIECE_SHOTS}/${name}-${test.info().project.name}.png`,
  });
}

test.describe("reader pieces", () => {
  test("pop-up: the not-on-file notice, Email me and Cancel", async ({
    page,
  }, testInfo) => {
    const vw = testInfo.project.use.viewport!.width;
    const writes: Writes = [];
    await withNotOnFileAnswer(page, writes);
    await visit(page, "/companies");
    await page.keyboard.press("Control+k");
    await expect(page.locator('[role="dialog"]').first()).toBeVisible({
      timeout: 20_000,
    });
    await expect(box(page)).toBeVisible({ timeout: 20_000 });
    await box(page).fill(QUESTION);
    await box(page).press("Enter");
    await shot(page, "popup-notice");
    await checkNotOnFile(page, vw, writes);
  });

  test("full page: the not-on-file notice", async ({ page }, testInfo) => {
    const vw = testInfo.project.use.viewport!.width;
    const writes: Writes = [];
    await withNotOnFileAnswer(page, writes);
    await visit(page, "/ask-socrates");
    await expect(box(page)).toBeVisible({ timeout: 20_000 });
    await box(page).fill(QUESTION);
    await box(page).press("Enter");
    await shot(page, "page-notice");
    await checkNotOnFile(page, vw, writes);
  });

  test("full page: 'He has answered this' under the box while typing", async ({
    page,
  }, testInfo) => {
    const vw = testInfo.project.use.viewport!.width;
    await asReader(page, []);
    await visit(page, "/ask-socrates");
    await expect(box(page)).toBeVisible({ timeout: 20_000 });
    await box(page).fill("How did Athena Gold fund its drilling");
    const line = page.locator('[data-testid="related-answer"]');
    await expect(line).toBeVisible({ timeout: 10_000 });
    await expect(line.getByRole("link")).toHaveAttribute(
      "href",
      `/ask-socrates/q/${RELATED.slug}`,
    );
    await expect(line).toContainText("(asked Nov 22)");
    const b = await boxOf(page, "related-answer");
    inside(b, vw, "related line");
    if (vw < 640) {
      // A 44px place to press on a phone (2026-12-08), the line itself the
      // same height, and the target never over the question box above it.
      const link = await page
        .locator('[data-testid="related-answer-link"]')
        .boundingBox();
      const lineBox = await line.boundingBox();
      const boxBox = await box(page).boundingBox();
      expect(link!.height, "link target height").toBeGreaterThanOrEqual(43.5);
      expect(lineBox!.height, "the line's own height").toBeLessThan(30);
      expect(link!.y, "target below the question box").toBeGreaterThanOrEqual(
        boxBox!.y + boxBox!.height - 1,
      );
    }
    await shot(page, "page-related");
    // A question on another subject: the line goes.
    await box(page).fill("Which copper juniors closed a financing this month");
    await expect(line).toHaveCount(0, { timeout: 10_000 });
  });

  test("page and pop-up: the companies a name names, or not covered", async ({
    page,
  }, testInfo) => {
    const vw = testInfo.project.use.viewport!.width;
    const vh = testInfo.project.use.viewport!.height;
    await asReader(page, []);
    await visit(page, "/ask-socrates");
    await expect(box(page)).toBeVisible({ timeout: 20_000 });

    const row = page.locator('[data-testid="company-match"]');
    const notCovered = page.locator('[data-testid="company-not-covered"]');
    await box(page).fill("Aston Bay");
    await expect(row).toBeVisible({ timeout: 10_000 });
    const first = row.getByRole("link").first();
    await expect(first).toHaveAttribute(
      "href",
      "/companies/1-aston-bay-holdings-inc",
    );
    await expect(first).toHaveAttribute("target", "_blank");
    await expect(first).toContainText("Aston Bay Holdings Inc. (TSXV: BAY)");
    inside(await boxOf(page, "company-match"), vw, "company row");
    if (vw < 640) {
      // Each link is a 44px target on a phone; the row scrolls, not wraps.
      const fb = await first.boundingBox();
      expect(fb!.height, "link height").toBeGreaterThanOrEqual(43.5);
    }
    await shot(page, "page-company-match");

    await box(page).fill("lucas mining");
    await expect(notCovered).toBeVisible({ timeout: 10_000 });
    await expect(notCovered).toContainText(
      "No company by that name is covered on this site.",
    );
    await expect(notCovered.getByRole("link")).toHaveAttribute(
      "href",
      "/companies/128-luca-mining",
    );
    inside(await boxOf(page, "company-not-covered"), vw, "not-covered line");
    await shot(page, "page-not-covered");

    // A question: the line goes.
    await box(page).fill("What is Aston Bay doing?");
    await expect(row).toHaveCount(0, { timeout: 10_000 });
    await expect(notCovered).toHaveCount(0);

    // The pop-up: the same line, except on a screen 600px tall or less.
    await visit(page, "/companies");
    await page.keyboard.press("Control+k");
    await expect(page.locator('[role="dialog"]').first()).toBeVisible({
      timeout: 20_000,
    });
    await expect(box(page)).toBeVisible({ timeout: 20_000 });
    await box(page).fill("Aston Bay");
    if (vh <= 600) {
      await page.waitForTimeout(1500);
      await expect(row).toHaveCount(0);
    } else {
      await expect(row).toBeVisible({ timeout: 10_000 });
      inside(
        await boxOf(page, "company-match"),
        vw,
        "company row in the pop-up",
      );
      await shot(page, "popup-company-match");
    }
  });

  test("full page: the editor's request to publish, then Allow", async ({
    page,
  }, testInfo) => {
    const vw = testInfo.project.use.viewport!.width;
    const now = new Date().toISOString();
    const writes: Writes = [];
    const dialogue: Record<string, unknown> = {
      id: 71,
      title: "How did Athena Gold fund its drilling?",
      company: null,
      listed_in_agora: false,
      publish_consent: false,
      publish_requested: true,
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
          content: "How did Athena Gold fund its drilling?",
          mode: "",
          sources: [],
          follow_up: null,
          tools_called: [],
          created_at: now,
        },
        {
          id: 2,
          role: "assistant",
          content: "Through a C$2.5M private placement closed in October.",
          mode: "",
          sources: [],
          follow_up: null,
          tools_called: ["financial_list_financings"],
          created_at: now,
        },
      ],
    };
    await asReader(page, writes, dialogue);
    await visit(page, "/ask-socrates?dialogue=71");
    const banner = page.locator('[data-testid="publish-request"]');
    await expect(banner).toBeVisible({ timeout: 20_000 });
    const b = await boxOf(page, "publish-request");
    inside(b, vw, "request banner");
    expect(b.scrollOverflow, "nothing in the banner runs past it").toBe(false);
    for (const name of ["Allow", "No thanks"]) {
      const bb = await banner.getByRole("button", { name }).boundingBox();
      expect(bb, `${name} is drawn`).not.toBeNull();
      inside({ left: bb!.x, right: bb!.x + bb!.width }, vw, name);
    }
    await shot(page, "page-request");
    await banner.getByRole("button", { name: "Allow" }).click();
    await expect(
      page.locator('[data-testid="publish-request-allowed"]'),
    ).toBeVisible();
    await expect(banner).toHaveCount(0);
    expect(
      writes.some(
        (w) =>
          w.method === "PATCH" && JSON.parse(w.body).publish_consent === true,
      ),
    ).toBe(true);
  });
});

test.describe("reader pieces on a desktop", () => {
  test.use({
    viewport: { width: 1366, height: 900 },
    isMobile: false,
    hasTouch: false,
    deviceScaleFactor: 1,
  });

  test("pop-up and page at 1366px", async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== "820px", "one desktop run");
    const writes: Writes = [];
    await withNotOnFileAnswer(page, writes);
    await visit(page, "/ask-socrates");
    await expect(box(page)).toBeVisible({ timeout: 20_000 });
    await box(page).fill("How did Athena Gold fund its drilling");
    await expect(page.locator('[data-testid="related-answer"]')).toBeVisible({
      timeout: 10_000,
    });
    await box(page).fill(QUESTION);
    await box(page).press("Enter");
    await shot(page, "desktop-page");
    await checkNotOnFile(page, 1366, writes);
  });
});
