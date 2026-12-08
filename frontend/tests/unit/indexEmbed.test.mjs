// Run with `node --test tests/unit/indexEmbed.test.mjs` (or `npm run
// test:unit`). lib/indexEmbed.ts is transpiled with the typescript package
// and imported from a data: URL, as capCopy.test.mjs does (it imports
// nothing at run time).
//
// What these hold in place (2026-12-04): the embed picture's chart is drawn
// inside its box with the reconstructed stretch ending where the index went
// live, a window's change is read from the level on or before its first
// day, and the two snippets link back to the index on the full address
// with the embed's own UTM tags.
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
    "lib/indexEmbed.ts must not import anything at run time",
  );
  return import(
    `data:text/javascript;base64,${Buffer.from(out).toString("base64")}`
  );
}

const lib = await load("../../lib/indexEmbed.ts");

// Twelve trading days over three months; live from the seventh.
const VALUES = [
  ["2026-09-28", 700],
  ["2026-09-29", 690],
  ["2026-09-30", 680],
  ["2026-10-01", 670],
  ["2026-10-09", 650],
  ["2026-10-12", 640],
  ["2026-10-13", 620],
  ["2026-10-30", 600],
  ["2026-11-02", 590],
  ["2026-11-26", 560],
  ["2026-12-02", 596],
  ["2026-12-03", 603],
].map(([date, level]) => ({ date, level }));

test("a day is cut from the string, not read through a time zone", () => {
  assert.equal(lib.fmtDayIso("2026-12-03"), "Dec 3, 2026");
  assert.equal(lib.fmtDayIso("2026-03-02"), "Mar 2, 2026");
});

test("a window's change starts at the level on or before its first day", () => {
  // Seven days before Dec 3 is Nov 26: 603 / 560.
  assert.ok(Math.abs(lib.changeOver(VALUES, 7) - (603 / 560 - 1)) < 1e-12);
  // Thirty days before is Nov 3, with no value: the one before it, Nov 2.
  assert.ok(Math.abs(lib.changeOver(VALUES, 30) - (603 / 590 - 1)) < 1e-12);
  assert.equal(lib.changeOver(VALUES, 400), null);
  assert.equal(lib.changeOver([], 7), null);
});

test("the chart stays inside its box and marks the reconstructed stretch", () => {
  const m = lib.chartModel(VALUES, "2026-10-13", 1000, 1100, 290);
  const numbers = m.line.replace(/[ML]/g, " ").trim().split(/\s+/).map(Number);
  const xs = numbers.filter((_, i) => i % 2 === 0);
  const ys = numbers.filter((_, i) => i % 2 === 1);
  assert.equal(xs.length, VALUES.length);
  assert.equal(xs[0], 0);
  assert.equal(xs.at(-1), 1100);
  assert.ok(ys.every((y) => y > 0 && y < 290));
  // The seventh of twelve points: six elevenths of the width.
  assert.equal(m.bandWidth, 600);
  assert.deepEqual(m.last, { x: 1100, y: ys.at(-1) });
  // The base of 1,000 is far above this year's range: no base line.
  assert.equal(m.baseY, null);
  assert.ok(m.area.endsWith("L1100 290 L0 290 Z"));
  // Months that begin inside the series, in order.
  assert.deepEqual(
    m.xTicks.map((t) => t.label),
    ["Oct", "Nov", "Dec"],
  );
  assert.ok(m.yTicks.length >= 2 && m.yTicks.length <= 6);
  assert.ok(m.yTicks.every((t) => t.y >= 0 && t.y <= 290));
});

test("the stretch covers everything, or nothing, when that is the case", () => {
  assert.equal(lib.chartModel(VALUES, null, null, 1100, 290).bandWidth, 1100);
  assert.equal(
    lib.chartModel(VALUES, "2027-01-01", null, 1100, 290).bandWidth,
    1100,
  );
  assert.equal(
    lib.chartModel(VALUES, "2026-01-01", null, 1100, 290).bandWidth,
    0,
  );
  assert.equal(lib.chartModel(VALUES.slice(0, 1), null, null, 1100, 290), null);
  // A base inside the range gets its line.
  assert.ok(lib.chartModel(VALUES, null, 650, 1100, 290).baseY > 0);
});

test("the chart snippet links back on the full address with its tags", () => {
  const html = lib.chartSnippet("jmi-gold", "JMI Gold");
  assert.ok(
    html.startsWith(
      '<a href="https://juniorminingintelligence.com/indexes/jmi-gold?utm_source=embed&amp;utm_medium=referral&amp;utm_campaign=jmi_chart"',
    ),
  );
  assert.ok(
    html.includes(
      'src="https://juniorminingintelligence.com/embed/chart/jmi-gold"',
    ),
  );
  assert.ok(html.includes('width="600" height="315"'));
  assert.ok(!html.includes("jmi.rocks"));
});

test("the badge snippet names the company and escapes its name", () => {
  const html = lib.badgeSnippet(2, 'A&B "Gold" Corp.', "jmi-gold", "JMI Gold");
  assert.ok(
    html.includes('src="https://juniorminingintelligence.com/embed/member/2"'),
  );
  assert.ok(
    html.includes(
      'alt="A&amp;B &quot;Gold&quot; Corp. is a member of the JMI Gold index"',
    ),
  );
  assert.ok(html.includes("utm_campaign=jmi_badge"));
  assert.ok(html.includes('width="240" height="80"'));
});

test("the master index's name is not followed by a second 'index'", () => {
  const html = lib.badgeSnippet(2, "Co", "jmi", "JMI Junior Mining Index");
  assert.ok(
    html.includes('alt="Co is a member of the JMI Junior Mining Index"'),
  );
  assert.equal(lib.indexPhrase("JMI Silver"), "JMI Silver index");
  assert.equal(lib.indexPhrase("Reindex"), "Reindex index");
});

// The "What moved the JMI" card (2026-12-04): signs as the site prints
// them, the window named as a period, names cut to their column, and a
// snippet that links the card's own page.
test("a signed figure rounds first, so a rounded zero has no sign", () => {
  assert.equal(lib.fmtSigned(2.14), "+2.1");
  assert.equal(lib.fmtSigned(-2.16), "−2.2");
  assert.equal(lib.fmtSigned(-0.04), "0.0");
  assert.equal(lib.fmtSigned(0), "0.0");
  assert.equal(lib.fmtSigned(7.504, 2), "+7.50");
});

test("the card names its window and its caption gives no reason", () => {
  assert.equal(
    lib.movedPeriod({ days: 7, to: "2026-12-04" }),
    "past 7 days to Dec 4, 2026",
  );
  assert.equal(
    lib.movedCaption({ label: "JMI", days: 7 }),
    "What moved the junior miners over the past 7 days.",
  );
  assert.equal(
    lib.movedCaption({ label: "JMI Gold", days: 7 }),
    "What moved JMI Gold over the past 7 days.",
  );
});

test("a long name is cut on a word, a short one left alone", () => {
  assert.equal(
    lib.clipName("Aldebaran Resources Inc.", 34),
    "Aldebaran Resources Inc.",
  );
  const cut = lib.clipName(
    "Radisson Mining Resources and Exploration Inc.",
    34,
  );
  assert.ok(cut.length <= 34);
  assert.equal(cut, "Radisson Mining Resources and…");
  // No space near the end: cut inside the word.
  assert.equal(lib.clipName("ABCDEFGHIJ", 7), "ABCDEF…");
});

test("the card snippet links the card's page with its own tags", () => {
  const html = lib.movedSnippet("jmi", 'JMI "Junior" Mining Index');
  assert.ok(
    html.startsWith(
      '<a href="https://juniorminingintelligence.com/indexes/jmi/moved?utm_source=embed&amp;utm_medium=referral&amp;utm_campaign=jmi_moved"',
    ),
  );
  assert.ok(
    html.includes('src="https://juniorminingintelligence.com/embed/moved/jmi"'),
  );
  assert.ok(
    html.includes("JMI &quot;Junior&quot; Mining Index: what moved it"),
  );
  assert.ok(html.includes('width="600" height="315"'));
  assert.equal(
    lib.movedPageUrl("jmi-gold"),
    "https://juniorminingintelligence.com/indexes/jmi-gold/moved",
  );
  assert.equal(
    lib.movedImageUrl("jmi-gold"),
    "https://juniorminingintelligence.com/embed/moved/jmi-gold",
  );
});
