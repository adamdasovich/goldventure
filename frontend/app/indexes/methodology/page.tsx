import type { Metadata } from "next";
import Link from "next/link";
import SiteNav from "@/components/SiteNav";

const BASE = "https://juniorminingintelligence.com";

export const revalidate = 86400;

export const metadata: Metadata = {
  title: "How the JMI Junior Mining Indexes Are Built: Rules and Methodology",
  description:
    "Every rule behind the JMI Junior Mining Index and its gold, silver, copper and lithium sub-indexes: who qualifies, how weights are set, how the divisor keeps the level continuous, the review calendar and the daily checks.",
  alternates: { canonical: `${BASE}/indexes/methodology` },
};

function nthFriday(year: number, month: number, n: number): Date {
  const first = new Date(Date.UTC(year, month - 1, 1));
  const offset = (5 - first.getUTCDay() + 7) % 7;
  return new Date(Date.UTC(year, month - 1, 1 + offset + 7 * (n - 1)));
}

function iso(d: Date): string {
  return d.toISOString().slice(0, 10);
}

function nextReviews(count = 4): { reference: string; effective: string }[] {
  const out: { reference: string; effective: string }[] = [];
  const today = new Date();
  for (let y = today.getUTCFullYear(); out.length < count; y += 1) {
    for (const m of [3, 6, 9, 12]) {
      const eff = nthFriday(y, m, 3);
      if (eff >= today && out.length < count) {
        out.push({ reference: iso(nthFriday(y, m, 2)), effective: iso(eff) });
      }
    }
  }
  return out;
}

const H2 = "mt-10 text-2xl font-bold text-gold-400";
const P = "mt-3 text-slate-300";
const TH = "px-3 py-2 text-left font-medium text-slate-400";
const TD = "px-3 py-2 align-top text-slate-200";

/**
 * /indexes/methodology: the full rule set, written for an investor who
 * wants to check a number. Thresholds here are the ones in
 * backend/core/index_calc.py; change both together.
 */
export default function IndexMethodologyPage() {
  const reviews = nextReviews();
  return (
    <div className="min-h-screen">
      <SiteNav />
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
                <td className={TD}>C$5M to C$500M</td>
                <td className={TD}>C$3M to C$625M</td>
                <td className={TD}>
                  C$500M is where &quot;junior&quot; ends on this platform;
                  producers, royalty companies and re-rated developers sit above
                  it. Below C$5M the price feed is unreliable.
                </td>
              </tr>
              <tr>
                <td className={TD}>Share price</td>
                <td className={TD}>at least C$0.05</td>
                <td className={TD}>at least C$0.03</td>
                <td className={TD}>
                  TSX Venture ticks in half cents; one tick on a 5-cent stock is
                  a 10% move.
                </td>
              </tr>
              <tr>
                <td className={TD}>Trading history</td>
                <td className={TD}>60 closes in the feed</td>
                <td className={TD}>same</td>
                <td className={TD}>
                  Three months of closes before a company can be weighted. (In
                  the reconstructed period, when the feed itself was younger
                  than that, 90% of the days the feed had.)
                </td>
              </tr>
              <tr>
                <td className={TD}>Trading continuity</td>
                <td className={TD}>
                  a close on 20 of the last 30 trading days
                </td>
                <td className={TD}>10 of 30</td>
                <td className={TD}>
                  Halted, suspended and cease-traded stocks stop producing
                  closes. This is the observable signal.
                </td>
              </tr>
              <tr>
                <td className={TD}>Liquidity (from the March 2027 review)</td>
                <td className={TD}>
                  median daily value traded over 63 trading days of C$10,000
                </td>
                <td className={TD}>C$5,000</td>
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
          basket&apos;s total, with a cap of 10% in the main index and 15% in a
          metal index. A member over the cap is held at it and the excess goes
          to the other members in proportion to their market value. Caps are set
          at each review; between reviews weights move with prices. Free-float
          adjustment is not applied because the platform holds no float figures.
          A metal index with fewer than 15 members is equal-weighted and says so
          on its page; one with fewer than 5 is not calculated.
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
          The divisor was set so that every index read 1,000.00 at the close of
          March 2, 2026. It changes only when the basket changes: at a review,
          when a member is removed, or when a share count is restated after a
          split or consolidation. At each such change it is rescaled so that the
          level the instant before equals the level the instant after. A price
          move never touches the divisor. The indexes are price return in
          Canadian dollars: no dividends are added back, and every member is
          quoted in C$.
        </p>
        <pre className="mt-3 overflow-x-auto rounded-lg bg-slate-900/70 p-4 text-sm text-slate-200">
          {`new divisor = old divisor × (market value of the new basket ÷ market value of the old basket)`}
        </pre>

        <h2 className={H2}>When the level is calculated</h2>
        <p className={P}>
          Every TSX trading day, as soon as the platform&apos;s 4:30 PM ET price
          fetch finishes. Exchange holidays are skipped. A day is published only
          when: members carrying at least 90% of the weight have a close dated
          that day; no member moved 50% or more against its previous close
          without evidence of a split; the index itself moved less than 8%; and
          the return reconciles to the weighted member returns. A day that fails
          is marked on the chart as carried or held rather than guessed, and the
          next day resumes from it.
        </p>
        <p className={P}>
          A member that is halted stays in at its last close. A member whose
          close is 5× or more the price in use (an unrestated consolidation, or
          a different instrument under the same symbol) is frozen at the
          previous price until its history is restated or it leaves at a review;
          one that moves 50% to 5× without a split on file is held for one day
          and flows on the next if the second close confirms.
        </p>

        <h2 className={H2}>Reviews and changes between them</h2>
        <p className={P}>
          Baskets are reviewed four times a year. The reference date is the
          second Friday of March, June, September and December; changes take
          effect after the close of the third Friday, and the additions,
          removals and new weights are listed on each index&apos;s page. Share
          counts are taken on the reference date and held until the next review:
          a financing, warrant exercise or buyback changes a member&apos;s
          weight only at the next review.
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
          close after ten trading days without a close. A split or consolidation
          that the platform restates in the price history is mirrored in the
          share count the same day, so the member&apos;s market value and the
          index level do not move on it.
        </p>

        <h2 className={H2}>The reconstructed period</h2>
        <p className={P}>
          The platform&apos;s daily price feed began in February 2026. Levels
          from March 2, 2026 to the launch date were reconstructed from the
          stored closes with the same rules, using today&apos;s share counts
          because the platform holds no dated counts from before launch. They
          are shaded on every chart. Four days in August 2026, when the feed
          itself was down, are marked carried.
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
