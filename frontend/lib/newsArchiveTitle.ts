/**
 * The title of a company's news archive, /companies/{id}-{slug}/news, and
 * the title test that began on 2026-12-09 (SEO plan of that day: the
 * archives sat at position 7.0 with a 0.49% click rate over 90 days, 68
 * clicks on 13,973 impressions; the searches Search Console names for them
 * are "{company} news").
 *
 * THE TEST. Companies with an even id get the dated title, which opens
 * with the words searched for and says how fresh the page is:
 *
 *   Fox Tungsten Ltd. News & Press Releases, December 2026 (TSXV: FOXT)
 *
 * Companies with an odd id keep the title the archives have had since they
 * were built:
 *
 *   Fox Tungsten Ltd. (TSXV: FOXT) News Releases & Press Releases
 *
 * The month is the newest release's, so a quiet company's title says so.
 * Only the title differs between the two; the description is the same.
 * Baseline, the 28 days to 2026-12-06: even ids 186 pages, 8 clicks on
 * 1,802 impressions (0.44%, position 8.4); odd ids 176 pages, 9 clicks on
 * 2,015 (0.45%, position 7.8). At nine clicks an arm only a large
 * difference will show: judge at 28 days and again at 56, each arm against
 * its own baseline, then give every archive the better title and delete the
 * loser from this file.
 *
 * No imports: tests/unit/newsArchiveTitle.test.mjs loads it from a data URL.
 */

export const TITLE_MAX = 70;
export const NEWS_TITLE_TEST_START = "2026-12-09";

export type NewsTitleArm = "dated" | "control";

/** Which title a company's archive carries while the test runs. */
export function newsTitleArm(companyId: number): NewsTitleArm {
  return Number.isInteger(companyId) && companyId % 2 === 0
    ? "dated"
    : "control";
}

const MONTHS = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
];

/** "December 2026" for "2026-12-03"; "" for anything that is not a day on
 *  or before `today` (a mis-dated release must not put a future month in a
 *  title). */
export function releaseMonth(
  iso: string | null | undefined,
  today: Date = new Date(),
): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso || "");
  if (!m) return "";
  const month = Number(m[2]);
  if (month < 1 || month > 12) return "";
  const day = new Date(`${m[1]}-${m[2]}-${m[3]}T00:00:00Z`);
  if (Number.isNaN(day.getTime()) || day.getTime() > today.getTime()) {
    return "";
  }
  return `${MONTHS[month - 1]} ${m[1]}`;
}

/** The title every archive had until the test: the ticker beside the name. */
export function controlNewsTitle(name: string, ticker: string): string {
  const withTicker = ticker ? `${name} (${ticker})` : name;
  const full = `${withTicker} News Releases & Press Releases`;
  if (full.length <= TITLE_MAX) return full;
  const short = `${withTicker} News Releases`;
  return short.length <= TITLE_MAX ? short : `${name} News Releases`;
}

/** The test's title: "{Name} News & Press Releases, {Month YYYY} ({listing})",
 *  giving up the listing, then the month, to stay within 70 characters. */
export function datedNewsTitle(
  name: string,
  ticker: string,
  newestIso: string | null | undefined,
  today: Date = new Date(),
): string {
  const lead = `${name} News & Press Releases`;
  const month = releaseMonth(newestIso, today);
  const candidates = [
    month && ticker ? `${lead}, ${month} (${ticker})` : "",
    month ? `${lead}, ${month}` : "",
    ticker ? `${lead} (${ticker})` : "",
    lead,
  ];
  for (const candidate of candidates) {
    if (candidate && candidate.length <= TITLE_MAX) return candidate;
  }
  // A name too long for any of them: the control's own shortest form.
  return controlNewsTitle(name, ticker);
}

/** The archive's title: `ticker` is the home listing as the profile prints
 *  it ("TSXV: AUMB", lib/companySeo.ts tickerLine), `newestIso` the newest
 *  release's day. */
export function newsArchiveTitle(
  company: { id: number; name?: string | null },
  ticker: string,
  newestIso: string | null | undefined,
  today: Date = new Date(),
): string {
  const name = String(company.name || "").trim();
  return newsTitleArm(company.id) === "dated"
    ? datedNewsTitle(name, ticker, newestIso, today)
    : controlNewsTitle(name, ticker);
}
