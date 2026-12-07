"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import IndexChart from "@/components/indexes/IndexChart";
import AskSocratesLink from "@/components/socrates/AskSocratesLink";
import {
  changeClass,
  fmtLevel,
  fmtPct,
  indexesAPI,
  statusLabel,
  type IndexHistory,
  type IndexSummary,
} from "@/lib/indexes";

const RANGES = [
  { days: 91, label: "3M" },
  { days: 182, label: "6M" },
  { days: 365, label: "1Y" },
  { days: 3660, label: "All" },
];

export default function IndexesClient({
  initialList,
  initialHistory,
}: {
  initialList: IndexSummary[];
  initialHistory: IndexHistory | null;
}) {
  const [list, setList] = useState<IndexSummary[]>(initialList);
  const [code, setCode] = useState("jmi");
  const [days, setDays] = useState(365);
  const [overlay, setOverlay] = useState(true);
  const [history, setHistory] = useState<IndexHistory | null>(initialHistory);
  const [loading, setLoading] = useState(false);
  // Picking another index or range dims the chart in the same render; the
  // history effect below only starts the fetch. With no server history the
  // first render is already a fetch for the default selection.
  const fetchKey = `${code}|${days}`;
  const [fetchedKey, setFetchedKey] = useState<string | null>(
    initialHistory ? fetchKey : null,
  );
  // The default selection with the server's history needs no fetch; coming
  // back to it mid-flight must also clear a spinner the cancelled fetch will
  // never clear (review 2026-10-31).
  const servedByServer =
    code === "jmi" &&
    days === 365 &&
    !!initialHistory &&
    history === initialHistory;
  if (fetchedKey !== fetchKey) {
    setFetchedKey(fetchKey);
    setLoading(!servedByServer);
  }

  useEffect(() => {
    if (initialList.length === 0) {
      indexesAPI
        .list()
        .then((d) => setList(d.indexes))
        .catch(() => {});
    }
  }, [initialList.length]);

  useEffect(() => {
    if (servedByServer) return;
    let cancelled = false;
    indexesAPI
      .history(code, days, true)
      .then((h) => {
        if (!cancelled) setHistory(h);
      })
      .catch(() => {
        if (!cancelled) setHistory(null);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [code, days]);

  const selected = list.find((i) => i.code === code);

  return (
    <div className="space-y-10">
      {/* Tiles */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
        {list.map((i) => {
          const l = i.latest;
          const active = i.code === code;
          return (
            <button
              key={i.code}
              type="button"
              onClick={() => setCode(i.code)}
              className={`rounded-lg border p-4 text-left transition ${
                active
                  ? "border-gold-500/60 bg-slate-800/70"
                  : "border-slate-700/60 bg-slate-900/50 hover:border-slate-600"
              }`}
            >
              <div className="text-xs uppercase tracking-wider text-slate-400">
                {i.name}
              </div>
              {l ? (
                <>
                  <div className="mt-1 text-2xl font-semibold tabular-nums text-white">
                    {fmtLevel(l.level)}
                  </div>
                  <div
                    className={`text-sm tabular-nums ${changeClass(l.day_change)}`}
                  >
                    {fmtPct(l.day_change, 2)}{" "}
                    <span className="text-slate-500">day</span>
                  </div>
                  <div className="mt-1 text-xs text-slate-400">
                    {l.members} members
                    {l.small_sample ? " · equal-weighted" : ""}
                    {l.status !== "published" ? ` · ${l.status}` : ""}
                  </div>
                </>
              ) : (
                <div className="mt-1 text-sm text-slate-500">
                  Not yet calculated
                </div>
              )}
            </button>
          );
        })}
      </div>

      {/* Chart */}
      <section>
        <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-xl font-semibold text-white">
              {selected?.name ?? "Index"}
            </h2>
            {selected?.latest && (
              <p className="text-sm text-slate-400">
                {fmtLevel(selected.latest.level)} on {selected.latest.date} ·{" "}
                <span className={changeClass(selected.latest.month_change)}>
                  {fmtPct(selected.latest.month_change)} 1M
                </span>{" "}
                ·{" "}
                <span className={changeClass(selected.latest.since_base)}>
                  {fmtPct(selected.latest.since_base)} since base
                </span>
                {statusLabel(selected.latest.status) && (
                  <span className="text-amber-400">
                    {" "}
                    · {statusLabel(selected.latest.status)}
                  </span>
                )}
              </p>
            )}
          </div>
          <div className="flex items-center gap-2 text-xs">
            {RANGES.map((r) => (
              <button
                key={r.days}
                type="button"
                onClick={() => setDays(r.days)}
                className={`rounded px-2.5 py-1 ${
                  days === r.days
                    ? "bg-gold-500/20 text-gold-300"
                    : "text-slate-400 hover:text-white"
                }`}
              >
                {r.label}
              </button>
            ))}
            {selected?.metal_symbol && (
              <label className="ml-2 inline-flex cursor-pointer items-center gap-1.5 text-slate-400">
                <input
                  type="checkbox"
                  checked={overlay}
                  onChange={(e) => setOverlay(e.target.checked)}
                  className="accent-gold-500"
                />
                metal price
              </label>
            )}
          </div>
        </div>
        <div className="rounded-lg bg-slate-900/50 p-4">
          {history ? (
            <>
              {/* Two drawings, one shown, as in IndexContextCard: the wide
                  one on a phone put its axis words at about 5px. */}
              <div className="sm:hidden">
                <IndexChart
                  history={history}
                  showMetal={overlay}
                  width={420}
                  height={260}
                  svgClassName="h-auto w-full"
                />
              </div>
              <div className="hidden sm:block">
                <IndexChart history={history} showMetal={overlay} />
              </div>
            </>
          ) : (
            <div className="flex h-64 items-center justify-center text-slate-400">
              {loading ? "Loading…" : "No history yet."}
            </div>
          )}
        </div>
        {selected && (
          <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
            <Link
              href={`/indexes/${selected.code}`}
              className="text-gold-400 hover:underline"
            >
              Members, weights and changes for the {selected.name} →
            </Link>
            <AskSocratesLink
              question={`Which members moved the ${selected.name} in the past 7 days?`}
              via="index_page"
            />
          </div>
        )}
      </section>

      {/* Methodology */}
      <section id="methodology" className="max-w-3xl space-y-4 text-slate-300">
        <h2 className="text-2xl font-bold text-gold-400">
          How the JMI indexes are built
        </h2>
        <p>
          The JMI Junior Mining Index tracks the Canadian-listed junior mining
          companies on this platform: every company listed on the TSX, TSX
          Venture or CSE with a market value between C$5 million and C$500
          million, a share price of at least five cents and a stock that
          actually trades. The Gold, Silver, Copper and Lithium indexes are the
          members of the main index whose main commodity is that metal, judged
          by their projects.
        </p>
        <p>
          Each index is weighted by market value (share price times shares
          outstanding), so a C$300 million company moves the index more than a
          C$5 million one. No single company can be more than 10% of the main
          index or 15% of a commodity index. An index with fewer than 15 members
          is equal-weighted and says so on its chart.
        </p>
        <p>
          All five indexes started at 1,000 on March 2, 2026. They are
          calculated in Canadian dollars from closing prices every trading day
          after the market closes, and they measure price only: dividends, which
          almost no junior pays, are not added back.
        </p>
        <p>
          The list of members is reviewed four times a year, in March, June,
          September and December. Changes are announced on the Monday after the
          second Friday of the month and take effect after the close on the
          third Friday. Between reviews no company is added, and a company is
          removed only when it is taken over, delisted or stops trading for two
          weeks. A company that grows past C$625 million leaves at the next
          review.
        </p>
        <p>
          A stock that is halted stays in at its last price until it trades
          again. If the data behind a day&apos;s calculation is incomplete, the
          day is marked on the chart rather than guessed.
        </p>
        <p>
          Values from March 2026 to the launch date are reconstructed from
          stored prices using the same rules and today&apos;s share counts, and
          are shaded on the chart. The full rules, including every threshold,
          how the divisor is adjusted and the review calendar, are on the{" "}
          <Link
            href="/indexes/methodology"
            className="text-gold-400 hover:underline"
          >
            methodology page
          </Link>
          ; each index&apos;s page shows its members, weights and composition.
        </p>
      </section>
    </div>
  );
}
