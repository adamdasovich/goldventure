// Run with `npm run test:unit`. lib/adjectiveAssay.ts is transpiled with
// the typescript package and imported from a data: URL (it imports nothing).
//
// The Adjective Assay's receipt says what each promotional hit was worth:
// a point, two in the headline, half beside a figure with a unit. These
// hold the words the sheet prints for each case.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

const source = readFileSync(
  new URL("../../lib/adjectiveAssay.ts", import.meta.url),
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
  "lib/adjectiveAssay.ts now imports something; stub it in this test",
);
const { weightWords, hitNote, points, groupHits, SEGMENT_CLASSES, ASSAY_NAME } =
  await import(
    `data:text/javascript;base64,${Buffer.from(transpiled).toString("base64")}`
  );

test("a hit's weight in words", () => {
  assert.equal(weightWords(1), "1 point");
  assert.equal(weightWords(0.5), "½ point");
  assert.equal(weightWords(2), "2 points");
});

test("why a hit counts what it counts", () => {
  assert.equal(
    hitNote({ where: "headline", backed: false }),
    "in the headline, counted twice",
  );
  assert.equal(
    hitNote({ where: "body", backed: true }),
    "beside a figure with a unit, counted half",
  );
  assert.equal(hitNote({ where: "body", backed: false }), "");
});

test("totals print as whole numbers or one decimal", () => {
  assert.equal(points(3), "3");
  assert.equal(points(2.5), "2.5");
  assert.equal(points(47), "47");
});

test("four segments, grey through amber, never red", () => {
  assert.equal(SEGMENT_CLASSES.length, 4);
  for (const c of SEGMENT_CLASSES) assert.doesNotMatch(c, /red|rose/);
  assert.equal(ASSAY_NAME, "Adjective Assay");
});

test("hits in one sentence share one card, each marked", () => {
  const sentence = "A district-scale land package with exceptional potential.";
  const hit = (label, s, e, where = "body") => ({
    label,
    group: "superlative",
    where,
    weight: 1,
    backed: false,
    sentence,
    at: [s, e],
  });
  const groups = groupHits([
    hit("exceptional", 35, 46),
    hit("district-scale", 2, 16),
    hit("world-class", 2, 16, "headline"),
  ]);
  assert.equal(groups.length, 2, "the headline is its own card");
  assert.deepEqual(groups[0].spans, [
    [2, 16],
    [35, 46],
  ]);
  assert.equal(groups[0].hits.length, 2);
  assert.equal(sentence.slice(...groups[0].spans[1]), "exceptional");
  // A span past the sentence is listed, not marked.
  assert.deepEqual(groupHits([hit("x", 50, 99)])[0].spans, []);
});
