// Run with `node --test tests/unit/redirects.test.mjs`. next.config.ts is
// transpiled with the typescript package and imported from a data: URL (it
// imports a type only, which the transpile drops).
//
// What this holds in place (2026-12-11): /answers and /data-sources, the
// addresses an outside SEO audit expected for the published answers and the
// methods page, redirect for good (308) to pages that exist; and no
// redirect points at a route the app does not have.
import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import ts from "typescript";

const FRONTEND = fileURLToPath(new URL("../../", import.meta.url));

async function loadConfig() {
  const source = readFileSync(join(FRONTEND, "next.config.ts"), "utf8");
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
    "next.config.ts grew a runtime import; load it another way",
  );
  const url = `data:text/javascript;base64,${Buffer.from(out).toString("base64")}`;
  return (await import(url)).default;
}

const config = await loadConfig();
const redirects = await config.redirects();

test("/answers and /data-sources redirect for good to the real pages", () => {
  const bySource = Object.fromEntries(redirects.map((r) => [r.source, r]));
  assert.deepEqual(
    [bySource["/answers"]?.destination, bySource["/answers"]?.permanent],
    ["/ask-socrates/answers", true],
  );
  assert.deepEqual(
    [
      bySource["/data-sources"]?.destination,
      bySource["/data-sources"]?.permanent,
    ],
    ["/methods", true],
  );
});

test("every redirect points at a route the app has", () => {
  for (const { source, destination } of redirects) {
    const path = destination.split("?")[0].replace(/^\//, "");
    assert.ok(
      existsSync(join(FRONTEND, "app", path, "page.tsx")),
      `${source} -> ${destination}: no app/${path}/page.tsx`,
    );
  }
});
