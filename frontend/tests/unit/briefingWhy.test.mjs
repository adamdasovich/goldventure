// Run with `npm run test:unit`. lib/briefingWhy.ts and lib/capCopy.ts are
// transpiled with the typescript package and imported from data: URLs, as
// capCopy.test.mjs does (neither imports anything at run time).
//
// What these hold in place (2026-12-02): the briefing card's line pairs a
// move with the release in its window and never claims cause, says so when
// a move came with nothing on file, and stays quiet for a small move; and
// "Watch these N" under an answer offers only the companies it names.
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
    `${rel} now imports something; stub it in this test`,
  );
  return import(
    `data:text/javascript;base64,${Buffer.from(out).toString("base64")}`
  );
}

const { whyLine, WHY_MOVE_PCT } = await load("../../lib/briefingWhy.ts");
const { companiesOfAnswer, WATCH_MANY_MAX } = await load(
  "../../lib/capCopy.ts",
);

const card = (over = {}) => ({
  price: { change_pct: 12.34 },
  news: [],
  financings: [],
  documents: [],
  insider: { items: [] },
  ...over,
});

test("a move under the bar says nothing", () => {
  assert.equal(
    whyLine(card({ price: { change_pct: WHY_MOVE_PCT - 0.1 } }), 7),
    null,
  );
  assert.equal(whyLine(card({ price: null }), 7), null);
  assert.equal(whyLine(card({ price: { change_pct: null } }), 7), null);
});

test("a move beside a release names the release and its day, not a cause", () => {
  const line = whyLine(
    card({
      news: [
        { type: "Corporate Update", date: "2026-11-26", is_material: false },
        { type: "Drill Results", date: "2026-11-28", is_material: true },
      ],
    }),
    7,
  );
  assert.equal(
    line,
    "Up 12.3% over 7 days, a window that includes its drill results release of Nov 28.",
  );
  assert.doesNotMatch(line, /because|after|on the back of/);
});

test("the day of a date-only release is its own day in any time zone", () => {
  const line = whyLine(
    card({ news: [{ type: "News", date: "2026-12-01", is_material: false }] }),
    7,
  );
  assert.match(line, /Dec 1\.$/);
});

test("a move with nothing on file says so", () => {
  assert.equal(
    whyLine(card({ price: { change_pct: -8 } }), 7),
    "Down 8.0% over 7 days with no release, financing or filing on file in that time.",
  );
});

test("a financing in the window is named when there is no release", () => {
  assert.match(whyLine(card({ financings: [{}] }), 7), /financing announced/);
});

test("an insider trade or a document alone gives no line", () => {
  assert.equal(whyLine(card({ documents: [{}] }), 7), null);
  assert.equal(whyLine(card({ insider: { items: [{}] } }), 7), null);
});

const company = (id, title) => ({
  kind: "company",
  title,
  url: `/companies/${id}-x`,
});

test("Watch these N: companies the answer names, in order, without repeats", () => {
  assert.deepEqual(
    companiesOfAnswer([
      company(3, "Three Corp."),
      { kind: "release", title: "A release", url: "/companies/9/news" },
      company(1, "One Corp."),
      company(3, "Three Corp."),
      // A person's row links a company without naming it.
      company(7, "Jane Doe, Director"),
    ]),
    [
      { id: 3, name: "Three Corp." },
      { id: 1, name: "One Corp." },
    ],
  );
});

test("Watch these N: one company is the single Watch, not a list", () => {
  assert.deepEqual(companiesOfAnswer([company(3, "Three Corp.")]), []);
  assert.deepEqual(companiesOfAnswer(null), []);
});

test("Watch these N: at most WATCH_MANY_MAX", () => {
  const rows = Array.from({ length: WATCH_MANY_MAX + 4 }, (_, i) =>
    company(i + 1, `Co ${i + 1}`),
  );
  assert.equal(companiesOfAnswer(rows).length, WATCH_MANY_MAX);
});
