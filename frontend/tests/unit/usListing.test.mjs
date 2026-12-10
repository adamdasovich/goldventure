// Run with `node --test tests/unit/usListing.test.mjs`. lib/companySeo.ts and
// lib/usDollars.ts are transpiled with the typescript package and imported
// from data: URLs (neither imports anything at run time).
//
// What these hold in place (SEO plan, 2026-12-09: the US trading symbol and
// US dollars on profiles and commodity tables): the symbol is printed only
// in a symbol's shape and under a market we label; the description names it
// beside the home ticker and gives it up before the last project name; the
// US-dollar figure is the listing-currency figure times the rate the
// company's own stored figures were written at, and nothing for a listing
// already in US dollars or a rate no dollar has traded at.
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

const { usListingLine, usTickerSymbol, companyDescription, companyTitle } =
  await load("../../lib/companySeo.ts");
const { usdPerListingUnit, usdCapOf, storedCap, compactMoney } = await load(
  "../../lib/usDollars.ts",
);

test("the US line is a labelled market and a symbol", () => {
  assert.equal(
    usListingLine({ us_symbol: "AUMBF", us_market: "otcqx" }),
    "OTCQX: AUMBF",
  );
  assert.equal(
    usListingLine({ us_symbol: "svm", us_market: "nyse_american" }),
    "NYSE American: SVM",
  );
  assert.equal(
    usListingLine({ us_symbol: "PGZFF", us_market: "pink" }),
    "OTC Pink: PGZFF",
  );
  // OTC Markets' tier of 2025-07-01, read since 2026-12-10.
  assert.equal(
    usListingLine({ us_symbol: "SLMLF", us_market: "otcid" }),
    "OTCID: SLMLF",
  );
  assert.equal(
    usTickerSymbol({ us_symbol: "SLMLF", us_market: "otcid" }),
    "OTCID:SLMLF",
  );
  // A market we do not label: the symbol alone. Nothing: nothing.
  assert.equal(
    usListingLine({ us_symbol: "ABCDF", us_market: "grey" }),
    "ABCDF",
  );
  assert.equal(usListingLine({ us_symbol: "", us_market: "otcqb" }), "");
  assert.equal(usListingLine({}), "");
  // Not a symbol's shape: not printed.
  assert.equal(
    usListingLine({ us_symbol: "see website", us_market: "otcqb" }),
    "",
  );
  assert.equal(usListingLine({ us_symbol: "TOOLONG", us_market: "otcqb" }), "");
});

test("the markup form has no space, as the home listing's has none", () => {
  assert.equal(
    usTickerSymbol({ us_symbol: "AUMBF", us_market: "otcqx" }),
    "OTCQX:AUMBF",
  );
  assert.equal(
    usTickerSymbol({ us_symbol: "SVM", us_market: "nyse_american" }),
    "NYSEAmerican:SVM",
  );
  assert.equal(
    usTickerSymbol({ us_symbol: "PGZFF", us_market: "pink" }),
    "OTCPink:PGZFF",
  );
  assert.equal(usTickerSymbol({}), "");
});

test("the description names the US symbol beside the home ticker", () => {
  const d = companyDescription({
    name: "1911 Gold Corporation",
    ticker_symbol: "AUMB",
    exchange: "tsxv",
    us_symbol: "AUMBF",
    us_market: "otcqx",
    projects: [
      { name: "True North", primary_commodity: "gold", is_flagship: true },
      { name: "Apex", primary_commodity: "gold" },
    ],
  });
  assert.match(
    d,
    /^1911 Gold Corporation \(TSXV: AUMB; OTCQX: AUMBF\) is a gold mining company/,
  );
  assert.match(d, /True North/);
  assert.ok(d.length <= 160, d);
});

test("the projects go to their short form before the US symbol is given up", () => {
  // 1911 Gold on 2026-12-09: the long form with the symbol ran to 170.
  const d = companyDescription({
    name: "1911 Gold Corporation",
    ticker_symbol: "AUMB",
    exchange: "tsxv",
    us_symbol: "AUMBF",
    us_market: "otcqx",
    projects: [
      {
        name: "True North Gold Mine",
        primary_commodity: "gold",
        is_flagship: true,
      },
    ],
  });
  assert.equal(
    d,
    "1911 Gold Corporation (TSXV: AUMB; OTCQX: AUMBF) is a gold mining company. Projects: True North Gold Mine. News releases, financings & NI 43-101 reports.",
  );
  assert.ok(d.length <= 160, d);
});

test("a long market label keeps the symbol and the project with the shorter tail", () => {
  // "; NYSE American: PGEZ" costs 21 characters. The short project form
  // saves 13 and the shorter tail 9, so whenever the plain form holds one
  // project name the form with the symbol holds it too (2026-12-09: eight
  // profiles had lost the symbol by one to six characters).
  const company = {
    name: "Stillwater Critical Minerals",
    ticker_symbol: "PGE",
    exchange: "tsxv",
    us_symbol: "PGEZ",
    us_market: "nyse_american",
    projects: [
      {
        name: "Stillwater West",
        primary_commodity: "nickel",
        is_flagship: true,
      },
    ],
  };
  assert.equal(
    companyDescription(company),
    "Stillwater Critical Minerals (TSXV: PGE; NYSE American: PGEZ) is a nickel mining company. Projects: Stillwater West. News, financings & NI 43-101 reports.",
  );
  // Canada Nickel's form that day: one over with the usual tail.
  const d = companyDescription({
    name: "Canada Nickel",
    ticker_symbol: "CNC",
    exchange: "tsxv",
    us_symbol: "CNIKF",
    us_market: "otcqx",
    projects: [
      {
        name: "Reid Nickel-Cobalt Sulphide Project",
        primary_commodity: "nickel",
        is_flagship: true,
      },
    ],
  });
  assert.equal(
    d,
    "Canada Nickel (TSXV: CNC; OTCQX: CNIKF) is a nickel mining company. Projects: Reid Nickel-Cobalt Sulphide Project. News, financings & NI 43-101 reports.",
  );
  assert.ok(d.length >= 120 && d.length <= 160, d);
});

test("no projects: the symbol rides in the lead when the whole fits", () => {
  const d = companyDescription({
    name: "Athena Gold Corporation",
    ticker_symbol: "ATHA",
    exchange: "cse",
    us_symbol: "AHNRF",
    us_market: "otcqb",
    projects: [],
  });
  assert.match(d, /\(CSE: ATHA; OTCQB: AHNRF\)/);
  assert.ok(d.length >= 120 && d.length <= 160, d);
});

test("without a home ticker nothing is said of a US symbol; the title never names it", () => {
  const company = {
    name: "Our Gold",
    ticker_symbol: "",
    us_symbol: "OURFF",
    us_market: "otcqb",
    projects: [],
  };
  assert.doesNotMatch(companyDescription(company), /OURFF/);
  assert.doesNotMatch(
    companyTitle({ ...company, ticker_symbol: "OUR", exchange: "tsxv" }),
    /OURFF/,
  );
});

test("US dollars at the rate the stored figures were written at", () => {
  const c = {
    exchange: "tsxv",
    current_price: "0.50",
    shares_outstanding: 100_000_000,
    market_cap_usd: "35075000.00",
  };
  assert.equal(storedCap(c), 50_000_000);
  assert.ok(Math.abs(usdPerListingUnit(c) - 0.7015) < 1e-9);
  assert.equal(usdCapOf(storedCap(c), c), "US$35.1M");
  // A live price moves both figures together.
  assert.equal(usdCapOf(0.6 * 100_000_000, c), "US$42.1M");
});

test("no US-dollar figure where it would be wrong or a repeat", () => {
  const base = {
    current_price: 2,
    shares_outstanding: 10_000_000,
    market_cap_usd: 20_000_000,
  };
  // Already in US dollars, or a currency we do not convert.
  assert.equal(
    usdCapOf(20_000_000, { ...base, exchange: "nyse_american" }),
    "",
  );
  assert.equal(usdCapOf(20_000_000, { ...base, exchange: "aim" }), "");
  // A rate no Canadian or Australian dollar has traded at: a stale figure.
  assert.equal(
    usdCapOf(20_000_000, {
      ...base,
      exchange: "tsxv",
      market_cap_usd: 2_000_000,
    }),
    "",
  );
  // A figure missing.
  assert.equal(
    usdCapOf(20_000_000, { ...base, exchange: "tsxv", market_cap_usd: null }),
    "",
  );
  assert.equal(
    usdCapOf(null, { ...base, exchange: "tsxv", market_cap_usd: 14_030_000 }),
    "",
  );
  assert.equal(storedCap({ current_price: null, shares_outstanding: 5 }), null);
});

test("compact money", () => {
  assert.equal(compactMoney(1_234_000_000), "1.23B");
  assert.equal(compactMoney(88_100_000), "88.1M");
  assert.equal(compactMoney(450_000), "450K");
});
