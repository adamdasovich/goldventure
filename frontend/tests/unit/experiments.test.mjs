// Run with `npm run test:unit`. lib/experiments.ts is transpiled with the
// typescript package and imported from a data: URL (it imports nothing).
//
// What these hold in place (A/B roadmap, 2026-12-11): a test assigns only
// between its start and its end, Toronto days; a cookie is honoured before
// the start (a look at a variant on production) and ignored from the end
// (the cap ends a test as Control); the arm a GA4 id gives is the same every
// time; the event names fit GA4's 40 characters; a guide's goal is a click
// into the platform's research, not into the glossary or another guide.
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
  EXPERIMENTS,
  EXPERIMENT_IDS,
  torontoDay,
  phase,
  chooseArm,
  hashArm,
  readCookie,
  armCookie,
  exposureEvent,
  goalEvent,
  isGuideGoalHref,
} = await load("../../lib/experiments.ts");

test("Toronto's day, not UTC's", () => {
  // 03:00 UTC on Dec 21 is 22:00 on Dec 20 in Toronto.
  assert.equal(torontoDay(new Date("2026-12-21T03:00:00Z")), "2026-12-20");
  assert.equal(torontoDay(new Date("2026-12-21T05:00:00Z")), "2026-12-21");
});

test("every test starts on a Monday and ends within six weeks", () => {
  for (const id of EXPERIMENT_IDS) {
    const { start, end } = EXPERIMENTS[id];
    const s = new Date(`${start}T12:00:00Z`);
    const e = new Date(`${end}T12:00:00Z`);
    assert.equal(s.getUTCDay(), 1, `${id} starts on a Monday`);
    const days = (e - s) / 86400000;
    assert.ok(days > 14 && days <= 42, `${id} runs ${days} days`);
  }
});

test("phase follows the start and the end", () => {
  const t = EXPERIMENTS.prof1;
  const at = (day) => new Date(`${day}T17:00:00Z`);
  assert.equal(phase("prof1", at("2026-12-20")), "before");
  assert.equal(phase("prof1", at(t.start)), "running");
  assert.equal(phase("prof1", at("2027-01-31")), "running");
  assert.equal(phase("prof1", at(t.end)), "ended");
});

test("chooseArm: new visitors only while running; cookies honoured until the end", () => {
  const before = new Date("2026-12-14T17:00:00Z");
  const during = new Date("2027-01-05T17:00:00Z");
  const after = new Date("2027-02-02T17:00:00Z");
  assert.equal(chooseArm("prof1", null, "GA1.1.1.1", before), null);
  assert.deepEqual(chooseArm("prof1", "b", null, before), {
    arm: "b",
    assign: false,
  });
  assert.deepEqual(chooseArm("prof1", "a", null, during), {
    arm: "a",
    assign: false,
  });
  assert.equal(chooseArm("prof1", "b", null, after), null, "the cap ends B");
  assert.equal(chooseArm("prof1", null, null, after), null);
  const fresh = chooseArm("prof1", null, null, during, () => 0.7);
  assert.deepEqual(fresh, { arm: "b", assign: true });
  assert.deepEqual(
    chooseArm("prof1", "junk", null, during, () => 0.2),
    {
      arm: "a",
      assign: true,
    },
  );
});

test("a GA4 id gives one arm per test, every time, and both arms occur", () => {
  const ids = Array.from(
    { length: 400 },
    (_, i) => `GA1.1.${1000 + i}.${17e8 + i}`,
  );
  const during = new Date("2027-01-05T17:00:00Z");
  let b = 0;
  for (const ga of ids) {
    const one = chooseArm("prof1", null, ga, during, () => 0);
    const two = chooseArm("prof1", null, ga, during, () => 0.99);
    assert.equal(one.arm, two.arm);
    assert.equal(one.arm, hashArm("prof1", ga));
    if (one.arm === "b") b += 1;
  }
  assert.ok(b > 160 && b < 240, `${b} of 400 in B`);
  // Independent tests: the same visitor is not always in the same arm.
  const agree = ids.filter(
    (ga) => hashArm("prof1", ga) === hashArm("guide1", ga),
  ).length;
  assert.ok(agree > 150 && agree < 250, `${agree} of 400 agree across tests`);
});

test("cookies are read by name and written for the whole site", () => {
  assert.equal(
    readCookie("a=1; jmi_ab_prof1=b; _ga=GA1.1.2.3", "jmi_ab_prof1"),
    "b",
  );
  assert.equal(readCookie("xjmi_ab_prof1=b", "jmi_ab_prof1"), null);
  assert.equal(readCookie("", "_ga"), null);
  assert.equal(
    armCookie("guide1", "a", true),
    "jmi_ab_guide1=a; Path=/; Max-Age=7776000; SameSite=Lax; Secure",
  );
  assert.ok(!armCookie("guide1", "a", false).includes("Secure"));
});

test("event names name the test and arm and fit GA4's 40 characters", () => {
  for (const id of EXPERIMENT_IDS) {
    for (const arm of ["a", "b"]) {
      for (const name of [exposureEvent(id, arm), goalEvent(id, arm)]) {
        assert.match(name, /^[a-z][a-z0-9_]*$/);
        assert.ok(name.length <= 40, name);
      }
    }
  }
  assert.equal(exposureEvent("prof1", "b"), "ab_exposure_prof1_b");
});

test("a guide's goal is a click into research, not into reading", () => {
  for (const href of [
    "/investor-tools/ni43101-analyzer",
    "/investor-tools",
    "/companies/2-1911-gold-corporation",
    "/ask-socrates?q=What%20does%20it%20assume",
    "/ask-socrates",
    "/open-financings",
    "/insiders",
    "/indexes/jmi",
    "https://juniorminingintelligence.com/companies/38-new-found-gold-corp",
  ]) {
    assert.equal(isGuideGoalHref(href), true, href);
  }
  for (const href of [
    "/glossary/ni-43-101",
    "/guides/how-to-interpret-mining-drill-results",
    "/companies",
    "/newsletter",
    "#structure",
    "https://www.sedarplus.ca/",
    "https://example.com/companies/1",
    null,
  ]) {
    assert.equal(isGuideGoalHref(href), false, String(href));
  }
});

test("the hero's questions match published answers by their words", async () => {
  const { matchPublishedAnswers, questionKey } = await load(
    "../../lib/experiments.ts",
  );
  const rows = [
    {
      slug: "newest-9",
      question:
        "Which companies had the most net insider buying in the last 90 days",
    },
    {
      slug: "older-3",
      question:
        "Which companies had the most net insider buying in the last 90 days?",
    },
    {
      slug: "other-5",
      question: "How is the JMI Gold index doing this month?",
    },
    { slug: "none-1" },
  ];
  const out = matchPublishedAnswers(
    [
      "Which companies had the most net insider buying in the last 90 days?",
      "What private placements were announced in the past 7 days, and at what price per share?",
    ],
    rows,
  );
  assert.deepEqual(out, {
    "Which companies had the most net insider buying in the last 90 days?":
      "newest-9",
  });
  assert.equal(questionKey("  What’s   new?! "), "what's new");
});
