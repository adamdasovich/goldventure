"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import {
  changeClass,
  fmtLevel,
  fmtPct,
  indexesAPI,
  type IndexHistory,
  type IndexSummary,
} from "@/lib/indexes";
import { trackIndexes } from "@/lib/analytics";
import IndexChart from "@/components/indexes/IndexChart";

interface IndexContextCardProps {
  /** Which indexes to show, in order. The master is "jmi". */
  codes: string[];
  /** Where the card sits, for the GA4 event. */
  placement: string;
  heading?: string;
  /** One sentence tying the numbers to the page. */
  intro?: string;
  className?: string;
  /** The first index's chart under the table (default on). */
  chart?: boolean;
}

/**
 * The JMI indexes where a reader meets the sector: a guide on picking
 * juniors, a commodity page. One row per index with the level, the day,
 * the month and the move since the base, and a line saying what a level
 * is. The homepage ticker shows the same numbers with no explanation, and
 * /indexes had 11 views in the 28 days to 2026-10-16.
 *
 * Fetched client-side like the ticker and the company benchmark: the
 * levels change daily and the pages this sits on are static.
 *
 * Since 2026-12-04 the card also draws its first index over the past year
 * (the index page's own chart, its metal beside it where it has one): the
 * table said where the group stands and nothing of how it got there. The
 * owner asked for the chart wherever it helps a reader; the homepage and
 * /metals got the card that day. The chart is a link to the index's page,
 * and its room is held before the history arrives so nothing below jumps.
 */
export default function IndexContextCard({
  codes,
  placement,
  heading = "Where the sector stands",
  intro,
  className = "",
  chart = true,
}: IndexContextCardProps) {
  const [rows, setRows] = useState<IndexSummary[]>([]);
  // Held with the code it answers, so a card whose codes change (the
  // /metals card follows the metal picked) never shows another index's line.
  const [history, setHistory] = useState<{
    code: string;
    data: IndexHistory;
  } | null>(null);
  const key = codes.join(",");
  const firstCode = rows[0]?.code;

  useEffect(() => {
    if (!chart || !firstCode) return;
    let cancelled = false;
    indexesAPI
      .history(firstCode)
      .then((data) => {
        if (!cancelled) setHistory({ code: firstCode, data });
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [chart, firstCode]);

  useEffect(() => {
    const wanted = key.split(",");
    let cancelled = false;
    indexesAPI
      .list()
      .then((r) => {
        if (cancelled) return;
        const byCode = new Map(r.indexes.map((i) => [i.code, i]));
        const picked = wanted
          .map((c) => byCode.get(c))
          .filter((i): i is IndexSummary => Boolean(i && i.latest));
        setRows(picked);
        if (picked.length) {
          trackIndexes("card_impression", {
            placement,
            codes: key,
          });
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [key, placement]);

  if (rows.length === 0) return null;

  return (
    <aside
      aria-labelledby={`index-card-${placement}`}
      className={`rounded-lg border border-gold-500/30 bg-slate-800/60 p-5 sm:p-6 ${className}`}
    >
      <p className="mb-1 text-xs font-semibold uppercase tracking-widest text-gold-400/80">
        JMI indexes
      </p>
      <h2
        id={`index-card-${placement}`}
        className="mb-2 text-xl font-bold text-gold-400"
      >
        {heading}
      </h2>
      <p className="mb-4 max-w-2xl text-sm leading-relaxed text-slate-300">
        {intro ??
          "The Junior Mining Index tracks the share prices of Canada's listed juniors, capped by market value, and was 1,000 on March 2, 2026. A level below 1,000 means the group is worth less than it was then."}
      </p>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-xs uppercase tracking-wider text-slate-500">
              <th className="py-1.5 pr-3 font-medium">Index</th>
              <th className="py-1.5 pr-3 text-right font-medium">Level</th>
              <th className="py-1.5 pr-3 text-right font-medium">Day</th>
              <th className="py-1.5 pr-3 text-right font-medium">Month</th>
              <th className="py-1.5 pr-3 text-right font-medium">Since base</th>
              <th className="py-1.5 text-right font-medium">Members</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((i) => {
              const l = i.latest!;
              return (
                <tr key={i.code} className="border-t border-slate-700/60">
                  <td className="py-2 pr-3">
                    <Link
                      href={`/indexes/${i.code}`}
                      onClick={() =>
                        trackIndexes("card_click", { placement, code: i.code })
                      }
                      className="inline-flex min-h-11 items-center font-semibold text-gold-400 hover:underline"
                    >
                      {i.name}
                    </Link>
                    {l.small_sample && (
                      <span className="ml-2 text-xs text-slate-500">
                        equal-weighted
                      </span>
                    )}
                  </td>
                  <td className="py-2 pr-3 text-right font-bold tabular-nums text-slate-100">
                    {fmtLevel(l.level)}
                  </td>
                  <td
                    className={`py-2 pr-3 text-right tabular-nums ${changeClass(l.day_change)}`}
                  >
                    {fmtPct(l.day_change)}
                  </td>
                  <td
                    className={`py-2 pr-3 text-right tabular-nums ${changeClass(l.month_change)}`}
                  >
                    {fmtPct(l.month_change)}
                  </td>
                  <td
                    className={`py-2 pr-3 text-right tabular-nums ${changeClass(l.since_base)}`}
                  >
                    {fmtPct(l.since_base)}
                  </td>
                  <td className="py-2 text-right tabular-nums text-slate-300">
                    {l.members}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {chart && (
        <div className="mt-5">
          <p className="mb-2 text-sm font-semibold text-slate-200">
            {rows[0].name}: the past year
          </p>
          <Link
            href={`/indexes/${rows[0].code}`}
            onClick={() =>
              trackIndexes("card_click", {
                placement,
                code: `${rows[0].code}-chart`,
              })
            }
            aria-label={`${rows[0].name}: chart, members and changes`}
            className="block"
          >
            {history && history.code === rows[0].code ? (
              <>
                {/* Two drawings, one shown: a phone's is narrower and
                    taller in its own units, so its axis words stay legible
                    where the wide one's would be a third of their size. */}
                <div className="sm:hidden">
                  <IndexChart
                    history={history.data}
                    width={420}
                    height={260}
                    svgClassName="h-auto w-full"
                  />
                </div>
                <div className="hidden sm:block">
                  <IndexChart
                    history={history.data}
                    height={300}
                    svgClassName="h-auto w-full"
                  />
                </div>
              </>
            ) : (
              <div
                aria-hidden
                className="mb-6 aspect-[21/13] w-full rounded bg-slate-900/40 sm:aspect-[8/3]"
              />
            )}
          </Link>
        </div>
      )}
      <p className="mt-3 text-xs text-slate-500">
        To {rows[0].latest!.date}, in Canadian dollars.{" "}
        <Link
          href="/guides/junior-mining-index"
          onClick={() =>
            trackIndexes("card_click", { placement, code: "guide" })
          }
          className="text-gold-400 hover:underline"
        >
          What the indexes measure
        </Link>{" "}
        &middot;{" "}
        <Link
          href="/indexes"
          onClick={() => trackIndexes("card_click", { placement, code: "all" })}
          className="text-gold-400 hover:underline"
        >
          Charts and members
        </Link>
      </p>
    </aside>
  );
}
