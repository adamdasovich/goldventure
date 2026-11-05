// Run with `npm run test:unit`. lib/dataExportsApi.ts is transpiled with the
// typescript package, as in proxy.test.mjs, and imported from a data: URL.
// Its two imports (the API client and the file saver) are stubbed: the
// functions under test, toQuery and valuesFromHistory, use neither.
//
// The contract checked here is the server's, core/data_exports/filters.py:
// only a list or a date reads "*"; a choice answers it with a 400.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

const dataUrl = (js) =>
  `data:text/javascript;base64,${Buffer.from(js).toString("base64")}`;
const STUBS = {
  "@/lib/api": dataUrl(
    "export const apiFetch = () => {}; export const authorizedFetch = () => {}; export const hasStoredSession = () => false;",
  ),
  "@/lib/download": dataUrl(
    "export const filenameFrom = () => ''; export const saveBlob = () => {};",
  ),
};

const source = readFileSync(
  new URL("../../lib/dataExportsApi.ts", import.meta.url),
  "utf8",
);
const transpiled = ts.transpileModule(source, {
  compilerOptions: {
    module: ts.ModuleKind.ESNext,
    target: ts.ScriptTarget.ES2022,
    removeComments: true,
  },
}).outputText;

const specifiers = [...transpiled.matchAll(/\bfrom\s+["']([^"']+)["']/g)].map(
  (m) => m[1],
);
assert.deepEqual(
  specifiers.sort(),
  Object.keys(STUBS).sort(),
  `dataExportsApi.ts imports changed (${specifiers.join(", ")}); update the stubs in this test`,
);
let js = transpiled;
for (const [name, url] of Object.entries(STUBS)) {
  js = js.replace(new RegExp(`(["'])${name}\\1`), `"${url}"`);
}
const { toQuery, valuesFromHistory } = await import(dataUrl(js));

// The insider-trades export's shape: a view (choice with a default), a list
// whose default is not empty, a date window, a yes/no and a number.
const DEF = {
  key: "insiders",
  filters: [
    {
      name: "view",
      kind: "choice",
      default: "trades",
      options: [
        { value: "trades", label: "Trades" },
        { value: "monthly", label: "Months" },
      ],
    },
    { name: "categories", kind: "multi", default: ["open_market"] },
    { name: "since", kind: "date", default: "2025-11-05" },
    { name: "watchlist", kind: "bool", default: false },
    { name: "min_value", kind: "number", default: null },
  ],
};

test("a choice newer than the history row takes its default, not '*'", () => {
  const values = valuesFromHistory(DEF, {
    categories: ["open_market"],
    since: "2025-11-05",
    watchlist: false,
  });
  assert.equal(values.view, "trades");
  const query = new URLSearchParams(toQuery(DEF, values));
  assert.equal(query.get("view"), null);
  assert.ok(![...query.values()].includes("*"), toQuery(DEF, values));
});

test("a cleared list and a cleared date still go as '*'", () => {
  const values = valuesFromHistory(DEF, { view: "monthly", watchlist: true });
  assert.deepEqual(values.categories, []);
  assert.equal(values.since, null);
  const query = new URLSearchParams(toQuery(DEF, values));
  assert.equal(query.get("categories"), "*");
  assert.equal(query.get("since"), "*");
  assert.equal(query.get("view"), "monthly");
  assert.equal(query.get("watchlist"), "1");
});

test("an emptied choice is left to the server's default", () => {
  const query = new URLSearchParams(
    toQuery(DEF, {
      view: null,
      categories: ["open_market"],
      since: "2025-11-05",
      watchlist: false,
      min_value: null,
    }),
  );
  assert.equal(query.toString(), "");
});
