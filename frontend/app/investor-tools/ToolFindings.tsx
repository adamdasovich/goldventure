import type { ReactNode } from "react";
import { fmtDayToronto } from "@/lib/format";

/**
 * What a tool's own data says today, in the page's HTML (2026-12-02).
 *
 * Every tool page explains its method in prose, and its table loads in the
 * browser, so a crawler, a newsletter writer and a reader arriving from
 * search saw no figure: the guides earned 168 organic sessions to the
 * tools' 4 (August), and 68 clicks to near none in November. Each block
 * here reads the endpoint the tool itself calls, as a visitor with no
 * account (the tier gate cuts the rows and leaves the aggregates), and
 * states the aggregate with its date. Server components, revalidated
 * hourly; on any failure the block is left out and the page reads as
 * before.
 */

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

export const FINDINGS_REVALIDATE = 3600;

async function fetchTool<T>(path: string): Promise<T | null> {
  try {
    const res = await fetch(`${API_BASE_URL}${path}`, {
      next: { revalidate: FINDINGS_REVALIDATE },
    });
    if (!res.ok) return null;
    return (await res.json()) as T;
  } catch {
    return null;
  }
}

function today(): string {
  return fmtDayToronto(new Date().toISOString(), "long");
}

/** A YYYY-MM-DD date as that same day: read bare, it is UTC midnight,
 *  which Toronto shows as the day before. */
function day(dateOnly: string, month: "short" | "long" = "long"): string {
  return fmtDayToronto(`${dateOnly.slice(0, 10)}T12:00:00Z`, month);
}

function pct(part: number, whole: number): string {
  return whole > 0 ? `${Math.round((part / whole) * 100)}%` : "0%";
}

function money(v: number): string {
  if (v >= 1e9) return `$${(v / 1e9).toFixed(1)} billion`;
  if (v >= 1e6) return `$${(v / 1e6).toFixed(1)} million`;
  if (v >= 1e3) return `$${Math.round(v).toLocaleString("en-CA")}`;
  return `$${Math.round(v)}`;
}

function Block({
  heading,
  children,
  stats,
}: {
  heading: string;
  children: ReactNode;
  stats: { label: string; value: string }[];
}) {
  return (
    <section
      id="findings"
      data-socrates-content
      className="scroll-mt-20 rounded-2xl border border-gold-500/30 bg-slate-800/30 p-5 sm:p-6"
    >
      <p className="font-mono text-[11px] uppercase tracking-widest text-gold-500">
        {`What the data shows, ${today()}`}
      </p>
      <h2 className="mt-1 text-2xl font-bold text-gold-400">{heading}</h2>
      <div className="mt-3 text-slate-300 leading-relaxed">{children}</div>
      <dl className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
        {stats.map((s) => (
          <div
            key={s.label}
            className="rounded-lg border border-slate-700/60 bg-slate-900/50 px-3 py-2"
          >
            <dt className="text-[11px] uppercase tracking-wide text-slate-500">
              {s.label}
            </dt>
            <dd className="mt-0.5 text-lg font-semibold text-white">
              {s.value}
            </dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

interface LiquidityTeaser {
  distribution?: Record<string, number>;
  summary?: {
    companies: number;
    median_daily_dollar_volume: number;
    under_5k: number;
  };
}

/** The Liquidity Screener's band counts (tools/liquidity-screener/). */
export async function LiquidityFindings() {
  const data = await fetchTool<LiquidityTeaser>("/tools/liquidity-screener/");
  const s = data?.summary;
  const d = data?.distribution;
  if (!s || !d || !s.companies) return null;
  const untradeable = d.untradeable ?? 0;
  const liquid = d.liquid ?? 0;
  return (
    <Block
      heading="How thin junior mining listings trade"
      stats={[
        {
          label: "Listings measured",
          value: s.companies.toLocaleString("en-CA"),
        },
        { label: "Under $5,000 a day", value: pct(s.under_5k, s.companies) },
        { label: "Under $1,000 a day", value: pct(untradeable, s.companies) },
        {
          label: "Median listing",
          value: `${money(s.median_daily_dollar_volume)}/day`,
        },
      ]}
    >
      <p>
        Of the {s.companies.toLocaleString("en-CA")} junior mining listings on
        file with five or more traded sessions in the last 60,{" "}
        {s.under_5k.toLocaleString("en-CA")} ({pct(s.under_5k, s.companies)})
        turn over less than $5,000 on a median day, and{" "}
        {untradeable.toLocaleString("en-CA")} less than $1,000. The median
        listing turns over {money(s.median_daily_dollar_volume)} a day; only{" "}
        {liquid.toLocaleString("en-CA")} clear $100,000. Dollar volume is in the
        currency each stock trades in, mostly Canadian dollars. The table below
        ranks every listing.
      </p>
    </Block>
  );
}

interface WarrantTeaser {
  summary?: {
    live_tranches: number;
    companies: number;
    est_warrants: number;
    in_the_money_tranches: number;
    est_proceeds_in_the_money: number;
    next_expiry: string | null;
  };
}

/** The Warrant Overhang Radar's totals (tools/warrant-radar/). */
export async function WarrantFindings() {
  const data = await fetchTool<WarrantTeaser>("/tools/warrant-radar/");
  const s = data?.summary;
  if (!s || !s.live_tranches) return null;
  const est = Math.round(s.est_warrants);
  return (
    <Block
      heading="Live warrants across the juniors on file"
      stats={[
        {
          label: "Live tranches",
          value: s.live_tranches.toLocaleString("en-CA"),
        },
        { label: "Companies", value: s.companies.toLocaleString("en-CA") },
        {
          label: "In the money",
          value: s.in_the_money_tranches.toLocaleString("en-CA"),
        },
        {
          label: "Next expiry",
          value: s.next_expiry ? day(s.next_expiry, "short") : "—",
        },
      ]}
    >
      <p>
        {s.live_tranches.toLocaleString("en-CA")} warrant tranches from recorded
        financings are live at {s.companies.toLocaleString("en-CA")} companies,
        an estimated {est.toLocaleString("en-CA")} warrants.{" "}
        {s.in_the_money_tranches.toLocaleString("en-CA")} are in the money at
        the latest close; exercising them would bring about{" "}
        {money(s.est_proceeds_in_the_money)} into the companies&apos;
        treasuries, in each issue&apos;s own currency, mostly Canadian dollars.
        {s.next_expiry
          ? ` The next tranche expires on ${day(s.next_expiry)}.`
          : ""}{" "}
        The radar below lists each tranche and its expiry.
      </p>
    </Block>
  );
}
