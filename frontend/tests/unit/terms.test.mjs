// Run with `node --test tests/unit/terms.test.mjs`. lib/terms.ts and
// lib/siteDisclaimer.ts are transpiled with the typescript package and
// imported from data: URLs (neither imports anything at run time).
//
// What these hold in place (SEO plan, 2026-12-09): /terms is a draft until
// TERMS_IN_FORCE is set, and while it is, next.config.ts sends it noindex,
// the sitemap leaves it out and no page links it; once in force, all three
// turn round together. The site-wide disclaimer is under every page but
// the full-height chat page and the admin and embed routes.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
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

const { TERMS_IN_FORCE, TERMS_UPDATED } = await load("../../lib/terms.ts");
const { SITE_DISCLAIMER, showsDisclaimer } = await load(
  "../../lib/siteDisclaimer.ts",
);

const read = (rel) => readFileSync(new URL(rel, import.meta.url), "utf8");
const FRONTEND = fileURLToPath(new URL("../../", import.meta.url));

function sourceFiles(dir, out = []) {
  for (const name of readdirSync(dir)) {
    if (name === "node_modules" || name.startsWith(".")) continue;
    const path = join(dir, name);
    if (statSync(path).isDirectory()) sourceFiles(path, out);
    else if (/\.(tsx?|mjs)$/.test(name)) out.push(path);
  }
  return out;
}

test("the terms' date is a real ISO date", () => {
  assert.match(TERMS_UPDATED, /^\d{4}-\d{2}-\d{2}$/);
  assert.ok(!Number.isNaN(Date.parse(TERMS_UPDATED)));
});

test("next.config.ts sends /terms noindex exactly while it is a draft", () => {
  const config = read("../../next.config.ts");
  const hasHeader =
    /source:\s*"\/terms",\s*headers:\s*\[\{\s*key:\s*"X-Robots-Tag"/.test(
      config,
    );
  assert.equal(hasHeader, !TERMS_IN_FORCE);
});

test("the sitemap lists /terms only once it is in force", () => {
  const sitemap = read("../../lib/sitemapEntries.ts");
  assert.equal(/["'`][^"'`]*\/terms["'`]/.test(sitemap), TERMS_IN_FORCE);
});

test("the homepage footer links /terms exactly once it is in force", () => {
  const home = read("../../app/HomeClient.tsx");
  assert.equal(home.includes('href="/terms"'), TERMS_IN_FORCE);
});

test("the line under every page links the terms and the privacy policy", () => {
  const line = read("../../components/SiteDisclaimer.tsx");
  assert.ok(line.includes('href="/privacy"'));
  assert.ok(line.includes('href="/terms"'));
  assert.match(line, /\{TERMS_IN_FORCE && \(\s*<Link href="\/terms"/);
});

test("no page links /terms while it is a draft", () => {
  if (TERMS_IN_FORCE) return;
  const linking = [
    ...sourceFiles(join(FRONTEND, "app")),
    ...sourceFiles(join(FRONTEND, "components")),
  ].filter((f) =>
    /href=["{`]*["'`]\/terms["'`#?]/.test(readFileSync(f, "utf8")),
  );
  assert.deepEqual(linking, []);
});

test("the disclaimer is the plan's sentence", () => {
  assert.equal(
    SITE_DISCLAIMER,
    "Information only, not investment advice. Data is extracted from company disclosure and may contain errors; check the source.",
  );
});

test("the disclaimer shows everywhere but the chat page, admin and embeds", () => {
  for (const path of [
    "/",
    "/companies/38-new-found-gold",
    "/ask-socrates/answers",
    "/ask-socrates/q/some-answer",
    "/guides/gold-grade-explained",
    "/administrators",
    null,
  ]) {
    assert.equal(showsDisclaimer(path), true, String(path));
  }
  for (const path of [
    "/ask-socrates",
    "/admin",
    "/admin/indexes",
    "/embed/chart/jmi",
  ]) {
    assert.equal(showsDisclaimer(path), false, path);
  }
});
