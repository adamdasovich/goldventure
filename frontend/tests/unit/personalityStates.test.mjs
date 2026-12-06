// Run with `node --test tests/unit/personalityStates.test.mjs` (or `npm run
// test:unit`). lib/socrates.ts and lib/emptyStates.ts are transpiled with
// the typescript package and imported from data: URLs, as
// indexEmbed.test.mjs does (neither imports anything at run time).
//
// What these hold in place (2026-12-04, the personality layer's error and
// empty states): an error message says "did not count" only on the
// server's word and only to a reader with a cap, the billing pause gets no
// retry advice, and an empty state's dated sentence is left out when its
// date is not known.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

async function load(rel) {
  const source = readFileSync(new URL(rel, import.meta.url), "utf8");
  const out = ts.transpileModule(source, {
    compilerOptions: {
      module: ts.ModuleKind.ESNext,
      target: ts.ScriptTarget.ES2022,
      removeComments: true,
    },
  }).outputText;
  assert.equal(
    [...out.matchAll(/\bfrom\s+["']([^"']+)["']/g)].length,
    0,
    `${rel} must not import anything at run time`,
  );
  return import(
    `data:text/javascript;base64,${Buffer.from(out).toString("base64")}`
  );
}

const socrates = await load("../../lib/socrates.ts");
const empty = await load("../../lib/emptyStates.ts");

test("an error says 'did not count' only when the server said so", () => {
  // Nothing known (a dropped connection, an older server): the plain hint.
  assert.equal(
    socrates.errorLine({ limit: 3 }),
    "Socrates has been handed the hemlock. Try again in a moment.",
  );
  assert.equal(
    socrates.errorLine({ counted: true, limit: 3 }),
    "Socrates has been handed the hemlock. Try again in a moment.",
  );
  // The server gave the question back.
  assert.equal(
    socrates.errorLine({ counted: false, limit: 3 }),
    "Socrates has been handed the hemlock. This one did not count against your three; ask again in a minute.",
  );
  // After the tools ran: he had the material and no answer.
  assert.equal(
    socrates.errorLine({ counted: false, afterTools: true, limit: 3 }),
    "Socrates lost his train of thought. This one did not count against your three; ask again in a minute.",
  );
});

test("a reader with no cap is told nothing about a count", () => {
  assert.equal(
    socrates.errorLine({ counted: false, afterTools: true, limit: 0 }),
    "Socrates lost his train of thought. Ask again in a minute.",
  );
  assert.equal(socrates.notCountedClause(0), "");
  assert.equal(socrates.notCountedClause(999), "");
  assert.equal(
    socrates.notCountedClause(5),
    "This one did not count against your five",
  );
  assert.equal(
    socrates.notCountedClause(25),
    "This one did not count against your 25",
  );
});

test("the billing pause gets no retry advice", () => {
  assert.equal(
    socrates.errorLine({ paused: true, limit: 3 }),
    "Socrates has been handed the hemlock.",
  );
  assert.equal(
    socrates.errorLine({ paused: true, counted: false, limit: 3 }),
    "Socrates has been handed the hemlock. This one did not count against your three.",
  );
  assert.equal(
    socrates.errorLine({ paused: true, counted: false, limit: 0 }),
    "Socrates has been handed the hemlock.",
  );
});

test("an unwritten answer's note, under the answer", () => {
  assert.equal(
    socrates.notCountedNote(false, 3),
    "This one did not count against your three.",
  );
  assert.equal(socrates.notCountedNote(undefined, 3), "");
  assert.equal(socrates.notCountedNote(true, 3), "");
  assert.equal(socrates.notCountedNote(false, 0), "");
});

test("the insider line is said only where it is known", () => {
  const base = { covered: true, locked: false, buys: 0, placements: 0 };
  assert.equal(empty.insidersNoPurchases(base), true);
  // A placement taken up by an insider is a purchase too.
  assert.equal(empty.insidersNoPurchases({ ...base, placements: 1 }), false);
  assert.equal(empty.insidersNoPurchases({ ...base, buys: 2 }), false);
  // So is a purchase from another holder (2026-12-06).
  assert.equal(
    empty.insidersNoPurchases({ ...base, privatePurchases: 1 }),
    false,
  );
  assert.equal(
    empty.insidersNoPurchases({ ...base, privatePurchases: 0 }),
    true,
  );
  // Not collected, or the 90-day window cut below Prospector: not known.
  assert.equal(empty.insidersNoPurchases({ ...base, covered: false }), false);
  assert.equal(empty.insidersNoPurchases({ ...base, locked: true }), false);
  assert.equal(empty.insidersNoPurchases({ ...base, buys: undefined }), false);
  assert.equal(empty.insidersNoPurchases({ ...base, buys: null }), false);
  assert.ok(
    empty.INSIDERS_NO_PURCHASES.endsWith(
      "An absence of filings is a fact; what it means is not.",
    ),
  );
});

test("a quiet news tab names the next MD&A only with a date", () => {
  assert.equal(empty.newsQuietLine({ quietDays: null }), null);
  assert.equal(empty.newsQuietLine({ quietDays: undefined }), null);
  assert.equal(
    empty.newsQuietLine({ quietDays: 90 }),
    "No releases on file in the past 90 days.",
  );
  assert.equal(
    empty.newsQuietLine({ quietDays: 90, nextMdaDue: "2027-04-30" }),
    "No releases on file in the past 90 days. The next MD&A is due by April 30, 2027.",
  );
});

test("no financings: since where the releases on file begin", () => {
  assert.equal(
    empty.financingsNoneLine("2024-03-14"),
    "No financings on file since March 14, 2024. The cash flow statement will say how the bills were paid.",
  );
  assert.equal(
    empty.financingsNoneLine(null),
    "No financings on file. The cash flow statement will say how the bills were paid.",
  );
});

test("after the bell: the day the figures are from", () => {
  assert.equal(
    empty.closesPendingLine("2026-12-03"),
    "Today's closes are not in yet. Figures below are from December 3's close; the price fetch runs at 4:30 p.m. Toronto time.",
  );
});

test("a day is cut from the string, not read through a time zone", () => {
  assert.equal(empty.longDay("2027-01-01"), "January 1, 2027");
  assert.equal(empty.longDay("2026-12-31"), "December 31, 2026");
});

test("the fixed lines", () => {
  assert.equal(
    empty.WATCHLIST_EMPTY,
    "Your watchlist is empty. Socrates admires the restraint.",
  );
  assert.equal(
    empty.FORUM_EMPTY,
    "No posts yet. The filings have been less shy.",
  );
  assert.equal(
    empty.WARRANTS_NONE,
    "No live warrants on file. One less thing to count.",
  );
});
