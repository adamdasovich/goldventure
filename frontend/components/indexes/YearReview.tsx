import Link from "next/link";
import IndexChart from "@/components/indexes/IndexChart";
import { fmtDate, fmtDayToronto } from "@/lib/format";
import { changeClass, fmtCap, fmtLevel, fmtPct } from "@/lib/indexes";
import type { IndexYearReview, YearReviewMover } from "@/lib/indexYearReview";

/** "Oct 13" from an ISO date. */
function dayMonth(iso: string | null | undefined): string {
  return fmtDate(iso).replace(/, \d{4}$/, "");
}

function signedPoints(v: number): string {
  return `${v > 0 ? "+" : ""}${v.toFixed(2)}`;
}

function MoverList({
  title,
  rows,
}: {
  title: string;
  rows: YearReviewMover[];
}) {
  return (
    <div>
      <h3 className="mb-2 text-sm font-semibold uppercase tracking-wider text-slate-400">
        {title}
      </h3>
      {rows.length === 0 ? (
        <p className="text-sm text-slate-500">None.</p>
      ) : (
        <ol className="divide-y divide-slate-800 rounded-lg border border-slate-700 text-sm">
          {rows.map((r) => (
            <li
              key={r.company_id}
              className="flex items-baseline justify-between gap-3 px-3 py-2"
            >
              <span className="min-w-0">
                <Link
                  href={r.path}
                  className="text-slate-100 hover:text-gold-400"
                >
                  {r.name}
                </Link>
                {r.ticker && (
                  <span className="ml-2 text-slate-500">{r.ticker}</span>
                )}
              </span>
              <span className="shrink-0 text-right tabular-nums">
                <span className={changeClass(r.points)}>
                  {signedPoints(r.points)} pts
                </span>
                <span className="ml-2 text-xs text-slate-500">
                  price {fmtPct(r.price_change)}
                </span>
              </span>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

/**
 * The JMI's year in review, from the stored snapshot (lib/indexYearReview,
 * core/index_year_review.py). Every index return is said beside "live
 * since <live_from>"; the stretch before it is labelled reconstructed.
 */
export default function YearReview({ data }: { data: IndexYearReview }) {
  const master = data.levels.find((l) => l.is_master) ?? data.levels[0];
  const live = dayMonth(master?.live_from);
  const through = fmtDate(data.through);
  const moved = data.contributors;
  const fin = data.financings;
  const rep = data.reports;
  const peas = rep.by_type.pea ?? 0;

  return (
    <article>
      {!data.is_published && (
        <p
          role="note"
          className="mb-6 rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm text-amber-300"
        >
          Draft, not published. Figures stored on{" "}
          {fmtDayToronto(data.generated_at)}; they may be rebuilt before
          publication. This page is not in search engines or the site&apos;s
          menus.
        </p>
      )}

      <p className="mb-2 text-sm">
        <Link href="/indexes" className="text-slate-400 hover:text-white">
          ← All JMI indexes
        </Link>
      </p>
      <header className="mb-6">
        <p className="font-mono text-[11px] uppercase tracking-widest text-gold-500">
          Year in review · to the close of {through}
        </p>
        <h1 className="mt-1 font-display text-3xl font-semibold tracking-tight text-gold-400 sm:text-4xl">
          The JMI in {data.year}
        </h1>
        {master?.live && (
          <p className="mt-3 max-w-3xl text-slate-300">
            The Junior Mining Index started at{" "}
            {fmtLevel(master.base?.level ?? master.base_value)} on{" "}
            {fmtDate(master.base_date)}. It has been calculated live from each
            day&apos;s closes since {fmtDate(master.live_from)}; the levels
            before that were reconstructed from stored closes with today&apos;s
            share counts. Live since {live}, it went from{" "}
            {fmtLevel(master.live.level)} to {fmtLevel(master.end.level)} (
            <span className={changeClass(master.change_live)}>
              {fmtPct(master.change_live)}
            </span>
            )
            {master.low &&
              `, with a low of ${fmtLevel(master.low.level)} on ${fmtDate(master.low.date)}`}
            .
          </p>
        )}
      </header>

      {data.history && (
        <section className="rounded-lg bg-slate-900/50 p-4">
          {/* Two drawings, one shown, as in IndexContextCard: a phone's is
              narrower in its own units, so its axis words stay legible. */}
          <div className="sm:hidden">
            <IndexChart
              history={data.history}
              showMetal={false}
              showPeriodChange={false}
              width={420}
              height={260}
              svgClassName="h-auto w-full"
            />
          </div>
          <div className="hidden sm:block">
            <IndexChart
              history={data.history}
              showMetal={false}
              showPeriodChange={false}
            />
          </div>
          <p className="mt-2 text-xs text-slate-500">
            The master index from its base to {through}. The shaded stretch is
            reconstructed; the index has been live since {live}.
          </p>
        </section>
      )}

      <section className="mt-10">
        <h2 className="mb-1 text-2xl font-bold text-gold-400">The indexes</h2>
        <p className="mb-4 text-sm text-slate-400">
          Each index&apos;s level on the day it went live and at {through}. The
          change from the base to {live} is reconstructed and shown apart.
        </p>
        <div className="overflow-x-auto">
          <table className="w-full overflow-hidden rounded-lg border border-slate-700 text-sm">
            <thead>
              <tr className="bg-slate-800/60 text-slate-400">
                <th className="px-3 py-2.5 text-left font-medium">Index</th>
                <th className="px-3 py-2.5 text-right font-medium">
                  Live since {live}
                </th>
                <th className="px-3 py-2.5 text-right font-medium">{live}</th>
                <th className="px-3 py-2.5 text-right font-medium">
                  {dayMonth(data.through)}
                </th>
                <th className="px-3 py-2.5 text-right font-medium">
                  {dayMonth(master?.base_date)} to {live}, reconstructed
                </th>
              </tr>
            </thead>
            <tbody>
              {data.levels.map((l) => (
                <tr
                  key={l.code}
                  className="border-b border-slate-800 last:border-0"
                >
                  <td className="min-w-[11rem] px-3 py-2">
                    <Link
                      href={`/indexes/${l.code}`}
                      className="text-slate-100 hover:text-gold-400"
                    >
                      {l.name}
                    </Link>
                    <span className="block text-xs text-slate-500">
                      {l.members} members
                      {l.equal_weighted ? ", equal-weighted" : ""}
                      {l.low &&
                        `; low ${fmtLevel(l.low.level)} on ${dayMonth(l.low.date)}`}
                    </span>
                  </td>
                  <td
                    className={`px-3 py-2 text-right tabular-nums ${changeClass(l.change_live)}`}
                  >
                    {fmtPct(l.change_live)}
                  </td>
                  <td className="px-3 py-2 text-right tabular-nums text-slate-200">
                    {fmtLevel(l.live?.level)}
                  </td>
                  <td className="px-3 py-2 text-right tabular-nums text-slate-200">
                    {fmtLevel(l.end.level)}
                  </td>
                  <td className="px-3 py-2 text-right tabular-nums text-slate-400">
                    {fmtPct(l.change_reconstructed)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {moved && (
        <section className="mt-10">
          <h2 className="mb-1 text-2xl font-bold text-gold-400">
            What moved it, live since {live}
          </h2>
          <p className="mb-4 text-sm text-slate-400">
            The members that added and took the most points from the master
            index between {fmtDate(moved.from)} and {fmtDate(moved.to)}, summed
            day by day over their closes (about: the index carries today&apos;s
            share counts). Price is each member&apos;s close-to-close change
            over the same dates.
            {moved.held_left_out > 0 &&
              " A member whose price is held for review is not named."}
          </p>
          <div className="grid gap-6 sm:grid-cols-2">
            <MoverList title="Added the most points" rows={moved.up} />
            <MoverList title="Took the most points" rows={moved.down} />
          </div>
        </section>
      )}

      <section className="mt-10">
        <h2 className="mb-1 text-2xl font-bold text-gold-400">
          Financings closed in {data.year}
        </h2>
        <p className="mb-4 max-w-3xl text-sm text-slate-300">
          {fin.equity.rounds} equity rounds (private placements, bought deals
          and rights offerings) closed from {fmtDate(fin.from)} to {through} and
          raised {fmtCap(fin.equity.amount)} at {fin.equity.companies}{" "}
          companies. Debt, royalties and streams, warrant exercises and other
          kinds are counted apart: {fin.other.rounds} closings,{" "}
          {fmtCap(fin.other.amount)}.
        </p>
        <div className="overflow-x-auto">
          <table className="w-full overflow-hidden rounded-lg border border-slate-700 text-sm">
            <thead>
              <tr className="bg-slate-800/60 text-slate-400">
                <th className="px-3 py-2.5 text-left font-medium">Metal</th>
                <th className="px-3 py-2.5 text-right font-medium">
                  Equity raised
                </th>
                <th className="px-3 py-2.5 text-right font-medium">Rounds</th>
                <th className="px-3 py-2.5 text-right font-medium">
                  Companies
                </th>
                <th className="px-3 py-2.5 text-right font-medium">
                  Other kinds
                </th>
              </tr>
            </thead>
            <tbody>
              {fin.by_metal.map((r) => (
                <tr
                  key={r.metal || "none"}
                  className="border-b border-slate-800 last:border-0"
                >
                  <td className="min-w-[8.5rem] px-3 py-2 text-slate-100">
                    {r.label}
                  </td>
                  <td className="px-3 py-2 text-right tabular-nums text-slate-200">
                    {r.equity_rounds ? fmtCap(r.equity_amount) : "–"}
                  </td>
                  <td className="px-3 py-2 text-right tabular-nums text-slate-300">
                    {r.equity_rounds || "–"}
                  </td>
                  <td className="px-3 py-2 text-right tabular-nums text-slate-300">
                    {r.equity_companies || "–"}
                  </td>
                  <td className="px-3 py-2 text-right tabular-nums text-slate-400">
                    {r.other_rounds
                      ? `${fmtCap(r.other_amount)} (${r.other_rounds})`
                      : "–"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {fin.other_types.length > 0 && (
          <p className="mt-3 text-sm text-slate-400">
            Other kinds:{" "}
            {fin.other_types
              .map((t) => `${t.label} ${t.rounds}, ${fmtCap(t.amount)}`)
              .join("; ")}
            .
          </p>
        )}
        <p className="mt-2 text-xs text-slate-500">
          Rounds recorded on this platform from the companies&apos; own
          releases, by closing date; amounts in Canadian dollars. A
          company&apos;s metal follows the index&apos;s rule: its flagship
          project&apos;s metal, else most of its projects&apos;.
        </p>
      </section>

      <section className="mt-10">
        <h2 className="mb-1 text-2xl font-bold text-gold-400">
          Technical reports dated {data.year}
        </h2>
        <p className="mb-4 max-w-3xl text-sm text-slate-300">
          {rep.reports} NI 43-101 technical reports dated from{" "}
          {fmtDate(rep.from)} to {through} are on file from {rep.companies}{" "}
          companies
          {peas > 0 && `, ${peas} of them preliminary economic assessments`}.
        </p>
        <div className="overflow-x-auto">
          <table className="w-full max-w-xl overflow-hidden rounded-lg border border-slate-700 text-sm">
            <thead>
              <tr className="bg-slate-800/60 text-slate-400">
                <th className="px-3 py-2.5 text-left font-medium">Metal</th>
                <th className="px-3 py-2.5 text-right font-medium">Reports</th>
                <th className="px-3 py-2.5 text-right font-medium">
                  Companies
                </th>
              </tr>
            </thead>
            <tbody>
              {rep.by_metal.map((r) => (
                <tr
                  key={r.metal || "none"}
                  className="border-b border-slate-800 last:border-0"
                >
                  <td className="min-w-[8.5rem] px-3 py-2 text-slate-100">
                    {r.label}
                  </td>
                  <td className="px-3 py-2 text-right tabular-nums text-slate-200">
                    {r.reports}
                  </td>
                  <td className="px-3 py-2 text-right tabular-nums text-slate-300">
                    {r.companies}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="mt-2 text-xs text-slate-500">
          Reports the platform holds for the companies it follows, counted by
          the date each report carries
          {rep.undated_on_file > 0 &&
            `; ${rep.undated_on_file} on file carry no date and are not counted`}
          .
        </p>
      </section>

      <footer className="mt-10 space-y-2 border-t border-slate-800 pt-6 text-sm text-slate-400">
        <p>
          Free to cite with a link to this page. The master index&apos;s chart
          updates itself after each close and embeds with one line of HTML: see
          &ldquo;Embed this chart&rdquo; on the{" "}
          <Link href="/indexes/jmi" className="text-gold-400 hover:underline">
            Junior Mining Index page
          </Link>
          . Rules and thresholds:{" "}
          <Link
            href="/indexes/methodology"
            className="text-gold-400 hover:underline"
          >
            how the JMI indexes are built
          </Link>
          .
        </p>
        <p>Data only, not investment advice.</p>
      </footer>
    </article>
  );
}
