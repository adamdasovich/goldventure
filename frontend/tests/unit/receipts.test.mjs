// Run with `npm run test:unit`. lib/receipts.ts is transpiled with the
// typescript package and imported from a data: URL, as capCopy.test.mjs
// does (it imports nothing).
//
// "Show me the receipts": the numbered markers in a Socrates answer. The
// server gives each marker's place as a character offset in the answer's
// text; here it is set into the markdown just before it is drawn. What
// these hold in place: a marker never breaks the markdown around it (a
// table row that no longer ends on its pipe falls out of its table, a link
// with a marker in its address is no link), and an offset that does not
// belong to the text is left out instead of landing somewhere.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

const source = readFileSync(
  new URL("../../lib/receipts.ts", import.meta.url),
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
  "lib/receipts.ts now imports something; stub it in this test",
);
const {
  withMarkers,
  splitMarkers,
  stripMarkers,
  markersIn,
  hasMarkers,
  safePlace,
  refDetails,
  RECEIPTS_LABEL,
} = await import(
  "data:text/javascript;base64," + Buffer.from(transpiled).toString("base64")
);

const ref = { kind: "passage", title: "A release" };
const receipt = (n, at) => ({ n, start: 0, at, refs: [ref] });
/** The marked text with each marker written as [n], to read in a test. */
const shown = (text, receipts) =>
  splitMarkers(withMarkers(text, receipts))
    .map((p) => (typeof p === "number" ? `[${p}]` : p))
    .join("");

test("the label is the doc's pick", () => {
  assert.equal(RECEIPTS_LABEL, "Show me the receipts");
});

test("a marker stands at its offset, the lowest number first", () => {
  const text = "It grades 1.02% Cu. Testing starts in 2027.";
  const at = text.indexOf(" Cu.") + 4;
  assert.equal(
    shown(text, [receipt(2, text.length), receipt(1, at)]),
    "It grades 1.02% Cu.[1] Testing starts in 2027.[2]",
  );
  // Two at one place keep their order.
  assert.equal(
    shown(text, [receipt(2, at), receipt(1, at)]),
    "It grades 1.02% Cu.[1][2] Testing starts in 2027.",
  );
  assert.deepEqual(markersIn(withMarkers(text, [receipt(1, at)])), [1]);
});

test("the text is untouched without receipts", () => {
  const text = "No figure here.";
  for (const none of [undefined, null, []]) {
    assert.equal(withMarkers(text, none), text);
  }
  assert.equal(hasMarkers(text), false);
  assert.equal(withMarkers("", [receipt(1, 3)]), "");
});

test("an offset outside the text, or a receipt with nothing behind it, is left out", () => {
  const text = "Short answer.";
  assert.equal(
    withMarkers(text, [
      receipt(1, 0),
      receipt(2, 400),
      receipt(3, -5),
      { n: 4, start: 0, at: 5, refs: [] },
      { n: 5, start: 0, at: 5.5, refs: [ref] },
    ]),
    text,
  );
});

test("a marker after a table row's last pipe moves into its last cell", () => {
  const text =
    "| Announced | Shares |\n|---|---|\n| Feb 23 | 33,333,333 |\n| Oct 28 | 8,571,428 |";
  const endOfRow = text.indexOf("33,333,333 |") + "33,333,333 |".length;
  const marked = shown(text, [receipt(1, endOfRow), receipt(2, text.length)]);
  assert.equal(
    marked,
    "| Announced | Shares |\n|---|---|\n| Feb 23 | 33,333,333[1] |\n| Oct 28 | 8,571,428[2] |",
  );
  // Every row still ends on its pipe.
  for (const line of withMarkers(text, [receipt(1, endOfRow)]).split("\n")) {
    assert.match(line, /\|\s*$/);
  }
  // Inside a cell it stays where it was asked for.
  const inCell = text.indexOf("Feb 23") + 6;
  assert.ok(shown(text, [receipt(1, inCell)]).includes("| Feb 23[1] |"));
});

test("a marker inside a link or a code span moves to its end", () => {
  const text =
    "See [the guide](/guides/gold-grade-explained) and `cutoff_grade` too.";
  const inAddress = text.indexOf("/guides") + 4;
  const inLabel = text.indexOf("the guide") + 3;
  const inCode = text.indexOf("cutoff") + 3;
  assert.equal(
    shown(text, [receipt(1, inAddress)]),
    "See [the guide](/guides/gold-grade-explained)[1] and `cutoff_grade` too.",
  );
  assert.equal(
    shown(text, [receipt(1, inLabel)]),
    "See [the guide](/guides/gold-grade-explained)[1] and `cutoff_grade` too.",
  );
  assert.equal(
    shown(text, [receipt(1, inCode)]),
    "See [the guide](/guides/gold-grade-explained) and `cutoff_grade`[1] too.",
  );
});

test("a marker never splits a pair of asterisks", () => {
  const text = "It raised **C$16 million** in two rounds.";
  const between = text.indexOf("million*") + "million*".length;
  assert.equal(
    shown(text, [receipt(1, between)]),
    "It raised **C$16 million**[1] in two rounds.",
  );
  assert.equal(safePlace(text, between), between + 1);
});

test("stripMarkers gives the text back", () => {
  const text = "A **bold** claim and a second one.";
  const marked = withMarkers(text, [receipt(1, 16), receipt(2, text.length)]);
  assert.notEqual(marked, text);
  assert.equal(hasMarkers(marked), true);
  assert.equal(stripMarkers(marked), text);
  assert.equal(stripMarkers(text), text);
});

test("a reference's details read date, page, section", () => {
  assert.equal(
    refDetails({
      kind: "passage",
      date: "2026-11-25",
      page: 41,
      section: "Mineral Resources",
    }),
    "November 25, 2026 · page 41 · Mineral Resources",
  );
  assert.equal(
    refDetails({ kind: "record", date: "2026-02-23" }),
    "February 23, 2026",
  );
  assert.equal(
    refDetails({ kind: "computed", section: "Shares issued" }),
    "Shares issued",
  );
  assert.equal(
    refDetails({ kind: "document", date: "November 2026" }),
    "November 2026",
  );
  assert.equal(refDetails({ kind: "record" }), "");
});
