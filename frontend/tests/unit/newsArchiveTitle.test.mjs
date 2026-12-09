// Run with `node --test tests/unit/newsArchiveTitle.test.mjs`.
// lib/newsArchiveTitle.ts is transpiled with the typescript package and
// imported from a data: URL (it imports nothing at run time).
//
// What these hold in place (SEO plan, 2026-12-09, the news archive title
// test): which companies carry the dated title, that the control is the
// title the archives had before, that no title passes 70 characters, and
// that a month in a title is never a future one.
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
  TITLE_MAX,
  newsTitleArm,
  releaseMonth,
  controlNewsTitle,
  datedNewsTitle,
  newsArchiveTitle,
} = await load("../../lib/newsArchiveTitle.ts");

const TODAY = new Date("2026-12-09T15:00:00Z");

test("even ids carry the dated title, odd ids the control", () => {
  assert.equal(newsTitleArm(2), "dated");
  assert.equal(newsTitleArm(343), "control");
  assert.equal(newsTitleArm(0), "dated");
  assert.equal(newsTitleArm(Number.NaN), "control");
});

test("the control is the title the archives had before the test", () => {
  assert.equal(
    controlNewsTitle("Fox Tungsten Ltd.", "TSXV: FOXT"),
    "Fox Tungsten Ltd. (TSXV: FOXT) News Releases & Press Releases",
  );
  assert.equal(
    controlNewsTitle("Laiva Gold", ""),
    "Laiva Gold News Releases & Press Releases",
  );
  // Past 70 characters it drops "& Press Releases", then the listing.
  const long = controlNewsTitle(
    "Argentina Lithium & Energy Corp. Holdings",
    "TSXV: LIT",
  );
  assert.equal(
    long,
    "Argentina Lithium & Energy Corp. Holdings (TSXV: LIT) News Releases",
  );
  assert.ok(long.length <= TITLE_MAX);
});

test("the dated title opens with the name and News, then the newest month", () => {
  assert.equal(
    datedNewsTitle("Fox Tungsten Ltd.", "TSXV: FOXT", "2026-12-03", TODAY),
    "Fox Tungsten Ltd. News & Press Releases, December 2026 (TSXV: FOXT)",
  );
  // A quiet company's title says how old its newest release is.
  assert.equal(
    datedNewsTitle("Laiva Gold", "TSXV: LAIV", "2025-03-14", TODAY),
    "Laiva Gold News & Press Releases, March 2025 (TSXV: LAIV)",
  );
});

test("the dated title gives up the listing, then the month, to fit", () => {
  const name = "Avalon Advanced Materials Inc.";
  const withListing = `${name} News & Press Releases, September 2026 (TSX: AVL)`;
  assert.ok(withListing.length > TITLE_MAX);
  assert.equal(
    datedNewsTitle(name, "TSX: AVL", "2026-09-30", TODAY),
    `${name} News & Press Releases, September 2026`,
  );
  const longer = "Argentina Lithium & Energy Corporation of the Americas";
  const title = datedNewsTitle(longer, "TSXV: LIT", "2026-09-30", TODAY);
  assert.ok(title.length <= TITLE_MAX, title);
  assert.ok(title.startsWith(longer));
});

test("no date, a bad date or a future date puts no month in the title", () => {
  assert.equal(releaseMonth("2026-12-09", TODAY), "December 2026");
  assert.equal(releaseMonth("2026-12-10", TODAY), "");
  assert.equal(releaseMonth("2027-01-04", TODAY), "");
  assert.equal(releaseMonth("2026-13-01", TODAY), "");
  assert.equal(releaseMonth("", TODAY), "");
  assert.equal(releaseMonth(null, TODAY), "");
  assert.equal(
    datedNewsTitle("Laiva Gold", "TSXV: LAIV", null, TODAY),
    "Laiva Gold News & Press Releases (TSXV: LAIV)",
  );
  assert.equal(
    datedNewsTitle("Laiva Gold", "", "2027-02-01", TODAY),
    "Laiva Gold News & Press Releases",
  );
});

test("the archive's title follows the company's arm", () => {
  assert.equal(
    newsArchiveTitle(
      { id: 2, name: "1911 Gold Corporation" },
      "TSXV: AUMB",
      "2026-12-03",
      TODAY,
    ),
    // 71 characters with the listing, so the listing is given up.
    "1911 Gold Corporation News & Press Releases, December 2026",
  );
  assert.equal(
    newsArchiveTitle(
      { id: 343, name: "Fox Tungsten Ltd." },
      "TSXV: FOXT",
      "2026-12-03",
      TODAY,
    ),
    "Fox Tungsten Ltd. (TSXV: FOXT) News Releases & Press Releases",
  );
});
