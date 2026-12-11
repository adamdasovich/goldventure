// Run with `npm run test:unit`. lib/sitemapGroups.ts is transpiled with the
// typescript package and imported from a data: URL (it imports nothing).
//
// 2026-12-11 (SEO audit B2): /sitemap.xml became an index of one sitemap per
// page template, so Search Console and Bing report indexed pages per
// template. Every address goes to exactly one group; the children together
// hold what the single sitemap held.
import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import ts from "typescript";

const root = new URL("../../", import.meta.url);
const read = (rel) => readFileSync(new URL(rel, root), "utf8");

const out = ts.transpileModule(read("lib/sitemapGroups.ts"), {
  compilerOptions: {
    module: ts.ModuleKind.ESNext,
    target: ts.ScriptTarget.ES2022,
    removeComments: true,
  },
}).outputText;
assert.equal(
  [...out.matchAll(/\bfrom\s+["']([^"']+)["']/g)].length,
  0,
  "lib/sitemapGroups.ts now imports something; stub it in this test",
);
const {
  SITEMAP_GROUPS,
  sitemapGroup,
  childSitemapPath,
  entriesOf,
  groupsWithEntries,
  sitemapIndexXml,
} = await import(
  `data:text/javascript;base64,${Buffer.from(out).toString("base64")}`
);

const BASE = "https://juniorminingintelligence.com";

test("each template has its own group", () => {
  const cases = {
    "/": "pages",
    "/companies": "pages",
    "/about": "pages",
    "/news/gold": "pages",
    "/ask-socrates": "pages",
    "/store/product/x": "pages",
    "/companies/31-atex-resources": "companies",
    "/companies/31-atex-resources/financing": "companies",
    "/companies/31-atex-resources/news": "company-news",
    "/companies/176-honey-badger-silver/projects/515": "projects",
    "/companies/commodity/copper": "commodities",
    "/companies/commodity/copper/tsxv": "commodities",
    "/insiders": "insiders",
    "/insiders/1234567": "insiders",
    "/ask-socrates/answers": "answers",
    "/ask-socrates/q/some-question-218": "answers",
    "/guides": "guides",
    "/guides/how-to-interpret-mining-drill-results": "guides",
    "/glossary/assay": "glossary",
    "/reports/weekly/2026-12-04": "reports",
    "/reports/financings/2026-11": "reports",
    "/services/12-some-lab": "services",
    "/indexes/jmi": "indexes",
    "/indexes/jmi/": "indexes",
  };
  for (const [path, group] of Object.entries(cases)) {
    assert.equal(sitemapGroup(path), group, path);
  }
  const hit = new Set(Object.values(cases));
  assert.deepEqual(
    [...SITEMAP_GROUPS].filter((g) => !hit.has(g)),
    [],
    "a group no case reaches",
  );
});

test("every address lands in one of the listed groups", () => {
  for (const path of ["/x", "/insidersx", "/glossaryy", "/companiesx/1"]) {
    assert.ok(SITEMAP_GROUPS.includes(sitemapGroup(path)), path);
  }
  assert.equal(sitemapGroup("/insidersx"), "pages");
});

test("a group's entries are the ones its addresses map to", () => {
  const entries = [
    { url: `${BASE}/companies/1-a` },
    { url: `${BASE}/companies/1-a/news` },
    { url: `${BASE}/companies/2-b` },
    { url: `${BASE}/guides/x` },
  ];
  assert.deepEqual(
    entriesOf(entries, "companies").map((e) => e.url),
    [`${BASE}/companies/1-a`, `${BASE}/companies/2-b`],
  );
  const all = SITEMAP_GROUPS.flatMap((g) => entriesOf(entries, g));
  assert.equal(all.length, entries.length);
});

test("the index lists groups with entries, newest lastmod first found", () => {
  const groups = groupsWithEntries([
    { url: `${BASE}/guides/a`, lastModified: "2026-12-01" },
    { url: `${BASE}/guides/b`, lastModified: new Date("2026-12-09T10:00:00Z") },
    { url: `${BASE}/companies/1-a` },
    { url: `${BASE}/`, lastModified: "not a date" },
  ]);
  assert.deepEqual(groups, [
    { group: "pages", lastmod: "" },
    { group: "companies", lastmod: "" },
    { group: "guides", lastmod: "2026-12-09T10:00:00.000Z" },
  ]);
  const xml = sitemapIndexXml(BASE, groups);
  assert.match(
    xml,
    /^<\?xml version="1\.0" encoding="UTF-8"\?>\n<sitemapindex /,
  );
  assert.ok(
    xml.includes(
      `<sitemap><loc>${BASE}/sitemaps/sitemap/guides.xml</loc><lastmod>2026-12-09T10:00:00.000Z</lastmod></sitemap>`,
    ),
  );
  assert.ok(
    xml.includes(
      `<sitemap><loc>${BASE}/sitemaps/sitemap/pages.xml</loc></sitemap>`,
    ),
  );
  assert.equal((xml.match(/<sitemap>/g) || []).length, 3);
  assert.equal(childSitemapPath("projects"), "/sitemaps/sitemap/projects.xml");
});

test("the index and the children read one source; no root sitemap route", () => {
  assert.equal(existsSync(new URL("app/sitemap.ts", root)), false);
  const index = read("app/sitemap.xml/route.ts");
  const children = read("app/sitemaps/sitemap.ts");
  for (const src of [index, children]) {
    assert.match(src, /allSitemapEntries/);
    assert.match(src, /export const revalidate = 3600;/);
  }
  assert.match(children, /generateSitemaps/);
  assert.match(read("app/robots.ts"), /\/sitemap\.xml`/);
});
