"use client";

/**
 * Insider Activity tab on the company profile: SEDI filings via TMX Money.
 *
 * Self-contained — fetches /api/companies/<id>/insider-activity/ with the
 * signed-in user's token so the backend can apply the Prospector gate. The
 * locked control is shown to everyone (house rule, see
 * ExportCompaniesButton); the server redacts independently, and this
 * component renders whatever survived: 30-day counts, the first few filings,
 * and an unlock banner for the rest. Free during the beta.
 */

import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import InsiderUnlockBanner from "@/components/insiders/InsiderUnlockBanner";
import InsiderPriceChart from "@/components/company/InsiderPriceChart";
import ChipGroup from "@/components/ui/ChipGroup";
import { useAuth } from "@/contexts/AuthContext";
import {
  CATEGORY_FILTERS,
  CONVICTION_COMPONENT_LABELS,
  WINDOW_OPTIONS,
  convictionTone,
  foreignNote,
  fetchInsiderJson,
  formatDate,
  formatMoney,
  formatPrice,
  formatUnits,
  moneyPrefix,
  num,
  shortRelationship,
  type CompanyInsiderActivity,
  type InsiderFiling,
  type InsiderPriceSeries,
} from "@/lib/insiders";
import { INSIDERS_NO_PURCHASES, insidersNoPurchases } from "@/lib/emptyStates";

interface Props {
  companyId: string | number;
  companyName: string;
}

export default function InsiderActivityPanel({
  companyId,
  companyName,
}: Props) {
  // Read auth here rather than through props: AuthContext restores the
  // token from localStorage in a mount effect, and a request sent before
  // that lands would draw the anonymous teaser for a signed-in user.
  const { accessToken, isLoading: authLoading } = useAuth();
  const [data, setData] = useState<CompanyInsiderActivity | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [windowKey, setWindowKey] = useState("90");
  const [category, setCategory] = useState("");
  const [series, setSeries] = useState<InsiderPriceSeries | null>(null);
  const seriesRef = useRef<{
    token: string | null;
    series: InsiderPriceSeries;
  } | null>(null);

  useEffect(() => {
    if (authLoading) return;
    const controller = new AbortController();
    const run = async () => {
      setLoading(true);
      setError(null);
      try {
        const params = new URLSearchParams({ limit: "200" });
        // The chart does not depend on the filter: one series fetch per
        // visit and per sign-in state (the gate redacts it for anonymous).
        if (seriesRef.current?.token !== (accessToken ?? null))
          params.set("series", "1");
        if (category) params.set("category", category);
        const payload = await fetchInsiderJson<CompanyInsiderActivity>(
          `/companies/${companyId}/insider-activity/?${params.toString()}`,
          controller.signal,
        );
        if (controller.signal.aborted) return;
        if (payload.series)
          seriesRef.current = {
            token: accessToken ?? null,
            series: payload.series,
          };
        setSeries(seriesRef.current?.series ?? null);
        setData(payload);
      } catch (err) {
        if (err instanceof Error && err.name === "AbortError") return;
        setError("Insider filings could not be loaded right now.");
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    };
    run();
    return () => controller.abort();
  }, [companyId, accessToken, authLoading, category]);

  const locked = Boolean(data?.is_locked);
  // Below Prospector only the 30-day window survives; show it whatever is
  // selected, so the teaser counts the backend kept are the ones on screen.
  const effectiveWindow =
    locked && !data?.summary.windows?.[windowKey] ? "30" : windowKey;
  const win = data?.summary.windows?.[effectiveWindow] ?? null;
  const lockedRows = data?.locked_count ?? 0;

  const visibleFilings = useMemo(() => data?.filings ?? [], [data]);

  return (
    <div
      id="tab-panel-insiders"
      role="tabpanel"
      aria-labelledby="tab-insiders"
      className="mb-12"
    >
      <div className="flex flex-col sm:flex-row sm:items-end sm:justify-between gap-3 mb-6">
        <div>
          <h2 className="text-3xl font-bold text-gold-400 mb-2">
            Insider Activity
          </h2>
          <p className="text-slate-400">
            What {companyName}&apos;s directors, officers and 10% holders filed
            on SEDI: open-market buys and sells, placement participation, grants
            and exercises.
          </p>
        </div>
        <ChipGroup
          variant="tab"
          className="flex gap-1"
          role="group"
          aria-label="Summary window"
          options={WINDOW_OPTIONS.map((w) => ({
            key: w.key,
            label: (
              <>
                {w.label}
                {locked && w.key !== "30" && (
                  <span className="ml-1 text-[10px] uppercase text-slate-500">
                    locked
                  </span>
                )}
              </>
            ),
          }))}
          value={effectiveWindow}
          onSelect={setWindowKey}
        />
      </div>

      {loading && (
        <p className="text-slate-400 py-8 text-center">
          Loading insider filings…
        </p>
      )}
      {error && <p className="text-red-300 py-8 text-center">{error}</p>}

      {data && !loading && (
        <>
          <CoverageNote data={data} />

          {data.summary.conviction && (
            <div className="mb-6 rounded-lg border border-slate-700 bg-slate-800/40 p-4 flex flex-col md:flex-row md:items-center gap-4">
              <div className="min-w-[9rem]">
                <div className="text-xs uppercase tracking-wide text-slate-500">
                  Conviction score
                </div>
                <div
                  className={`text-4xl font-bold ${convictionTone(data.summary.conviction.score)}`}
                >
                  {data.summary.conviction.score}
                  <span className="text-base text-slate-500 font-normal">
                    {" "}
                    / 100
                  </span>
                </div>
                <div className="text-sm text-slate-300">
                  {data.summary.conviction.label}
                </div>
              </div>
              <div className="flex-1 text-xs text-slate-400">
                {data.summary.conviction.components ? (
                  <ul className="grid sm:grid-cols-2 gap-x-6 gap-y-1">
                    {Object.entries(data.summary.conviction.components).map(
                      ([k, v]) => (
                        <li key={k} className="flex justify-between gap-3">
                          <span
                            title={data.summary.conviction?.notes?.[k] || ""}
                          >
                            {CONVICTION_COMPONENT_LABELS[k] || k}
                          </span>
                          <span
                            className={`font-mono ${v > 0 ? "text-emerald-300" : v < 0 ? "text-rose-300" : "text-slate-500"}`}
                          >
                            {v > 0 ? "+" : ""}
                            {v}
                          </span>
                        </li>
                      ),
                    )}
                  </ul>
                ) : (
                  <p>The breakdown behind the score is part of Prospector.</p>
                )}
                <p className="mt-2 text-slate-500">
                  50 is neutral. Net open-market buying against the float, CEO
                  or CFO trades, repeat buyers, cluster buys, timing against the
                  52-week range and the number of buyers, over the last{" "}
                  {data.summary.conviction.window_days} days.
                </p>
              </div>
            </div>
          )}

          {series && (
            <div className="mb-6">
              <InsiderPriceChart series={series} />
            </div>
          )}

          {data.summary.cluster && (
            <div className="mb-6 rounded-lg border border-emerald-500/40 bg-emerald-500/10 p-4">
              <div className="text-xs uppercase tracking-wide text-emerald-300">
                Cluster buy
              </div>
              <div className="text-slate-100 font-medium">
                {data.summary.cluster.insiders} insiders bought on the open
                market between {formatDate(data.summary.cluster.first_date)} and{" "}
                {formatDate(data.summary.cluster.last_date)}
                {data.summary.cluster.value != null
                  ? `, ${formatMoney(data.summary.cluster.value)} in total`
                  : ""}
                .
              </div>
              {data.summary.cluster.names ? (
                <div className="mt-1 text-xs text-slate-400">
                  {data.summary.cluster.names.join(" · ")}
                </div>
              ) : (
                <div className="mt-1 text-xs text-slate-500">
                  Names and dollars are part of Prospector.
                </div>
              )}
              <div className="mt-1 text-xs text-slate-500">
                Two or more insiders buying within ten days is the most cited
                insider signal in junior mining.
              </div>
            </div>
          )}

          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 mb-6">
            <Tile
              label="Insider buys"
              tone="text-emerald-300"
              main={win ? `${win.buys.count ?? 0}` : "—"}
              sub={
                win && !locked
                  ? `${formatMoney(win.buys.value)} · ${win.buys.insiders ?? 0} insider${(win.buys.insiders ?? 0) === 1 ? "" : "s"}`
                  : locked
                    ? "value locked"
                    : ""
              }
              hint="Open-market purchases of common shares"
            />
            <Tile
              label="Insider sells"
              tone="text-rose-300"
              main={win ? `${win.sells.count ?? 0}` : "—"}
              sub={
                win && !locked
                  ? `${formatMoney(win.sells.value)} · ${win.sells.insiders ?? 0} insider${(win.sells.insiders ?? 0) === 1 ? "" : "s"}`
                  : locked
                    ? "value locked"
                    : ""
              }
              hint="Open-market sales of common shares"
            />
            <Tile
              label="Net"
              tone={netTone(win?.net_value)}
              main={
                win && !locked
                  ? formatMoney(win.net_value)
                  : locked
                    ? "•••"
                    : "—"
              }
              sub={
                win && !locked
                  ? `${formatUnits(win.net_units, true)} shares`
                  : ""
              }
              hint="Buys minus sells, open market only"
            />
            <Tile
              label="Placements"
              tone="text-gold-300"
              main={win ? `${win.placements.count ?? 0}` : "—"}
              sub={
                win && !locked
                  ? formatMoney(win.placements.value)
                  : locked
                    ? "value locked"
                    : ""
              }
              hint="Insider participation in private placements"
            />
          </div>

          {win &&
            !locked &&
            (win.buys.foreign_count ?? 0) +
              (win.sells.foreign_count ?? 0) +
              (win.placements.foreign_count ?? 0) >
              0 && (
              <p className="-mt-3 mb-6 text-xs text-amber-300">
                Dollar totals are Canadian dollars.{" "}
                {foreignNote(
                  (win.buys.foreign_count ?? 0) +
                    (win.sells.foreign_count ?? 0) +
                    (win.placements.foreign_count ?? 0),
                )}
                .
              </p>
            )}

          {/* Shares bought from another holder, not from the issuer: not a
              placement and not open market, so neither tile counts it
              (2026-12-06; the API and Socrates already gave it). */}
          {win && !locked && (win.private_purchases?.count ?? 0) > 0 && (
            <p
              data-testid="insiders-private-purchases"
              className="-mt-3 mb-6 text-xs text-slate-400"
            >
              Also bought privately from another holder, not from the company:{" "}
              {win.private_purchases?.count} filing
              {win.private_purchases?.count === 1 ? "" : "s"},{" "}
              {/* A filing with no price sums to nothing: PPX's 5.5M shares
                    of 2026-12-02 read "C$0" until 2026-12-11. */}
              {Number(win.private_purchases?.value ?? 0) > 0
                ? `${formatMoney(win.private_purchases?.value ?? null)} in this window`
                : `no price filed, in this window`}
              . Not a placement, so the tiles above leave it out.
            </p>
          )}

          {/* Nothing bought in 90 days, said only where it is known
              (lib/emptyStates.ts): a fact, and no guess at what it means. */}
          {insidersNoPurchases({
            covered: data.coverage.status === "covered",
            locked,
            buys: data.summary.windows?.["90"]?.buys.count,
            placements: data.summary.windows?.["90"]?.placements.count,
            privatePurchases:
              data.summary.windows?.["90"]?.private_purchases?.count,
          }) && (
            <p
              data-testid="insiders-no-purchases"
              className="-mt-3 mb-6 text-sm text-slate-400"
            >
              {INSIDERS_NO_PURCHASES}
            </p>
          )}

          {locked && (
            <InsiderUnlockBanner
              heading={
                lockedRows > 0
                  ? `${lockedRows} more filing${lockedRows === 1 ? "" : "s"}, dollar values and the 90-day and 1-year windows`
                  : "Dollar values and the 90-day and 1-year windows"
              }
              body="See who bought, at what price, and how their holdings changed, for every company on the platform."
            />
          )}

          <ChipGroup
            variant="pill"
            className="flex flex-wrap gap-1 mb-3"
            role="group"
            aria-label="Filing type"
            options={CATEGORY_FILTERS}
            value={category}
            onSelect={setCategory}
          />

          <FilingsTable filings={visibleFilings} />

          <p className="text-xs text-slate-500 mt-4">
            {category && data.matching_filings !== undefined
              ? `${data.matching_filings.toLocaleString()} of ${data.total_filings.toLocaleString()} filings match this filter`
              : `${data.total_filings.toLocaleString()} filing${data.total_filings === 1 ? "" : "s"} on record`}
            {data.summary.latest_transaction_date
              ? `, latest trade ${formatDate(data.summary.latest_transaction_date)}`
              : ""}
            . Source: SEDI filings as published by TMX Money
            {data.coverage.last_fetch_at
              ? `, refreshed ${formatDate(data.coverage.last_fetch_at)}`
              : ""}
            . Official record:{" "}
            <a
              href={data.source.url}
              target="_blank"
              rel="noopener noreferrer"
              className="text-gold-400 hover:underline"
            >
              sedi.ca
            </a>
            . Insiders have five calendar days to file after a trade.
          </p>
        </>
      )}
    </div>
  );
}

function netTone(v: string | number | null | undefined): string {
  const n = num(v);
  if (n === null || n === 0) return "text-slate-100";
  return n > 0 ? "text-emerald-300" : "text-rose-300";
}

function Tile({
  label,
  main,
  sub,
  hint,
  tone,
}: {
  label: string;
  main: string;
  sub: string;
  hint: string;
  tone: string;
}) {
  return (
    <div
      className="bg-slate-800/50 border border-slate-700 rounded-lg p-4"
      title={hint}
    >
      <div className="text-xs uppercase tracking-wide text-slate-500">
        {label}
      </div>
      <div className={`text-2xl font-semibold ${tone}`}>{main}</div>
      <div className="text-xs text-slate-500 min-h-[1rem]">{sub}</div>
    </div>
  );
}

function CoverageNote({ data }: { data: CompanyInsiderActivity }) {
  const s = data.coverage.status;
  if (s === "covered" || data.total_filings > 0) return null;
  const text =
    s === "no_symbol"
      ? "This company is not quoted on TSX, TSX-V or CSE, so TMX Money carries no SEDI filings for it."
      : s === "no_data"
        ? "TMX Money returns no insider filings for this ticker. That usually means the issuer renamed or moved boards; the filings still exist on SEDI under the issuer's profile."
        : s === "pending"
          ? "Insider filings for this company have not been collected yet. They are refreshed nightly."
          : "Insider filings for this company could not be refreshed on the last attempt.";
  return (
    <div className="mb-6 rounded-lg border border-slate-700 bg-slate-800/40 p-4 text-sm text-slate-300">
      {text}{" "}
      <a
        href="https://www.sedi.ca/"
        target="_blank"
        rel="noopener noreferrer"
        className="text-gold-400 hover:underline"
      >
        Search SEDI directly →
      </a>
    </div>
  );
}

function FilingsTable({ filings }: { filings: InsiderFiling[] }) {
  if (filings.length === 0) {
    return (
      <div className="rounded-lg border border-slate-700 bg-slate-800/30 p-8 text-center text-slate-400">
        No filings match this filter.
      </div>
    );
  }
  return (
    <div className="overflow-x-auto rounded-lg border border-slate-700">
      <table className="min-w-full text-sm">
        <thead className="bg-slate-800/70 text-xs uppercase tracking-wide text-slate-400">
          <tr>
            <th className="px-3 py-2 text-left">Trade date</th>
            <th className="px-3 py-2 text-left">Insider</th>
            <th className="px-3 py-2 text-left">Transaction</th>
            <th className="px-3 py-2 text-left">Security</th>
            <th className="px-3 py-2 text-right">Units</th>
            <th className="px-3 py-2 text-right">Price</th>
            <th className="px-3 py-2 text-right">Value</th>
            <th className="px-3 py-2 text-right">Balance after</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-800">
          {filings.map((f) =>
            f.is_locked ? (
              <LockedRow key={f.id} />
            ) : (
              <FilingRow key={f.id} f={f} />
            ),
          )}
        </tbody>
      </table>
    </div>
  );
}

function FilingRow({ f }: { f: InsiderFiling }) {
  const amount = num(f.amount) ?? 0;
  const tone =
    amount > 0
      ? "text-emerald-300"
      : amount < 0
        ? "text-rose-300"
        : "text-slate-300";
  const isSignal = f.category === "open_market";
  return (
    <tr className={isSignal ? "bg-slate-800/20" : ""}>
      <td className="px-3 py-2 whitespace-nowrap text-slate-300">
        {formatDate(f.transaction_date)}
        {f.is_amendment && (
          <span
            className="ml-1 text-[10px] uppercase text-amber-300"
            title="Amended filing"
          >
            amend
          </span>
        )}
      </td>
      <td className="px-3 py-2">
        <div className="text-slate-100">
          {f.insider_number && f.relationship !== "Issuer" ? (
            <Link
              href={`/insiders/people/${encodeURIComponent(f.insider_number)}`}
              className="hover:text-gold-300"
              title="This insider across every company"
            >
              {f.insider_name}
            </Link>
          ) : (
            f.insider_name
          )}
        </div>
        <div className="text-xs text-slate-500">
          {shortRelationship(f.relationship)}
          {f.ownership_type && f.ownership_type !== "Direct"
            ? ` · ${f.ownership_type.toLowerCase()}`
            : ""}
        </div>
      </td>
      <td className="px-3 py-2">
        <span
          className={`inline-block rounded px-1.5 py-0.5 text-xs ${
            isSignal
              ? "bg-gold-500/15 text-gold-300"
              : "bg-slate-700/60 text-slate-300"
          }`}
        >
          {f.category_label || f.transaction_type}
        </span>
        {isSignal && (
          <span className={`ml-2 text-xs font-medium ${tone}`}>
            {amount > 0 ? "Buy" : "Sell"}
          </span>
        )}
      </td>
      <td
        className="px-3 py-2 text-slate-300 max-w-[14rem] truncate"
        title={f.security_designation || ""}
      >
        {f.security_designation}
      </td>
      <td
        className={`px-3 py-2 text-right whitespace-nowrap font-mono ${tone}`}
      >
        {formatUnits(f.amount, true)}
      </td>
      <td className="px-3 py-2 text-right whitespace-nowrap font-mono text-slate-300">
        {formatPrice(f.unit_price, f.price_currency)}
      </td>
      <td className="px-3 py-2 text-right whitespace-nowrap font-mono text-slate-200">
        {formatMoney(f.market_value, moneyPrefix(f.price_currency), false)}
      </td>
      <td className="px-3 py-2 text-right whitespace-nowrap font-mono text-slate-400">
        {formatUnits(f.balance_after)}
      </td>
    </tr>
  );
}

function LockedRow() {
  return (
    <tr className="opacity-70">
      <td className="px-3 py-2 text-slate-500">•••• •• ••</td>
      <td className="px-3 py-2">
        <div className="h-3 w-28 rounded bg-slate-700/70" />
        <div className="mt-1 h-2 w-16 rounded bg-slate-800" />
      </td>
      <td className="px-3 py-2">
        <div className="h-4 w-20 rounded bg-slate-700/70" />
      </td>
      <td className="px-3 py-2">
        <div className="h-3 w-24 rounded bg-slate-700/70" />
      </td>
      <td className="px-3 py-2 text-right text-slate-500">•••</td>
      <td className="px-3 py-2 text-right text-slate-500">•••</td>
      <td className="px-3 py-2 text-right text-slate-500">•••</td>
      <td className="px-3 py-2 text-right text-slate-500">•••</td>
    </tr>
  );
}
