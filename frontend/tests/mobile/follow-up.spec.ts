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
 * Read-only: the session and the dialogue are stand-ins answered here, the
 * chip is never tapped, and nothing but public GETs (with no Authorization
 * header) reaches the server.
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

/** A member with questions left, looking at a saved dialogue whose last
 *  answer ends on `followUp`. */
async function withDialogue(page: Page, followUp: string) {
  await page.addInitScript((user) => {
    localStorage.setItem("accessToken", "test-token");
    localStorage.setItem("refreshToken", "test-refresh");
    localStorage.setItem("user", JSON.stringify(user));
  }, READER);
  const now = new Date().toISOString();
  const dialogue = {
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
  };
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
    if (url.includes("/socrates/dialogues/55/")) return json(dialogue);
    if (/\/socrates\/dialogues\/(\?|$)/.test(url)) {
      return json({ results: [{ ...dialogue, turns: undefined }] });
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

async function measure(page: Page) {
  const chip = page.locator('[data-testid="follow-up-chip"]');
  await expect(chip).toBeVisible({ timeout: 20_000 });
  await page.waitForTimeout(400);
  return chip.evaluate((c) => {
    const text = c.querySelectorAll("span")[1] as HTMLElement;
    const box = c.getBoundingClientRect();
    const composer = document.querySelector(
      'textarea[aria-label="Your question for Socrates"]',
    );
    const cb = composer?.getBoundingClientRect();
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
});
