import { test, expect, type Page } from "@playwright/test";
import { visit } from "./helpers";

/**
 * The "Next" chip under an answer (components/socrates/SocratesConversation.tsx).
 * A tap sends its question, so the reader has to see all of it.
 *
 * The model's own follow-up is one short question and keeps its single
 * line. A counter-question (backend core/socrates_wit.py, 2026-12-04) is a
 * figure from the platform's rows and then the question it raises, about 150
 * characters: cut at one line it showed the figure and lost the question, on
 * a desktop as on a phone. A follow-up over LONG_FOLLOW_UP characters is
 * shown whole, on as many lines as it takes, and the box under it has to
 * stay on screen.
 *
 * The pop-up and a company's dock draw the same chip in less room: their
 * frame is a share of the screen's height, and the chip, the box and the
 * line under it are taken out of the answer's room. Measured on production
 * on 2026-12-04, after an answer that arrives as a stream (a saved dialogue
 * opens on the full page only): on a 320x568 phone and on a phone held
 * sideways the list was 24px, all of it padding, with any chip; a
 * counter-question's chip pushed the box 61px past the pop-up's frame at
 * 320x568 and left none of the answer in view at 375x667. Since then the
 * pop-up is taller on a short screen, the dock too once a question is
 * asked, the empty box is one line during a conversation (and can shrink:
 * it could not), and on a screen 600px tall or less the chip stands under
 * the answer instead of over the box. These cases hold all of that: the
 * chip whole, the box and the line under it inside the frame, and the
 * answer's first lines in view.
 *
 * Read-only: the session, the dialogue and the streamed answer are stand-ins
 * answered here, the chip is never tapped, and nothing but public GETs (with
 * no Authorization header) reaches the server.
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

// The longest shape a counter-question takes: a long company name, the
// insider wording with two amounts.
const COUNTER =
  "Insiders took 7.4% of Argentina Lithium & Energy's last placement, C$325,600 of C$4.4M. How much of their own money is in the thesis?";
const ORDINARY = "How has Argentina Lithium funded itself since 2024?";

const QUESTION = "Is Argentina Lithium the next big thing?";
// Long enough that the list has to scroll in a pop-up on a phone.
const ANSWER = [
  "Socrates cites and does not recommend. What is on file for Argentina Lithium & Energy:",
  "It closed one private placement in the past year, C$4.4M of units at C$0.10, each with a full warrant at C$0.15 for three years.",
  "Its market cap at the last close was C$11.2M, and its latest MD&A puts the cash at the quarter's end under the year's planned drilling.",
  "No resource estimate is on file for any of its projects, so there is no grade or tonnage to compare with its peers.",
].join("\n\n");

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
      const seconds = 4 * 3600;
      return json({
        usage_remaining: {
          messages_today: 1,
          message_limit: 3,
          tokens_today: 0,
          token_limit: 0,
          resets_at: new Date(Date.now() + seconds * 1000).toISOString(),
          resets_in: seconds,
        },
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

/** A member with questions left, looking at a saved dialogue whose last
 *  answer ends on `followUp`. */
async function withDialogue(page: Page, followUp: string) {
  const now = new Date().toISOString();
  await asReader(page, {
    id: 55,
    title: "Is Argentina Lithium undervalued?",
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
        content: "Is Argentina Lithium undervalued?",
        mode: "",
        sources: [],
        follow_up: null,
        tools_called: [],
        created_at: now,
      },
      {
        id: 2,
        role: "assistant",
        content:
          "Socrates cites and does not recommend. The figures on file: a market cap of C$11.2M and one placement closed in the past year.",
        mode: "",
        sources: [],
        follow_up: followUp,
        tools_called: ["company_dossier"],
        created_at: now,
      },
    ],
  });
}

/** The same member, whose next question is answered in the page as a real
 *  stream ending on `followUp`. A stream, not one fulfilled body: an answer
 *  that arrives whole flips "loading" in the same commit as its text, and
 *  the list is then not scrolled the way a reader's is. Nothing is sent. */
async function withStreamedAnswer(page: Page, followUp: string) {
  await asReader(page);
  await page.addInitScript(
    ([answer, next]) => {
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
            for (let i = 0; i < words.length; i += 4) {
              c.enqueue(
                frame({ type: "text", text: words.slice(i, i + 4).join("") }),
              );
              await wait(20);
            }
            const seconds = 4 * 3600;
            c.enqueue(
              frame({
                type: "done",
                follow_up: next,
                sources: [],
                tools_called: ["company_dossier"],
                counted: true,
                dialogue_id: null,
                usage_remaining: {
                  messages_today: 2,
                  message_limit: 3,
                  tokens_today: 0,
                  token_limit: 0,
                  resets_at: new Date(
                    Date.now() + seconds * 1000,
                  ).toISOString(),
                  resets_in: seconds,
                },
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
    [ANSWER, followUp] as const,
  );
}

/** Type the question into the surface's box and send it. */
async function ask(page: Page) {
  const box = page
    .locator('textarea[aria-label="Your question for Socrates"]')
    .last();
  await expect(box).toBeVisible({ timeout: 20_000 });
  await box.fill(QUESTION);
  await box.press("Enter");
}

async function measure(page: Page) {
  // A long one is drawn twice in the pop-up and the dock, over the box and
  // under the answer, and the screen's height shows one of them.
  const chip = page.locator('[data-testid="follow-up-chip"]:visible');
  await expect(chip).toBeVisible({ timeout: 20_000 });
  // The pop-up's code arrives lazily and its layout settles.
  await page.waitForTimeout(700);
  return chip.evaluate((c) => {
    const text = c.querySelectorAll("span")[1] as HTMLElement;
    const box = c.getBoundingClientRect();
    // The composer's block (first in the DOM, drawn last) and the list of
    // messages after it.
    const composer = Array.from(
      document.querySelectorAll(
        'textarea[aria-label="Your question for Socrates"]',
      ),
    ).find((t) => t.getBoundingClientRect().height > 0);
    const block = composer?.closest(".order-last") as HTMLElement;
    const list = block.nextElementSibling as HTMLElement | null;
    const cb = composer?.getBoundingClientRect();
    // What clips the box: the pop-up's or the dock's card when there is
    // one, the window otherwise.
    let clip = { top: 0, bottom: window.innerHeight };
    for (let a = block.parentElement; a; a = a.parentElement) {
      const s = getComputedStyle(a);
      if (/(hidden|auto|scroll|clip)/.test(s.overflowY)) {
        const r = a.getBoundingClientRect();
        clip = {
          top: Math.max(clip.top, r.top),
          bottom: Math.min(clip.bottom, r.bottom),
        };
      }
    }
    // The answer's own words, and how much of their height is in the list's
    // window.
    const lr = list?.getBoundingClientRect();
    const bubbles = list
      ? Array.from(list.querySelectorAll(".animate-slide-in-up"))
      : [];
    const last = bubbles[bubbles.length - 1]?.getBoundingClientRect();
    const answerInView =
      lr && last
        ? Math.max(
            0,
            Math.min(lr.bottom, last.bottom) - Math.max(lr.top, last.top),
          )
        : null;
    return {
      shown: text.innerText,
      // Wider or taller inside than its box: some of the words are cut.
      cutAcross: text.scrollWidth > text.clientWidth + 1,
      cutDown: text.scrollHeight > text.clientHeight + 1,
      lines: Math.round(
        text.getBoundingClientRect().height /
          parseFloat(getComputedStyle(text).lineHeight),
      ),
      left: box.left,
      right: box.right,
      top: box.top,
      bottom: box.bottom,
      height: box.height,
      composerTop: cb?.top ?? null,
      composerBottom: cb?.bottom ?? null,
      underAnswer: !!list?.contains(c),
      blockBottom: block.getBoundingClientRect().bottom,
      listLeft: lr?.left ?? null,
      listRight: lr?.right ?? null,
      answerInView,
      clip,
    };
  });
}

test.describe('the "Next" chip under an answer', () => {
  test("a counter-question is shown whole, with the box still on screen", async ({
    page,
  }, testInfo) => {
    const { width: vw, height: vh } = testInfo.project.use.viewport!;
    await withDialogue(page, COUNTER);
    await visit(page, "/ask-socrates?dialogue=55");
    const m = await measure(page);
    expect(m.shown).toBe(COUNTER);
    expect(m.cutAcross, "no word is cut at the chip's edge").toBe(false);
    expect(m.cutDown, "no line is cut under the chip").toBe(false);
    expect(m.lines, "it wraps on a phone").toBeGreaterThan(1);
    expect(m.left, "chip left edge").toBeGreaterThanOrEqual(-1);
    expect(m.right, "chip right edge").toBeLessThanOrEqual(vw + 1);
    expect(m.top, "chip top is on screen").toBeGreaterThanOrEqual(-1);
    expect(m.height, "a 44px target").toBeGreaterThanOrEqual(44);
    expect(m.composerTop, "the question box is there").not.toBeNull();
    expect(m.composerBottom!, "the box is on screen").toBeLessThanOrEqual(
      vh + 1,
    );
  });

  test("the model's own follow-up keeps its single line", async ({ page }) => {
    await withDialogue(page, ORDINARY);
    await visit(page, "/ask-socrates?dialogue=55");
    const m = await measure(page);
    expect(m.lines).toBe(1);
    expect(m.cutDown).toBe(false);
  });

  // The pop-up and a company's dock, for both kinds of chip.
  type Measured = Awaited<ReturnType<typeof measure>>;
  function checkInFrame(m: Measured, followUp: string, vw: number, vh: number) {
    const long = followUp === COUNTER;
    if (long) {
      expect(m.shown).toBe(COUNTER);
      expect(m.cutAcross, "no word is cut at the chip's edge").toBe(false);
    } else {
      expect(m.lines, "the model's own follow-up keeps one line").toBe(1);
    }
    expect(m.cutDown, "no line is cut under the chip").toBe(false);
    expect(m.height, "the chip is a 40px target").toBeGreaterThanOrEqual(40);
    // Where it stands goes by the screen's height.
    expect(
      m.underAnswer,
      vh <= 600 ? "under the answer on a short screen" : "over the box",
    ).toBe(vh <= 600);
    if (m.underAnswer) {
      expect(m.left, "chip inside the list").toBeGreaterThanOrEqual(
        m.listLeft! - 1,
      );
      expect(m.right, "chip inside the list").toBeLessThanOrEqual(
        m.listRight! + 1,
      );
    } else {
      expect(m.top, "chip inside the frame").toBeGreaterThanOrEqual(
        m.clip.top - 1,
      );
      expect(m.left, "chip left edge").toBeGreaterThanOrEqual(-1);
      expect(m.right, "chip right edge").toBeLessThanOrEqual(vw + 1);
    }
    expect(m.composerTop, "the question box is there").not.toBeNull();
    expect(
      m.composerTop!,
      "the box is inside the frame",
    ).toBeGreaterThanOrEqual(m.clip.top - 1);
    expect(
      m.composerBottom! - m.composerTop!,
      "an empty box is one line during a conversation",
    ).toBeLessThanOrEqual(46);
    expect(
      m.blockBottom,
      "the box and the line under it end inside the frame",
    ).toBeLessThanOrEqual(m.clip.bottom + 1);
    expect(m.blockBottom, "and on screen").toBeLessThanOrEqual(vh + 1);
    // The answer's label, its padding and its first line are 56px.
    expect(
      m.answerInView,
      "the answer's first lines are in view",
    ).toBeGreaterThanOrEqual(60);
  }

  for (const [name, followUp] of [
    ["a counter-question", COUNTER],
    ["the model's own follow-up", ORDINARY],
  ] as const) {
    test(`pop-up, ${name}: the box inside the frame, the answer in view`, async ({
      page,
    }, testInfo) => {
      const { width: vw, height: vh } = testInfo.project.use.viewport!;
      await withStreamedAnswer(page, followUp);
      await visit(page, "/companies");
      await page.keyboard.press("Control+k");
      await expect(page.locator('[role="dialog"]')).toBeVisible({
        timeout: 20_000,
      });
      await ask(page);
      const m = await measure(page);
      if (process.env.SHOW_MEASURES) {
        console.log(
          `MEASURE popup ${followUp.length} ${testInfo.project.name} ${JSON.stringify({ ...m, shown: undefined })}`,
        );
      }
      checkInFrame(m, followUp, vw, vh);
    });

    test(`a company's dock, ${name}: the box inside the frame, the answer in view`, async ({
      page,
    }, testInfo) => {
      const { width: vw, height: vh } = testInfo.project.use.viewport!;
      await withStreamedAnswer(page, followUp);
      await visit(page, "/companies/418-visionary-copper-and-gold-mines-inc");
      await page
        .locator('button[aria-label^="Ask Socrates about"]')
        .first()
        .click();
      await ask(page);
      const m = await measure(page);
      if (process.env.SHOW_MEASURES) {
        console.log(
          `MEASURE dock ${followUp.length} ${testInfo.project.name} ${JSON.stringify({ ...m, shown: undefined })}`,
        );
      }
      checkInFrame(m, followUp, vw, vh);
    });
  }
});
