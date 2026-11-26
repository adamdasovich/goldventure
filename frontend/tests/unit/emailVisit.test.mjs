// Run with `npm run test:unit`. lib/emailVisit.ts is transpiled with the
// typescript package and imported from a data: URL, as format.test.mjs does
// (it imports nothing).
//
// A visit that arrives from one of our emails is an account holder's: the
// Socrates account card then leads with "Sign in". The mark has to outlive
// the query string (/ask-socrates strips it) and must never be set by a
// visit that did not come from an email.
import { test, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

const source = readFileSync(
  new URL("../../lib/emailVisit.ts", import.meta.url),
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
  "lib/emailVisit.ts now imports something; stub it in this test",
);
const { noteEmailVisit, isEmailVisit } = await import(
  `data:text/javascript;base64,${Buffer.from(transpiled).toString("base64")}`
);

function fakeStorage({ broken = false } = {}) {
  const data = new Map();
  const guard = () => {
    if (broken) throw new Error("storage is blocked");
  };
  return {
    getItem: (k) => (guard(), data.has(k) ? data.get(k) : null),
    setItem: (k, v) => (guard(), void data.set(k, String(v))),
    removeItem: (k) => (guard(), void data.delete(k)),
  };
}
const arriveAt = (search) => {
  globalThis.window = { location: { search } };
};

beforeEach(() => {
  globalThis.sessionStorage = fakeStorage();
  arriveAt("");
});

test("a link from an email marks the visit", () => {
  // As the backend writes it (urlencode: spaces are "+").
  arriveAt(
    "?q=Which+companies+had+the+most+net+insider+buying%3F&utm_source=email&utm_medium=email&utm_campaign=first_question",
  );
  assert.equal(isEmailVisit(), false, "not before the page load notes it");
  noteEmailVisit();
  assert.equal(isEmailVisit(), true);
});

test("the mark outlives the query string", () => {
  arriveAt("?utm_source=email&utm_medium=email&utm_campaign=welcome");
  noteEmailVisit();
  // /ask-socrates replaces its address once it has read the question, and
  // the next page of the visit has no tags at all.
  arriveAt("");
  noteEmailVisit();
  assert.equal(isEmailVisit(), true);
});

test("an ordinary visit, an ad click and a search are not email visits", () => {
  for (const search of [
    "",
    "?q=What+changed%3F",
    "?utm_source=google&utm_medium=cpc",
    "?utm_medium=email",
    "?utm_source=emailer",
    "?gclid=abc",
  ]) {
    arriveAt(search);
    noteEmailVisit();
    assert.equal(isEmailVisit(), false, search);
  }
});

test("blocked storage: nothing throws and the card stays as every visitor sees it", () => {
  globalThis.sessionStorage = fakeStorage({ broken: true });
  arriveAt("?utm_source=email");
  assert.doesNotThrow(() => noteEmailVisit());
  assert.equal(isEmailVisit(), false);
});
