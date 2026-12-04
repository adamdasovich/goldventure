"use client";

/**
 * /insiders — who is buying their own stock. Open-market common-share buys
 * and sells per company from SEDI filings (via TMX Money): net buyers and net
 * sellers, biggest first. Prospector feature; the backend stubs rows past
 * the preview of each list to the company identity and this renders them
 * locked in the list they came from. Free during the beta.
 */

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { useAuth } from "@/contexts/AuthContext";
import InsiderUnlockBanner from "@/components/insiders/InsiderUnlockBanner";
import ChipGroup from "@/components/ui/ChipGroup";
import WatchButton from "@/components/WatchButton";
import { exchangeLabel } from "@/lib/companySeo";
import { companyHref } from "@/lib/companyUrl";
import {
  fetchInsiderJson,
  foreignNote,
  formatDate,
  formatMoney,
  formatUnits,
  num,
  convictionTone,
  type InsiderBoard,
  type InsiderBoardRow,
  type InsiderCluster,
} from "@/lib/insiders";

const DAY_OPTIONS = [
  { key: 30, label: "30 days" },
  { key: 90, label: "90 days" },
  { key: 365, label: "1 year" },
];

const EXCHANGE_OPTIONS = [
  { key: "", label: "All markets" },
  { key: "tsx", label: "TSX" },
  { key: "tsxv", label: "TSX-V" },
  { key: "cse", label: "CSE" },
];

const netOf = (r: InsiderBoardRow) => num(r.net_value) ?? 0;
const SORTS = [
  { key: "net", label: "By net dollars" },
  { key: "conviction", label: "By conviction" },
];

export default function InsidersClient() {
  const { accessToken, isLoading: authLoading } = useAuth();
  const [days, setDays] = useState(30);
  const [exchange, setExchange] = useState("");
  const [sort, setSort] = useState("net");
  const [data, setData] = useState<InsiderBoard | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // ?days=90&exchange=tsxv&sort=conviction (an Ask Socrates answer links
  // here with the window and market it read): adopted once, on mount, before
  // the fetch below runs (it waits for auth). Read off window.location: the
  // page is prerendered.
  const adoptedParams = useRef(false);
  useEffect(() => {
    if (adoptedParams.current) return;
    adoptedParams.current = true;
    const params = new URLSearchParams(window.location.search);
    const d = Number(params.get("days"));
    if (DAY_OPTIONS.some((o) => o.key === d)) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- adopts the URL's filters once; the controls own the same state
      setDays(d);
    }
    const ex = params.get("exchange") || "";
    if (EXCHANGE_OPTIONS.some((o) => o.key === ex)) setExchange(ex);
    const s = params.get("sort") || "";
    if (SORTS.some((o) => o.key === s)) setSort(s);
  }, []);

  useEffect(() => {
    if (authLoading) return;
    const controller = new AbortController();
    const run = async () => {
      setLoading(true);
      setError(null);
      try {
        const params = new URLSearchParams({
          days: String(days),
          limit: "100",
        });
        if (exchange) params.set("exchange", exchange);
        if (sort === "conviction") params.set("sort", "conviction");
        const payload = await fetchInsiderJson<InsiderBoard>(
          `/insiders/recent/?${params.toString()}`,
          controller.signal,
        );
        if (controller.signal.aborted) return;
        setData(payload);
      } catch (err) {
        if (err instanceof Error && err.name === "AbortError") return;
        setError("Insider activity could not be loaded right now.");
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    };
    run();
    return () => controller.abort();
  }, [days, exchange, sort, accessToken, authLoading]);

  const locked = Boolean(data?.is_locked);
  // Each list arrives sorted biggest-first with its locked stubs at the end;
  // sort the unlocked rows explicitly and keep stubs where they are.
  const order = (rows: InsiderBoardRow[], sign: 1 | -1) =>
    [...rows].sort((a, b) => {
      if (a.is_locked || b.is_locked)
        return Number(!!a.is_locked) - Number(!!b.is_locked);
      if (sort === "conviction") {
        const ca = a.conviction_score ?? (sign === 1 ? -1 : 101);
        const cb = b.conviction_score ?? (sign === 1 ? -1 : 101);
        if (ca !== cb) return sign * (cb - ca);
      }
      return sign * (netOf(b) - netOf(a));
    });
  const buyers = order(data?.buyers ?? [], 1);
  const sellers = order(data?.sellers ?? [], -1);

  return (
    <div className="max-w-6xl mx-auto px-4 py-10">
      <div className="mb-8">
        {/* The board's name since 2026-12-04 (tools.ts, insider-activity);
            the literal one stays as the h1's second line and the <title>. */}
        <h1 className="text-4xl font-bold text-gold-400 mb-3">
          Who Bought, Who Sold
          <span className="mt-1 block text-lg font-semibold text-slate-300">
            Insider Buying &amp; Selling
          </span>
        </h1>
        {/* Placements are left off this board (see the note below it); the
            tracker is where they are read. */}
        <p className="text-xs text-slate-500 mb-2 flex flex-wrap gap-x-4 gap-y-1">
          <Link
            href="/insiders/people"
            className="inline-flex min-h-11 items-center text-gold-400 hover:underline md:min-h-6"
          >
            Most active insiders →
          </Link>
          <Link
            href="/investor-tools/insider-placements"
            className="inline-flex min-h-11 items-center text-gold-400 hover:underline md:min-h-6"
          >
            Which insiders took part in their own company&apos;s placements? →
          </Link>
        </p>
        <p className="text-slate-400 max-w-3xl">
          Directors, officers and 10% holders must report their trades on SEDI
          within five days. This board sums their open-market purchases and
          sales of common shares per company, so you can see where the people
          who know the ground best are putting their own money. Grants, option
          exercises and plan purchases are left out.
        </p>
      </div>

      <div className="flex flex-wrap items-center gap-2 mb-6">
        <ChipGroup
          variant="tab"
          className="flex gap-1"
          role="group"
          aria-label="Window"
          options={DAY_OPTIONS}
          value={days}
          onSelect={setDays}
        />
        <ChipGroup
          variant="pill"
          className="flex gap-1 sm:ml-4"
          role="group"
          aria-label="Market"
          options={EXCHANGE_OPTIONS}
          value={exchange}
          onSelect={setExchange}
        />
        <ChipGroup
          variant="pill"
          className="flex gap-1 sm:ml-4"
          role="group"
          aria-label="Sort"
          options={SORTS}
          value={sort}
          onSelect={setSort}
        />
        {data && (
          <span className="text-xs text-slate-500 sm:ml-auto">
            {data.companies_covered} companies covered
            {data.as_of ? ` · refreshed ${formatDate(data.as_of)}` : ""}
          </span>
        )}
      </div>

      {loading && (
        <p className="text-slate-400 py-12 text-center">
          Loading insider activity…
        </p>
      )}
      {error && <p className="text-red-300 py-12 text-center">{error}</p>}

      {data && !loading && (
        <>
          {locked && (
            <InsiderUnlockBanner
              className="mb-8"
              plural={(data.locked_count ?? 0) > 0}
              heading={
                (data.locked_count ?? 0) > 0
                  ? `${data.locked_count} more compan${data.locked_count === 1 ? "y" : "ies"} with insider trades`
                  : "The full insider board"
              }
              body="Every company's buys, sells and net insider dollars, plus the filing-level detail on each profile."
            />
          )}

          {(data.cluster_buys?.length ?? 0) > 0 && (
            <section className="mb-10">
              <h2 className="text-xl font-semibold mb-1 text-emerald-300">
                Cluster buys
              </h2>
              <p className="text-xs text-slate-500 mb-3">
                Two or more insiders buying on the open market within ten days
                of each other, the most cited insider signal in the sector.
              </p>
              <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-3">
                {(data.cluster_buys ?? []).map((c) =>
                  (c as InsiderCluster & { is_locked?: boolean }).is_locked ? (
                    <div
                      key={c.company_id}
                      className="rounded-lg border border-slate-700 bg-slate-800/30 p-4 opacity-70"
                    >
                      <Link
                        href={companyHref({
                          id: c.company_id,
                          slug: c.company_slug,
                          name: c.company_name,
                        })}
                        className="text-slate-200 hover:text-gold-300 font-medium"
                      >
                        {c.company_name}
                      </Link>
                      <div className="mt-2 h-3 w-32 rounded bg-slate-700/70" />
                    </div>
                  ) : (
                    <div
                      key={c.company_id}
                      className="rounded-lg border border-emerald-500/30 bg-emerald-500/5 p-4"
                    >
                      <Link
                        href={`${companyHref({ id: c.company_id, slug: c.company_slug, name: c.company_name })}?tab=insiders`}
                        className="text-slate-100 hover:text-gold-300 font-medium"
                      >
                        {c.company_name}
                      </Link>
                      {c.ticker_symbol && (
                        <span className="ml-2 text-xs text-slate-500">
                          {c.ticker_symbol}
                        </span>
                      )}
                      <div className="mt-1 text-sm text-emerald-300">
                        {c.insiders} insiders · {c.filings} buys ·{" "}
                        {formatMoney(c.value)}
                      </div>
                      <div className="text-xs text-slate-500">
                        {formatDate(c.first_date)} – {formatDate(c.last_date)}
                      </div>
                      {c.names && (
                        <div className="mt-1 text-xs text-slate-400">
                          {c.names.join(" · ")}
                        </div>
                      )}
                    </div>
                  ),
                )}
              </div>
            </section>
          )}

          <Section
            title="Net buyers"
            tone="text-emerald-300"
            rows={buyers}
            emptyText="No net insider buying in this window."
          />
          <Section
            title="Net sellers"
            tone="text-rose-300"
            rows={sellers}
            emptyText="No net insider selling in this window."
          />

          <p className="text-xs text-slate-500 mt-6">
            Dollar figures are Canadian dollars, using the market value TMX
            Money reports for each filing; filings priced in another currency
            are counted but not added to the totals. Official record:{" "}
            <a
              href={data.source.url}
              target="_blank"
              rel="noopener noreferrer"
              className="text-gold-400 hover:underline"
            >
              sedi.ca
            </a>
            . A company missing here either had no open-market insider trades in
            the window or is not carried by TMX Money for its current ticker.
          </p>
        </>
      )}
    </div>
  );
}

function Section({
  title,
  tone,
  rows,
  emptyText,
}: {
  title: string;
  tone: string;
  rows: InsiderBoardRow[];
  emptyText: string;
}) {
  return (
    <section className="mb-10">
      <h2 className={`text-xl font-semibold mb-3 ${tone}`}>{title}</h2>
      {rows.length === 0 ? (
        <div className="rounded-lg border border-slate-700 bg-slate-800/30 p-8 text-center text-slate-400">
          {emptyText}
        </div>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-slate-700">
          <table className="min-w-full text-sm">
            <thead className="bg-slate-800/70 text-xs uppercase tracking-wide text-slate-400">
              <tr>
                <th className="px-3 py-2 text-left">Company</th>
                <th className="px-3 py-2 text-left">Market</th>
                <th className="px-3 py-2 text-right">Buys</th>
                <th className="px-3 py-2 text-right">Bought</th>
                <th className="px-3 py-2 text-right">Sells</th>
                <th className="px-3 py-2 text-right">Sold</th>
                <th className="px-3 py-2 text-right">Net</th>
                <th className="px-3 py-2 text-right">Insiders</th>
                <th className="px-3 py-2 text-right">Last trade</th>
                <th
                  className="px-3 py-2 text-right"
                  title="Insider conviction score, 0-100, 50 neutral"
                >
                  Conviction
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800">
              {rows.map((r) => (
                <BoardRow key={r.company_id} r={r} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function BoardRow({ r }: { r: InsiderBoardRow }) {
  const href = companyHref({
    id: r.company_id,
    slug: r.company_slug,
    name: r.company_name,
  });
  const market = exchangeLabel(r.exchange);
  if (r.is_locked) {
    return (
      <tr className="opacity-70">
        <td className="px-3 py-2">
          <div className="flex items-center gap-1">
            <WatchStar r={r} />
            <div>
              <Link href={href} className="text-slate-200 hover:text-gold-300">
                {r.company_name}
              </Link>
              {r.ticker_symbol && (
                <span className="ml-2 text-xs text-slate-500">
                  {r.ticker_symbol}
                </span>
              )}
            </div>
          </div>
        </td>
        <td className="px-3 py-2 text-slate-400">{market}</td>
        {Array.from({ length: 8 }).map((_, i) => (
          <td key={i} className="px-3 py-2 text-right text-slate-500">
            •••
          </td>
        ))}
      </tr>
    );
  }
  const net = netOf(r);
  const foreign = foreignNote(r.foreign_count);
  return (
    <tr>
      <td className="px-3 py-2">
        <div className="flex items-center gap-1">
          <WatchStar r={r} />
          <div>
            <Link
              href={href}
              className="text-slate-100 hover:text-gold-300 font-medium"
            >
              {r.company_name}
            </Link>
            {r.ticker_symbol && (
              <span className="ml-2 text-xs text-slate-500">
                {r.ticker_symbol}
              </span>
            )}
            {foreign && (
              <span
                className="ml-2 text-[10px] uppercase text-amber-300"
                title={foreign}
              >
                +{r.foreign_count} non-CAD
              </span>
            )}
          </div>
        </div>
      </td>
      <td className="px-3 py-2 text-slate-400">{market}</td>
      <td className="px-3 py-2 text-right font-mono text-emerald-300">
        {r.buy_count ?? 0}
      </td>
      <td
        className="px-3 py-2 text-right font-mono text-slate-200"
        title={`${formatUnits(r.buy_units)} shares`}
      >
        {formatMoney(r.buy_value)}
      </td>
      <td className="px-3 py-2 text-right font-mono text-rose-300">
        {r.sell_count ?? 0}
      </td>
      <td
        className="px-3 py-2 text-right font-mono text-slate-200"
        title={`${formatUnits(r.sell_units)} shares`}
      >
        {formatMoney(r.sell_value)}
      </td>
      <td
        className={`px-3 py-2 text-right font-mono font-semibold ${
          net > 0
            ? "text-emerald-300"
            : net < 0
              ? "text-rose-300"
              : "text-slate-200"
        }`}
      >
        {formatMoney(r.net_value)}
      </td>
      <td className="px-3 py-2 text-right font-mono text-slate-300">
        {r.insiders ?? (r.buyers ?? 0) + (r.sellers ?? 0)}
      </td>
      <td className="px-3 py-2 text-right text-slate-400 whitespace-nowrap">
        {formatDate(r.last_transaction_date)}
      </td>
      <td
        className={`px-3 py-2 text-right font-mono ${convictionTone(r.conviction_score)}`}
      >
        {r.conviction_score ?? "—"}
      </td>
    </tr>
  );
}

/** Locked rows keep the company identity, so they can be watched too. The
 *  negative margins keep the 36px button from adding to the row height. */
function WatchStar({ r }: { r: InsiderBoardRow }) {
  return (
    <WatchButton
      companyId={r.company_id}
      companyName={r.company_name}
      surface="insiders"
      variant="star"
      className="-my-2 -ml-2"
    />
  );
}
