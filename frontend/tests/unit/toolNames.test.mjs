// Run with `node --test tests/unit/toolNames.test.mjs` (or `npm run
// test:unit`). app/investor-tools/tools.ts is transpiled with the typescript
// package and imported from a data: URL; its one import (the tool count) is
// replaced by the number toolCount.ts holds.
//
// What these hold in place (2026-12-04, the Socrates Personality Layer doc,
// section 2): a renamed tool keeps the literal name it had and a one-line
// descriptor, the slugs and addresses did not move, a tool is named both
// ways wherever it stands without a subtitle, and no description goes back
// to the three promotional lines.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

const read = (rel) => readFileSync(new URL(rel, import.meta.url), "utf8");
const count = /AVAILABLE_TOOL_COUNT\s*=\s*(\d+)/.exec(
  read("../../app/investor-tools/toolCount.ts"),
)[1];
const source = read("../../app/investor-tools/tools.ts").replace(
  /import \{ AVAILABLE_TOOL_COUNT \} from "\.\/toolCount";/,
  `const AVAILABLE_TOOL_COUNT = ${count};`,
);
const out = ts.transpileModule(source, {
  compilerOptions: {
    module: ts.ModuleKind.ESNext,
    target: ts.ScriptTarget.ES2022,
    removeComments: true,
  },
}).outputText;
const lib = await import(
  `data:text/javascript;base64,${Buffer.from(out).toString("base64")}`
);

// slug: [the name it goes by, the literal name it keeps]
const RENAMED = {
  "liquidity-screener": ["Can I Actually Sell?", "Liquidity & Days to Exit"],
  "warrant-radar": ["Shares That Don't Exist Yet", "Warrant Overhang Radar"],
  "signal-to-noise": ["Results or Just Releases?", "Signal-to-Noise Ratio"],
  "peer-comparison": ["Compared to What?", "Peer Comparison Engine"],
  "resource-growth": ["Did They Find More Rock?", "Resource Growth Tracker"],
  "insider-placements": ["Skin in the Round", "Insider Placement Tracker"],
  "insider-activity": ["Who Bought, Who Sold", "Insider Activity Dashboard"],
  "grade-ranker": ["Grade, With the Fine Print", "Resource Grade Ranker"],
  // 2026-12-08 (the growth plan doc's "Copy adopted").
  "dilution-tracker": ["Where Did All These Shares Come From?", "Dilution Tracker"],
  "financing-flow": ["Who Raised, and How?", "Financing Flow Tracker"],
};

test("the renamed tools carry both names and a descriptor", () => {
  for (const [slug, [title, literal]] of Object.entries(RENAMED)) {
    const tool = lib.toolBySlug(slug);
    assert.ok(tool, slug);
    assert.equal(tool.title, title);
    assert.equal(tool.literal, literal);
    assert.ok(tool.descriptor && tool.descriptor.length <= 80, slug);
    assert.ok(
      !tool.descriptor.endsWith("."),
      `${slug}: a line, not a sentence`,
    );
  }
  const renamed = lib.TOOLS.filter((t) => t.literal).map((t) => t.slug);
  assert.deepEqual(renamed.sort(), Object.keys(RENAMED).sort());
});

test("slugs and addresses did not move with the names", () => {
  for (const slug of Object.keys(RENAMED)) {
    const tool = lib.toolBySlug(slug);
    assert.equal(
      tool.href,
      slug === "insider-activity" ? "/insiders" : `/investor-tools/${slug}`,
    );
  }
  assert.equal(new Set(lib.TOOLS.map((t) => t.slug)).size, lib.TOOLS.length);
  assert.equal(new Set(lib.TOOLS.map((t) => t.title)).size, lib.TOOLS.length);
});

test("a tool is named both ways where it stands without a subtitle", () => {
  assert.equal(
    lib.toolNameBothWays("liquidity-screener"),
    "Can I Actually Sell? (Liquidity & Days to Exit)",
  );
  assert.equal(lib.toolTitle("warrant-radar"), "Shares That Don't Exist Yet");
  assert.equal(
    lib.toolLiteralNote("warrant-radar"),
    " (Warrant Overhang Radar)",
  );
  // A tool that was not renamed has one name.
  assert.equal(
    lib.toolNameBothWays("unusual-activity"),
    "Unusual Activity Detector",
  );
  assert.equal(lib.toolLiteralNote("unusual-activity"), "");
  assert.equal(
    lib.toolLiteral(lib.toolBySlug("dilution-tracker")),
    "Dilution Tracker",
  );
  assert.equal(
    lib.toolLiteral(lib.toolBySlug("grade-ranker")),
    "Resource Grade Ranker",
  );
  assert.equal(lib.toolNameBothWays("no-such-tool"), "no-such-tool");
});

test("no description goes back to the promotional lines", () => {
  for (const tool of lib.TOOLS) {
    assert.doesNotMatch(
      tool.description,
      /mispriced|smart money|before the crowd|no other screener|undervalued|explorers from promoters/i,
      tool.slug,
    );
  }
});
