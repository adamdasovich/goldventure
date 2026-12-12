// Run with `npm run test:unit`. lib/catalystStrip.ts is transpiled with the
// typescript package and imported from a data: URL (it imports nothing).
//
// What these hold in place (the profile's A/B arm B, 2026-12-11): four cards
// in one order whatever is on file; the conviction card shows only the
// anonymous summary's label and score (never a gated dollar figure) and says
// so in words when there is none; the financing card prefers an open round
// to a closed one and leaves out a cancelled one; the technical card takes
// the newer of the drill row and the report; the Socrates card asks the
// profile chips' "How it is funded" wording, which passed the preset check.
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

const { catalystCards, cadCompact, cadPrice, shortDate } = await load(
  "../../lib/catalystStrip.ts",
);

const BASE = {
  companyId: 2,
  companyName: "1911 Gold Corporation",
  conviction: null,
  insiderCovered: false,
  financings: [],
  drill: null,
  report: null,
  socratesQuestion:
    "How has 1911 Gold Corporation been funding itself, and on what terms?",
};

const card = (cards, key) => cards.find((c) => c.key === key);

test("four cards, in one order, with nothing on file", () => {
  const cards = catalystCards(BASE);
  assert.deepEqual(
    cards.map((c) => c.key),
    ["insiders", "financing", "technical", "socrates"],
  );
  assert.equal(card(cards, "insiders").value, "Not on file");
  assert.equal(card(cards, "insiders").tab, null);
  assert.equal(card(cards, "financing").value, "None on file");
  assert.equal(card(cards, "technical").value, "None on file");
  for (const c of cards.slice(0, 3)) assert.equal(c.cta, null, c.key);
});

test("conviction: the label and score, or words when there was no trade", () => {
  const scored = catalystCards({
    ...BASE,
    insiderCovered: true,
    conviction: { label: "Selling", score: 37, as_of: "2026-12-09" },
  });
  const c = card(scored, "insiders");
  assert.equal(c.value, "Selling");
  assert.equal(
    c.detail,
    "Score 37 of 100, where 50 is no lean; as of Dec 9, 2026",
  );
  assert.equal(c.tab, "insiders");
  assert.equal(c.cta, "Insider trades");
  assert.ok(!/\$/.test(c.detail), "no dollar figure");
  const quiet = card(
    catalystCards({ ...BASE, insiderCovered: true, conviction: null }),
    "insiders",
  );
  assert.equal(quiet.value, "No open-market trades");
});

test("financing: an open round before a closed one; cancelled ones left out", () => {
  const financings = [
    {
      id: 281,
      status: "closed",
      financing_type: "bought_deal",
      amount_raised_usd: "35650000.00",
      announced_date: "2026-06-16",
      closing_date: "2026-07-29",
    },
    {
      id: 900,
      status: "cancelled",
      financing_type: "private_placement",
      amount_raised_usd: "99000000.00",
      announced_date: "2026-12-01",
    },
    {
      id: 631,
      status: "announced",
      financing_type: "private_placement",
      amount_raised_usd: "14100000.00",
      price_per_share: "0.3500",
      announced_date: "2026-11-25",
      closing_date: "2026-12-17",
    },
  ];
  const open = card(catalystCards({ ...BASE, financings }), "financing");
  assert.equal(open.value, "Raising C$14.1M");
  assert.equal(
    open.detail,
    "Private placement at C$0.35; announced Nov 25, 2026; expected to close Dec 17, 2026",
  );
  assert.equal(open.tab, "financings");
  const closed = card(
    catalystCards({ ...BASE, financings: financings.slice(0, 2) }),
    "financing",
  );
  assert.equal(closed.value, "Last closed C$35.6M");
  assert.equal(closed.detail, "Bought deal, Jul 29, 2026; none open");
});

test("technical: the newer of the drill row and the report", () => {
  const drill = {
    date: "2026-11-04",
    interval: "68.24 g/t Au over 6.2 m",
    url: "https://example.com/release",
  };
  const report = {
    label: "NI 43-101 Technical Report",
    date: "2026-10-01",
    url: "https://example.com/report.pdf",
  };
  const byDrill = card(catalystCards({ ...BASE, drill, report }), "technical");
  assert.equal(byDrill.value, "68.24 g/t Au over 6.2 m");
  assert.equal(byDrill.detail, "Drill result, released Nov 4, 2026");
  assert.equal(byDrill.cta, "Read the release");
  assert.equal(byDrill.external, true);
  const byReport = card(
    catalystCards({
      ...BASE,
      drill,
      report: { ...report, date: "2026-12-01" },
    }),
    "technical",
  );
  assert.equal(byReport.value, "NI 43-101 Technical Report");
  assert.equal(byReport.detail, "Dated Dec 1, 2026");
  assert.equal(byReport.cta, "Open the report");
});

test("the Socrates card asks the profile's checked wording", () => {
  const s = card(catalystCards(BASE), "socrates");
  assert.equal(s.question, BASE.socratesQuestion);
  // The wording has one home, lib/socrates.ts fundingPrompt, which
  // companyPrompts' "How it is funded" chip and the profile's strip both use.
  const read = (rel) =>
    readFileSync(new URL(rel, import.meta.url), "utf8").replace(/\s+/g, " ");
  const prompts = read("../../lib/socrates.ts");
  assert.ok(
    prompts.includes(
      "return `How has ${name} been funding itself, and on what terms?`;",
    ),
    "fundingPrompt's words changed: rerun `npm run presets` and the check",
  );
  assert.ok(prompts.includes("prompt: fundingPrompt(name)"));
  assert.ok(
    read("../../app/companies/[id]/renderProfile.tsx").includes(
      "socratesQuestion: fundingPrompt(company.name)",
    ),
    "the profile's strip no longer takes its question from fundingPrompt",
  );
  assert.ok(
    !read("../../lib/catalystStrip.ts").includes("been funding itself"),
    "the strip types the wording again",
  );
});

test("money, prices and days are written the site's way", () => {
  assert.equal(cadCompact(14100000), "C$14.1M");
  assert.equal(cadCompact(850000), "C$850K");
  assert.equal(cadCompact(2000000), "C$2M");
  assert.equal(cadCompact(1250000000), "C$1.25B");
  assert.equal(cadPrice(0.35), "C$0.35");
  assert.equal(cadPrice(0.075), "C$0.075");
  assert.equal(shortDate("2026-01-05"), "Jan 5, 2026");
  assert.equal(shortDate("not a day"), null);
});
