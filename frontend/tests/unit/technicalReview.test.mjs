// Run with `node --test tests/unit/technicalReview.test.mjs`.
// lib/technicalReview.ts is transpiled with the typescript package and
// imported from a data: URL (it imports nothing at run time).
//
// What these hold in place (SEO plan, 2026-12-09, the owner's decisions):
// a reviewed guide says "Technical review: a professional geologist
// (P.Geo.), {date}", the geologist is not named, no guide carries
// reviewedBy markup, and every guide in the date map renders the line for
// its own path.
import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync, readdirSync } from "node:fs";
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

const { TECHNICAL_REVIEWS, technicalReviewLine, longDate } = await load(
  "../../lib/technicalReview.ts",
);

const GUIDES = new URL("../../app/guides/", import.meta.url);

test("the line names the role, never a person", () => {
  assert.equal(
    technicalReviewLine("/guides/gold-grade-explained"),
    "Technical review: a professional geologist (P.Geo.), December 9, 2026",
  );
  assert.equal(technicalReviewLine("/guides/junior-mining-newsletters"), null);
  assert.equal(longDate("2027-01-05"), "January 5, 2027");
});

test("every reviewed guide exists and renders the line for its own path", () => {
  for (const [path, date] of Object.entries(TECHNICAL_REVIEWS)) {
    assert.match(date, /^\d{4}-\d{2}-\d{2}$/, path);
    const slug = path.replace(/^\/guides\//, "");
    const file = new URL(`${slug}/page.tsx`, GUIDES);
    assert.ok(existsSync(file), `${path} has no page`);
    assert.ok(
      readFileSync(file, "utf8").includes(
        `<TechnicalReviewLine path="${path}" />`,
      ),
      `${path} does not render its review line`,
    );
  }
});

test("no guide renders a review line for a path not in the map", () => {
  for (const slug of readdirSync(GUIDES)) {
    const file = new URL(`${slug}/page.tsx`, GUIDES);
    if (!existsSync(file)) continue;
    const src = readFileSync(file, "utf8");
    for (const m of src.matchAll(/<TechnicalReviewLine path="([^"]+)"/g)) {
      assert.equal(m[1], `/guides/${slug}`, `${slug} renders ${m[1]}`);
      assert.ok(TECHNICAL_REVIEWS[m[1]], `${m[1]} is not in the map`);
    }
  }
});

test("no guide carries reviewedBy markup", () => {
  for (const slug of readdirSync(GUIDES)) {
    const file = new URL(`${slug}/page.tsx`, GUIDES);
    if (!existsSync(file)) continue;
    assert.ok(
      !readFileSync(file, "utf8").includes("reviewedBy"),
      `${slug} has reviewedBy`,
    );
  }
});
