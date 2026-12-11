// Run with `node --test tests/unit/countFloors.test.mjs`.
//
// What this holds in place (SEO plan, 2026-12-09): a count in prose
// ("400+ junior mining companies", "100+ mining terms") comes from
// lib/countFloors.ts, never typed into a page. "500+ companies" sat in
// /investor-tools' share text and "60+ terms" on /about and elsewhere with
// 423 companies and 114 terms on file. The scan reads string literals,
// template text and JSX text with the TypeScript parser, so a comment that
// quotes an old figure does not count.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import ts from "typescript";

const FRONTEND = fileURLToPath(new URL("../../", import.meta.url));
const ALLOWED = new Set(["lib/countFloors.ts", "lib/platformStats.ts"]);
// The singular counts too, as a noun's modifier ("400+ company dataset",
// "400+ company profiles": seven of them passed the plural-only pattern
// until 2026-12-09).
const TYPED_FLOOR =
  /\b\d[\d,]*\+\s+(?:(?:[A-Za-z-]+\s+){0,3}(?:companies|miners|stocks|terms|reports|releases|filings|documents|definitions)\b|(?:[A-Za-z-]+\s+){0,2}company\s+[a-z])/;

function sourceFiles(dir, out = []) {
  for (const name of readdirSync(dir)) {
    if (name === "node_modules" || name.startsWith(".")) continue;
    const path = join(dir, name);
    if (statSync(path).isDirectory()) sourceFiles(path, out);
    else if (/\.(tsx?|mjs)$/.test(name)) out.push(path);
  }
  return out;
}

function proseIn(path) {
  const text = readFileSync(path, "utf8");
  const file = ts.createSourceFile(
    path,
    text,
    ts.ScriptTarget.Latest,
    true,
    path.endsWith("x") ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
  );
  const found = [];
  const visit = (node) => {
    if (
      ts.isStringLiteral(node) ||
      ts.isNoSubstitutionTemplateLiteral(node) ||
      ts.isTemplateHead(node) ||
      ts.isTemplateMiddle(node) ||
      ts.isTemplateTail(node) ||
      ts.isJsxText(node)
    ) {
      found.push({ text: node.text ?? node.getText(), pos: node.getStart() });
    }
    ts.forEachChild(node, visit);
  };
  visit(file);
  return found.map((f) => ({
    ...f,
    line: file.getLineAndCharacterOfPosition(f.pos).line + 1,
  }));
}

test("no page types a count floor of its own", () => {
  const offenders = [];
  for (const dir of ["app", "components", "lib"]) {
    for (const path of sourceFiles(join(FRONTEND, dir))) {
      const rel = relative(FRONTEND, path).replaceAll("\\", "/");
      if (ALLOWED.has(rel)) continue;
      for (const { text, line } of proseIn(path)) {
        const m = TYPED_FLOOR.exec(text);
        if (m) offenders.push(`${rel}:${line}: ${m[0]}`);
      }
    }
  }
  assert.deepEqual(offenders, []);
});

// An index level typed into prose goes stale with the next close: the guides
// hub's card said "what a level of 726 means" while the JMI closed at 572.6
// (2026-12-10). The guide's own worked example ("A level of 800 means ...
// 20% less") is arithmetic on the base, not a reading, and is the one place
// allowed.
const TYPED_LEVEL = /\blevel of \d[\d,.]*\s+means\b/i;
const LEVEL_EXAMPLE = /A level of 800 means the group's share prices/;

test("no page types an index level", () => {
  const offenders = [];
  for (const dir of ["app", "components", "lib"]) {
    for (const path of sourceFiles(join(FRONTEND, dir))) {
      const rel = relative(FRONTEND, path).replaceAll("\\", "/");
      for (const { text, line } of proseIn(path)) {
        const m = TYPED_LEVEL.exec(text);
        if (m && !LEVEL_EXAMPLE.test(text))
          offenders.push(`${rel}:${line}: ${m[0]}`);
      }
    }
  }
  assert.deepEqual(offenders, []);
});

test("the floors are round figures with a plus", () => {
  const all = readFileSync(join(FRONTEND, "lib/countFloors.ts"), "utf8");
  const src = all.slice(all.indexOf("export const FLOORS"));
  const values = [...src.matchAll(/:\s*"([^"]+)"/g)].map((m) => m[1]);
  assert.ok(values.length >= 4, "floors not found");
  for (const v of values) assert.match(v, /^\d{1,3}(,\d{3})*\+$/, v);
});
