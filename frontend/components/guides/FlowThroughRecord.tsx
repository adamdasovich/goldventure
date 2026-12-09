import Link from "next/link";
import { companyHref } from "@/lib/companyUrl";
import { fmtDate } from "@/lib/format";

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

/** Six hours, as the endpoint caches its day. */
export const FLOW_THROUGH_REVALIDATE = 21600;

type RecentRound = {
  financing_id: number;
  company: {
    id: number;
    name: string;
    slug: string | null;
    ticker: string | null;
    exchange: string | null;
  };
  closing_date: string;
  ft_amount: number;
  ft_kind: string | null;
  ft_price: number | null;
  hard_dollar_price: number | null;
  premium_pct: number | null;
  ft_series: number;
  release_url: string | null;
};

export type FlowThroughSummary = {
  as_of: string;
  since: string;
  equity_rounds: number;
  flow_through_rounds: number;
  flow_through_share_pct: number | null;
  flow_through_dollars: number;
  premium_pairs: number;
  premium_median_pct: number | null;
  premium_quartiles_pct: [number, number, number] | null;
  premium_zero_or_less: number;
  closed_nov_dec: number;
  closed_nov_dec_pct: number | null;
  recent: RecentRound[];
};

async function fetchSummary(): Promise<FlowThroughSummary | null> {
  try {
    const r = await fetch(`${API_BASE_URL}/financing-stats/flow-through/`, {
      next: { revalidate: FLOW_THROUGH_REVALIDATE },
    });
    if (!r.ok) return null;
    return (await r.json()) as FlowThroughSummary;
  } catch {
    return null;
  }
}

const EXCHANGE: Record<string, string> = {
  tsxv: "TSXV",
  tsx: "TSX",
  cse: "CSE",
  asx: "ASX",
};

function cadMillions(x: number): string {
  const m = x / 1_000_000;
  return `C$${m >= 100 ? Math.round(m).toLocaleString("en-US") : m.toFixed(1)} million`;
}

function cadAmount(x: number): string {
  return x >= 1_000_000
    ? `C$${(x / 1_000_000).toFixed(1)}M`
    : `C$${Math.round(x / 1000).toLocaleString("en-US")}K`;
}

function price(x: number): string {
  // Two decimals unless the price has a third (C$0.035, C$0.233).
  const two = x.toFixed(2);
  return `C$${Number(two) === x ? two : x.toFixed(3)}`;
}

function pct(x: number): string {
  return `${Math.round(x)}%`;
}

function longDate(iso: string): string {
  const d = new Date(`${iso}T00:00:00Z`);
  return d.toLocaleDateString("en-US", {
    year: "numeric",
    month: "long",
    day: "numeric",
    timeZone: "UTC",
  });
}

/**
 * The flow-through guide's "in the record" section: what the financing
 * table holds for the 12 months to today, from
 * `financing-stats/flow-through/` (backend core/flow_through_stats.py).
 * Rendered on the server, so the figures are in the guide's HTML; nothing
 * at all when the API does not answer (SEO plan of 2026-12-09: the guide's
 * rework).
 */
export default async function FlowThroughRecord() {
  const s = await fetchSummary();
  if (!s || s.flow_through_rounds === 0) return null;
  const q = s.premium_quartiles_pct;
  return (
    <section id="in-the-record" className="mb-16">
      <h2 className="text-3xl font-bold text-gold-400 mb-4">
        Flow-through in the record: the last 12 months
      </h2>
      <p className="text-slate-300 mb-4 leading-relaxed">
        Every round below was recorded from the company&apos;s own releases,
        class by class, as the release states it. In the 12 months to{" "}
        {longDate(s.as_of)}, {s.flow_through_rounds.toLocaleString("en-US")} of
        the {s.equity_rounds.toLocaleString("en-US")} equity rounds closed on
        file sold a flow-through class
        {s.flow_through_share_pct !== null
          ? ` (${pct(s.flow_through_share_pct)})`
          : ""}
        , for {cadMillions(s.flow_through_dollars)} of flow-through shares and
        units.
      </p>
      {s.premium_median_pct !== null && (
        <p className="text-slate-300 mb-4 leading-relaxed">
          Where a round sold flow-through shares beside hard-dollar shares, or
          flow-through units beside hard-dollar units ({s.premium_pairs}{" "}
          rounds), the flow-through price was a median{" "}
          <strong className="text-gold-400">
            {pct(s.premium_median_pct)} above
          </strong>{" "}
          the hard-dollar price
          {q ? `; half of them sat between ${pct(q[0])} and ${pct(q[2])}` : ""}
          {s.premium_zero_or_less > 0
            ? `, and ${s.premium_zero_or_less} carried no premium at all`
            : ""}
          . A flow-through share sold beside a hard-dollar unit is left out of
          that figure: the unit carries a warrant the share does not.
        </p>
      )}
      {s.closed_nov_dec_pct !== null && (
        <p className="text-slate-300 mb-4 leading-relaxed">
          {s.closed_nov_dec} of the {s.flow_through_rounds} (
          {pct(s.closed_nov_dec_pct)}) closed in November or December, the
          months the look-back rule described above favours: the investor
          deducts in the year of the agreement, and the company has the next
          calendar year to spend the money.
        </p>
      )}
      <h3 className="text-xl font-bold text-slate-200 mb-2">
        The newest flow-through rounds on file
      </h3>
      <ul className="space-y-3 text-slate-300 mb-4 list-none pl-0">
        {s.recent.map((r) => {
          const exch = r.company.exchange
            ? EXCHANGE[r.company.exchange.toLowerCase()] ||
              r.company.exchange.toUpperCase()
            : null;
          return (
            <li
              key={r.financing_id}
              className="border-b border-slate-700/50 pb-3 last:border-b-0"
            >
              <Link
                href={companyHref(r.company)}
                className="font-semibold text-gold-400 hover:underline"
              >
                {r.company.name}
              </Link>
              {exch && r.company.ticker
                ? ` (${exch}: ${r.company.ticker})`
                : ""}
              {": closed "}
              {fmtDate(r.closing_date)}, {cadAmount(r.ft_amount)} of
              flow-through {r.ft_kind?.includes("units") ? "units" : "shares"}
              {r.ft_price !== null ? ` at ${price(r.ft_price)}` : ""}
              {r.hard_dollar_price !== null && r.premium_pct !== null
                ? `, against ${price(r.hard_dollar_price)} hard-dollar (${pct(r.premium_pct)} premium)`
                : ""}
              {r.ft_series > 1 ? `, in ${r.ft_series} flow-through series` : ""}
              .{" "}
              {r.release_url && (
                <a
                  href={r.release_url}
                  rel="nofollow noopener"
                  target="_blank"
                  className="text-sm text-slate-400 underline hover:text-gold-300"
                >
                  The release
                </a>
              )}
            </li>
          );
        })}
      </ul>
      <p className="text-sm text-slate-400 mb-0 leading-relaxed">
        Amounts in Canadian dollars. Every closed round is on the{" "}
        <Link
          href="/closed-financings"
          className="text-gold-400 hover:underline"
        >
          closed financings
        </Link>{" "}
        page and in the{" "}
        <Link
          href="/reports/financings"
          className="text-gold-400 hover:underline"
        >
          weekly financing roundup
        </Link>
        ; the rounds still taking subscriptions are on{" "}
        <Link href="/open-financings" className="text-gold-400 hover:underline">
          open financings
        </Link>
        .
      </p>
    </section>
  );
}
