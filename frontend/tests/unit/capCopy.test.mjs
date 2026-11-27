// Run with `npm run test:unit`. lib/capCopy.ts is transpiled with the
// typescript package and imported from a data: URL, as chipAsk.test.mjs
// does (it imports nothing).
//
// The reader with no question left today. What these hold in place: a page
// that says a question is left when none is sends the reader into a refusal
// (3 of the last 7 cap days before 2026-11-27), one that says none is left
// after the day has turned locks them out, and "after midnight" told to a
// reader at 00:37 sent them back six hours later to be refused.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

const source = readFileSync(
  new URL("../../lib/capCopy.ts", import.meta.url),
  "utf8",
);
const transpiled = ts.transpileModule(source, {
  compilerOptions: {
    module: ts.ModuleKind.ESNext,
    target: ts.ScriptTarget.ES2022,
    removeComments: true,
  },
}).outputText;
assert.equal(
  [...transpiled.matchAll(/\bfrom\s+["']([^"']+)["']/g)].length,
  0,
  "lib/capCopy.ts now imports something; stub it in this test",
);
const {
  KEPT_TTL_MS,
  atCap,
  capHeadline,
  companyOfAnswer,
  countdown,
  keptIsLive,
  questionsLeft,
  quotaFromServer,
  reminderLine,
  replacesKept,
  resetLine,
} = await import(
  `data:text/javascript;base64,${Buffer.from(transpiled).toString("base64")}`
);

const MIDNIGHT = Date.parse("2026-11-28T00:00:00-05:00");
const H = 3_600_000;
const MIN = 60_000;

// ------------------------------------------------------------------ the count

test("the server's count becomes a quota with the reset instant", () => {
  const now = MIDNIGHT - 4 * H;
  assert.deepEqual(
    quotaFromServer(
      {
        messages_today: 3,
        message_limit: 3,
        resets_at: "2026-11-28T00:00:00-05:00",
        resets_in: 4 * 3600,
      },
      now,
    ),
    {
      messagesToday: 3,
      messageLimit: 3,
      resetsAt: MIDNIGHT,
      resetsClock: MIDNIGHT,
    },
  );
});

test("a server that sends only the timestamp is read by it", () => {
  const q = quotaFromServer(
    {
      messages_today: 3,
      message_limit: 3,
      resets_at: "2026-11-28T00:00:00-05:00",
    },
    MIDNIGHT - H,
  );
  assert.equal(q.resetsAt, MIDNIGHT);
  assert.equal(q.resetsClock, MIDNIGHT);
});

test("a device whose clock is a day ahead still holds the cap", () => {
  // The server refused a question four hours before Toronto's midnight. On
  // this device it is already tomorrow afternoon: read by the timestamp
  // alone the day would have "turned", the box would open, and the next
  // question would be refused again, with nothing said.
  const deviceNow = MIDNIGHT + 14 * H;
  const q = quotaFromServer(
    {
      messages_today: 3,
      message_limit: 3,
      resets_at: "2026-11-28T00:00:00-05:00",
      resets_in: 4 * 3600,
    },
    deviceNow,
  );
  assert.equal(atCap(q, deviceNow), true);
  assert.equal(q.resetsAt, deviceNow + 4 * H);
  // It unlocks four hours on by its own clock, when the server's day turns.
  assert.equal(atCap(q, deviceNow + 4 * H), false);
  // And what time that is where the reader is comes from the true instant.
  assert.equal(q.resetsClock, MIDNIGHT);
});

test("a device whose clock is behind is not held past the reset", () => {
  const deviceNow = MIDNIGHT - 30 * H;
  const q = quotaFromServer(
    {
      messages_today: 3,
      message_limit: 3,
      resets_at: "2026-11-28T00:00:00-05:00",
      resets_in: 600,
    },
    deviceNow,
  );
  assert.equal(atCap(q, deviceNow + 9 * MIN), true);
  assert.equal(atCap(q, deviceNow + 10 * MIN), false);
});

test("a server that sends no reset time, or a bad one, gives none", () => {
  assert.equal(
    quotaFromServer({ messages_today: 1, message_limit: 3 }, MIDNIGHT).resetsAt,
    null,
  );
  const bad = quotaFromServer(
    { messages_today: 1, message_limit: 3, resets_at: "soon", resets_in: -5 },
    MIDNIGHT,
  );
  assert.equal(bad.resetsAt, null);
  assert.equal(bad.resetsClock, null);
});

test("no count is no quota", () => {
  assert.equal(quotaFromServer(null, MIDNIGHT), null);
  assert.equal(quotaFromServer(undefined, MIDNIGHT), null);
  assert.equal(quotaFromServer({}, MIDNIGHT), null);
});

test("three of three is the cap; two of three is not", () => {
  const now = MIDNIGHT - 4 * H;
  assert.equal(
    atCap({ messagesToday: 3, messageLimit: 3, resetsAt: MIDNIGHT }, now),
    true,
  );
  assert.equal(
    atCap({ messagesToday: 2, messageLimit: 3, resetsAt: MIDNIGHT }, now),
    false,
  );
});

test("no daily limit is never the cap", () => {
  assert.equal(
    atCap({ messagesToday: 40, messageLimit: 0, resetsAt: MIDNIGHT }, 0),
    false,
  );
});

test("nothing known is not the cap: the box stays open", () => {
  assert.equal(atCap(null, 0), false);
  assert.equal(atCap(undefined, 0), false);
});

test("past the reset the count is yesterday's: an open tab unlocks", () => {
  const q = { messagesToday: 3, messageLimit: 3, resetsAt: MIDNIGHT };
  assert.equal(atCap(q, MIDNIGHT - 1), true);
  assert.equal(atCap(q, MIDNIGHT), false);
  assert.equal(atCap(q, MIDNIGHT + H), false);
});

test("at the cap with no reset time it stays the cap", () => {
  assert.equal(
    atCap({ messagesToday: 3, messageLimit: 3, resetsAt: null }, MIDNIGHT + H),
    true,
  );
});

test("questions left", () => {
  const now = MIDNIGHT - H;
  assert.equal(
    questionsLeft(
      { messagesToday: 1, messageLimit: 3, resetsAt: MIDNIGHT },
      now,
    ),
    2,
  );
  assert.equal(
    questionsLeft(
      { messagesToday: 5, messageLimit: 3, resetsAt: MIDNIGHT },
      now,
    ),
    0,
  );
  assert.equal(
    questionsLeft(
      { messagesToday: 3, messageLimit: 3, resetsAt: MIDNIGHT },
      MIDNIGHT + 1,
    ),
    3,
  );
  assert.equal(
    questionsLeft({ messagesToday: 9, messageLimit: 0, resetsAt: null }, now),
    null,
  );
  assert.equal(questionsLeft(null, now), null);
});

// ------------------------------------------------------------------ the words

test("the headline names the limit in words", () => {
  assert.equal(capHeadline(3), "That is your three for today.");
  assert.equal(capHeadline(5), "That is your five for today.");
  assert.equal(capHeadline(1), "That is your question for today.");
  assert.equal(capHeadline(25), "That is your 25 for today.");
});

test("the countdown is in hours and minutes, never zero", () => {
  assert.equal(countdown(4 * H + 20 * MIN), "in 4 h 20 min");
  assert.equal(countdown(4 * H), "in 4 h");
  assert.equal(countdown(20 * MIN), "in 20 min");
  assert.equal(countdown(59 * MIN + 1), "in 1 h");
  assert.equal(countdown(30_000), "in 1 min");
  assert.equal(countdown(0), "in 1 min");
});

test("a reader outside Toronto's time gets their own clock", () => {
  assert.equal(
    resetLine(3, MIDNIGHT, MIDNIGHT - (4 * H + 20 * MIN), "9:00 PM"),
    "Three more at midnight Toronto time: 9:00 PM where you are, in 4 h 20 min.",
  );
});

test("a reader on Toronto's time is told midnight", () => {
  assert.equal(
    resetLine(3, MIDNIGHT, MIDNIGHT - 2 * H, null),
    "Three more at midnight, in 2 h.",
  );
});

test("the reader who capped at 00:37 is told how far away it is", () => {
  const at = Date.parse("2026-11-26T00:37:00-05:00");
  const next = Date.parse("2026-11-27T00:00:00-05:00");
  assert.equal(
    resetLine(3, next, at, null),
    "Three more at midnight, in 23 h 23 min.",
  );
});

test("with no reset time it names Toronto and promises nothing", () => {
  assert.equal(
    resetLine(3, null, MIDNIGHT, null),
    "Three more after midnight, Toronto time.",
  );
  assert.equal(
    resetLine(3, MIDNIGHT, MIDNIGHT + 5, "9:00 PM"),
    "Three more after midnight, Toronto time.",
  );
});

test("one question a day reads in the singular", () => {
  assert.equal(
    resetLine(1, MIDNIGHT, MIDNIGHT - H, null),
    "One more at midnight, in 1 h.",
  );
});

// ------------------------------------------------------------- kept question

const kept = (more = {}) => ({
  question: "Who was the lead agent on it?",
  source: "next",
  userId: 9,
  savedAt: MIDNIGHT,
  ...more,
});

test("a kept question lives three days and only for its account", () => {
  assert.equal(keptIsLive(kept(), MIDNIGHT + H, 9), true);
  assert.equal(keptIsLive(kept(), MIDNIGHT + KEPT_TTL_MS + 1, 9), false);
  assert.equal(keptIsLive(kept(), MIDNIGHT + H, 10), false);
});

test("whose it is can be left for later", () => {
  assert.equal(keptIsLive(kept(), MIDNIGHT + H, null), true);
  assert.equal(keptIsLive(kept({ userId: null }), MIDNIGHT + H, 9), true);
});

test("nothing, a blank or a broken record is not kept", () => {
  assert.equal(keptIsLive(null, MIDNIGHT, 9), false);
  assert.equal(keptIsLive(kept({ question: "  " }), MIDNIGHT, 9), false);
  assert.equal(keptIsLive(kept({ savedAt: "yesterday" }), MIDNIGHT, 9), false);
  assert.equal(
    keptIsLive({ source: "typed", savedAt: MIDNIGHT }, MIDNIGHT, 9),
    false,
  );
});

test("the reader's own words replace whatever is kept", () => {
  const typed = kept({ source: "typed", question: "What is its cash?" });
  assert.equal(replacesKept(null, typed), true);
  assert.equal(replacesKept(kept(), typed), true);
  assert.equal(replacesKept(kept({ source: "typed" }), typed), true);
});

test("Socrates' proposal never replaces the reader's own words", () => {
  const next = kept({ question: "And its insiders?" });
  assert.equal(replacesKept(kept({ source: "typed" }), next), false);
  assert.equal(replacesKept(kept(), next), true);
  assert.equal(replacesKept(null, next), true);
});

test("a blank is never kept", () => {
  assert.equal(replacesKept(null, kept({ question: "   " })), false);
});

// ------------------------------------------------------------------ reminder

test("the reminder names its weekday, read as a plain date", () => {
  assert.equal(
    reminderLine("2026-11-28"),
    "One email on Saturday morning, at 7:30 Toronto time.",
  );
  assert.equal(
    reminderLine("2026-11-30"),
    "One email on Monday morning, at 7:30 Toronto time.",
  );
});

test("a reminder with no readable day still says what comes", () => {
  assert.equal(reminderLine(null), "One email when your questions are back.");
  assert.equal(
    reminderLine("tomorrow"),
    "One email when your questions are back.",
  );
});

// --------------------------------------------------------------------- watch

const company = (id, title, more = {}) => ({
  kind: "company",
  title,
  url: `/companies/${id}-slug`,
  ...more,
});

test("the conversation's own company comes first", () => {
  assert.deepEqual(
    companyOfAnswer([company(38, "New Found Gold Corp.")], {
      companyId: 7,
      companyName: "Aston Bay Holdings",
    }),
    { id: 7, name: "Aston Bay Holdings" },
  );
});

test("a dossier's Watch row names the company", () => {
  assert.deepEqual(
    companyOfAnswer([
      company(38, "New Found Gold Corp."),
      company(12, "Aston Bay Holdings"),
      {
        kind: "action",
        action: "watch",
        company_id: 38,
        title: "New Found Gold Corp.",
        url: null,
      },
    ]),
    { id: 38, name: "New Found Gold Corp." },
  );
});

test("one linked company is the answer's company", () => {
  assert.deepEqual(
    companyOfAnswer([
      { kind: "release", title: "Drill results", url: "https://x.test/r" },
      company(38, "New Found Gold Corp."),
      company(38, "New Found Gold Corp."),
    ]),
    { id: 38, name: "New Found Gold Corp." },
  );
});

test("an answer about several companies has no Watch button", () => {
  assert.equal(
    companyOfAnswer([
      company(38, "New Found Gold Corp."),
      company(12, "Aston Bay"),
    ]),
    null,
  );
});

test("an answer that links none has no Watch button", () => {
  assert.equal(companyOfAnswer([]), null);
  assert.equal(companyOfAnswer(null), null);
  assert.equal(
    companyOfAnswer([
      { kind: "company", title: "Acme", url: "https://acme.test" },
    ]),
    null,
  );
});

test("a person's row links a company but does not name it", () => {
  // "Name, Title" over the company's address: the id is known, the name not.
  assert.equal(companyOfAnswer([company(38, "Jane Doe, Director")]), null);
  assert.deepEqual(
    companyOfAnswer([
      company(38, "Jane Doe, Director"),
      company(38, "New Found Gold Corp."),
    ]),
    { id: 38, name: "New Found Gold Corp." },
  );
});

test("a company id is read whole, not as a prefix", () => {
  assert.deepEqual(
    companyOfAnswer([
      { kind: "company", title: "Acme", url: "/companies/380" },
      { kind: "company", title: "Acme", url: "/companies/380?tab=news" },
    ]),
    { id: 380, name: "Acme" },
  );
});
