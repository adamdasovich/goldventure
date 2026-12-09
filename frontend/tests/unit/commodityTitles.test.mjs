// Run with `node --test tests/unit/commodityTitles.test.mjs`. lib/commodityTitles.ts
// is transpiled with the typescript package and imported from a data: URL,
// as metaDescription.test.mjs does (it imports nothing at run time).
//
// What these hold in place (SEO plan, 2026-12-09): the four commodity pages
// titled for a search keep those words in the title, the h1 and the opening
// sentence; the gold title counts only Canadian listings and the page says
// so; every title stays within 70 characters; the other facets keep the
// label's formula.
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

const {
  SEARCH_TITLES,
  FACET_TITLE_MAX,
  canadianCount,
  facetTitle,
  descriptionLead,
  countLine,
} = await load("../../lib/commodityTitles.ts");

const FACETS_SOURCE = readFileSync(
  new URL("../../lib/commodityFacets.ts", import.meta.url),
  "utf8",
);

const list = (spec) =>
  Object.entries(spec).flatMap(([exchange, n]) =>
    Array.from({ length: n }, () => ({
      exchange: exchange === "none" ? null : exchange,
    })),
  );

// The gold list as production had it on 2026-12-09.
const GOLD = list({
  tsxv: 191,
  cse: 41,
  tsx: 33,
  none: 2,
  nyse_american: 1,
  asx: 2,
});

test("the gold title counts the Canadian listings only", () => {
  assert.equal(canadianCount(GOLD), 265);
  assert.equal(
    facetTitle("gold", "Gold", GOLD),
    "Canadian Gold Stocks: 265 Junior Gold Mining Companies",
  );
});

test("the gold page states both counts when they differ", () => {
  assert.equal(
    countLine("gold", "Gold", GOLD),
    "270 gold companies in our database, 265 of them listed on the TSX, TSX-V or CSE.",
  );
  const allCanadian = list({ tsxv: 3 });
  assert.equal(
    countLine("gold", "Gold", allCanadian),
    "3 gold companies in our database.",
  );
  assert.equal(
    countLine("copper", "Copper", list({ tsxv: 1, asx: 1 })),
    "2 copper companies in our database.",
  );
});

test("the search titles count every company on the page", () => {
  const copper = list({ tsxv: 82, cse: 15, tsx: 8, asx: 2, none: 1 });
  assert.equal(
    facetTitle("copper", "Copper", copper),
    "Copper Mining Stocks: 108 Junior Copper Companies",
  );
  assert.equal(
    facetTitle("critical-minerals", "Critical Minerals", list({ tsxv: 168 })),
    "Critical Minerals Stocks: 168 Junior Critical Minerals Companies",
  );
  assert.equal(
    facetTitle("uranium", "Uranium", []),
    "Uranium Mining Stocks: Junior Uranium Companies",
  );
});

test("every title fits within 70 characters at four-digit counts", () => {
  const many = list({ tsxv: 1000 });
  for (const slug of Object.keys(SEARCH_TITLES)) {
    const t = facetTitle(slug, "x", many);
    assert.ok(t.length <= FACET_TITLE_MAX, `${slug}: ${t} (${t.length})`);
  }
  const t = facetTitle("rare-earths", "Rare Earths", many);
  assert.ok(t.length <= FACET_TITLE_MAX, t);
});

test("other facets keep the label's formula", () => {
  assert.equal(
    facetTitle("lithium", "Lithium", list({ tsxv: 40 })),
    "Lithium Mining Companies — 40 Junior Lithium Stocks",
  );
  assert.equal(
    descriptionLead("lithium", "Lithium", list({ tsxv: 40 })),
    "Browse 40 lithium mining companies and exploration stocks.",
  );
});

test("rare earths and silver take their searches' words", () => {
  assert.equal(
    facetTitle("rare-earths", "Rare Earths", list({ tsxv: 30 })),
    "Rare Earth Stocks: 30 Junior Rare Earth Companies",
  );
  assert.equal(
    facetTitle("silver", "Silver", list({ tsxv: 40 })),
    "Silver Mining Stocks: 40 Junior Silver Companies",
  );
  assert.equal(
    descriptionLead("silver", "Silver", list({ tsxv: 40 })),
    "Browse 40 silver mining stocks: the junior silver companies on file.",
  );
});

test("the description opens with the title's words", () => {
  assert.equal(
    descriptionLead("gold", "Gold", GOLD),
    "Browse 265 Canadian gold stocks: junior gold mining companies on the TSX-V, TSX and CSE.",
  );
  assert.equal(
    descriptionLead("copper", "Copper", list({ tsxv: 108 })),
    "Browse 108 copper mining stocks: the junior copper companies on file.",
  );
});

test("each search facet's h1 and opening sentence use the title's words", () => {
  for (const [slug, { lead, tail }] of Object.entries(SEARCH_TITLES)) {
    // From the facet's slug to the next facet's.
    const at = FACETS_SOURCE.indexOf(`slug: "${slug}"`);
    const next = FACETS_SOURCE.indexOf('slug: "', at + 1);
    const block =
      at < 0 ? null : FACETS_SOURCE.slice(at, next < 0 ? undefined : next);
    assert.ok(block, `no facet block for ${slug}`);
    assert.ok(
      block.includes(`h1: "${lead}: ${tail}"`),
      `${slug}: h1 is not "${lead}: ${tail}"`,
    );
    const intro = block.slice(block.indexOf("intro: ["));
    const first = intro.slice(intro.indexOf('"') + 1).split(/(?<=\.) /)[0];
    assert.ok(
      first.toLowerCase().startsWith(lead.toLowerCase()),
      `${slug}: opening sentence starts "${first.slice(0, 40)}"`,
    );
  }
});
