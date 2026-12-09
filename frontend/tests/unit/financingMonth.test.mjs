// Run with `node --test tests/unit/financingMonth.test.mjs`.
// lib/financingMonth.ts is transpiled with the typescript package and
// imported from a data: URL; its one import (the API fetch helper) is
// replaced by a stub, since nothing here fetches.
//
// What these hold in place (the monthly financing report, 2026-12-09): the
// month's address is told from a week's; amounts read the same in the
// title, the tables and the picture; the chart's scale ends on a figure a
// reader can say and every bar is inside it; the snippet's link is the
// attribution, tagged as an embed.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

const source = readFileSync(
  new URL("../../lib/financingMonth.ts", import.meta.url),
  "utf8",
).replace(
  /import \{ fetchJsonOr404 \} from "@\/lib\/apiFetch";/,
  "const fetchJsonOr404 = async () => null;",
);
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
  "lib/financingMonth.ts imports something new; stub it in this test",
);
const {
  MONTH_RE,
  shortCad,
  shortDay,
  longDay,
  axisMonth,
  barModel,
  roundCeiling,
  monthSnippet,
  latestMonthSnippet,
  citeLine,
} = await import(
  `data:text/javascript;base64,${Buffer.from(out).toString("base64")}`
);

test("a month's address is not a week's", () => {
  assert.ok(MONTH_RE.test("2026-11"));
  assert.ok(MONTH_RE.test("2027-01"));
  assert.ok(!MONTH_RE.test("2026-11-27"));
  assert.ok(!MONTH_RE.test("2026-13"));
  assert.ok(!MONTH_RE.test("2026-00"));
  assert.ok(!MONTH_RE.test("latest"));
});

test("amounts read the same everywhere", () => {
  assert.equal(shortCad(1_050_240_408.95), "C$1.05B");
  assert.equal(shortCad(338_405_165.38), "C$338M");
  assert.equal(shortCad(58_495_405.86), "C$58.5M");
  assert.equal(shortCad(3_997_425), "C$4.0M");
  assert.equal(shortCad(523_820), "C$524K");
  assert.equal(shortCad(0), "–");
  assert.equal(shortCad(null), "–");
});

test("dates come from the string, whatever the time zone", () => {
  assert.equal(shortDay("2026-11-03"), "Nov 3");
  assert.equal(longDay("2027-01-04T11:20:00+00:00"), "January 4, 2027");
  assert.equal(longDay(null), "");
  assert.equal(axisMonth("2026-11"), "Nov");
  assert.equal(axisMonth("2027-01"), "Jan ’27");
});

test("the scale ends on a round figure at or above the tallest bar", () => {
  assert.equal(roundCeiling(1_050_240_408), 1_200_000_000);
  assert.equal(roundCeiling(338_405_165), 400_000_000);
  assert.equal(roundCeiling(800_000_000), 800_000_000);
  assert.equal(roundCeiling(95), 100);
  assert.equal(roundCeiling(0), 0);
});

test("twelve bars inside the box, the tallest under the ceiling", () => {
  const series = Array.from({ length: 12 }, (_, i) => ({
    month: `2026-${String(i + 1).padStart(2, "0")}`,
    label: `M${i + 1}`,
    equity_rounds: i + 20,
    equity_amount: (i + 1) * 90_000_000,
    other_rounds: 0,
    other_amount: 0,
  }));
  const { bars, ceiling, ticks } = barModel(series, 700, 220);
  assert.equal(bars.length, 12);
  assert.equal(ceiling, 1_200_000_000);
  for (const b of bars) {
    assert.ok(b.x >= 0 && b.x + b.width <= 700 + 1e-9, b.month);
    assert.ok(b.y >= 0 && b.y + b.height <= 220 + 1e-9, b.month);
  }
  // 1.08B of a 1.2B ceiling: nine tenths of the box.
  assert.ok(Math.abs(bars[11].height - 198) < 1e-6);
  assert.deepEqual(
    ticks.map((t) => t.value),
    [600_000_000, 1_200_000_000],
  );
  // No rounds at all: no bars taller than nothing, no division by zero.
  const empty = barModel(
    series.map((s) => ({ ...s, equity_amount: 0 })),
    700,
    220,
  );
  assert.ok(empty.bars.every((b) => b.height === 0));
});

test("the snippet links the month's page as the attribution", () => {
  const html = monthSnippet("2026-11", "November 2026");
  assert.match(
    html,
    /^<a href="https:\/\/juniorminingintelligence\.com\/reports\/financings\/2026-11\?utm_source=embed&utm_medium=referral&utm_campaign=financing_month"/,
  );
  assert.match(
    html,
    /<img src="https:\/\/juniorminingintelligence\.com\/embed\/financings\/2026-11" /,
  );
  assert.match(html, /width="600" height="315"/);
  assert.match(html, /alt="Junior mining financings, November 2026: /);
});

test("the cite line names the page and the licence", () => {
  assert.equal(
    citeLine({ label: "November 2026", month: "2026-11" }),
    'Junior Mining Intelligence, "Junior Mining Financings, November 2026", https://juniorminingintelligence.com/reports/financings/2026-11 (CC BY 4.0).',
  );
});

test("the newest-month snippet shows the picture that keeps itself current", () => {
  const html = latestMonthSnippet();
  assert.ok(
    html.startsWith(
      '<a href="https://juniorminingintelligence.com/reports/financings?utm_source=embed&utm_medium=referral&utm_campaign=financing_month"',
    ),
  );
  assert.ok(
    html.includes(
      'src="https://juniorminingintelligence.com/embed/financings/latest"',
    ),
  );
  assert.ok(html.includes('width="600" height="315"'));
});
