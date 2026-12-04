// Run with `node --test tests/unit/dilutionReceipt.test.mjs` (or `npm run
// test:unit`). lib/dilutionReceipt.ts is transpiled with the typescript
// package and imported from a data: URL, as indexEmbed.test.mjs does (it
// imports nothing at run time).
//
// What these hold in place (2026-12-04): the tall receipt's height is known
// from its line count before it is drawn (the image route gives each row
// the same fixed height), a response with a `reason` draws nothing, and the
// addresses a share and an embed carry are the receipt's own page on the
// full address with its own UTM tags.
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
    "lib/dilutionReceipt.ts must not import anything at run time",
  );
  return import(
    `data:text/javascript;base64,${Buffer.from(out).toString("base64")}`
  );
}

const lib = await load("../../lib/dilutionReceipt.ts");

const line = (kind = "round") => ({
  kind,
  date: "2026-09-04",
  date_text: "2026-09-04",
  label: "Units, 1 wt",
});
const receipt = (lines, notes) => ({
  company: { id: 227, name: "Strike Point Gold" },
  lines: Array.from({ length: lines }, () => line()),
  totals_lines: Array.from({ length: 5 }, (_, i) => ({
    label: `T${i}`,
    value: "1",
    note: "",
  })),
  notes: Array.from({ length: notes }, (_, i) => `note ${i}`),
});

test("the tall receipt's height follows its lines and notes", () => {
  const R = lib.RECEIPT_ROWS;
  const fixed =
    R.padTop +
    R.head +
    4 * R.rule +
    R.columns +
    5 * R.total +
    R.foot +
    R.padBottom;
  assert.equal(lib.receiptHeight(receipt(1, 0)), fixed + R.line);
  assert.equal(
    lib.receiptHeight(receipt(7, 2)),
    fixed + 7 * R.line + 2 * R.note,
  );
  // Each more line or note adds exactly its row.
  assert.equal(
    lib.receiptHeight(receipt(8, 2)) - lib.receiptHeight(receipt(7, 2)),
    R.line,
  );
  assert.equal(
    lib.receiptHeight(receipt(7, 3)) - lib.receiptHeight(receipt(7, 2)),
    R.note,
  );
});

test("a response with a reason, or with nothing to print, is no receipt", () => {
  assert.equal(lib.hasReceipt(receipt(3, 0)), true);
  assert.equal(
    lib.hasReceipt({ ...receipt(3, 0), reason: "held_rounds_exceed_count" }),
    false,
  );
  assert.equal(lib.hasReceipt({ company: {}, reason: "no_rounds" }), false);
  assert.equal(lib.hasReceipt(receipt(0, 0)), false);
  assert.equal(lib.hasReceipt(null), false);
});

test("the picture's two shapes and the day in its address", () => {
  assert.equal(lib.receiptImagePath(227), "/embed/receipt/227");
  assert.equal(
    lib.receiptImagePath(227, { printed: "2026-12-04" }),
    "/embed/receipt/227?d=2026-12-04",
  );
  assert.equal(
    lib.receiptImagePath(227, { wide: true, printed: "2026-12-04" }),
    "/embed/receipt/227?shape=wide&d=2026-12-04",
  );
});

test("a share and an embed carry the receipt's own page", () => {
  assert.equal(
    lib.receiptPageUrl(227),
    "https://juniorminingintelligence.com/investor-tools/dilution-tracker/receipt/227",
  );
  const html = lib.receiptSnippet(227, 'Strike "Point" & Gold', 1282);
  assert.ok(
    html.startsWith(
      '<a href="https://juniorminingintelligence.com/investor-tools/dilution-tracker/receipt/227?utm_source=embed&amp;utm_medium=referral&amp;utm_campaign=receipt"',
    ),
  );
  assert.ok(
    html.includes(
      'src="https://juniorminingintelligence.com/embed/receipt/227"',
    ),
  );
  // Shown at half its drawn size, and the name cannot close the attribute.
  assert.ok(html.includes('width="600" height="641"'));
  assert.ok(html.includes("Strike &quot;Point&quot; &amp; Gold"));
});

test("a long name is cut on a word, with an ellipsis", () => {
  assert.equal(lib.clipText("Strike Point Gold", 44), "Strike Point Gold");
  assert.equal(
    lib.clipText(
      "WESTERN EXPLORATION AND DEVELOPMENT HOLDINGS CORPORATION",
      44,
    ),
    "WESTERN EXPLORATION AND DEVELOPMENT…",
  );
});
