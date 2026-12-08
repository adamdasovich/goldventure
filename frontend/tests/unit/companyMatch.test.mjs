// Run with `npm run test:unit`. lib/companyMatch.ts is transpiled with the
// typescript package and imported from a data: URL, as chipAsk.test.mjs does
// (it imports types only, which the transpile drops).
//
// The company look-up under the question box (2026-12-08): which texts are
// sent to it, and which answers are worth a line.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

const source = readFileSync(
  new URL("../../lib/companyMatch.ts", import.meta.url),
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
  "lib/companyMatch.ts now imports something; stub it in this test",
);
const { matchQuery, usableMatch } = await import(
  `data:text/javascript;base64,${Buffer.from(transpiled).toString("base64")}`
);

test("a name or ticker is looked up as typed, spaces evened", () => {
  assert.equal(matchQuery("  Aston   Bay "), "Aston Bay");
  assert.equal(matchQuery("LAM.TO"), "LAM.TO");
  assert.equal(
    matchQuery("Collective Mining (CNL)"),
    "Collective Mining (CNL)",
  );
});

test("a question, the @ picker or a long text is not looked up", () => {
  assert.equal(matchQuery("Is Thesis Gold on file?"), "");
  assert.equal(matchQuery("@aston"), "");
  assert.equal(matchQuery("a"), "");
  assert.equal(
    matchQuery("what are the latest drill results at Aston Bay"),
    "",
  );
});

const ASTON = {
  id: 7,
  name: "Aston Bay Holdings Inc.",
  slug: "aston-bay",
  ticker: "BAY",
  exchange: "tsxv",
};

test("companies named are kept; not covered only without them", () => {
  assert.deepEqual(
    usableMatch({ matches: [ASTON], not_covered: false, closest: null }),
    {
      matches: [ASTON],
      not_covered: false,
      closest: null,
    },
  );
  assert.deepEqual(
    usableMatch({ matches: [], not_covered: true, closest: ASTON }),
    {
      matches: [],
      not_covered: true,
      closest: ASTON,
    },
  );
});

test("nothing to say, or a malformed answer, is no line", () => {
  assert.equal(
    usableMatch({ matches: [], not_covered: false, closest: null }),
    null,
  );
  assert.equal(usableMatch(null), null);
  assert.equal(
    usableMatch({ matches: [{ id: "x" }], not_covered: false }),
    null,
  );
  assert.equal(usableMatch({ matches: "junk", not_covered: "yes" }), null);
});
