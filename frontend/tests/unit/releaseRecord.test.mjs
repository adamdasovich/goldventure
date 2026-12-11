// Run with `node --test tests/unit/releaseRecord.test.mjs` (or `npm run
// test:unit`). lib/releaseRecord.ts is transpiled with the typescript
// package and imported from a data: URL, as dilutionReceipt.test.mjs does
// (it imports nothing at run time).
//
// What these hold in place (2026-12-10, drawing The Release and the Record
// before its first publish): the 1200 x 630 picture never cuts a figure
// (Alaska Silver's resource line had printed "... Inferred 6.4 Mt at…"),
// keeps a results claim's two interval lines together, and leaves a
// second figure to the page, or makes the type smaller, only when the
// estimate says the two pairs do not fit. The cards are the deployed
// module's own, built from production's rows that evening.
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
    "lib/releaseRecord.ts must not import anything at run time",
  );
  return import(
    `data:text/javascript;base64,${Buffer.from(out).toString("base64")}`
  );
}

const lib = await load("../../lib/releaseRecord.ts");

const fact = (text, source = "the release's own text") => ({
  text,
  source,
  url: "",
});
const card = (pairs) => ({
  label: "Socrates puts the release beside the record",
  release: { id: 1, title: "t", date: "2026-10-28", url: "" },
  company: {
    id: 1,
    name: "Westhaven Gold Corp.",
    ticker: "WHN",
    exchange: "TSXV",
  },
  pairs,
  footer: "Quotes are verbatim. Each figure links to its page. Not advice.",
});

const RESULTS = {
  kind: "results",
  where: "headline",
  quote:
    "Westhaven Reports New High-Grade South Zone Results Including 23m Grading 6.69 g/t Au and 42 g/t Ag and Advances Exploration and Pre-Feasibility Programs, Shovelnose Project, Southern British Columbia",
  cut_before: false,
  cut_after: false,
  facts: [
    fact(
      "Highest grade stated, historical and previously released intervals left out: 20.9 g/t Au over 1.5 m.",
    ),
    fact(
      "Highest grade times width among them: 6.69 g/t Au over 23 m (26 intervals of Au).",
    ),
    fact(
      "Resource on file, Shovelnose Gold (Feb 2025): M&I 3.4 Mt at 6.13 g/t Au; Inferred 2.3 Mt at 3.67 g/t Au.",
      "the resource estimate on file",
    ),
  ],
};
const FUNDING = {
  kind: "funding",
  where: "paragraph 3",
  quote:
    "Following the recent completion of its C$11.4 million equity financing, Sun Peak is well funded to carry out its planned exploration programs across its Saudi Arabian portfolio.",
  cut_before: false,
  cut_after: false,
  facts: [
    fact(
      "Equity rounds closed in the 12 months to the release: 2, C$18.1M in all; the last C$11.4M on Oct 16, 2026.",
      "the financings on file",
    ),
    fact(
      "Latest MD&A on file before the release: period ended Sep 30, 2026.",
      "the filing on file",
    ),
  ],
};
const SCALE = {
  kind: "scale",
  where: "paragraph 3",
  quote:
    "Headquartered in Alaska and Arizona, Alaska Silver is led by a team with a proven track record of large-scale mine discoveries.",
  cut_before: false,
  cut_after: false,
  facts: [
    fact(
      "Resource on file, Illinois Creek Project (Feb 2024): M&I 8.7 Mt at 34.4 g/t Ag (9,600,000 oz Ag); Inferred 6.4 Mt at 139 g/t Ag (28,700,000 oz Ag).",
      "the resource estimate on file",
    ),
  ],
};

test("a figure is drawn whole, however long", () => {
  const layout = lib.recordPictureLayout(card([SCALE]));
  assert.equal(layout.facts[0][0].text, SCALE.facts[0].text);
  assert.equal(layout.factSize, 21);
  assert.equal(layout.quoteSize, 34);
  assert.equal(layout.more, 0);
});

test("one results claim: its two interval lines, the third left to the page", () => {
  const layout = lib.recordPictureLayout(card([RESULTS]));
  assert.deepEqual(
    layout.facts[0].map((f) => f.text),
    RESULTS.facts.slice(0, 2).map((f) => f.text),
  );
  assert.equal(layout.factSize, 21);
});

test("two pairs that do not fit at full size: smaller type before a figure goes", () => {
  const layout = lib.recordPictureLayout(card([RESULTS, FUNDING]));
  assert.equal(layout.pairs.length, 2);
  assert.equal(layout.quoteSize, 26);
  // The results claim keeps both interval lines in every outcome.
  assert.equal(layout.facts[0].length, 2);
  const total = layout.facts.flat().length;
  assert.ok(total === 4 ? layout.factSize < 21 : layout.facts[1].length === 1);
  for (const f of layout.facts.flat())
    assert.ok(
      [...RESULTS.facts, ...FUNDING.facts].some((g) => g.text === f.text),
    );
});

test("a long second pair loses its second figure, never the results lines", () => {
  const long = {
    ...SCALE,
    facts: [
      SCALE.facts[0],
      {
        ...SCALE.facts[0],
        text: SCALE.facts[0].text.replace(
          "Illinois Creek Project",
          "Round Top Project",
        ),
      },
    ],
  };
  const layout = lib.recordPictureLayout(card([RESULTS, long]));
  assert.equal(layout.facts[0].length, 2);
  assert.ok(layout.facts[1].length <= 2);
  if (layout.pairs.length === 2 && layout.facts[1].length === 2)
    assert.ok(layout.factSize < 21);
});

test("the estimate of lines keeps words whole", () => {
  // 54 characters a line at 21 px (1,100 / 21 = 52).
  assert.equal(lib.pictureLines("word ".repeat(10).trim(), 21), 1);
  assert.equal(lib.pictureLines(SCALE.facts[0].text, 21), 3);
  assert.ok(lib.pictureLines(SCALE.facts[0].text, 17) <= 3);
});

test("clipText cuts at a word and marks the cut", () => {
  assert.equal(lib.clipText("short", 10), "short");
  assert.equal(lib.clipText("one two three four", 10), "one two…");
});
