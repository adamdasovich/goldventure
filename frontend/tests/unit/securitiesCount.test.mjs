// Run with `node --test tests/unit/securitiesCount.test.mjs`. lib/financing.ts
// is transpiled with the typescript package and imported from a data: URL
// (it imports nothing at run time).
//
// What this holds in place (2026-12-10): the review form derives a class's
// count from its amount and price. Dividing in floating point and flooring
// put five counts on file one short of their releases; each pair below is
// one of them, with the count the release states.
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

const { calcSecurities } = await load("../../lib/financing.ts");
const count = (amount, price) =>
  Number(calcSecurities(amount, price).replace(/[^0-9]/g, ""));

test("a count that divides exactly is not cut by one", () => {
  // In floating point each of these quotients falls just under the integer.
  assert.equal(902916 / 0.28 < 3224700, true);
  assert.equal(count("902,916", "0.28"), 3224700); // Metallic Minerals #292
  assert.equal(count("16,266,801.60", "2.10"), 7746096); // Kenorland #560
  assert.equal(count("3,072,636", "0.28"), 10973700); // Domestic Metals #215
  assert.equal(count("2,055,000", "1.37"), 1500000); // Sitka #54
  assert.equal(count("1,211,679.15", "0.05"), 24233583); // Capacitor #104
});

test("a count that does not divide exactly is floored", () => {
  assert.equal(count("1,000,000", "0.30"), 3333333);
  assert.equal(count("750,000", "0.72"), 1041666);
  assert.equal(count("150,000", "0.055"), 2727272);
  // A sub-cent price keeps its digits (the price column holds four
  // decimals; the form may be given five).
  assert.equal(count("68,250", "0.06825"), 1000000);
});

test("nothing to divide gives nothing", () => {
  assert.equal(calcSecurities("", "0.28"), "");
  assert.equal(calcSecurities("1,000", ""), "");
  assert.equal(calcSecurities("1,000", "0"), "");
  assert.equal(calcSecurities("1,000", "-1"), "");
  assert.equal(calcSecurities("abc", "0.10"), "");
});
