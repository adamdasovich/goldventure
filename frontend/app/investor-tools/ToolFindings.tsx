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

interface SignalTeaser {
  summary?: {
    companies: number;
    sector_signal_pct: number;
    total_releases: number;
    hard_releases: number;
    min_releases: number;
  };
}

/** The Signal-to-Noise sector line (tools/signal-to-noise/, every release
 *  on file, companies with min_releases or more). */
export async function SignalFindings() {
  const data = await fetchTool<SignalTeaser>("/tools/signal-to-noise/");
  const s = data?.summary;
  if (!s || !s.companies || !s.total_releases) return null;
  const share = `${Number(s.sector_signal_pct).toFixed(1)}%`;
  return (
    <Block
      heading="How much junior mining news reports a result"
      stats={[
        { label: "Companies", value: s.companies.toLocaleString("en-CA") },
        {
          label: "Releases classified",
          value: s.total_releases.toLocaleString("en-CA"),
        },
        {
          label: "Report a result",
          value: s.hard_releases.toLocaleString("en-CA"),
        },
        { label: "Sector signal", value: share },
      ]}
    >
      <p>
        Of the {s.total_releases.toLocaleString("en-CA")} press releases on file
        from the {s.companies.toLocaleString("en-CA")} companies with at least{" "}
        {s.min_releases} of them, {s.hard_releases.toLocaleString("en-CA")} (
        {share}) report drill results, a resource update or a study. The rest
        are financings, appointments, conference notices and other corporate
        news. That share is the sector line the table below measures each
        company against.
      </p>
    </Block>
  );
}

interface InsiderPlacementTeaser {
  summary?: {
    rounds_checked: number;
    rounds_with_take_up: number;
    total_insider_value: number;
    median_share_of_round: number | null;
    rounds_majority_insider: number;
    window_days: number;
  };
}

/** The Insider Placement Tracker's totals (tools/insider-placements/). */
export async function InsiderPlacementFindings() {
  const data = await fetchTool<InsiderPlacementTeaser>(
    "/tools/insider-placements/",
  );
  const s = data?.summary;
  if (!s || !s.rounds_checked || !s.rounds_with_take_up) return null;
  const median =
    s.median_share_of_round != null
      ? `${Math.round(s.median_share_of_round * 100)}%`
      : null;
  return (
    <Block
      heading="Insider money in the past year's financings"
      stats={[
        {
          label: "Financings",
          value: s.rounds_checked.toLocaleString("en-CA"),
        },
        {
          label: "Insiders bought in",
          value: `${s.rounds_with_take_up.toLocaleString("en-CA")} (${pct(s.rounds_with_take_up, s.rounds_checked)})`,
        },
        { label: "Insider dollars", value: `C${money(s.total_insider_value)}` },
        {
          label: "Insiders took half+",
          value: s.rounds_majority_insider.toLocaleString("en-CA"),
        },
      ]}
    >
      <p>
        Of the {s.rounds_checked.toLocaleString("en-CA")} financings announced
        at the juniors on file in the last {s.window_days} days, insiders filed
        placement purchases on SEDI in{" "}
        {s.rounds_with_take_up.toLocaleString("en-CA")} (
        {pct(s.rounds_with_take_up, s.rounds_checked)}), for about C
        {money(s.total_insider_value)} in all.
        {median
          ? ` In the median round they bought into, they took ${median} of the announced size; in ${s.rounds_majority_insider.toLocaleString("en-CA")} they took half or more.`
          : ` In ${s.rounds_majority_insider.toLocaleString("en-CA")} they took half or more of the announced size.`}{" "}
        The table below lists each round and who filed.
      </p>
    </Block>
  );
}

interface FinancingFlowTeaser {
  summary?: { total_count: number; total_usd: number; period_months: number };
  by_type?: { type: string; count: number; total_usd: number }[];
  by_commodity?: { commodity: string; count: number }[];
  monthly_trend?: { month: string; count: number }[];
}

const EQUITY = new Set(["private_placement", "bought_deal", "rights_offering"]);

/** "2026-09-01" as "September 2026". */
function monthName(isoMonth: string): string {
  const [y, m] = isoMonth.slice(0, 7).split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, 15)).toLocaleDateString("en-CA", {
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  });
}

/** The Financing Flow Tracker's split (tools/financing-flow/). Equity and
 *  debt are stated apart: a dozen loan facilities outweigh the placements
 *  in dollars, so one total would read as money raised from investors. */
export async function FinancingFlowFindings() {
  const data = await fetchTool<FinancingFlowTeaser>("/tools/financing-flow/");
  const s = data?.summary;
  const types = data?.by_type;
  if (!s || !s.total_count || !types?.length) return null;
  const equity = types.filter((t) => EQUITY.has(t.type));
  const equityCount = equity.reduce((n, t) => n + (t.count || 0), 0);
  const equityTotal = equity.reduce((n, t) => n + (t.total_usd || 0), 0);
  const debt = types.find((t) => t.type === "debt");
  const gold = data?.by_commodity?.find((c) => c.commodity === "gold");
  const busiest = [...(data?.monthly_trend ?? [])].sort(
    (a, b) => b.count - a.count,
  )[0];
  if (!equityCount) return null;
  return (
    <Block
      heading={`Where junior mining capital went in the last ${s.period_months} months`}
      stats={[
        { label: "Financings", value: s.total_count.toLocaleString("en-CA") },
        {
          label: "Equity rounds",
          value: equityCount.toLocaleString("en-CA"),
        },
        { label: "Equity raised", value: `C${money(equityTotal)}` },
        {
          label: "Gold companies",
          value: gold ? pct(gold.count, s.total_count) : "—",
        },
      ]}
    >
      <p>
        {s.total_count.toLocaleString("en-CA")} financings were announced at the
        juniors on file in the last {s.period_months} months.{" "}
        {equityCount.toLocaleString("en-CA")} were equity rounds (private
        placements, bought deals and rights offerings) for about C
        {money(equityTotal)}.
        {debt && debt.count
          ? ` ${debt.count.toLocaleString("en-CA")} were loan facilities for C${money(debt.total_usd)}: a few large loans outweigh hundreds of placements in dollars, which is why the breakdown below separates the types.`
          : ""}
        {gold
          ? ` Gold companies announced ${gold.count.toLocaleString("en-CA")} of the ${s.total_count.toLocaleString("en-CA")} (${pct(gold.count, s.total_count)}).`
          : ""}
        {busiest && busiest.count
          ? ` The busiest month was ${monthName(busiest.month)}, with ${busiest.count}.`
          : ""}{" "}
        Amounts are in each round&apos;s own currency, mostly Canadian dollars.
      </p>
    </Block>
  );
}

interface DilutionTeaser {
  sector?: {
    companies: number;
    rounds: number;
    median_pct: number;
    over_25_pct: number;
    over_50_pct: number;
    window_days: number;
  } | null;
}

/** The Dilution Tracker's sector line (tools/dilution-tracker/ with no
 *  company: core/tool_sector.py). */
export async function DilutionFindings() {
  const data = await fetchTool<DilutionTeaser>("/tools/dilution-tracker/");
  const s = data?.sector;
  if (!s || !s.companies) return null;
  const median = `${Number(s.median_pct).toFixed(1)}%`;
  return (
    <Block
      heading="How much the juniors issued in the past year"
      stats={[
        { label: "Companies", value: s.companies.toLocaleString("en-CA") },
        { label: "Median issued", value: median },
        {
          label: "A quarter or more",
          value: s.over_25_pct.toLocaleString("en-CA"),
        },
        { label: "Half or more", value: s.over_50_pct.toLocaleString("en-CA") },
      ]}
    >
      <p>
        {s.companies.toLocaleString("en-CA")} companies on file closed{" "}
        {s.rounds.toLocaleString("en-CA")} financings in the last{" "}
        {Math.round(s.window_days / 30.4)} months. The median company sold
        shares equal to {median} of its share count today in those rounds;{" "}
        {s.over_25_pct.toLocaleString("en-CA")} sold a quarter or more, and{" "}
        {s.over_50_pct.toLocaleString("en-CA")} half or more. Shares are counted
        in today&apos;s terms across any consolidation, and only those sold in
        recorded financings: warrant and option exercises and shares issued for
        acquisitions are not in it. Pick a company below for its own history.
      </p>
    </Block>
  );
}

interface ResourceTeaser {
  sector?: {
    projects: number;
    companies: number;
    gold_projects_compared: number;
    grew?: number;
    shrank?: number;
    median_change_pct?: number;
    median_years?: number;
  } | null;
}

/** The Resource Growth Tracker's sector line (tools/resource-growth/ with
 *  no company: core/tool_sector.py). */
export async function ResourceGrowthFindings() {
  const data = await fetchTool<ResourceTeaser>("/tools/resource-growth/");
  const s = data?.sector;
  if (!s || !s.projects) return null;
  const compared = s.gold_projects_compared;
  const change =
    s.median_change_pct != null
      ? `${s.median_change_pct > 0 ? "+" : ""}${Number(s.median_change_pct).toFixed(1)}%`
      : null;
  return (
    <Block
      heading="How resource estimates have moved"
      stats={[
        { label: "Projects", value: s.projects.toLocaleString("en-CA") },
        { label: "Gold, compared", value: compared.toLocaleString("en-CA") },
        {
          label: "Grew / fell",
          value: compared ? `${s.grew ?? 0} / ${s.shrank ?? 0}` : "—",
        },
        { label: "Median change", value: change ?? "—" },
      ]}
    >
      <p>
        {s.projects.toLocaleString("en-CA")} projects at{" "}
        {s.companies.toLocaleString("en-CA")} companies have resource estimates
        on file.
        {compared && change
          ? ` ${compared} gold projects have two or more to compare: from the first on file to the latest, contained gold grew at ${s.grew ?? 0} and fell at ${s.shrank ?? 0}, a median change of ${change} over ${s.median_years} years.`
          : ""}{" "}
        Contained gold is Inferred, Indicated and Measured together, as the
        tracker charts it. Pick a company below for each estimate.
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
