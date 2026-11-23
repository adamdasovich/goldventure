// Run with `npm run test:unit`. lib/format.ts is transpiled with the
// typescript package, as in proxy.test.mjs, and imported from a data: URL
// (it imports nothing).
//
// fmtDayToronto prints the platform's day. The public answer page formatted
// in the UTC server's zone and dated a question asked at 9:30 PM Eastern the
// next day, while the answers list said the day it was asked (review of
// 2026-11-23).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

const source = readFileSync(
  new URL("../../lib/format.ts", import.meta.url),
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
  "lib/format.ts now imports something; stub it in this test",
);
const { fmtDayToronto } = await import(
  `data:text/javascript;base64,${Buffer.from(transpiled).toString("base64")}`
);

test("an evening question is dated the day it was asked in Toronto", () => {
  // 21:30 EST on Nov 22 is 02:30 UTC on Nov 23.
  assert.equal(fmtDayToronto("2026-11-23T02:30:00Z"), "Nov 22, 2026");
  assert.equal(
    fmtDayToronto("2026-11-23T02:30:00Z", "long"),
    "November 22, 2026",
  );
  assert.equal(fmtDayToronto("2026-11-23T05:30:00Z"), "Nov 23, 2026");
});

test("summer time is Toronto's too", () => {
  // 23:30 EDT on Jul 10 is 03:30 UTC on Jul 11.
  assert.equal(fmtDayToronto("2026-07-11T03:30:00Z"), "Jul 10, 2026");
});

test("missing or unparseable is blank", () => {
  assert.equal(fmtDayToronto(null), "");
  assert.equal(fmtDayToronto(undefined), "");
  assert.equal(fmtDayToronto(""), "");
  assert.equal(fmtDayToronto("not a date"), "");
});
