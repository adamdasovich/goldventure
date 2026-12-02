"use client";

/**
 * Insider Placement Tracker: which financings insiders took up, and how
 * much of each round. Rows come from /api/tools/insider-placements/; the
 * tier gate stubs rows past the preview to the company identity, and the
 * investor-tools layout's TierGateBanner explains the rest.
 */

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import ChipGroup from "@/components/ui/ChipGroup";
import { toolsAPI } from "@/lib/api";
import {
  oneOf,
  useAdoptFromAddress,
  useToolView,
} from "@/lib/savedViews";
import { companyHref } from "@/lib/companyUrl";
import { exchangeLabel } from "@/lib/companySeo";
import {
  formatDate,
  formatMoney,
  type InsiderParticipation,
} from "@/lib/insiders";

interface Round {
  financing_id: number;
  company_id: number;
  company_name: string;
  company_slug?: string | null;
  ticker: string | null;
  exchange: string | null;
  financing_type: string | null;
  financing_type_display: string | null;
  status: string | null;
  is_closed: boolean | null;
  announced_date: string | null;
  closing_date: string | null;
  amount: number | null;
  price_per_share: number | null;
  insider_participation: InsiderParticipation | null;
  is_locked?: boolean;
}

interface PlacementsData {
  summary: {
    rounds_checked: number;
    rounds_with_take_up: number;
    total_insider_value: number;
    median_share_of_round: number | null;
    rounds_majority_insider: number;
    window_days: number;
  };
  rounds: Round[];
  rounds_truncated: number;
  method: { match: string; currency: string; source: string };
  is_locked?: boolean;
  locked_count?: number;
}

const WINDOWS = [
  { key: "180", label: "6 months" },
  { key: "365", label: "12 months" },
  { key: "730", label: "24 months" },
];
const EXCHANGES = [
  { key: "", label: "All markets" },
  { key: "tsx", label: "TSX" },
  { key: "tsxv", label: "TSX-V" },
  { key: "cse", label: "CSE" },
];
const SHARES = [
  { key: "0", label: "Any take-up" },
  { key: "0.1", label: "≥ 10% of round" },
  { key: "0.25", label: "≥ 25%" },
  { key: "0.5", label: "Majority insider" },
];

const pct = (v: number | null | undefined) =>
  v == null ? "—" : `${Math.round(v * 100)}%`;

export default function InsiderPlacementsClient() {
  const [days, setDays] = useState("365");
  const [exchange, setExchange] = useState("");
  const [minShare, setMinShare] = useState("0");

  // The filters in the address, read once and written back, for "Save
  // this view" (lib/savedViews.ts, 2026-12-02); defaults are left out.
  const adopted = useAdoptFromAddress((p) => {
    const d = oneOf(
      p.get("days"),
      WINDOWS.map((w) => w.key),
    );
    if (d) setDays(d);
    const x = oneOf(
      p.get("exchange"),
      EXCHANGES.map((e) => e.key),
    );
    if (x) setExchange(x);
    const s = oneOf(
      p.get("min_share"),
      SHARES.map((o) => o.key),
    );
    if (s) setMinShare(s);
  });
  const labelOf = (list: { key: string; label: string }[], key: string) =>
    list.find((o) => o.key === key)?.label ?? "";
  useToolView(
    {
      days: days !== "365" ? days : null,
      exchange: exchange || null,
      min_share: minShare !== "0" ? minShare : null,
    },
    [
      days !== "365" ? labelOf(WINDOWS, days) : "",
      exchange ? labelOf(EXCHANGES, exchange) : "",
      minShare !== "0" ? labelOf(SHARES, minShare) : "",
    ]
      .filter(Boolean)
      .join(", ") || null,
    adopted,
  );
  const [data, setData] = useState<PlacementsData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // A filter change shows the spinner and clears the old error in the same
  // render; the effect below only starts the request for the new filters.
  const fetchKey = `${days}|${exchange}|${minShare}`;
  const [fetchedKey, setFetchedKey] = useState(fetchKey);
  if (fetchedKey !== fetchKey) {
    setFetchedKey(fetchKey);
    setLoading(true);
    setError(null);
  }

  useEffect(() => {
    let cancelled = false;
    const params: Record<string, string> = { days, limit: "150" };
    if (exchange) params.exchange = exchange;
    if (minShare !== "0") params.min_share = minShare;
    toolsAPI
      .insiderPlacements(params)
      .then((d: PlacementsData) => {
        if (!cancelled) setData(d);
      })
      .catch(() => {
        if (!cancelled)
          setError("Insider placements could not be loaded right now.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [days, exchange, minShare]);

  const rounds = useMemo(() => data?.rounds ?? [], [data]);

  return (
    <div>
      <div className="flex flex-wrap items-center gap-2 mb-5">
        <ChipGroup
          variant="tab"
          className="flex gap-1"
          role="group"
          aria-label="Window"
          options={WINDOWS}
          value={days}
          onSelect={setDays}
        />
        <ChipGroup
          variant="pill"
          className="flex gap-1"
          role="group"
          aria-label="Market"
          options={EXCHANGES}
          value={exchange}
          onSelect={setExchange}
        />
        <ChipGroup
          variant="pill"
          className="flex gap-1"
          role="group"
          aria-label="Insider share"
          options={SHARES}
          value={minShare}
          onSelect={setMinShare}
        />
      </div>

      {data?.summary && (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 mb-6">
          <Tile
            label="Rounds with insider take-up"
            main={`${data.summary.rounds_with_take_up}`}
            sub={`of ${data.summary.rounds_checked} announced in ${data.summary.window_days} days`}
            tone="text-gold-300"
          />
          <Tile
            label="Insider dollars"
            main={formatMoney(data.summary.total_insider_value)}
            sub="placement filings, CAD"
            tone="text-emerald-300"
          />
          <Tile
            label="Median insider share"
            main={pct(data.summary.median_share_of_round)}
            sub="of the round, where known"
            tone="text-slate-100"
          />
          <Tile
            label="Majority-insider rounds"
            main={`${data.summary.rounds_majority_insider}`}
            sub="insiders took 50% or more"
            tone="text-slate-100"
          />
        </div>
      )}

      {loading && (
        <p className="text-slate-400 py-10 text-center">Loading rounds…</p>
      )}
      {error && <p className="text-red-300 py-10 text-center">{error}</p>}

      {data && !loading && (
        <>
          {rounds.length === 0 ? (
            <div className="rounded-lg border border-slate-700 bg-slate-800/30 p-8 text-center text-slate-400">
              No rounds match these filters.
            </div>
          ) : (
            <div className="overflow-x-auto rounded-lg border border-slate-700">
              <table className="min-w-full text-sm">
                <thead className="bg-slate-800/70 text-xs uppercase tracking-wide text-slate-400">
                  <tr>
                    <th className="px-3 py-2 text-left">Company</th>
                    <th className="px-3 py-2 text-left">Round</th>
                    <th className="px-3 py-2 text-right">Announced</th>
                    <th className="px-3 py-2 text-right">Round size</th>
                    <th className="px-3 py-2 text-right">Insiders took</th>
                    <th className="px-3 py-2 text-right">Share</th>
                    <th className="px-3 py-2 text-right">Insiders</th>
                    <th className="px-3 py-2 text-right">Filed</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800">
                  {rounds.map((r, i) => (
                    <RoundRow
                      key={r.financing_id ?? `${r.company_id}-${i}`}
                      r={r}
                    />
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {data.rounds_truncated > 0 && (
            <p className="mt-2 text-xs text-slate-500">
              {data.rounds_truncated} more round
              {data.rounds_truncated === 1 ? "" : "s"} beyond the first 150;
              narrow the filters to see them.
            </p>
          )}
          <p className="mt-4 text-xs text-slate-500">
            {data.method.match}. {data.method.currency}. Source:{" "}
            {data.method.source}; official record at{" "}
            <a
              href="https://www.sedi.ca/"
              target="_blank"
              rel="noopener noreferrer"
              className="text-gold-400 hover:underline"
            >
              sedi.ca
            </a>
            . A 10% holder taking most of a round is a strategic investment, not
            management buying; the Insiders tab on each profile shows who filed.
          </p>
        </>
      )}
    </div>
  );
}

function RoundRow({ r }: { r: Round }) {
  const href = `${companyHref({ id: r.company_id, slug: r.company_slug, name: r.company_name })}?tab=insiders`;
  const market = exchangeLabel(r.exchange);
  if (r.is_locked) {
    return (
      <tr className="opacity-70">
        <td className="px-3 py-2">
          <Link href={href} className="text-slate-200 hover:text-gold-300">
            {r.company_name}
          </Link>
          {r.ticker && (
            <span className="ml-2 text-xs text-slate-500">{r.ticker}</span>
          )}
          {market && (
            <span className="ml-2 text-xs text-slate-600">{market}</span>
          )}
        </td>
        {Array.from({ length: 7 }).map((_, i) => (
          <td key={i} className="px-3 py-2 text-right text-slate-500">
            •••
          </td>
        ))}
      </tr>
    );
  }
  const p = r.insider_participation;
  const share = p?.share_of_round ?? null;
  const shareTone =
    share == null
      ? "text-slate-300"
      : share >= 0.5
        ? "text-gold-300 font-semibold"
        : share >= 0.25
          ? "text-emerald-300"
          : "text-slate-200";
  return (
    <tr>
      <td className="px-3 py-2">
        <Link
          href={href}
          className="text-slate-100 hover:text-gold-300 font-medium"
        >
          {r.company_name}
        </Link>
        {r.ticker && (
          <span className="ml-2 text-xs text-slate-500">{r.ticker}</span>
        )}
        {market && (
          <span className="ml-2 text-xs text-slate-600">{market}</span>
        )}
      </td>
      <td className="px-3 py-2 text-slate-300">
        {r.financing_type_display || r.financing_type}
        <span
          className={`ml-2 text-[10px] uppercase ${r.is_closed ? "text-slate-500" : "text-amber-300"}`}
        >
          {r.is_closed ? "closed" : r.status || "open"}
        </span>
      </td>
      <td className="px-3 py-2 text-right text-slate-400 whitespace-nowrap">
        {formatDate(r.announced_date)}
      </td>
      <td className="px-3 py-2 text-right font-mono text-slate-200">
        {formatMoney(r.amount)}
      </td>
      <td className="px-3 py-2 text-right font-mono text-emerald-300">
        {p ? formatMoney(p.value) : "—"}
      </td>
      <td className={`px-3 py-2 text-right font-mono ${shareTone}`}>
        {pct(share)}
      </td>
      <td className="px-3 py-2 text-right font-mono text-slate-300">
        {p ? p.insiders : "—"}
      </td>
      <td className="px-3 py-2 text-right text-slate-400 whitespace-nowrap">
        {p ? formatDate(p.last_date) : "—"}
      </td>
    </tr>
  );
}

function Tile({
  label,
  main,
  sub,
  tone,
}: {
  label: string;
  main: string;
  sub: string;
  tone: string;
}) {
  return (
    <div className="bg-slate-800/50 border border-slate-700 rounded-lg p-4">
      <div className="text-xs uppercase tracking-wide text-slate-500">
        {label}
      </div>
      <div className={`text-2xl font-semibold ${tone}`}>{main}</div>
      <div className="text-xs text-slate-500">{sub}</div>
    </div>
  );
}
