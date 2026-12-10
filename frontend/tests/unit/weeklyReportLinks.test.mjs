// Run with `npm run test:unit`. lib/weeklyReportLinks.ts is transpiled with
// the typescript package and imported from a data: URL (it imports nothing).
//
// What this holds in place (2026-12-09): the Weekly Snapshot pages are
// rendered on the server, which asks the API at its loopback address, and
// the API builds `pdf_url` from the host that asked. Printed as a link, it
// read http://localhost:8000/... in the HTML of /reports/weekly (31 links)
// and of every report's page. The pages build the address themselves, as a
// path on this site.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import ts from "typescript";

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, "..", "..");

async function load(rel) {
  const source = readFileSync(join(root, rel), "utf8");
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

const { weeklyPdfPath, weeklyPrintPath } = await load(
  "lib/weeklyReportLinks.ts",
);

test("a week's PDF and print view are paths on this site", () => {
  assert.equal(
    weeklyPdfPath("2026-12-04"),
    "/api/reports/weekly/2026-12-04/pdf/",
  );
  assert.equal(
    weeklyPrintPath("2026-12-04"),
    "/api/reports/weekly/2026-12-04/",
  );
  for (const path of [
    weeklyPdfPath("2026-12-04"),
    weeklyPrintPath("2026-12-04"),
  ])
    assert.ok(path.startsWith("/") && !path.includes("://"));
});

test("the report pages do not print the API's own address as a link", () => {
  for (const rel of [
    join("app", "reports", "weekly", "page.tsx"),
    join("app", "reports", "weekly", "[week_ending]", "page.tsx"),
  ]) {
    const source = readFileSync(join(root, rel), "utf8");
    assert.ok(
      !/href=\{[^}]*(pdf_url|html_url)/.test(source),
      `${rel} links pdf_url or html_url: the API builds it from the host that asked`,
    );
    assert.ok(source.includes("weeklyPdfPath("), `${rel} builds the PDF path`);
  }
});
