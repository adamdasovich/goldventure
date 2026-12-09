// Run with `node --test tests/unit/commodityExchange.test.mjs`.
// lib/commodityExchange.ts is transpiled with the typescript package and
// imported from a data: URL (it imports nothing at run time).
//
// What these hold in place (SEO plan, 2026-12-09, the commodity x exchange
// test): only the three listed pairs are pages, titles stay within 70
// characters and descriptions within 160, and the market-value figures
// count only companies with a close and a share count on file.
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
  EXCHANGE_PAGES,
  EXCHANGE_INFO,
  EXCHANGE_TITLE_MAX,
  MIN_EXCHANGE_COMPANIES,
  isExchangePage,
  exchangePagesFor,
  onExchange,
  exchangeTitle,
  exchangeH1,
  exchangeDescription,
  capOf,
  capFigures,
  largestByCap,
} = await load("../../lib/commodityExchange.ts");

test("three pairs are pages, and every one has its exchange described", () => {
  assert.equal(EXCHANGE_PAGES.length, 3);
  assert.equal(MIN_EXCHANGE_COMPANIES, 10);
  assert.ok(isExchangePage("gold", "tsxv"));
  assert.ok(isExchangePage("gold", "tsx"));
  assert.ok(isExchangePage("copper", "tsxv"));
  assert.ok(!isExchangePage("copper", "tsx"));
  assert.ok(!isExchangePage("gold", "TSXV"));
  assert.ok(!isExchangePage("lithium", "asx"));
  for (const page of EXCHANGE_PAGES) assert.ok(EXCHANGE_INFO[page.exchange]);
  assert.deepEqual(
    exchangePagesFor("gold").map((p) => p.exchange),
    ["tsxv", "tsx"],
  );
  assert.deepEqual(exchangePagesFor("silver"), []);
});

test("titles name the exchange first and stay within 70 characters", () => {
  assert.equal(
    exchangeTitle("Gold", "tsxv", 191),
    "TSXV Gold Stocks: 191 Junior Gold Companies on the TSX Venture",
  );
  assert.equal(
    exchangeTitle("Gold", "tsx", 33),
    "TSX Gold Stocks: 33 Gold Mining Companies Listed in Toronto",
  );
  assert.equal(
    exchangeTitle("Copper", "tsxv", 82),
    "TSXV Copper Stocks: 82 Junior Copper Companies on the TSX Venture",
  );
  assert.equal(
    exchangeH1("Gold", "tsxv"),
    "TSXV Gold Stocks: Junior Gold Companies on the TSX Venture",
  );
  for (const label of ["Gold", "Copper", "Silver", "Critical Minerals"]) {
    for (const exchange of Object.keys(EXCHANGE_INFO)) {
      const title = exchangeTitle(label, exchange, 1234);
      assert.ok(title.length <= EXCHANGE_TITLE_MAX, title);
    }
  }
  // A long label gives up the place, not the count.
  assert.equal(
    exchangeTitle("Critical Minerals", "tsxv", 140),
    "TSXV Critical Minerals Stocks: 140 Critical Minerals Companies",
  );
});

test("descriptions open with the count and fit 120 to 160 characters", () => {
  for (const [label, exchange, count] of [
    ["Gold", "tsxv", 191],
    ["Gold", "tsx", 33],
    ["Copper", "tsxv", 82],
  ]) {
    const d = exchangeDescription(label, exchange, count);
    assert.ok(d.startsWith(`${count} ${label.toLowerCase()} companies`), d);
    assert.ok(d.length >= 120 && d.length <= 160, `${d.length}: ${d}`);
  }
});

test("a listing is matched whole, whatever its case on file", () => {
  const rows = [
    { name: "A", exchange: "tsxv" },
    { name: "B", exchange: "TSXV " },
    { name: "C", exchange: "tsx" },
    { name: "D", exchange: null },
  ];
  assert.deepEqual(
    onExchange(rows, "tsxv").map((r) => r.name),
    ["A", "B"],
  );
  assert.deepEqual(
    onExchange(rows, "tsx").map((r) => r.name),
    ["C"],
  );
});

test("market value figures count only companies with a close and shares", () => {
  const rows = [
    {
      current_price: "0.50",
      shares_outstanding: 100_000_000,
      market_cap_usd: "35000000",
    },
    {
      current_price: 2,
      shares_outstanding: "10000000",
      market_cap_usd: 14_000_000,
    },
    {
      current_price: "1.00",
      shares_outstanding: 5_000_000,
      market_cap_usd: null,
    },
    { current_price: null, shares_outstanding: 9_000_000, market_cap_usd: 1 },
    { current_price: "0", shares_outstanding: 9_000_000 },
  ];
  assert.equal(capOf(rows[0]), 50_000_000);
  assert.equal(capOf(rows[3]), null);
  assert.equal(capOf(rows[4]), null);
  const f = capFigures(rows);
  assert.equal(f.valued, 3);
  assert.equal(f.total, 75_000_000);
  assert.equal(f.totalUsd, 49_000_000);
  assert.equal(f.median, 20_000_000);
  assert.deepEqual(capFigures([]), {
    valued: 0,
    total: 0,
    totalUsd: 0,
    median: null,
  });
  assert.equal(capFigures(rows.slice(0, 2)).median, 35_000_000);
  assert.deepEqual(
    largestByCap(rows, 2).map((r) => capOf(r)),
    [50_000_000, 20_000_000],
  );
});
