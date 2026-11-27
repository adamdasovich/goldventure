// Run with `npm run test:unit`. lib/chipAsk.ts is transpiled with the
// typescript package and imported from a data: URL, as firstQuestion.test.mjs
// does (it imports nothing).
//
// What a click on a question chip does. The two ways to get it wrong both
// cost something real: a member's click that asks spends one of the day's
// three questions on a question they only wanted to read, and a member shown
// the account card (the session not yet restored) is told to create an
// account they have.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

const source = readFileSync(
  new URL("../../lib/chipAsk.ts", import.meta.url),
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
  "lib/chipAsk.ts now imports something; stub it in this test",
);
const { chipAsksAtOnce, chipAsksInDock, isPlainClick } = await import(
  `data:text/javascript;base64,${Buffer.from(transpiled).toString("base64")}`
);

// ------------------------------------------------------------ who is clicking

test("a visitor with no session: the chip asks at once", () => {
  assert.equal(chipAsksAtOnce(false, false), true);
});

test("a member: the chip only fills the box", () => {
  assert.equal(chipAsksAtOnce(false, true), false);
});

test("while the session is still being restored, nobody is treated as signed out", () => {
  // The first moments after a page load: a member looks signed out until
  // storage has been read. A click then must not show them the account card.
  assert.equal(chipAsksAtOnce(true, false), false);
  assert.equal(chipAsksAtOnce(true, true), false);
});

// ------------------------------------------------------------ where it asks

test("on a company's profile, a chip about that company asks in the page's dock", () => {
  assert.equal(chipAsksInDock(38, 38), true);
});

test("a chip about another company, or about none, asks in the pop-up", () => {
  // A profile's row about a different issuer, and a chip with no company.
  assert.equal(chipAsksInDock(38, 1), false);
  assert.equal(chipAsksInDock(38, null), false);
  assert.equal(chipAsksInDock(38, undefined), false);
});

test("a page with no dock: the pop-up, whatever the chip's company", () => {
  assert.equal(chipAsksInDock(null, 38), false);
  assert.equal(chipAsksInDock(undefined, 38), false);
  // No dock and no company must not read as a match.
  assert.equal(chipAsksInDock(null, null), false);
  assert.equal(chipAsksInDock(undefined, undefined), false);
});

// ------------------------------------------------------------ which click

test("a plain click is the page's to handle", () => {
  assert.equal(isPlainClick({ button: 0 }), true);
  // A synthetic event with no button reads as the main one.
  assert.equal(isPlainClick({}), true);
});

test("a new tab or window is the browser's: the plain link opens, which never sends", () => {
  assert.equal(isPlainClick({ button: 0, ctrlKey: true }), false);
  assert.equal(isPlainClick({ button: 0, metaKey: true }), false);
  assert.equal(isPlainClick({ button: 0, shiftKey: true }), false);
  assert.equal(isPlainClick({ button: 0, altKey: true }), false);
  assert.equal(isPlainClick({ button: 1 }), false, "middle click");
  assert.equal(isPlainClick({ button: 2 }), false, "right click");
});

test("a click something else already handled is left alone", () => {
  assert.equal(isPlainClick({ button: 0, defaultPrevented: true }), false);
});
