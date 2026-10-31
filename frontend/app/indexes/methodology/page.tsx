import type { Metadata } from "next";
import Link from "next/link";
import SiteHeader from "@/components/SiteHeader";
import { fetchJsonOr404 } from "@/lib/apiFetch";
import type { IndexList, IndexMethodology, ReviewDate } from "@/lib/indexes";

const BASE = "https://juniorminingintelligence.com";
const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

export const revalidate = 86400;

export const metadata: Metadata = {
  title: "How the JMI Junior Mining Indexes Are Built: Rules and Methodology",
  description:
    "Every rule behind the JMI Junior Mining Index and its gold, silver, copper and lithium sub-indexes: who qualifies, how weights are set, how the divisor keeps the level continuous, the review calendar and the daily checks.",
  alternates: { canonical: `${BASE}/indexes/methodology` },
};

/**
 * The numbers on this page come from /indexes/methodology/, which reads
 * them from backend/core/index_calc.py's constants, so the page cannot
 * drift from the code. These literals are used only when that fetch fails;
 * they mirror index_calc.py as of 2026-10-31 and are not the source.
 */
const FALLBACK: IndexMethodology = {
  as_of: "",
  source: "fallback",
  exchanges: ["tsx", "tsxv", "cse"],
  currency: "CAD",
  base: { date: "2026-03-02", value: 1000 },
  market_cap: {
    entry_min: 5_000_000,
    entry_max: 500_000_000,
    stay_min: 3_000_000,
    stay_max: 625_000_000,
  },
  price: { entry_min: 0.05, stay_min: 0.03 },
  history: { closes: 60, feed_start: "2026-02-04", young_feed_fraction: 0.9 },
  continuity: { window: 30, entry_min: 20, stay_min: 10 },
  liquidity: {
    from: "2027-01-01",
    days: 63,
    entry_min: 10_000,
    stay_min: 5_000,
    active: false,
  },
  weighting: {
    master_cap: 0.1,
    sub_index_cap: 0.15,
    equal_weight_below: 15,
    min_members: 5,
  },
  checks: {
    coverage_min: 0.9,
    index_move_max: 0.08,
    freeze_ratio: 5,
    stale_remove_days: 10,
    fresh_window_days: 5,
  },
  reviews: {
    months: [3, 6, 9, 12],
    reference_friday: 2,
    effective_friday: 3,
    next: [],
  },
  reconstructed: {
    from: "2026-03-02",
    live_from: "2026-10-13",
    history_required_at_base: 16,
    continuity_required_at_base: 12,
    continuity_required_incumbent_at_base: 6,
    history_full_rule_from: "2026-05-11",
    continuity_full_rule_from: "2026-03-18",
    carried_days: null,
  },
  cap_bands: [],
  indexes: [],
};

// The rules: null only when the API is down (lib/apiFetch.ts throws after
// three attempts), in which case the literals above stand in.
async function loadRules(): Promise<IndexMethodology | null> {
  try {
    return await fetchJsonOr404<IndexMethodology>(
      `${API_BASE_URL}/indexes/methodology/`,
      { next: { revalidate: 86400 } },
    );
  } catch {
    return null;
  }
}

// null only on an API 404; anything else throws (lib/apiFetch.ts) so ISR
// keeps the last good render. The calendar comes from the backend
// (review_dates), which rolls a holiday third Friday back a day.
async function loadReviews(): Promise<ReviewDate[]> {
  const list = await fetchJsonOr404<IndexList>(`${API_BASE_URL}/indexes/`, {
    next: { revalidate: 86400 },
  });
  return list?.next_reviews ?? [];
}

// --- formatting -------------------------------------------------------------

/** C$5M, C$625M, C$10,000, C$0.05. */
function cad(v: number): string {
  if (v >= 1_000_000) {
    const m = v / 1_000_000;
    return `C$${Number.isInteger(m) ? m : m.toFixed(1)}M`;
  }
  if (v >= 1) return `C$${v.toLocaleString("en-US")}`;
  return `C$${v.toFixed(2)}`;
}

function pct(v: number): string {
  return `${Math.round(v * 100)}%`;
}

function parseIso(iso: string): Date {
  return new Date(`${iso}T00:00:00`);
}

/** March 2, 2026 */
function longDate(iso: string): string {
  return parseIso(iso).toLocaleDateString("en-US", {
    month: "long",
    day: "numeric",
    year: "numeric",
  });
}

/** March 2026 */
function monthYear(iso: string): string {
  return parseIso(iso).toLocaleDateString("en-US", {
    month: "long",
    year: "numeric",
  });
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

/** "March, June, September and December" */
function monthList(months: number[]): string {
  const names = months.map((m) => MONTHS[m - 1]);
  if (names.length < 2) return names.join("");
  return `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

const ORDINALS = ["", "first", "second", "third", "fourth", "fifth"];

/** The first review whose reference date is on or after `iso`, as "March 2027". */
function firstReviewFrom(iso: string, reviews: ReviewDate[]): string | null {
  const r = reviews.find((x) => x.reference >= iso);
  return r ? monthYear(r.reference) : null;
}

/** "two days in August 2026" / "four days (August 11, 12, 13 and 14, 2026)". */
function carriedSentence(days: string[]): string | null {
  if (days.length === 0) return null;
  const count = days.length;
  const months = Array.from(new Set(days.map(monthYear)));
  const when =
    months.length === 1
      ? `in ${months[0]}`
      : `between ${longDate(days[0])} and ${longDate(days[days.length - 1])}`;
  return `${count === 1 ? "One day" : `${count} days`} ${when}, when the feed itself was down, ${count === 1 ? "is" : "are"} marked carried.`;
}

const H2 = "mt-10 text-2xl font-bold text-gold-400";
const P = "mt-3 text-slate-300";
const TH = "px-3 py-2 text-left font-medium text-slate-400";
const TD = "px-3 py-2 align-top text-slate-200";

/**
 * /indexes/methodology: the full rule set, written for an investor who
 * wants to check a number. Every threshold is read from the API
 * (/indexes/methodology/, which serves backend/core/index_calc.py's
 * constants); the text is written here.
 */
export default async function IndexMethodologyPage() {
  const fetched = await loadRules();
  const rules = fetched ?? FALLBACK;
  const reviews =
    fetched && fetched.reviews.next.length > 0
      ? fetched.reviews.next
      : await loadReviews();

  const {
    market_cap: cap,
    price,
    history,
    continuity,
    liquidity,
    weighting,
    checks,
    reconstructed,
  } = rules;
  const masterCap = weighting.master_cap ?? FALLBACK.weighting.master_cap!;
  const subCap = weighting.sub_index_cap ?? FALLBACK.weighting.sub_index_cap!;
  const equalBelow =
    weighting.equal_weight_below ?? FALLBACK.weighting.equal_weight_below!;
  const minMembers = weighting.min_members ?? FALLBACK.weighting.min_members!;
  const liquidityReview =
    firstReviewFrom(liquidity.from, reviews) ?? monthYear(liquidity.from);
  const liveFrom = reconstructed.live_from;
  const carried =
    reconstructed.carried_days === null
      ? "Four days in August 2026, when the feed itself was down, are marked carried."
      : carriedSentence(reconstructed.carried_days);

  return (
    <div className="min-h-screen">
      <SiteHeader active="/indexes" />
      <main className="mx-auto max-w-3xl px-4 py-8 sm:px-6 lg:px-8">
        <p className="mb-2 text-sm">
          <Link href="/indexes" className="text-slate-400 hover:text-white">
            ← JMI indexes
          </Link>
        </p>
        <h1 className="font-display text-3xl font-semibold tracking-tight text-gold-400 sm:text-4xl">
          How the JMI indexes are built
        </h1>
        <p className={P}>
          The JMI Junior Mining Index measures the Canadian-listed junior mining
          companies on this platform as a group; the Gold, Silver, Copper and
          Lithium indexes measure the members whose main commodity is that
          metal. Every rule below is applied by code, from the platform&apos;s
          own daily closes, and every change to a basket is recorded on the
          index&apos;s page under &quot;Changes&quot;.
        </p>

        <h2 className={H2}>Who qualifies</h2>
        <p className={P}>
          The universe is every public, active company on the platform with a
          primary listing on the TSX, TSX Venture or CSE and a ticker. At each
          quarterly review a company joins when it passes all of the tests
          below, measured at the close of the reference date. A company already
          in the index stays while it meets the looser figure in the third
          column, so a small move around a threshold does not bounce it in and
          out.
        </p>
        <div className="mt-4 overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-slate-800/60">
              <tr>
                <th className={TH}>Test</th>
                <th className={TH}>To join</th>
                <th className={TH}>To stay</th>
                <th className={TH}>Why</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800">
              <tr>
                <td className={TD}>
                  Market value (last close × shares outstanding, C$)
                </td>
                <td className={TD}>
                  {cad(cap.entry_min)} to {cad(cap.entry_max)}
                </td>
                <td className={TD}>
                  {cad(cap.stay_min)} to {cad(cap.stay_max)}
                </td>
                <td className={TD}>
                  {cad(cap.entry_max)} is where &quot;junior&quot; ends on this
                  platform; producers, royalty companies and re-rated developers
                  sit above it. Below {cad(cap.entry_min)} the price feed is
                  unreliable.
                </td>
              </tr>
              <tr>
                <td className={TD}>Share price</td>
                <td className={TD}>at least {cad(price.entry_min)}</td>
                <td className={TD}>at least {cad(price.stay_min)}</td>
                <td className={TD}>
                  TSX Venture ticks in half cents; one tick on a 5-cent stock is
                  a 10% move.
                </td>
              </tr>
              <tr>
                <td className={TD}>Trading history</td>
                <td className={TD}>{history.closes} closes in the feed</td>
                <td className={TD}>same</td>
                <td className={TD}>
                  Three months of closes before a company can be weighted. (In
                  the reconstructed period, when the feed itself was younger
                  than that, {pct(history.young_feed_fraction)} of the days the
                  feed had; see below.)
                </td>
              </tr>
              <tr>
                <td className={TD}>Trading continuity</td>
                <td className={TD}>
                  a close on {continuity.entry_min} of the last{" "}
                  {continuity.window} trading days
                </td>
                <td className={TD}>
                  {continuity.stay_min} of {continuity.window}
                </td>
                <td className={TD}>
                  Halted, suspended and cease-traded stocks stop producing
                  closes. This is the observable signal.
                </td>
              </tr>
              <tr>
                <td className={TD}>
                  Liquidity ({liquidity.active ? "since" : "from"} the{" "}
                  {liquidityReview} review)
                </td>
                <td className={TD}>
                  median daily value traded over {liquidity.days} trading days
                  of {cad(liquidity.entry_min)}
                </td>
                <td className={TD}>{cad(liquidity.stay_min)}</td>
                <td className={TD}>
                  Volume has been recorded since late September 2026; the test
                  switches on once three months exist.
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <h2 className={H2}>Which metal a company belongs to</h2>
        <p className={P}>
          A company&apos;s commodity is read from its projects, in this order,
          stopping at the first rule that answers: an editor&apos;s override;
          the flagship project&apos;s commodity; the commodity held by more than
          half of its projects; on a tie, the tied commodity whose most advanced
          project is furthest along; otherwise none, and the company sits in the
          main index only. The assignment is fixed between reviews.
        </p>

        <h2 className={H2}>How weights are set</h2>
        <p className={P}>
          Each member&apos;s weight is its market value as a share of the
          basket&apos;s total, with a cap of {pct(masterCap)} in the main index
          and {pct(subCap)} in a metal index. A member over the cap is held at
          it and the excess goes to the other members in proportion to their
          market value. Caps are set at each review; between reviews weights
          move with prices. Free-float adjustment is not applied because the
          platform holds no float figures. A metal index with fewer than{" "}
          {equalBelow} members is equal-weighted and says so on its page; one
          with fewer than {minMembers} is not calculated.
        </p>

        <h2 className={H2}>How the level is calculated</h2>
        <p className={P}>
          Every index is a divisor index, the arithmetic S&amp;P uses for the
          S&amp;P/TSX Venture Composite. The level on a day is the capped market
          value of the basket divided by a divisor:
        </p>
        <pre className="mt-3 overflow-x-auto rounded-lg bg-slate-900/70 p-4 text-sm text-slate-200">
          {`level = Σ (close × shares outstanding × cap factor) ÷ divisor`}
        </pre>
        <p className={P}>
          The divisor was set so that every index read{" "}
          {rules.base.value.toLocaleString("en-US", {
            minimumFractionDigits: 2,
            maximumFractionDigits: 2,
          })}{" "}
          at the close of {longDate(rules.base.date)}. It changes only when the
          basket changes: at a review, when a member is removed, or when a share
          count is restated after a split or consolidation. At each such change
          it is rescaled so that the level the instant before equals the level
          the instant after. A price move never touches the divisor. The indexes
          are price return in Canadian dollars: no dividends are added back, and
          every member is quoted in C$.
        </p>
        <pre className="mt-3 overflow-x-auto rounded-lg bg-slate-900/70 p-4 text-sm text-slate-200">
          {`new divisor = old divisor × (market value of the new basket ÷ market value of the old basket)`}
        </pre>

        <h2 className={H2}>When the level is calculated</h2>
        <p className={P}>
          Every TSX trading day, as soon as the platform&apos;s 4:30 PM ET price
          fetch finishes. Exchange holidays are skipped. A day is published only
          when: members carrying at least {pct(checks.coverage_min)} of the
          weight have a close dated that day (an equal-weighted basket of fewer
          than {equalBelow} members counts a close from the last{" "}
          {checks.fresh_window_days ?? FALLBACK.checks.fresh_window_days}{" "}
          trading days, because one thin name that did not trade would otherwise
          fail it, and only on a day the master index itself published); no
          member&apos;s close is {checks.freeze_ratio}× or more away from its
          previous close (the freeze described below); the index itself moved
          less than {pct(checks.index_move_max)}; and the return reconciles to
          the weighted member returns. A day that fails is marked on the chart
          as carried or held rather than guessed, and the next day resumes from
          it.
        </p>
        <p className={P}>
          A member that is halted stays in at its last close. A member whose
          close is {checks.freeze_ratio}× or more away from its previous close
          (an unrestated consolidation, or a different instrument under the same
          symbol) is frozen at the previous close, every day, until its price
          history is restated or an editor confirms the print is real; either
          release is absorbed by the divisor so the level does not move on it.
          Moves inside that band flow as trades.
        </p>

        <h2 className={H2}>Reviews and changes between them</h2>
        <p className={P}>
          Baskets are reviewed {rules.reviews.months.length} times a year. The
          reference date is the {ORDINALS[rules.reviews.reference_friday]}{" "}
          Friday of {monthList(rules.reviews.months)}; changes take effect after
          the close of the {ORDINALS[rules.reviews.effective_friday]} Friday,
          and the additions, removals and new weights are listed on each
          index&apos;s page. Share counts are taken on the reference date and
          held until the next review: a financing, warrant exercise or buyback
          changes a member&apos;s weight only at the next review.
        </p>
        <div className="mt-4 overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-slate-800/60">
              <tr>
                <th className={TH}>Next reviews</th>
                <th className={TH}>Reference date</th>
                <th className={TH}>Effective after the close of</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800">
              {reviews.map((r, i) => (
                <tr key={r.effective}>
                  <td className={TD}>{i === 0 ? "Next" : ""}</td>
                  <td className={TD}>{r.reference}</td>
                  <td className={TD}>{r.effective}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className={P}>
          Between reviews nothing is added. A member is removed at the close of
          the day it is taken over, delisted or deactivated, and at a month-end
          close after {checks.stale_remove_days} trading days without a close. A
          split or consolidation that the platform restates in the price history
          is mirrored in the share count the same day, so the member&apos;s
          market value and the index level do not move on it.
        </p>

        <h2 className={H2}>The reconstructed period</h2>
        <p className={P}>
          The platform&apos;s daily price feed began in{" "}
          {monthYear(history.feed_start)}. Levels from{" "}
          {longDate(reconstructed.from)} to{" "}
          {liveFrom ? longDate(liveFrom) : "the launch date"} were reconstructed
          from the stored closes with the same rules, using today&apos;s share
          counts because the platform holds no dated counts from before launch.
          They are shaded on every chart.
          {carried ? ` ${carried}` : ""}
        </p>
        <p className={P}>
          In that period the two entry tests that look back in time were scaled
          to the feed&apos;s age, because the feed itself was younger than their
          windows. The trading-history test asked for closes on{" "}
          {pct(history.young_feed_fraction)} of the trading days the feed had
          had rather than {history.closes}:{" "}
          {reconstructed.history_required_at_base} closes at the base date,
          reaching the full {history.closes} on{" "}
          {reconstructed.history_full_rule_from
            ? longDate(reconstructed.history_full_rule_from)
            : "the day the feed had 60 trading days"}
          . The continuity test asked for the same proportion of the days
          available rather than {continuity.entry_min} of {continuity.window}:{" "}
          {reconstructed.continuity_required_at_base} at the base date (
          {reconstructed.continuity_required_incumbent_at_base} to stay),
          reaching the full {continuity.entry_min} of {continuity.window} on{" "}
          {reconstructed.continuity_full_rule_from
            ? longDate(reconstructed.continuity_full_rule_from)
            : "the day the feed had 30 trading days"}
          . The scaling is in the code that runs every review (history_required
          and continuity_required in index_calc.py) and is inactive once the
          feed is older than the windows, so every review since{" "}
          {reconstructed.history_full_rule_from
            ? monthYear(reconstructed.history_full_rule_from)
            : "then"}{" "}
          has applied the rules as written above.
          {liveFrom
            ? ` Levels from ${longDate(liveFrom)} are live: calculated on the day from that day's closes and share counts, and never restated.`
            : ""}
        </p>

        <h2 className={H2}>Reading the pages</h2>
        <ul className="mt-3 list-disc space-y-2 pl-5 text-slate-300">
          <li>
            Each index page shows the current members by weight, a composition
            view (weight by metal, by exchange and by size band, with how
            concentrated the basket is), and every change since the base date.
          </li>
          <li>
            On a member&apos;s profile, &quot;Against its index&quot; sets the
            company&apos;s price return beside its index over one, three and six
            months and since the base.
          </li>
          <li>
            A member marked &quot;capped&quot; sits at the weight cap; its
            excess has been spread over the others.
          </li>
          <li>
            The metal overlay on the chart is the metal&apos;s price rebased to
            the index&apos;s level on the first day shown, so the two can be
            read on one axis.
          </li>
        </ul>

        <h2 className={H2}>Sources and limits</h2>
        <p className={P}>
          Closes come from the same feed that prices every company page here,
          quoted from the listing exchange. Share counts come from company
          filings and websites as recorded on the platform; a count that
          computes to an implausible market value is held out of the index and
          reviewed by hand. No dividend, free-float, halt or cease-trade data is
          held, which is why the rules use closes and market value alone. The
          indexes are information, not advice, and they are not investable
          products.
        </p>
      </main>
    </div>
  );
}
