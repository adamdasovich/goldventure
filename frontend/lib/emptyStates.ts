/**
 * What a page says when it has nothing to show (2026-12-04, the Socrates
 * Personality Layer doc, section 8). Each line states a fact on file and
 * then one dry sentence; none guesses at a motive ("an absence of filings
 * is a fact; what it means is not"). A line that names a date or a window
 * takes it from the API, and is left out when the fact behind it is not
 * known: the insider line only where SEDI coverage is in place, the MD&A
 * date only where the company's year-end has been learned.
 *
 * Pure (no run-time import), so tests/unit/emptyStates.test.mjs loads it.
 */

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

/** "2027-01-29" as "January 29, 2027". Cut from the string: a Date would
 *  read the day in the browser's time zone. */
export function longDay(iso: string): string {
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  if (!y || !m || !d) return iso;
  return `${MONTHS[m - 1]} ${d}, ${y}`;
}

/** "2026-12-03" as "December 3". */
function monthDay(iso: string): string {
  const [, m, d] = iso.slice(0, 10).split("-").map(Number);
  if (!m || !d) return iso;
  return `${MONTHS[m - 1]} ${d}`;
}

/* ---- the dashboard briefing after the bell, before the day's closes ---- */

/** Shown when the API says the day's closes are awaited (`closes_pending`:
 *  a trading day, 4 PM Toronto or later, the briefing still on an earlier
 *  session), with the day the figures are from. */
export function closesPendingLine(sessionDate: string): string {
  return `Today's closes are not in yet. Figures below are from ${monthDay(sessionDate)}'s close; the price fetch runs at 4:30 p.m. Toronto time.`;
}

/* ---- the Insiders tab: no purchases in 90 days ---- */

export const INSIDERS_NO_PURCHASES =
  "No insider purchases filed on SEDI in the past 90 days. An absence of filings is a fact; what it means is not.";

/**
 * Said only when it is known: the company's SEDI filings are collected
 * (`covered`), the 90-day window is on the response (it is cut below
 * Prospector), and that window holds no open-market buy and no placement
 * take-up, which is a purchase too, and no private purchase from another
 * holder.
 */
export function insidersNoPurchases(o: {
  covered: boolean;
  locked: boolean;
  buys: number | null | undefined;
  placements: number | null | undefined;
  /** Shares bought privately from another holder: a purchase too. */
  privatePurchases?: number | null | undefined;
}): boolean {
  return (
    o.covered &&
    !o.locked &&
    o.buys === 0 &&
    (o.placements ?? 0) === 0 &&
    (o.privatePurchases ?? 0) === 0
  );
}

/* ---- the dashboard: nothing watched ---- */

export const WATCHLIST_EMPTY =
  "Your watchlist is empty. Socrates admires the restraint.";

/* ---- a company's news tab: nothing on file in 90 days ---- */

/**
 * "No releases on file in the past 90 days. The next MD&A is due by
 * January 29, 2027." Null when the company is not quiet. The second
 * sentence only with a due date (the API gives one where the year-end is
 * known: 60 / 120 days after the period for a venture issuer, 45 / 90 on
 * the TSX).
 */
export function newsQuietLine(o: {
  quietDays: number | null | undefined;
  nextMdaDue?: string | null;
}): string | null {
  if (!o.quietDays) return null;
  const first = `No releases on file in the past ${o.quietDays} days.`;
  return o.nextMdaDue
    ? `${first} The next MD&A is due by ${longDay(o.nextMdaDue)}.`
    : first;
}

/* ---- a company's financings tab: none on file ---- */

/** `firstReleaseDate` is where the company's releases on file begin, which
 *  is as far back as a financing could have been recorded from. */
export function financingsNoneLine(firstReleaseDate?: string | null): string {
  const since = firstReleaseDate ? ` since ${longDay(firstReleaseDate)}` : "";
  return `No financings on file${since}. The cash flow statement will say how the bills were paid.`;
}

/* ---- a company's forum: no posts ---- */

export const FORUM_EMPTY = "No posts yet. The filings have been less shy.";

/* ---- the Warrant Radar on one company: no live warrants ---- */

export const WARRANTS_NONE =
  "No live warrants on file. One less thing to count.";
