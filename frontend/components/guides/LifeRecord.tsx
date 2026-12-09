import Link from "next/link";
import { companyHref } from "@/lib/companyUrl";
import { fmtDate } from "@/lib/format";
import {
  RECORD_API_BASE,
  RECORD_REVALIDATE,
  cadAmount,
  cadMillions,
  cadPrice,
  listingNote,
  longDate,
  plural,
  wholePct,
  type RecordCompany,
} from "./recordFormat";

type LifeRound = {
  financing_id: number;
  company: RecordCompany;
  announced_date: string | null;
  closing_date: string | null;
  amount: number;
  kind: string | null;
  price: number | null;
  units: boolean;
  flow_through: boolean;
  release_url: string | null;
};

export type LifeSummary = {
  as_of: string;
  since: string;
  equity_rounds: number;
  life_rounds: number;
  life_share_pct: number | null;
  life_dollars: number;
  median_amount: number | null;
  largest_amount: number | null;
  with_units: number;
  with_flow_through: number;
  timed_rounds: number;
  days_to_close_median: number | null;
  closed_within_limit: number;
  close_limit_days: number;
  by_exchange: Record<string, number>;
  open_days: number;
  open_count: number;
  open: LifeRound[];
  recent: LifeRound[];
};

async function fetchSummary(): Promise<LifeSummary | null> {
  try {
    const r = await fetch(`${RECORD_API_BASE}/financing-stats/life/`, {
      next: { revalidate: RECORD_REVALIDATE },
    });
    if (!r.ok) return null;
    return (await r.json()) as LifeSummary;
  } catch {
    return null;
  }
}

/** "units at C$0.25", "flow-through shares at C$0.30", "shares". */
function sold(r: LifeRound): string {
  const what = `${r.kind?.startsWith("ft_") ? "flow-through " : ""}${
    r.kind?.includes("units") ? "units" : "shares"
  }`;
  return r.price !== null ? `${what} at ${cadPrice(r.price)}` : what;
}

function RoundRow({ r, open }: { r: LifeRound; open?: boolean }) {
  const extra =
    r.flow_through && !r.kind?.startsWith("ft_")
      ? ", with a flow-through class"
      : "";
  return (
    <li className="border-b border-slate-700/50 pb-3 last:border-b-0">
      <Link
        href={companyHref(r.company)}
        className="font-semibold text-gold-400 hover:underline"
      >
        {r.company.name}
      </Link>
      {listingNote(r.company)}
      {open
        ? `: announced ${r.announced_date ? fmtDate(r.announced_date) : ""}, `
        : `: closed ${r.closing_date ? fmtDate(r.closing_date) : ""}, `}
      {cadAmount(r.amount)}, {sold(r)}
      {extra}.{" "}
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
}

/**
 * The LIFE guide's "in the record" section: the LIFE rounds the financing
 * table holds for the 12 months to today, from `financing-stats/life/`
 * (backend core/life_stats.py). Rendered on the server, so the figures are
 * in the guide's HTML; nothing at all when the API does not answer.
 */
export default async function LifeRecord() {
  const s = await fetchSummary();
  if (!s || s.life_rounds === 0) return null;
  const others = s.life_rounds - s.with_units;
  return (
    <section id="in-the-record" className="mb-16">
      <h2 className="text-3xl font-bold text-gold-400 mb-4">
        LIFE offerings in the record: the last 12 months
      </h2>
      <p className="text-slate-300 mb-4 leading-relaxed">
        Every round below was recorded from the company&apos;s own releases. In
        the 12 months to {longDate(s.as_of)},{" "}
        {s.life_rounds.toLocaleString("en-US")} of the{" "}
        {s.equity_rounds.toLocaleString("en-US")} equity rounds closed on file
        are marked as sold in whole or in part under the exemption
        {s.life_share_pct !== null ? ` (${wholePct(s.life_share_pct)})` : ""}.
        The mark is set when a round is recorded and some rounds are still
        without it, so the count is a floor. Together the marked rounds raised{" "}
        {cadMillions(s.life_dollars)}
        {s.median_amount !== null && s.largest_amount !== null
          ? `; the median round was ${cadAmount(s.median_amount)} and the largest ${cadAmount(s.largest_amount)}`
          : ""}
        . Where a company sold a LIFE offering beside a concurrent private
        placement and announced them as one financing, the figure is the whole
        financing.
      </p>
      <p className="text-slate-300 mb-4 leading-relaxed">
        Of the {plural(s.life_rounds, "round")}, {s.with_units} sold units (a
        share with a warrant, or part of one, attached)
        {others > 0 ? ` and ${others} sold shares alone` : ""}
        {s.with_flow_through > 0
          ? `; ${s.with_flow_through} included a flow-through class`
          : ""}
        .
        {s.days_to_close_median !== null
          ? ` Of the ${s.timed_rounds} rounds on file with both an announcement and a closing day, the median closed ${Math.round(s.days_to_close_median)} days after it was announced, and ${s.closed_within_limit} closed within the ${s.close_limit_days} days the exemption allows from the announcement to the closing.`
          : ""}
      </p>
      {s.open.length > 0 && (
        <>
          <h3 className="text-xl font-bold text-slate-200 mb-2">
            LIFE offerings announced in the last {s.open_days} days and not yet
            closed on file
          </h3>
          <ul className="space-y-3 text-slate-300 mb-6 list-none pl-0">
            {s.open.map((r) => (
              <RoundRow key={r.financing_id} r={r} open />
            ))}
          </ul>
        </>
      )}
      <h3 className="text-xl font-bold text-slate-200 mb-2">
        The newest LIFE rounds closed on file
      </h3>
      <ul className="space-y-3 text-slate-300 mb-4 list-none pl-0">
        {s.recent.map((r) => (
          <RoundRow key={r.financing_id} r={r} />
        ))}
      </ul>
      <p className="text-sm text-slate-400 mb-0 leading-relaxed">
        Amounts in Canadian dollars. A row is a record of what a company
        announced, not an offer: the offering document and the company are the
        source for any round still open. Every round still taking subscriptions
        is on{" "}
        <Link href="/open-financings" className="text-gold-400 hover:underline">
          open financings
        </Link>
        , every closed round on{" "}
        <Link
          href="/closed-financings"
          className="text-gold-400 hover:underline"
        >
          closed financings
        </Link>
        , and the{" "}
        <Link
          href="/reports/financings"
          className="text-gold-400 hover:underline"
        >
          monthly financing report
        </Link>{" "}
        counts each month&apos;s LIFE rounds.
      </p>
    </section>
  );
}
