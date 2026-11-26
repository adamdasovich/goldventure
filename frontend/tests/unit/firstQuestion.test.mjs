// Run with `npm run test:unit`. lib/firstQuestion.ts is transpiled with the
// typescript package and imported from a data: URL, as format.test.mjs does
// (it imports nothing).
//
// The first question a new account is offered depends on the page it landed
// on after registering, and the offer is made once. Both rules are here: a
// wrong one either asks a new member about the wrong thing or opens a pop-up
// on every page load.
import { test, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

const source = readFileSync(
  new URL("../../lib/firstQuestion.ts", import.meta.url),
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
  "lib/firstQuestion.ts now imports something; stub it in this test",
);
const {
  FIRST_QUESTION_COMPANIES,
  FIRST_QUESTION_DEFAULT,
  firstQuestionFor,
  firstQuestionForCompany,
  firstQuestionPlace,
  markNewAccount,
  takeNewAccountMark,
} = await import(
  `data:text/javascript;base64,${Buffer.from(transpiled).toString("base64")}`
);

/** A sessionStorage for the mark; `broken` makes every call throw, as a
 *  private window with site data blocked does. */
function fakeStorage({ broken = false } = {}) {
  const data = new Map();
  const guard = () => {
    if (broken) throw new Error("storage is blocked");
  };
  return {
    getItem: (k) => (guard(), data.has(k) ? data.get(k) : null),
    setItem: (k, v) => (guard(), void data.set(k, String(v))),
    removeItem: (k) => (guard(), void data.delete(k)),
    data,
  };
}

beforeEach(() => {
  globalThis.sessionStorage = fakeStorage();
});

// ---------------------------------------------------------------- the place

test("the directory, a company's page and a tool page each have their own rule", () => {
  assert.deepEqual(firstQuestionPlace("/companies"), { kind: "companies" });
  assert.deepEqual(firstQuestionPlace("/companies/"), { kind: "companies" });
  assert.deepEqual(firstQuestionPlace("/companies/240-vizsla-copper-corp"), {
    kind: "company",
    companyId: 240,
  });
  assert.deepEqual(firstQuestionPlace("/companies/240"), {
    kind: "company",
    companyId: 240,
  });
  assert.deepEqual(
    firstQuestionPlace("/companies/240-vizsla-copper-corp/news"),
    {
      kind: "company",
      companyId: 240,
    },
  );
  assert.deepEqual(firstQuestionPlace("/investor-tools/warrant-radar"), {
    kind: "tool",
    slug: "warrant-radar",
  });
});

test("a /companies page that is not one company takes the default", () => {
  assert.deepEqual(firstQuestionPlace("/companies/commodity/gold"), {
    kind: "default",
  });
});

test("the tools index, the dashboard and content pages take the default", () => {
  for (const path of [
    "/investor-tools",
    "/dashboard",
    "/",
    "/news",
    "/insiders",
    "/open-financings",
    "/guides/gold-grade-explained",
    "/investor-tools/warrant-radar/extra",
  ]) {
    assert.deepEqual(firstQuestionPlace(path), { kind: "default" }, path);
  }
});

test("no offer on the Socrates page, plans, checkout, account, admin, password reset", () => {
  for (const path of [
    "/ask-socrates",
    "/ask-socrates/answers",
    "/ask-socrates/q/some-answer",
    "/pricing",
    "/store",
    "/store/checkout",
    "/account/notifications",
    "/admin/companies",
    "/reset-password",
  ]) {
    assert.deepEqual(firstQuestionPlace(path), { kind: "none" }, path);
    assert.equal(firstQuestionFor(path), null, path);
  }
});

test("a prefix is a path segment, not a string prefix", () => {
  // /storefront is not /store; /accounting is not /account.
  assert.deepEqual(firstQuestionPlace("/storefront"), { kind: "default" });
  assert.deepEqual(firstQuestionPlace("/accounting"), { kind: "default" });
});

// ------------------------------------------------------------- the question

test("the directory gets the screen question", () => {
  assert.deepEqual(firstQuestionFor("/companies"), {
    question: FIRST_QUESTION_COMPANIES,
    kind: "companies",
  });
});

test("a company's page asks for that company's dossier, under its scope", () => {
  const offer = firstQuestionFor("/companies/240-vizsla-copper-corp", {
    company: { id: 240, name: "Vizsla Copper Corp." },
  });
  assert.equal(offer.kind, "company");
  assert.equal(offer.question, firstQuestionForCompany("Vizsla Copper Corp."));
  assert.match(
    offer.question,
    /^Give me the dossier on Vizsla Copper Corp\.: /,
  );
  assert.deepEqual(offer.scope, {
    companyId: 240,
    companyName: "Vizsla Copper Corp.",
  });
});

test("a company's page that has not named its company takes the default, unscoped", () => {
  for (const company of [undefined, null, { id: 240, name: "  " }]) {
    const offer = firstQuestionFor("/companies/240-vizsla-copper-corp", {
      company,
    });
    assert.deepEqual(offer, {
      question: FIRST_QUESTION_DEFAULT,
      kind: "default",
    });
  }
});

test("another page's company is not used for this one", () => {
  // The published company is stale (the page before); never ask about it.
  const offer = firstQuestionFor("/companies/240-vizsla-copper-corp", {
    company: { id: 196, name: "Pacific Empire Minerals" },
  });
  assert.deepEqual(offer, {
    question: FIRST_QUESTION_DEFAULT,
    kind: "default",
  });
});

test("a tool page gets the tool's own question; an unknown tool the default", () => {
  const toolQuestion = (slug) =>
    slug === "warrant-radar"
      ? " Which juniors have warrants about to expire? "
      : null;
  assert.deepEqual(
    firstQuestionFor("/investor-tools/warrant-radar", { toolQuestion }),
    { question: "Which juniors have warrants about to expire?", kind: "tool" },
  );
  assert.deepEqual(
    firstQuestionFor("/investor-tools/not-a-tool", { toolQuestion }),
    { question: FIRST_QUESTION_DEFAULT, kind: "default" },
  );
  assert.deepEqual(firstQuestionFor("/investor-tools/warrant-radar"), {
    question: FIRST_QUESTION_DEFAULT,
    kind: "default",
  });
});

test("everywhere else gets the default question", () => {
  assert.deepEqual(firstQuestionFor("/dashboard"), {
    question: FIRST_QUESTION_DEFAULT,
    kind: "default",
  });
});

// ------------------------------------------------------------------ the mark

test("no mark, no offer", () => {
  assert.equal(takeNewAccountMark(), false);
});

test("the mark is taken once", () => {
  markNewAccount();
  assert.equal(takeNewAccountMark(), true);
  assert.equal(takeNewAccountMark(), false, "a reload shows nothing");
});

test("a mark from a tab left for more than ten minutes is not an offer, and is cleared", () => {
  markNewAccount();
  const [key] = [...globalThis.sessionStorage.data.keys()];
  globalThis.sessionStorage.data.set(key, String(Date.now() - 11 * 60 * 1000));
  assert.equal(takeNewAccountMark(), false);
  assert.equal(globalThis.sessionStorage.data.size, 0);
});

test("a mark that is not a time is not an offer", () => {
  markNewAccount();
  const [key] = [...globalThis.sessionStorage.data.keys()];
  globalThis.sessionStorage.data.set(key, "1");
  // "1" is a time (1970): far too old.
  assert.equal(takeNewAccountMark(), false);
  globalThis.sessionStorage.data.set(key, "soon");
  assert.equal(takeNewAccountMark(), false);
});

test("blocked storage: nothing throws and no offer is made", () => {
  globalThis.sessionStorage = fakeStorage({ broken: true });
  assert.doesNotThrow(() => markNewAccount());
  assert.equal(takeNewAccountMark(), false);
});
