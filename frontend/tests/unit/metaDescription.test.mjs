// Run with `npm run test:unit`. lib/metaDescription.ts and lib/companySeo.ts
// are transpiled with the typescript package and imported from data: URLs,
// as briefingWhy.test.mjs does (neither imports anything at run time).
//
// What these hold in place (2026-12-08, Bing's "meta descriptions on many
// pages are too short"): a description grows only by sentences that fit
// under 160 characters and stops once it reaches 120; a list is a set of
// alternatives, first that fits; nothing is cut mid-word; and a company
// profile without projects reaches 120 with its tail.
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
  fitDescription,
  firstSentence,
  endSentence,
  dateSpan,
  monthYear,
  cutAtWord,
  withoutLegalForm,
  projectTitle,
  projectDisplayName,
  nameHasPlace,
  TITLE_MAX,
  DESCRIPTION_MIN,
  DESCRIPTION_MAX,
} = await load("../../lib/metaDescription.ts");
const { companyDescription } = await load("../../lib/companySeo.ts");

test("adds sentences until the minimum, never past the maximum", () => {
  const lead =
    "The length of mineralised rock a drill hole passed through, quoted with its grade.";
  const out = fitDescription(lead, [
    "Intercepts are the raw output of exploration and the main driver of junior share prices.",
    "Headline intercepts are chosen by the company.",
    "Defined in plain English for junior mining investors.",
  ]);
  // The first is too long to fit; the second fits and reaches 120.
  assert.equal(out, `${lead} Headline intercepts are chosen by the company.`);
  assert.ok(out.length >= DESCRIPTION_MIN && out.length <= DESCRIPTION_MAX);
});

test("a lead already long enough is left alone", () => {
  const lead = "x".repeat(130);
  assert.equal(fitDescription(lead, ["More words here."]), lead);
});

test("a list is alternatives: the first that fits, then the next entry", () => {
  const lead = "a".repeat(100);
  const out = fitDescription(lead, [
    ["b".repeat(70), "c".repeat(10)],
    "d".repeat(5),
  ]);
  assert.equal(out, `${lead} ${"c".repeat(10)} ${"d".repeat(5)}`);
});

test("nothing that fits leaves the lead as it was", () => {
  const lead = "a".repeat(100);
  assert.equal(fitDescription(lead, ["b".repeat(80), "", null]), lead);
});

test("first sentence stops at a real sentence end", () => {
  assert.equal(
    firstSentence("Grade is 0.5 g/t over 3.2 m. Then more follows here."),
    "Grade is 0.5 g/t over 3.2 m.",
  );
  assert.equal(firstSentence("No full stop at all"), "No full stop at all.");
  assert.equal(firstSentence("y".repeat(200) + ". Short."), "");
  assert.equal(firstSentence(undefined), "");
});

test("a tagline gets its full stop", () => {
  assert.equal(
    endSentence("Precision & Accuracy Assured"),
    "Precision & Accuracy Assured.",
  );
  assert.equal(
    endSentence("Plan better, build Together."),
    "Plan better, build Together.",
  );
});

test("date span reads months from the string", () => {
  assert.equal(monthYear("2024-03-05"), "March 2024");
  assert.equal(monthYear("2026-12-01T00:00:00Z"), "December 2026");
  assert.equal(
    dateSpan("Filings", "2024-03-05", "2026-11-28"),
    "Filings from March 2024 to November 2026.",
  );
  assert.equal(
    dateSpan("Filings", "2026-11-02", "2026-11-28"),
    "Filings from November 2026.",
  );
  assert.equal(dateSpan("Filings", null, null), "");
});

test("a title is cut at a word with its ellipsis counted", () => {
  const q =
    "Athena Gold Corporation is raising money. On what terms, and were insiders buying before it?";
  const cut = cutAtWord(q, TITLE_MAX - " · Ask Socrates".length);
  assert.equal(cut, "Athena Gold Corporation is raising money. On what…");
  assert.ok(`${cut} · Ask Socrates`.length <= TITLE_MAX);
  assert.equal(
    cutAtWord("Can you tell me about Nevgold", 55),
    "Can you tell me about Nevgold",
  );
  assert.equal(cutAtWord("Grades, widths, and more words here", 14), "Grades…");
});

test("a legal form comes off a company's name, and nothing else", () => {
  assert.equal(
    withoutLegalForm("Prospect Ridge Resources Corp."),
    "Prospect Ridge Resources",
  );
  assert.equal(
    withoutLegalForm("Regal Funds Management PTY Limited"),
    "Regal Funds Management",
  );
  assert.equal(
    withoutLegalForm("Visionary Copper and Gold Mines Inc."),
    "Visionary Copper and Gold Mines",
  );
  assert.equal(withoutLegalForm("Snowline Gold"), "Snowline Gold");
  assert.equal(
    withoutLegalForm("Limited Edition Metals"),
    "Limited Edition Metals",
  );
});

test("a company without projects reaches 120 with the long tail", () => {
  const d = companyDescription({
    name: "Athena Gold Corporation",
    ticker_symbol: "ATHA",
    exchange: "cse",
    projects: [],
  });
  assert.ok(d.length >= DESCRIPTION_MIN && d.length <= DESCRIPTION_MAX, d);
  assert.match(d, /insider filings/);
  const asx = companyDescription({
    name: "Southern Cross Gold Consolidated",
    ticker_symbol: "SX2",
    exchange: "asx",
    projects: [],
  });
  assert.doesNotMatch(asx, /insider filings/);
  assert.ok(asx.length <= DESCRIPTION_MAX, asx);
});

// Project pages (2026-12-08): two of 658 titles ran past 70 because the
// project name alone had no limit, and six dropped the company where
// leaving out a bracket would have kept it.
test("a project title keeps the company, then drops a bracket, then cuts", () => {
  assert.equal(
    projectTitle(
      "Rowan Property Gold Project",
      "West Red Lake Gold",
      "TSXV: WRLG",
    ),
    "Rowan Property Gold Project – West Red Lake Gold (TSXV: WRLG)",
  );
  assert.equal(
    projectTitle(
      "Mann Nickel Sulphide Project (Mann West and Mann Central Ni-Co-Pd-Pt Deposits) Nickel Project",
      "Canada Nickel",
      "TSXV: CNC",
    ),
    "Mann Nickel Sulphide Project Nickel Project – Canada Nickel",
  );
  assert.equal(
    projectTitle(
      "Caber Complex (Matagami Mining Camp) Zinc Project",
      "Nuvau Minerals Corp.",
      "TSXV: NMC",
    ),
    "Caber Complex Zinc Project – Nuvau Minerals Corp. (TSXV: NMC)",
  );
  const cut = projectTitle(
    "Ishkoday Property - Sturgeon River Mine Waste Pile and Tailings Gold Project",
    "Laurion Mineral Exploration Inc.",
    "TSXV: LME",
  );
  assert.equal(
    cut,
    "Ishkoday Property - Sturgeon River Mine Waste Pile and Tailings Gold…",
  );
  assert.ok(cut.length <= TITLE_MAX);
  // A name that fits alone, with no bracket to drop, stays whole.
  assert.equal(
    projectTitle(
      "Bayan Khundii and Dark Horse Gold Project",
      "Erdene Resource Development Corporation",
      "TSX: ERD",
    ),
    "Bayan Khundii and Dark Horse Gold Project",
  );
});

test("a verified province goes after the project's name, before the ticker is kept", () => {
  // The SEO plan's examples (2026-12-09).
  assert.equal(
    projectTitle(
      "Plata Silver Project",
      "Honey Badger Silver",
      "TSXV: TUF",
      "Yukon",
    ),
    "Plata Silver Project, Yukon – Honey Badger Silver (TSXV: TUF)",
  );
  assert.equal(
    projectTitle(
      "True North Gold Mine",
      "1911 Gold Corporation",
      "TSXV: AUMB",
      "Manitoba",
    ),
    "True North Gold Mine, Manitoba – 1911 Gold Corporation (TSXV: AUMB)",
  );
  // Too long with the ticker: the place stays, the ticker goes.
  assert.equal(
    projectTitle(
      "Nanisivik Mine Area",
      "Honey Badger Silver Corporation Inc.",
      "TSXV: TUF",
      "Nunavut",
    ),
    "Nanisivik Mine Area, Nunavut – Honey Badger Silver Corporation Inc.",
  );
  // Too long with the company's legal form: the form goes before the place
  // does (Eagle Plains, 71 characters with "Ltd." and no ticker).
  assert.equal(
    projectTitle(
      "Iron Range Gold Project",
      "Eagle Plains Resources Ltd.",
      "TSXV: EPL",
      "British Columbia",
    ),
    "Iron Range Gold Project, British Columbia – Eagle Plains Resources",
  );
  // No legal form to drop and still too long: the place goes, the company
  // and ticker stay (Sunrise Lake, 72 characters with the place).
  assert.equal(
    projectTitle(
      "Sunrise Lake Silver Project",
      "Honey Badger Silver",
      "TSXV: TUF",
      "Northwest Territories",
    ),
    "Sunrise Lake Silver Project – Honey Badger Silver (TSXV: TUF)",
  );
  // No place: as before.
  assert.equal(
    projectTitle(
      "Plata Silver Project",
      "Honey Badger Silver",
      "TSXV: TUF",
      "",
    ),
    "Plata Silver Project – Honey Badger Silver (TSXV: TUF)",
  );
});

// The page's name for a project (2026-12-09). Counted over the 1,326
// projects that day: 8 names say what they are before a closing bracket and
// 29 part-way through, and each was given "Project" a second time.
test("a project is named once: the metal and 'Project' only where the name lacks them", () => {
  const named = projectDisplayName;
  assert.equal(named("Plata", "Silver"), "Plata Silver Project");
  assert.equal(named("Eliza Silver", "Silver"), "Eliza Silver Project");
  assert.equal(named("  Plata  ", ""), "Plata Project");
  // already says what it is, at its end
  assert.equal(named("Rowan Property", "Gold"), "Rowan Property");
  assert.equal(named("True North Gold Mine", "Gold"), "True North Gold Mine");
  assert.equal(named("Caber Complex", "Zinc"), "Caber Complex");
  // at its end, before a bracket: the plan's four words
  for (const name of [
    "Yankee-Dundee Project (British Columbia)",
    "Pickle Crow Gold Project (30% interest)",
    "Greenstone Gold Mine (Hardrock)",
    "Despinassy Gold Project (DAC Gold Deposit)",
  ])
    assert.equal(named(name, "Gold"), name);
  // the wider list is for a last word only
  assert.equal(
    named("Caber Complex (Matagami Mining Camp)", "Zinc"),
    "Caber Complex (Matagami Mining Camp) Zinc Project",
  );
  assert.equal(
    named("Ying Mining District (Ying Property)", "Silver"),
    "Ying Mining District (Ying Property) Silver Project",
  );
  // part-way through the name
  for (const name of [
    "Savant Gold Project Ontario",
    "Gabbs Project, Nevada",
    "Klow Property, British Columbia",
    "Silver-1 Mine, Ecuador",
    "Project Shaakichiuwaanaan",
    "Holly Project- Guatemala",
  ])
    assert.equal(named(name, "Gold"), name);
  // words inside a bracket say nothing about the name
  assert.equal(
    named("Surebet (within Golddigger property)", "Gold"),
    "Surebet (within Golddigger property) Project",
  );
  assert.equal(
    named("Hyndman (Tremblay Project)", "Gold"),
    "Hyndman (Tremblay Project) Gold Project",
  );
  assert.equal(
    named("Surebet (Main Zone)", "Gold"),
    "Surebet (Main Zone) Gold Project",
  );
  // "Mine" as a place's own first word, or inside a longer phrase
  assert.equal(named("Mine Road", "Gold"), "Mine Road Gold Project");
  assert.equal(
    named("Mine Centre, Ontario Canada", "Gold"),
    "Mine Centre, Ontario Canada Gold Project",
  );
  assert.equal(
    named("Old Mine Creek", "Copper"),
    "Old Mine Creek Copper Project",
  );
});

test("a place the name already states is not said twice", () => {
  assert.equal(nameHasPlace("Gabbs Project, Nevada", "Nevada"), true);
  assert.equal(
    nameHasPlace("Reliance Gold Project, B.C.", "British Columbia"),
    true,
  );
  assert.equal(nameHasPlace("Treaty Creek (BC)", "British Columbia"), true);
  assert.equal(nameHasPlace("ABC Gold Project", "British Columbia"), false);
  assert.equal(nameHasPlace("Plata Silver Project", "Yukon"), false);
  assert.equal(nameHasPlace("Plata Silver Project", ""), false);
  assert.equal(
    projectTitle(
      "Gabbs Project, Nevada",
      "P2 Gold Inc.",
      "TSXV: PGLD",
      "Nevada",
    ),
    "Gabbs Project, Nevada – P2 Gold Inc. (TSXV: PGLD)",
  );
  assert.equal(
    projectTitle(
      "Reliance Gold Project, B.C.",
      "Endurance Gold Corporation",
      "TSXV: EDG",
      "British Columbia",
    ),
    "Reliance Gold Project, B.C. – Endurance Gold Corporation (TSXV: EDG)",
  );
});

test("British Columbia is 'BC' where the long form cannot fit", () => {
  // Fits spelled out: spelled out.
  assert.equal(
    projectTitle(
      "Iron Range Gold Project",
      "Eagle Plains Resources Ltd.",
      "TSXV: EPL",
      "British Columbia",
    ),
    "Iron Range Gold Project, British Columbia – Eagle Plains Resources",
  );
  // No form with "British Columbia" fits (the shortest is 72): "BC", with
  // the ticker back.
  const t = projectTitle(
    "Kitsault Valley Silver-Gold Project",
    "Dolly Varden Silver Corporation",
    "TSXV: DV",
    "British Columbia",
  );
  assert.equal(
    t,
    "Kitsault Valley Silver-Gold Project, BC – Dolly Varden Silver",
  );
  assert.ok(t.length <= TITLE_MAX);
  // A province with no short form is still given up when nothing fits.
  assert.equal(
    projectTitle(
      "Sunrise Lake Silver Project",
      "Honey Badger Silver",
      "TSXV: TUF",
      "Northwest Territories",
    ),
    "Sunrise Lake Silver Project – Honey Badger Silver (TSXV: TUF)",
  );
});

test("a place stated only in the name's bracket comes back when the bracket goes", () => {
  // 2026-12-09: with the bracket the shortest form is 71 characters; the
  // title dropped the bracket and the province went with it.
  const t = projectTitle(
    "Yankee-Dundee Project (British Columbia)",
    "Stillwater Critical Minerals",
    "TSXV: PGE",
    "British Columbia",
  );
  assert.equal(
    t,
    "Yankee-Dundee Project, British Columbia – Stillwater Critical Minerals",
  );
  assert.ok(t.length <= TITLE_MAX);
  // The short form where the long one cannot fit beside the company.
  assert.equal(
    projectTitle(
      "Kitsault Valley Silver-Gold Project (British Columbia)",
      "Dolly Varden Silver Corporation",
      "TSXV: DV",
      "British Columbia",
    ),
    "Kitsault Valley Silver-Gold Project, BC – Dolly Varden Silver",
  );
  // The whole name fits: the bracket stays and nothing is said twice.
  assert.equal(
    projectTitle(
      "Cora (Arizona) Copper Project",
      "T2 Metals Corp.",
      "",
      "Arizona",
    ),
    "Cora (Arizona) Copper Project – T2 Metals Corp.",
  );
  // A bracket that says something else changes nothing: no place is added
  // that the name outside the bracket already states.
  assert.equal(
    projectTitle(
      "Gabbs Project, Nevada (Sullivan Zone)",
      "P2 Gold Inc.",
      "TSXV: PGLD",
      "Nevada",
    ),
    "Gabbs Project, Nevada (Sullivan Zone) – P2 Gold Inc. (TSXV: PGLD)",
  );
});
