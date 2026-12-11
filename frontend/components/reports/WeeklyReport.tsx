"use client";

/**
 * The Friday weekly industry report, rendered from the JSON at
 * /api/reports/weekly/<date>/data/. Replaced the iframe of the print-styled
 * HTML on 2026-09-22.
 *
 * Every section renders only when its data exists, because the eighteen
 * weeks generated before the breadth / deal-terms / forward-calendar
 * sections were added carry only the original keys (unless
 * `manage.py refresh_weekly_report_sections` has been run on them).
 */

import Link from "next/link";
import ChipGroup, {
  PHONE_TARGET,
  type ChipClasses,
} from "@/components/ui/ChipGroup";
import { formatMoney } from "@/lib/insiders";
import { useMemo, useState } from "react";

/* The drill board's commodity filter, on the report's light paper. */
const DRILL_CHIP: ChipClasses = {
  base: `${PHONE_TARGET} rounded-full border px-2.5 py-1 text-xs font-medium md:min-h-0`,
  on: "border-gold-600 bg-gold-600 text-white",
  off: "border-slate-300 bg-white text-slate-700 hover:border-slate-400",
};

// ---------------------------------------------------------------------------
// types (loose on purpose: the snapshot is a frozen JSON document)
// ---------------------------------------------------------------------------

interface Summary {
  n: number;
  up: number;
  down: number;
  flat: number;
  pct_up: number | null;
  median: number | null;
}
interface Pick {
  company_id: number;
  name: string;
  ticker: string;
  slug: string;
  ret: number;
}
interface Cohort extends Summary {
  commodity: string;
  best: Pick;
  worst: Pick;
  metal: string | null;
  metal_wow: number | null;
}
interface Metal {
  metal: string;
  label: string;
  unit: string;
  end_price: number;
  start_price: number | null;
  wow_change_pct: number | null;
  trend_4w_pct: number;
  series?: { d: string; p: number }[];
}
interface Deal {
  financing_id: number;
  company_id: number;
  company_name: string;
  ticker: string;
  slug?: string;
  company_slug?: string;
  exchange?: string;
  financing_type: string;
  status: string;
  announced_date: string;
  amount_raised_usd: number;
  press_release_url?: string;
  primary_commodity: string;
  market_cap_usd?: number | null;
  price_per_share?: number | null;
  current_price?: number | null;
  discount_pct?: number | null;
  shares_issued?: number | null;
  shares_outstanding?: number | null;
  dilution_pct?: number | null;
  has_warrants?: boolean;
  warrant_strike?: number | null;
  warrant_expiry?: string | null;
  closing_date?: string | null;
}
interface Release {
  release_id: number;
  company_id: number;
  company_name: string;
  ticker: string;
  slug?: string;
  project_name?: string;
  title: string;
  release_type: string;
  release_date: string;
  url: string;
  summary?: string;
  commodity?: string;
  ret?: number | null;
  vol_multiple?: number | null;
}
interface Development {
  company_id: number;
  company_name: string;
  ticker: string;
  exchange?: string;
  slug?: string;
  primary_commodity: string;
  weekly_return_pct: number;
  sector_zscore: number | null;
  market_cap_usd: number | null;
  vol_multiple?: number | null;
  catalyst?: {
    kind: string;
    title?: string;
    release_type?: string;
    url?: string;
    date?: string;
  } | null;
}
interface Filing {
  company_id: number;
  company_name: string;
  ticker: string;
  slug?: string;
  fiscal_year: number | null;
  fiscal_quarter: number | null;
  period_end: string | null;
  // The statements and the MD&A for one period, as separate documents.
  filings: {
    financial_document_id: number;
    doc_kind: string;
    includes_mda: boolean;
    status: string;
    url: string;
  }[];
  cash: number | null;
  total_current_assets: number | null;
  total_current_liabilities: number | null;
  working_capital: number | null;
  currency: string | null;
  material_uncertainty: boolean | null;
}
interface InsiderMover {
  company_id: number;
  company_name: string;
  slug?: string | null;
  ticker?: string | null;
  exchange?: string | null;
  buy_count: number;
  sell_count: number;
  buy_value: number | null;
  sell_value: number | null;
  net_value: number | null;
  insiders: number;
}
interface InsiderCluster {
  company_id: number;
  company_name: string;
  slug?: string | null;
  ticker?: string | null;
  insiders: number;
  filings: number;
  value: number | null;
  first_date: string | null;
  last_date: string | null;
  names: string[];
}
interface InsiderPlacement {
  financing_id: number;
  company_id: number;
  company_name: string;
  slug?: string | null;
  ticker?: string | null;
  financing_type: string;
  announced_date: string | null;
  amount: number | null;
  insider_value: number | null;
  insiders: number;
  share_of_round: number | null;
}
const cad = (v: number | null | undefined) => formatMoney(v);
interface FilingDue {
  company_id: number;
  company_name: string;
  ticker: string;
  slug?: string;
  period_end: string | null;
  deadline: string;
  days_left: number;
  overdue: boolean;
  is_annual: boolean;
}
const kindLabel = (k: string) =>
  ({
    annual_fs: "Annual statements",
    interim_fs: "Interim statements",
    annual_mda: "Annual MD&A",
    interim_mda: "Interim MD&A",
    annual_report: "Annual report",
    aif: "AIF",
    other_financial: "Financial document",
  })[k] || label(k);

export interface IndexWeekMember {
  company_id: number;
  name: string;
  ticker?: string | null;
  slug?: string | null;
  ret_pct: number;
}

export interface IndexWeek {
  code: string;
  name: string;
  date: string;
  level: number;
  wow_change_pct: number | null;
  since_base_pct: number | null;
  members: number;
  small_sample: boolean;
  status: string;
  best: IndexWeekMember | null;
  worst: IndexWeekMember | null;
  added: string[];
  removed: string[];
  series: { d: string; p: number }[];
  live_from?: string | null;
  /** "1,000 on March 2, 2026", from the index's own base fields. */
  base_label?: string;
  /** Went live within a month of the week: the section introduces it. */
  is_new?: boolean;
  /** The members that added and took away the most index points over the
   *  week (since 2026-12-02; absent on older reports). */
  movers?: {
    up: {
      company_id: number;
      name: string;
      ticker: string | null;
      points: number;
    }[];
    down: {
      company_id: number;
      name: string;
      ticker: string | null;
      points: number;
    }[];
  } | null;
}

export interface WeeklyData {
  week_ending: string;
  window_start: string;
  window_end: string;
  generated_at?: string | null;
  // The API's own address for the PDF, built from the host that asked: not
  // for a link (lib/weeklyReportLinks.ts). `has_pdf` says whether one exists.
  pdf_url?: string | null;
  has_pdf?: boolean;
  executive_summary?: string;
  narrative?: {
    executive_summary?: string;
    development_glosses?: { rank: number; gloss: string }[];
    theme_note?: string | null;
    filings_note?: string | null;
  };
  coverage?: { companies: number; priced: number };
  breadth?: {
    summary: Summary;
    by_exchange: Record<string, Summary>;
    cohorts: Cohort[];
  };
  previous_week?: {
    week_ending: string;
    breadth?: Summary | null;
    cohort_medians?: Record<string, number | null>;
    financings?: { count: number; total_amount_usd: number };
    material_count?: number | null;
  };
  stock_movers?: Development[];
  top_developments?: Development[];
  metals?: Metal[];
  indexes?: IndexWeek[];
  gold_silver_ratio?: { now: number | null; prev: number | null };
  financings?: {
    count: number;
    total_amount_usd: number;
    pending_review_flag_count?: number;
    with_warrants?: number;
    avg_deal_usd?: number;
    prior4?: { count_weekly_avg: number; amount_weekly_avg: number };
    commodity_share?: {
      this_week: Record<string, number>;
      prior4: Record<string, number>;
    };
    by_type?: { type: string; count: number; amount_usd: number }[];
    items: Deal[];
  };
  technical_reports?: {
    document_id: number;
    company_id: number;
    company_name: string;
    ticker: string;
    project_name?: string;
    title: string;
    document_type: string;
    document_date: string;
    file_url?: string;
    economics?: Record<string, number | string | null> | null;
  }[];
  material_releases?: Release[];
  attention?: {
    company_id: number;
    company_name: string;
    ticker: string;
    slug?: string;
    pageviews: number;
    // GA4 engaged sessions; the rows' ranking since 2026-11-04 (absent before).
    engaged_sessions?: number;
    moved: boolean;
    had_news: boolean;
    ret: number | null;
  }[];
  // Countries left out of `attention` (since 2026-11-03); absent on reports
  // whose rows were counted without an exclusion.
  attention_excluded_countries?: string[];
  // "engaged_sessions" since 2026-11-04; absent on reports ranked by views.
  attention_ranked_by?: string;
  open_financings?: {
    items: {
      financing_id: number;
      company_id: number;
      company_name: string;
      ticker: string;
      slug?: string;
      financing_type: string;
      amount_usd: number | null;
      price_per_share: number | null;
      current_price: number | null;
      discount_pct: number | null;
      closing_date: string;
      has_warrants: boolean;
      warrant_strike: number | null;
    }[];
    stale_count: number;
  };
  warrant_radar?: {
    items: {
      financing_id: number;
      // One row per unit class since 2026-11-28 (a round with two classes
      // is two rows); reports stored before then have one per round.
      tranche_key?: string;
      company_id: number;
      company_name: string;
      ticker: string;
      slug?: string;
      expiry: string;
      strike: number | null;
      current_price: number | null;
      moneyness_pct: number | null;
      // Reports stored before 2026-11-28: one warrant per unit assumed.
      max_proceeds_usd?: number | null;
      // Since then: the class's own warrants per unit.
      est_proceeds?: number | null;
      warrants_per_unit?: number;
      ratio_on_file?: boolean;
      financing_type: string;
      announced_date: string;
    }[];
    outstanding_count: number;
  };
  reports_due?: {
    flag_id: number;
    company_id: number;
    company_name: string;
    ticker: string;
    slug?: string;
    release_title: string;
    release_date: string;
    release_url: string;
    report_type: string;
    project_name: string;
    expected_by: string;
    days_left: number;
    hunt_status: string;
  }[];
  insider_activity?: {
    window_start: string;
    window_end: string;
    buy_count: number;
    sell_count: number;
    buy_value: number;
    sell_value: number;
    net_value: number;
    companies_active: number;
    insiders_active: number;
    buyers: InsiderMover[];
    sellers: InsiderMover[];
    cluster_buys: InsiderCluster[];
    placements: InsiderPlacement[];
    // Rows held back because this page is public; the insider endpoints
    // gate the same lists behind Prospector.
    buyers_withheld?: number;
    sellers_withheld?: number;
    cluster_buys_withheld?: number;
    placements_withheld?: number;
    coverage: { companies_covered: number };
  };
  financial_filings?: {
    count: number;
    documents?: number;
    companies: number;
    by_kind: Record<string, number>;
    material_uncertainty_count: number;
    prior4_weekly_avg: number;
    items: Filing[];
    due: FilingDue[];
    due_total?: number;
    overdue_count: number;
    coverage: {
      companies_hunted: number;
      documents_catalogued: number;
      documents_processed: number;
    };
  };
  release_mix?: {
    this_week: Record<string, number>;
    prior4_weekly_avg: Record<string, number>;
    total: number;
    material: number;
    total_prior4_avg: number;
    material_prior4_avg: number;
  };
}

// ---------------------------------------------------------------------------
// formatting
// ---------------------------------------------------------------------------

const money = (v: number | null | undefined) =>
  v == null
    ? "—"
    : v >= 1e9
      ? `$${(v / 1e9).toFixed(2)}B`
      : v >= 1e6
        ? `$${(v / 1e6).toFixed(1)}M`
        : v >= 1e3
          ? `$${(v / 1e3).toFixed(0)}K`
          : `$${v}`;
const pct = (v: number | null | undefined, d = 1) =>
  v == null ? "—" : `${v > 0 ? "+" : ""}${Number(v).toFixed(d)}%`;
const tone = (v: number | null | undefined) =>
  v == null
    ? "text-slate-500"
    : v > 0
      ? "text-emerald-700"
      : v < 0
        ? "text-red-700"
        : "text-slate-500";
const fmtDate = (iso: string | null | undefined) =>
  iso
    ? new Date(`${iso}T12:00:00Z`).toLocaleDateString("en-US", {
        month: "short",
        day: "numeric",
        timeZone: "UTC",
      })
    : "—";
const label = (s: string | null | undefined) =>
  (s || "").replace(/_/g, " ").replace(/\b\w/g, (m) => m.toUpperCase());
const commodityLabel = (c: string | null | undefined) =>
  (
    ({
      pgm: "PGM",
      ree: "Rare earths",
      rare_earths: "Rare earths",
      other: "Other",
      "": "Unassigned",
    }) as Record<string, string>
  )[c || ""] ?? label(c);
const companyHref = (id: number, slug?: string | null) =>
  `/companies/${id}-${slug || "company"}`;

// The AI-written paragraphs name companies and tickers as plain text. Every
// company the snapshot carries is indexed by name (and by name without its
// corporate suffix) and by ticker, then matched whole-word, longest first.
// Tickers match upper-case only so a ticker never links an ordinary word.
interface CompanyRef {
  id: number;
  slug?: string | null;
  name: string;
  ticker?: string | null;
}
const CORP_SUFFIX =
  /[\s,]+(corp(oration)?|inc|incorporated|ltd|limited|plc|co)\.?$/i;
const escapeRe = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

function buildCompanyLinker(refs: CompanyRef[]) {
  const byKey = new Map<string, CompanyRef>();
  for (const r of refs) {
    if (!r.id || !r.name) continue;
    const base = r.name.replace(CORP_SUFFIX, "").trim();
    for (const k of [r.name, base]) {
      if (k.length >= 3 && !byKey.has(k)) byKey.set(k, r);
    }
    if (r.ticker && r.ticker.length >= 2 && !byKey.has(r.ticker)) {
      byKey.set(r.ticker, r);
    }
  }
  if (byKey.size === 0) return (text: string): React.ReactNode => text;
  const keys = [...byKey.keys()].sort((a, c) => c.length - a.length);
  // A leading group rather than a lookbehind, which older Safari rejects at
  // parse time (that would take the whole page down, not just the links).
  const re = new RegExp(`(^|\\W)(${keys.map(escapeRe).join("|")})(?!\\w)`, "g");
  return (text: string): React.ReactNode => {
    const out: React.ReactNode[] = [];
    let last = 0;
    for (const m of text.matchAll(re)) {
      const ref = byKey.get(m[2]);
      if (!ref) continue;
      const at = (m.index ?? 0) + m[1].length;
      if (at > last) out.push(text.slice(last, at));
      out.push(
        <Link
          key={`${at}-${ref.id}`}
          href={companyHref(ref.id, ref.slug)}
          className="font-semibold text-slate-900 hover:text-gold-700 hover:underline"
        >
          {m[2]}
        </Link>,
      );
      last = at + m[2].length;
    }
    if (last === 0) return text;
    if (last < text.length) out.push(text.slice(last));
    return out;
  };
}

function Co({
  id,
  slug,
  name,
}: {
  id: number;
  slug?: string | null;
  name: string;
}) {
  return (
    <Link
      href={companyHref(id, slug)}
      className="font-semibold text-slate-900 hover:text-gold-700 hover:underline"
    >
      {name}
    </Link>
  );
}
function Ticker({ t }: { t?: string | null }) {
  return t ? (
    <span className="ml-1 text-xs font-semibold tracking-wide text-slate-500">
      {t}
    </span>
  ) : null;
}
function Pill({
  children,
  kind = "",
}: {
  children: React.ReactNode;
  kind?: "" | "pos" | "neg" | "warn" | "accent";
}) {
  const cls = {
    "": "bg-slate-100 text-slate-700",
    pos: "bg-emerald-50 text-emerald-700",
    neg: "bg-red-50 text-red-700",
    warn: "bg-amber-50 text-amber-800",
    accent: "bg-gold-50 text-gold-800",
  }[kind];
  return (
    <span
      className={`inline-block whitespace-nowrap rounded-full px-2 py-px text-[11px] font-semibold ${cls}`}
    >
      {children}
    </span>
  );
}
function SectionHead({
  title,
  sub,
  isNew,
}: {
  title: string;
  sub?: string;
  isNew?: boolean;
}) {
  return (
    <div className="mb-3 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 border-b border-slate-300 pb-2">
      <h2 className="font-display text-2xl font-semibold text-slate-900">
        {title} {isNew && <Pill kind="accent">new</Pill>}
      </h2>
      {sub && <div className="text-sm text-slate-500">{sub}</div>}
    </div>
  );
}
function Card({
  children,
  className = "",
}: {
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <div
      className={`rounded-lg border border-slate-200 bg-white p-4 shadow-sm ${className}`}
    >
      {children}
    </div>
  );
}

function Sparkline({ series }: { series?: { d: string; p: number }[] }) {
  if (!series || series.length < 2)
    return <span className="text-xs text-slate-400">no history</span>;
  const ps = series.map((s) => s.p);
  const min = Math.min(...ps),
    max = Math.max(...ps),
    span = max - min || 1;
  const W = 96,
    H = 26;
  const pts = ps.map((p, i) => [
    (i / (ps.length - 1)) * W,
    H - ((p - min) / span) * (H - 4) - 2,
  ]);
  const d = pts
    .map((p, i) => `${i ? "L" : "M"}${p[0].toFixed(1)} ${p[1].toFixed(1)}`)
    .join(" ");
  const last = pts[pts.length - 1];
  const up = ps[ps.length - 1] >= ps[0];
  return (
    <svg
      viewBox={`0 0 ${W} ${H}`}
      className="block h-7 w-24 overflow-visible"
      aria-hidden="true"
    >
      <path d={`${d} L${W} ${H} L0 ${H} Z`} fill="#fef3c7" />
      <path d={d} fill="none" stroke="#b8860b" strokeWidth="1.5" />
      <circle
        cx={last[0].toFixed(1)}
        cy={last[1].toFixed(1)}
        r="2.5"
        fill={up ? "#047857" : "#b91c1c"}
      />
    </svg>
  );
}

// ---------------------------------------------------------------------------
// component
// ---------------------------------------------------------------------------

// Module scope, not inside the render body: a component created per render
// gets a new identity each time and React remounts every instance on each
// state change (every header cell, every release row).
function Th({
  k,
  children,
  right,
  sortKey,
  sortAsc,
  onSort,
}: {
  k?: keyof Deal;
  children: React.ReactNode;
  right?: boolean;
  sortKey: keyof Deal;
  sortAsc: boolean;
  onSort: (k: keyof Deal) => void;
}) {
  return (
    <th
      onClick={k ? () => onSort(k) : undefined}
      className={`whitespace-nowrap px-2 py-2 text-[11px] font-semibold uppercase tracking-wider text-slate-500 ${right ? "text-right" : "text-left"} ${k ? "cursor-pointer select-none hover:text-gold-700" : ""}`}
    >
      {children}
      {k && sortKey === k ? (sortAsc ? " ▴" : " ▾") : ""}
    </th>
  );
}

function ReleaseRow({ r }: { r: Release }) {
  return (
    <div className="grid grid-cols-[1fr_64px] gap-x-3 gap-y-1 border-t border-slate-200 py-2 first:border-t-0">
      <div>
        <Co id={r.company_id} slug={r.slug} name={r.company_name} />
        <Ticker t={r.ticker} />
        {r.project_name && (
          <span className="ml-1 text-xs text-slate-500">
            · {r.project_name}
          </span>
        )}
        <div>
          <a
            href={r.url}
            target="_blank"
            rel="noopener noreferrer"
            className="text-sm font-medium text-gold-800 hover:underline"
          >
            {r.title}
          </a>
        </div>
      </div>
      <div className={`text-right font-semibold ${tone(r.ret)}`}>
        {pct(r.ret)}
      </div>
      {r.summary && (
        <p className="col-span-2 max-w-[80ch] text-sm text-slate-600">
          {r.summary}
        </p>
      )}
      <div className="col-span-2 flex flex-wrap items-center gap-2 text-xs text-slate-500">
        <span>{fmtDate(r.release_date)}</span>
        {r.commodity && <Pill>{commodityLabel(r.commodity)}</Pill>}
        {r.vol_multiple != null && r.vol_multiple >= 2 && (
          <Pill kind="warn">{r.vol_multiple}× volume</Pill>
        )}
      </div>
    </div>
  );
}

export default function WeeklyReport({ data }: { data: WeeklyData }) {
  const b = data.breadth?.summary;
  const bp = data.previous_week?.breadth;
  const f = data.financings;
  const fp = data.previous_week?.financings;
  const mix = data.release_mix;
  const metals = data.metals || [];
  const gold = metals.find((m) => m.metal === "XAU");
  const silver = metals.find((m) => m.metal === "XAG");
  const narrative = data.narrative || {};
  const mats = useMemo(
    () => data.material_releases || [],
    [data.material_releases],
  );
  const drills = useMemo(
    () => mats.filter((r) => r.release_type === "drill_results"),
    [mats],
  );
  const drillCounts = useMemo(() => {
    const c: Record<string, number> = {};
    drills.forEach((r) => {
      const k = r.commodity || "other";
      c[k] = (c[k] || 0) + 1;
    });
    return Object.entries(c).sort((x, y) => y[1] - x[1]);
  }, [drills]);
  const linkText = useMemo(() => {
    const refs: CompanyRef[] = [];
    const add = (
      rows:
        | {
            company_id: number;
            company_name: string;
            ticker?: string | null;
            slug?: string | null;
          }[]
        | undefined,
    ) =>
      (rows || []).forEach((r) =>
        refs.push({
          id: r.company_id,
          slug: r.slug,
          name: r.company_name,
          ticker: r.ticker,
        }),
      );
    add(data.top_developments);
    add(data.stock_movers);
    add(data.financings?.items);
    add(data.technical_reports);
    add(data.material_releases);
    add(data.attention);
    add(data.open_financings?.items);
    add(data.warrant_radar?.items);
    add(data.reports_due);
    add(data.financial_filings?.items);
    add(data.financial_filings?.due);
    add(data.insider_activity?.buyers);
    add(data.insider_activity?.sellers);
    add(data.insider_activity?.cluster_buys);
    add(data.insider_activity?.placements);
    (data.breadth?.cohorts || []).forEach((c) =>
      [c.best, c.worst].forEach((p) =>
        refs.push({
          id: p.company_id,
          slug: p.slug,
          name: p.name,
          ticker: p.ticker,
        }),
      ),
    );
    return buildCompanyLinker(refs);
  }, [data]);
  const [drillFilter, setDrillFilter] = useState<string | null>(null);
  const [dueAll, setDueAll] = useState(false);
  const [sortKey, setSortKey] = useState<keyof Deal>("amount_raised_usd");
  const [sortAsc, setSortAsc] = useState(false);
  const [openDeal, setOpenDeal] = useState<number | null>(null);

  const deals = useMemo(() => {
    const items = [...(f?.items || [])];
    items.sort((a, c) => {
      const x = a[sortKey] as number | string | null | undefined,
        y = c[sortKey] as number | string | null | undefined;
      if (x == null) return 1;
      if (y == null) return -1;
      return (x < y ? -1 : x > y ? 1 : 0) * (sortAsc ? 1 : -1);
    });
    return items;
  }, [f, sortKey, sortAsc]);
  const hasDealTerms = (f?.items || []).some((i) => i.price_per_share != null);
  const dueList = data.reports_due || [];
  const dueSoon = dueList.filter((r) => r.days_left <= 14).length;
  const drillNow = mix?.this_week?.drill_results ?? drills.length;
  const drillPrior = mix?.prior4_weekly_avg?.drill_results;
  const glossByRank = Object.fromEntries(
    (narrative.development_glosses || []).map((g) => [g.rank, g.gloss]),
  );
  const cohorts = (data.breadth?.cohorts || []).filter(
    (c) => c.commodity !== "other",
  );
  const maxAbs = Math.max(8, ...cohorts.map((c) => Math.abs(c.median || 0)));
  const share = f?.commodity_share;
  const shareKeys = share
    ? [
        ...new Set([
          ...Object.keys(share.this_week),
          ...Object.keys(share.prior4),
        ]),
      ].slice(0, 7)
    : [];
  const withDisc = (f?.items || []).filter((i) => i.discount_pct != null);
  const withDil = (f?.items || []).filter((i) => i.dilution_pct != null);
  const med = (arr: number[]) => {
    if (!arr.length) return null;
    const s = [...arr].sort((a, c) => a - c);
    const m = Math.floor(s.length / 2);
    return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
  };
  const closing = data.open_financings?.items || [];
  const ff = data.financial_filings;
  const ia = data.insider_activity;
  const radar = data.warrant_radar;
  // Per-class rows since 2026-11-28; a report stored before reads as it was.
  const radarPerClass = !!radar?.items.some((w) => w.tranche_key != null);
  const radarAssumed = !!radar?.items.some((w) => w.ratio_on_file === false);
  const corp = mats.filter(
    (r) => r.release_type === "acquisition" || r.release_type === "management",
  );
  const resources = mats.filter(
    (r) =>
      r.release_type === "resource_update" ||
      r.release_type === "study_results",
  );
  const attention = (data.attention || []).slice(0, 10);
  const attentionExcluded = data.attention_excluded_countries || [];
  const attentionByEngaged = data.attention_ranked_by === "engaged_sessions";
  const mixOrder = [
    "drill_results",
    "financing",
    "resource_update",
    "study_results",
    "acquisition",
    "management",
    "corporate",
    "other",
  ];

  const sortBy = (k: keyof Deal) => {
    if (sortKey === k) setSortAsc(!sortAsc);
    else {
      setSortKey(k);
      setSortAsc(k === "company_name" || k === "closing_date");
    }
  };
  const thProps = { sortKey, sortAsc, onSort: sortBy };
  const largest = (f?.items || []).reduce<Deal | null>(
    (best, i) =>
      best == null || i.amount_raised_usd > best.amount_raised_usd ? i : best,
    null,
  );

  return (
    <div className="text-sm text-slate-800 [font-variant-numeric:tabular-nums]">
      {/* section nav */}
      <nav
        aria-label="Sections"
        className="sticky top-0 z-10 -mx-4 mb-4 overflow-x-auto border-b border-slate-200 bg-slate-50/95 px-4 backdrop-blur"
      >
        <ul className="flex gap-1 whitespace-nowrap py-1 md:py-2">
          {[
            ["summary", "Summary"],
            ["developments", "Developments"],
            ["market", "Market"],
            ["capital", "Capital"],
            // A report from before the filings section, or a week with none,
            // has no such section: its nav link went nowhere (found on
            // /reports/weekly/2026-05-22 on 2026-12-09).
            ...(ff && (ff.items.length > 0 || ff.due.length > 0)
              ? [["filings", "Filings"]]
              : []),
            ["insiders", "Insiders"],
            ["drilling", "Drilling"],
            ["ahead", "Week ahead"],
            ["corporate", "Corporate"],
            ["themes", "Themes"],
          ]
            .concat(
              (data.indexes?.length ?? 0) > 0
                ? [["indexes", "JMI indexes"]]
                : [],
            )
            .map(([id, t]) => (
              <li key={id}>
                <a
                  href={`#${id}`}
                  className="inline-flex min-h-11 items-center rounded-md px-2.5 py-1 text-[13px] text-slate-600 hover:bg-slate-100 md:min-h-0"
                >
                  {t}
                </a>
              </li>
            ))}
        </ul>
      </nav>

      {/* KPI strip. A week with no closes at both ends (holiday, dead
          price fetch) has n = 0 and null percentages; skip it rather than
          print "null% up". */}
      {b && b.n > 0 && (
        <div className="mb-8 grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-slate-200 bg-slate-200 sm:grid-cols-3 lg:grid-cols-6">
          {[
            [
              "Breadth",
              `${b.pct_up}% up`,
              `${b.up} up · ${b.down} down · ${b.flat} flat${bp && bp.pct_up != null ? ` · last week ${bp.pct_up}% up` : ""}`,
              "",
            ],
            [
              "Median move",
              pct(b.median),
              bp ? `last week ${pct(bp.median)}` : "",
              tone(b.median),
            ],
            [
              "Financed",
              money(f?.total_amount_usd),
              `${f?.count ?? 0} deals${fp ? ` · last week ${money(fp.total_amount_usd)}` : ""}${f?.prior4 ? ` · 4-wk avg ${money(f.prior4.amount_weekly_avg)}` : ""}`,
              "",
            ],
            [
              "Drill releases",
              String(drillNow),
              `${drillPrior != null ? `4-wk avg ${drillPrior}/wk · ` : ""}${mix ? `${mix.material} material of ${mix.total}` : `${mats.length} material`}`,
              "",
            ],
            [
              "Gold",
              gold ? `$${gold.end_price.toLocaleString("en-US")}` : "—",
              gold
                ? `${pct(gold.wow_change_pct, 2)} wk${silver ? ` · silver ${pct(silver.wow_change_pct, 2)}` : ""}`
                : "",
              tone(gold?.wow_change_pct),
            ],
            [
              "Reports due",
              String(dueSoon),
              `within 14 days · ${dueList.length} in pipeline · ${(data.technical_reports || []).length} filed this week`,
              "",
            ],
          ].map(([k, v, d, cls]) => (
            <div key={k} className="bg-white px-4 py-3">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                {k}
              </div>
              <div
                className={`font-display mt-1 text-2xl font-semibold leading-tight ${cls}`}
              >
                {v}
              </div>
              <div className="mt-1 text-xs text-slate-600">{d}</div>
            </div>
          ))}
        </div>
      )}

      {/* summary */}
      <section id="summary" className="scroll-mt-14">
        <div className="max-w-[72ch] rounded-r-lg border border-l-4 border-slate-200 border-l-gold-600 bg-white p-5 shadow-sm">
          <p className="font-display text-lg leading-relaxed text-slate-900">
            {linkText(
              narrative.executive_summary || data.executive_summary || "",
            )}
          </p>
          {b && bp && f && fp && (
            <p className="mt-3 text-sm text-slate-600">
              <strong>What changed:</strong> breadth {b.pct_up}% up vs{" "}
              {bp.pct_up}% last week; median {pct(b.median)} vs {pct(bp.median)}
              ; {f.count} deals for {money(f.total_amount_usd)} vs {fp.count}{" "}
              for {money(fp.total_amount_usd)}
              {data.previous_week?.material_count != null
                ? `; ${mats.length} material releases vs ${data.previous_week.material_count}`
                : ""}
              .
            </p>
          )}
        </div>
      </section>

      {/* developments */}
      {(data.top_developments || []).length > 0 && (
        <section id="developments" className="mt-9 scroll-mt-14">
          <SectionHead
            title="Top developments"
            sub="Composite of move, volume, catalyst weight and size · z-score against the commodity cohort"
          />
          {data.top_developments!.map((d, i) => {
            const c = d.catalyst;
            const kind =
              c?.kind === "release"
                ? label(c.release_type)
                : c?.kind === "financing"
                  ? "Financing"
                  : c?.kind === "technical_report"
                    ? "Technical report"
                    : "No material release";
            return (
              <div
                key={d.company_id}
                className="grid grid-cols-[30px_1fr_auto] items-start gap-x-3 gap-y-1.5 border-t border-slate-200 py-3 first:border-t-0"
              >
                <div className="font-display text-xl text-gold-700">
                  {i + 1}
                </div>
                <div>
                  <span className="text-[15px]">
                    <Co id={d.company_id} slug={d.slug} name={d.company_name} />
                  </span>
                  <Ticker t={d.ticker} />
                  <span className="ml-1 text-xs text-slate-500">
                    · {commodityLabel(d.primary_commodity)} · mkt cap{" "}
                    {money(d.market_cap_usd)}
                  </span>
                </div>
                <div
                  className={`font-display text-right text-xl font-semibold ${tone(d.weekly_return_pct)}`}
                >
                  {pct(d.weekly_return_pct)}
                </div>
                <div className="col-start-2 col-end-4 flex flex-wrap gap-1.5">
                  <Pill kind={c ? "accent" : ""}>{kind}</Pill>
                  {d.vol_multiple != null && (
                    <Pill kind={d.vol_multiple >= 2 ? "warn" : ""}>
                      {d.vol_multiple}× 20-day volume
                    </Pill>
                  )}
                  {d.sector_zscore != null && (
                    <Pill>
                      z {d.sector_zscore > 0 ? "+" : ""}
                      {d.sector_zscore} vs {commodityLabel(d.primary_commodity)}
                    </Pill>
                  )}
                </div>
                <p className="col-start-2 col-end-4 max-w-[70ch] text-slate-600">
                  {linkText(glossByRank[i + 1] || c?.title || "")}
                  {c?.url && (
                    <>
                      {" "}
                      <a
                        href={c.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="text-gold-800 hover:underline"
                      >
                        Release ↗
                      </a>
                    </>
                  )}
                </p>
              </div>
            );
          })}
        </section>
      )}

      {/* market */}
      <section
        id="market"
        className="mt-9 grid scroll-mt-14 grid-cols-1 gap-7 lg:grid-cols-[1.15fr_1fr]"
      >
        {cohorts.length > 0 && (
          <div>
            <SectionHead
              title="Sector cohorts"
              isNew
              sub={`${data.coverage?.priced ?? b?.n} companies grouped by flagship-project commodity · cohorts of 5 or more`}
            />
            <div className="overflow-x-auto">
              <table className="w-full border-collapse">
                <thead>
                  <tr>
                    {[
                      "Cohort",
                      "n",
                      "Median move",
                      "Median",
                      "% up",
                      "Metal wk",
                      "Best · worst",
                    ].map((h, i) => (
                      <th
                        key={h}
                        className={`px-2 py-2 text-[11px] font-semibold uppercase tracking-wider text-slate-500 ${[1, 3, 4, 5].includes(i) ? "text-right" : "text-left"}`}
                      >
                        {h}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {cohorts.map((c) => {
                    const w = (Math.abs(c.median || 0) / maxAbs) * 50;
                    const left = (c.median || 0) >= 0 ? 50 : 50 - w;
                    const prev =
                      data.previous_week?.cohort_medians?.[c.commodity];
                    return (
                      <tr
                        key={c.commodity}
                        className="border-b border-slate-200"
                      >
                        <td className="px-2 py-2">
                          <strong>{commodityLabel(c.commodity)}</strong>
                          {prev != null && (
                            <div className="text-xs text-slate-500">
                              last wk {pct(prev)}
                            </div>
                          )}
                        </td>
                        <td className="px-2 py-2 text-right">{c.n}</td>
                        <td className="min-w-[140px] px-2 py-2">
                          <div className="relative h-2.5 rounded bg-slate-100">
                            <div className="absolute -top-0.5 -bottom-0.5 left-1/2 w-px bg-slate-300" />
                            <div
                              className={`absolute top-0 h-full rounded ${(c.median || 0) >= 0 ? "bg-emerald-600" : "bg-red-600"}`}
                              style={{ left: `${left}%`, width: `${w}%` }}
                            />
                          </div>
                        </td>
                        <td
                          className={`px-2 py-2 text-right font-semibold ${tone(c.median)}`}
                        >
                          {pct(c.median)}
                        </td>
                        <td className="px-2 py-2 text-right">{c.pct_up}%</td>
                        <td
                          className={`px-2 py-2 text-right ${tone(c.metal_wow)}`}
                        >
                          {c.metal_wow == null ? (
                            <span className="text-slate-400">no quote</span>
                          ) : (
                            pct(c.metal_wow, 2)
                          )}
                        </td>
                        <td className="px-2 py-2 text-xs">
                          <span className="text-emerald-700">
                            <Link
                              href={companyHref(c.best.company_id, c.best.slug)}
                              title={c.best.name}
                              className="hover:underline"
                            >
                              {c.best.ticker}
                            </Link>{" "}
                            {pct(c.best.ret)}
                          </span>{" "}
                          ·{" "}
                          <span className="text-red-700">
                            <Link
                              href={companyHref(
                                c.worst.company_id,
                                c.worst.slug,
                              )}
                              title={c.worst.name}
                              className="hover:underline"
                            >
                              {c.worst.ticker}
                            </Link>{" "}
                            {pct(c.worst.ret)}
                          </span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            {data.breadth?.by_exchange && (
              <p className="mt-2 text-xs text-slate-500">
                By exchange:{" "}
                {Object.entries(data.breadth.by_exchange)
                  .map(
                    ([k, v]) =>
                      `${k.toUpperCase()} ${v.pct_up}% up, median ${pct(v.median)} (n=${v.n})`,
                  )
                  .join(" · ")}
              </p>
            )}
          </div>
        )}
        {/* Below 400px the metal and index rows drop their sparkline
            column: at 320px its 96px left the metal's name 30px, and the
            name's longest word widened the row past the screen (2026-12-11). */}
        {metals.length > 0 && (
          <div>
            <SectionHead title="Metals" sub="Week-over-week · 4-week trend" />
            {metals.map((m) => (
              <div
                key={m.metal}
                className="grid grid-cols-[1fr_70px_62px] items-center gap-2.5 border-t border-slate-200 py-2 first:border-t-0 min-[400px]:grid-cols-[1fr_96px_70px_62px]"
              >
                <div className="font-semibold">
                  {(
                    {
                      CO: "Cobalt hydroxide",
                      LI: "Lithium carbonate",
                      REE: "Neodymium (REE)",
                      NI: "Nickel",
                    } as Record<string, string>
                  )[m.metal] || m.label}{" "}
                  <span className="text-xs font-normal text-slate-500">
                    $
                    {m.end_price.toLocaleString("en-US", {
                      maximumFractionDigits: 2,
                    })}
                    /{m.unit}
                  </span>
                </div>
                <div title="Last 22 trading days" className="hidden min-[400px]:block">
                  <Sparkline series={m.series} />
                </div>
                <div
                  className={`text-right font-semibold ${tone(m.wow_change_pct)}`}
                >
                  {pct(m.wow_change_pct, 2)}
                </div>
                <div className="text-right text-xs text-slate-500">
                  {pct(m.trend_4w_pct)} 4w
                </div>
              </div>
            ))}
            {data.gold_silver_ratio?.now && (
              <div className="mt-3 rounded-md bg-slate-100 px-3 py-2 text-[13px]">
                <strong>Gold : silver</strong> {data.gold_silver_ratio.now}
                {data.gold_silver_ratio.prev && (
                  <span className="text-slate-500">
                    {" "}
                    (last week {data.gold_silver_ratio.prev})
                  </span>
                )}
              </div>
            )}
          </div>
        )}
      </section>

      {/* JMI indexes */}
      {(data.indexes?.length ?? 0) > 0 && (
        <section id="indexes" className="mt-9 scroll-mt-14">
          <SectionHead
            title="JMI indexes"
            sub={`Market-cap weighted, ${
              (
                data.indexes!.find((ix) => ix.code === "jmi") ??
                data.indexes![0]
              ).base_label ?? "1,000 on March 2, 2026"
            } · week change · best and worst member`}
            isNew={data.indexes!.some((ix) => ix.is_new)}
          />
          {data.indexes!.some((ix) => ix.is_new) && (
            <p className="font-display mb-3 max-w-[80ch] text-base text-slate-800">
              New this month: the JMI indexes are price indexes of Canadian
              junior miners on the TSX, TSX-V and CSE, one for the whole
              universe and one per commodity, built from the platform&apos;s own
              closes and set to{" "}
              {(
                data.indexes!.find((ix) => ix.code === "jmi") ??
                data.indexes![0]
              ).base_label ?? "1,000 on March 2, 2026"}
              . Membership is reviewed each quarter; a company&apos;s profile
              now shows its return against its own index.{" "}
              <Link href="/indexes" className="text-gold-700 hover:underline">
                Levels, members and changes
              </Link>
              .
            </p>
          )}
          <div className="rounded-lg border border-slate-200 bg-white">
            {data.indexes!.map((ix) => (
              <div
                key={ix.code}
                className="grid grid-cols-[1fr_80px_70px] items-center gap-2.5 border-t border-slate-200 px-3 py-2 first:border-t-0 min-[400px]:grid-cols-[1fr_96px_80px_70px] sm:grid-cols-[1fr_96px_80px_70px_1.4fr]"
              >
                <div>
                  <Link
                    href={`/indexes/${ix.code}`}
                    className="font-semibold text-slate-900 hover:text-gold-700 hover:underline"
                  >
                    {ix.name}
                  </Link>
                  <span className="ml-2 text-xs text-slate-500">
                    {ix.members} members
                    {ix.small_sample ? " · equal-weighted" : ""}
                  </span>
                </div>
                <div title="Last 22 trading days" className="hidden min-[400px]:block">
                  <Sparkline series={ix.series} />
                </div>
                <div className="text-right font-semibold tabular-nums">
                  {ix.level.toLocaleString("en-US", {
                    maximumFractionDigits: 1,
                  })}
                </div>
                <div
                  className={`text-right font-semibold ${tone(ix.wow_change_pct)}`}
                >
                  {pct(ix.wow_change_pct, 2)}
                </div>
                <div className="col-span-3 text-xs text-slate-600 min-[400px]:col-span-4 sm:col-span-1">
                  {ix.best && (
                    <>
                      <span className="text-green-700">
                        {pct(ix.best.ret_pct)}
                      </span>{" "}
                      <Co
                        id={ix.best.company_id}
                        slug={ix.best.slug}
                        name={ix.best.name}
                      />
                    </>
                  )}
                  {ix.best && ix.worst && " · "}
                  {ix.worst && (
                    <>
                      <span className="text-red-700">
                        {pct(ix.worst.ret_pct)}
                      </span>{" "}
                      <Co
                        id={ix.worst.company_id}
                        slug={ix.worst.slug}
                        name={ix.worst.name}
                      />
                    </>
                  )}
                  {ix.movers &&
                    (ix.movers.up.length > 0 || ix.movers.down.length > 0) && (
                      <div className="mt-0.5 text-slate-500">
                        Moved by:{" "}
                        {[...ix.movers.up, ...ix.movers.down]
                          .map(
                            (m) =>
                              `${m.ticker || m.name} ${m.points > 0 ? "+" : "−"}${Math.abs(m.points).toFixed(1)}`,
                          )
                          .join(", ")}{" "}
                        pts
                      </div>
                    )}
                  {(ix.added.length > 0 || ix.removed.length > 0) && (
                    <div className="mt-0.5 text-slate-500">
                      {ix.added.length > 0 && `Added: ${ix.added.join(", ")}`}
                      {ix.added.length > 0 && ix.removed.length > 0 && " · "}
                      {ix.removed.length > 0 &&
                        `Removed: ${ix.removed.join(", ")}`}
                    </div>
                  )}
                </div>
              </div>
            ))}
          </div>
          <p className="mt-2 text-xs text-slate-500">
            Price indexes in Canadian dollars from the platform&apos;s own
            closes;{" "}
            <Link
              href="/indexes/methodology"
              className="text-gold-700 hover:underline"
            >
              how they are built
            </Link>
            .
          </p>
        </section>
      )}

      {/* capital */}
      {f && (
        <section id="capital" className="mt-9 scroll-mt-14">
          <SectionHead
            title="Capital markets"
            sub={`${f.count} financings announced · ${money(f.total_amount_usd)}${f.avg_deal_usd ? ` · average ${money(f.avg_deal_usd)}` : ""}${f.with_warrants != null ? ` · ${f.with_warrants} of ${f.count} carry warrants` : ""}`}
          />
          <div className="grid grid-cols-1 gap-7 lg:grid-cols-[1.15fr_1fr]">
            <div>
              {(f.by_type || []).length > 0 && (
                <>
                  <h3 className="mb-2 font-semibold">By type</h3>
                  {[...f.by_type!]
                    .sort((a, c) => c.amount_usd - a.amount_usd)
                    .map((t, _, arr) => (
                      <div
                        key={t.type}
                        className="grid grid-cols-[110px_1fr_110px] items-center gap-2.5 py-1 text-[13px]"
                      >
                        <span>{label(t.type)}</span>
                        <div className="h-3 overflow-hidden rounded bg-slate-100">
                          <div
                            className="h-full rounded bg-gold-600"
                            style={{
                              width: `${(t.amount_usd / arr[0].amount_usd) * 100}%`,
                            }}
                          />
                        </div>
                        <span className="text-right">
                          {money(t.amount_usd)}{" "}
                          <span className="text-slate-500">· {t.count}</span>
                        </span>
                      </div>
                    ))}
                </>
              )}
              {share && (
                <>
                  <h3 className="mb-2 mt-4 font-semibold">
                    By commodity, share of dollars{" "}
                    <Pill kind="accent">new</Pill>
                  </h3>
                  {shareKeys.map((k) => (
                    <div
                      key={k}
                      className="grid grid-cols-[110px_1fr_110px] items-center gap-2.5 py-1 text-[13px]"
                    >
                      <span>{commodityLabel(k)}</span>
                      <div>
                        <div className="h-3 overflow-hidden rounded bg-slate-100">
                          <div
                            className="h-full rounded bg-gold-600"
                            style={{ width: `${share.this_week[k] || 0}%` }}
                          />
                        </div>
                        <div className="mt-0.5 h-1.5 overflow-hidden rounded bg-slate-100">
                          <div
                            className="h-full rounded bg-slate-300"
                            style={{ width: `${share.prior4[k] || 0}%` }}
                          />
                        </div>
                      </div>
                      <span className="text-right">
                        {(share.this_week[k] || 0).toFixed(0)}%{" "}
                        <span className="text-slate-500">
                          · {(share.prior4[k] || 0).toFixed(0)}%
                        </span>
                      </span>
                    </div>
                  ))}
                  <p className="mt-1.5 text-xs text-slate-500">
                    Solid: this week. Grey: prior four weeks.
                  </p>
                </>
              )}
            </div>
            {hasDealTerms && (
              <Card>
                <h3 className="font-semibold">
                  Deal terms <Pill kind="accent">new</Pill>
                </h3>
                <p className="mb-2 mt-0.5 text-xs text-slate-500">
                  Price against the stock&apos;s current price and shares issued
                  against shares outstanding, from the financing record.
                </p>
                <div className="grid grid-cols-2 gap-2">
                  {[
                    [
                      "Median price vs market",
                      pct(med(withDisc.map((i) => i.discount_pct as number))),
                      `${withDisc.filter((i) => (i.discount_pct as number) < 0).length} of ${withDisc.length} priced below market`,
                    ],
                    [
                      "Median dilution",
                      pct(med(withDil.map((i) => i.dilution_pct as number))),
                      "shares issued ÷ outstanding",
                    ],
                    [
                      "Warrant coverage",
                      `${f.with_warrants ?? 0}/${f.count}`,
                      "deals with a warrant tranche",
                    ],
                    [
                      "Largest",
                      money(largest?.amount_raised_usd),
                      largest && f.total_amount_usd
                        ? `${largest.ticker} · ${((largest.amount_raised_usd / f.total_amount_usd) * 100).toFixed(0)}% of the week`
                        : "",
                    ],
                  ].map(([k, v, d]) => (
                    <div
                      key={k}
                      className="rounded-md border border-slate-200 bg-slate-50 px-3 py-2"
                    >
                      <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                        {k}
                      </div>
                      <div className="font-display mt-0.5 text-xl font-semibold">
                        {v}
                      </div>
                      <div className="text-xs text-slate-600">
                        {linkText(d)}
                      </div>
                    </div>
                  ))}
                </div>
              </Card>
            )}
          </div>
          {deals.length > 0 && (
            <div className="mt-4 overflow-x-auto">
              <table className="w-full border-collapse">
                <thead>
                  <tr>
                    <Th {...thProps} k="company_name">
                      Company
                    </Th>
                    <Th {...thProps} k="financing_type">
                      Type
                    </Th>
                    <Th {...thProps} k="amount_raised_usd" right>
                      Amount
                    </Th>
                    {hasDealTerms && (
                      <>
                        <Th {...thProps} k="price_per_share" right>
                          Price
                        </Th>
                        <Th {...thProps} k="discount_pct" right>
                          vs market
                        </Th>
                        <Th {...thProps} k="dilution_pct" right>
                          Dilution
                        </Th>
                        <Th {...thProps}>Warrants</Th>
                        <Th {...thProps} k="closing_date">
                          Closes
                        </Th>
                      </>
                    )}
                    <Th {...thProps}>Status</Th>
                  </tr>
                </thead>
                <tbody>
                  {deals.map((i) => (
                    <FragmentRow
                      key={i.financing_id}
                      open={openDeal === i.financing_id}
                      onToggle={() =>
                        setOpenDeal(
                          openDeal === i.financing_id ? null : i.financing_id,
                        )
                      }
                      cols={hasDealTerms ? 9 : 4}
                      detail={
                        <>
                          {i.shares_issued
                            ? `${i.shares_issued.toLocaleString("en-US")} shares issued of ${(i.shares_outstanding || 0).toLocaleString("en-US")} outstanding · `
                            : ""}
                          mkt cap {money(i.market_cap_usd)} · announced{" "}
                          {fmtDate(i.announced_date)}
                          {i.press_release_url && (
                            <>
                              {" "}
                              ·{" "}
                              <a
                                href={i.press_release_url}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="text-gold-800 hover:underline"
                              >
                                Press release ↗
                              </a>
                            </>
                          )}{" "}
                          ·{" "}
                          <Link
                            href="/investor-tools/dilution-tracker"
                            className="text-gold-800 hover:underline"
                          >
                            Dilution tracker ↗
                          </Link>
                        </>
                      }
                    >
                      <td className="px-2 py-2">
                        <Co
                          id={i.company_id}
                          slug={i.slug || i.company_slug}
                          name={i.company_name}
                        />
                        <div>
                          <Ticker t={i.ticker} />{" "}
                          <span className="text-xs text-slate-500">
                            {commodityLabel(i.primary_commodity)}
                          </span>
                        </div>
                      </td>
                      <td className="px-2 py-2">{label(i.financing_type)}</td>
                      <td className="px-2 py-2 text-right font-semibold">
                        {money(i.amount_raised_usd)}
                      </td>
                      {hasDealTerms && (
                        <>
                          <td className="px-2 py-2 text-right">
                            {i.price_per_share != null
                              ? `$${i.price_per_share.toFixed(2)}`
                              : "—"}
                            <div className="text-xs text-slate-500">
                              mkt{" "}
                              {i.current_price != null
                                ? `$${i.current_price.toFixed(2)}`
                                : "—"}
                            </div>
                          </td>
                          <td className="px-2 py-2 text-right">
                            {pct(i.discount_pct)}
                          </td>
                          <td
                            className={`px-2 py-2 text-right ${(i.dilution_pct || 0) > 20 ? "text-red-700" : ""}`}
                          >
                            {i.dilution_pct != null
                              ? `${i.dilution_pct.toFixed(1)}%`
                              : "—"}
                          </td>
                          <td className="px-2 py-2">
                            {i.has_warrants ? (
                              <Pill>
                                ${i.warrant_strike?.toFixed(2)} to{" "}
                                {fmtDate(i.warrant_expiry)}
                              </Pill>
                            ) : (
                              <span className="text-slate-400">none</span>
                            )}
                          </td>
                          <td className="px-2 py-2">
                            {fmtDate(i.closing_date)}
                          </td>
                        </>
                      )}
                      <td className="px-2 py-2">
                        <Pill kind={i.status === "closed" ? "pos" : "warn"}>
                          {i.status}
                        </Pill>
                      </td>
                    </FragmentRow>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {!!f.pending_review_flag_count && (
            <p className="mt-2 text-xs text-amber-800">
              {f.pending_review_flag_count} flagged release
              {f.pending_review_flag_count === 1 ? "" : "s"} still awaiting
              review, so totals are a floor.
            </p>
          )}
        </section>
      )}

      {/* insider activity */}
      {ia &&
        (ia.buyers.length > 0 ||
          ia.sellers.length > 0 ||
          ia.cluster_buys.length > 0 ||
          ia.placements.length > 0) && (
          <section id="insiders" className="mt-9 scroll-mt-14">
            <SectionHead
              title="Insider activity"
              isNew
              sub={`${cad(ia.buy_value)} bought and ${cad(ia.sell_value)} sold on the open market by ${ia.insiders_active} insider${ia.insiders_active === 1 ? "" : "s"} at ${ia.companies_active} compan${ia.companies_active === 1 ? "y" : "ies"} · ${ia.coverage.companies_covered} companies covered`}
            />
            <div className="grid gap-4 lg:grid-cols-2">
              <Card>
                <h3 className="font-semibold">Net buyers</h3>
                <p className="mb-2 mt-0.5 text-xs text-slate-500">
                  Directors, officers and 10% holders paying market price with
                  their own cash (SEDI filings). Grants, exercises and plan
                  purchases are excluded. Canadian dollars.
                </p>
                {ia.buyers.length > 0 ? (
                  <table className="w-full border-collapse">
                    <tbody>
                      {ia.buyers.map((b) => (
                        <tr
                          key={b.company_id}
                          className="border-t border-slate-100"
                        >
                          <td className="py-1.5 pr-2">
                            <Co
                              id={b.company_id}
                              slug={b.slug}
                              name={b.company_name}
                            />
                            <Ticker t={b.ticker} />
                          </td>
                          <td className="py-1.5 pr-2 text-right text-xs text-slate-500 sm:whitespace-nowrap">
                            {b.buy_count} buy{b.buy_count === 1 ? "" : "s"} ·{" "}
                            {b.insiders} insider{b.insiders === 1 ? "" : "s"}
                          </td>
                          <td className="py-1.5 text-right font-semibold tabular-nums text-emerald-700 whitespace-nowrap">
                            +{cad(b.net_value)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                ) : (
                  <p className="text-sm text-slate-500">
                    No net insider buying this week.
                  </p>
                )}
                {!!ia.buyers_withheld && (
                  <p className="mt-2 text-xs text-slate-500">
                    {ia.buyers_withheld} more net buyer
                    {ia.buyers_withheld === 1 ? "" : "s"} this week on the{" "}
                    <Link
                      href="/insiders"
                      className="text-gold-700 hover:underline"
                    >
                      insider board
                    </Link>
                    .
                  </p>
                )}
                {ia.cluster_buys.length > 0 && (
                  <p className="mt-3 text-xs text-slate-600">
                    <span className="font-semibold">Cluster buying: </span>
                    {ia.cluster_buys.map((c, i) => (
                      <span key={c.company_id}>
                        {i > 0 ? "; " : ""}
                        <Co
                          id={c.company_id}
                          slug={c.slug}
                          name={c.company_name}
                        />{" "}
                        ({c.insiders} insiders, {cad(c.value)})
                      </span>
                    ))}
                    {ia.cluster_buys_withheld
                      ? ` and ${ia.cluster_buys_withheld} more.`
                      : "."}
                  </p>
                )}
              </Card>
              <Card>
                <h3 className="font-semibold">Net sellers</h3>
                <p className="mb-2 mt-0.5 text-xs text-slate-500">
                  Open-market sales; option exercises followed by a sale count
                  only for the sale.
                </p>
                {ia.sellers.length > 0 ? (
                  <table className="w-full border-collapse">
                    <tbody>
                      {ia.sellers.map((s) => (
                        <tr
                          key={s.company_id}
                          className="border-t border-slate-100"
                        >
                          <td className="py-1.5 pr-2">
                            <Co
                              id={s.company_id}
                              slug={s.slug}
                              name={s.company_name}
                            />
                            <Ticker t={s.ticker} />
                          </td>
                          <td className="py-1.5 pr-2 text-right text-xs text-slate-500 sm:whitespace-nowrap">
                            {s.sell_count} sell{s.sell_count === 1 ? "" : "s"} ·{" "}
                            {s.insiders} insider{s.insiders === 1 ? "" : "s"}
                          </td>
                          <td className="py-1.5 text-right font-semibold tabular-nums text-red-700 whitespace-nowrap">
                            −{cad(Math.abs(s.net_value ?? 0))}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                ) : (
                  <p className="text-sm text-slate-500">
                    No net insider selling this week.
                  </p>
                )}
                {!!ia.sellers_withheld && (
                  <p className="mt-2 text-xs text-slate-500">
                    {ia.sellers_withheld} more net seller
                    {ia.sellers_withheld === 1 ? "" : "s"} this week on the{" "}
                    <Link
                      href="/insiders"
                      className="text-gold-700 hover:underline"
                    >
                      insider board
                    </Link>
                    .
                  </p>
                )}
                {ia.placements.length > 0 && (
                  <p className="mt-3 text-xs text-slate-600">
                    <span className="font-semibold">
                      Insiders in placements:{" "}
                    </span>
                    {ia.placements.map((p, i) => (
                      <span key={p.financing_id}>
                        {i > 0 ? "; " : ""}
                        <Co
                          id={p.company_id}
                          slug={p.slug}
                          name={p.company_name}
                        />{" "}
                        {cad(p.insider_value)}
                        {p.share_of_round != null
                          ? ` (${Math.round(p.share_of_round * 100)}% of the round)`
                          : ""}
                      </span>
                    ))}
                    {ia.placements_withheld
                      ? ` and ${ia.placements_withheld} more.`
                      : "."}
                  </p>
                )}
                <p className="mt-3 text-xs text-slate-500">
                  Source: SEDI filings as published by TMX Money. Full board at{" "}
                  <Link
                    href="/insiders"
                    className="text-gold-700 hover:underline"
                  >
                    /insiders
                  </Link>
                  .
                </p>
              </Card>
            </div>
          </section>
        )}

      {/* financial filings */}
      {ff && (ff.items.length > 0 || ff.due.length > 0) && (
        <section id="filings" className="mt-9 scroll-mt-14">
          <SectionHead
            title="Financial filings"
            isNew
            sub={`${ff.count} current-period filing${ff.count === 1 ? "" : "s"} from ${ff.companies} compan${ff.companies === 1 ? "y" : "ies"} · ${ff.coverage.companies_hunted} companies tracked for filings`}
          />
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-[1.3fr_1fr]">
            <Card>
              <h3 className="font-semibold">Filed this week</h3>
              <p className="mb-2 mt-0.5 text-xs text-slate-500">
                Statements and MD&amp;A first seen in the window. Cash and
                working capital are read from the balance sheet of processed
                statements; a material-uncertainty flag means the auditor or the
                notes cast doubt on going concern.
              </p>
              {ff.items.length > 0 ? (
                <div className="overflow-x-auto">
                  <table className="w-full border-collapse">
                    <thead>
                      <tr>
                        {[
                          "Company",
                          "Filing",
                          "Period",
                          "Cash",
                          "Working capital",
                          "",
                        ].map((h, i) => (
                          <th
                            key={h || "flag"}
                            className={`px-2 py-2 text-[11px] font-semibold uppercase tracking-wider text-slate-500 ${[3, 4].includes(i) ? "text-right" : "text-left"}`}
                          >
                            {h}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {ff.items.map((x) => (
                        <tr
                          key={`${x.company_id}-${x.period_end}`}
                          className="border-b border-slate-200"
                        >
                          <td className="px-2 py-2">
                            <Co
                              id={x.company_id}
                              slug={x.slug}
                              name={x.company_name}
                            />
                            <Ticker t={x.ticker} />
                          </td>
                          <td className="px-2 py-2">
                            {x.filings.map((doc, i) => (
                              <span key={doc.financial_document_id}>
                                {i > 0 && (
                                  <span className="text-slate-400"> + </span>
                                )}
                                <a
                                  href={doc.url}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="text-gold-800 hover:underline"
                                >
                                  {kindLabel(doc.doc_kind)}
                                </a>
                                {doc.includes_mda && (
                                  <span className="text-xs text-slate-500">
                                    {" "}
                                    (incl. MD&amp;A)
                                  </span>
                                )}
                              </span>
                            ))}
                            {x.filings.some(
                              (d) => d.status !== "processed",
                            ) && (
                              <div className="text-xs text-slate-400">
                                not yet processed
                              </div>
                            )}
                          </td>
                          <td className="px-2 py-2">
                            {x.fiscal_quarter && x.fiscal_quarter < 4
                              ? `Q${x.fiscal_quarter} `
                              : x.fiscal_quarter === 4
                                ? "FY "
                                : ""}
                            {x.fiscal_year ?? ""}
                            {x.period_end && (
                              <div className="text-xs text-slate-500">
                                to {fmtDate(x.period_end)}
                              </div>
                            )}
                          </td>
                          <td className="px-2 py-2 text-right">
                            {x.cash != null ? (
                              money(x.cash)
                            ) : (
                              <span className="text-slate-400">—</span>
                            )}
                            {x.currency && x.cash != null && (
                              <div className="text-xs text-slate-500">
                                {x.currency}
                              </div>
                            )}
                          </td>
                          <td
                            className={`px-2 py-2 text-right ${x.working_capital != null && x.working_capital < 0 ? "text-red-700" : ""}`}
                          >
                            {x.working_capital != null ? (
                              x.working_capital < 0 ? (
                                `(${money(-x.working_capital)})`
                              ) : (
                                money(x.working_capital)
                              )
                            ) : (
                              <span className="text-slate-400">—</span>
                            )}
                          </td>
                          <td className="px-2 py-2">
                            {x.material_uncertainty && (
                              <Pill kind="neg">going-concern doubt</Pill>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p className="text-slate-500">
                  No current-period filings this week.
                </p>
              )}
              {ff.material_uncertainty_count > 0 && (
                <p className="mt-2 text-xs text-slate-600">
                  {ff.material_uncertainty_count} of the processed filings carry
                  material-uncertainty language about going concern.
                </p>
              )}
            </Card>
            <Card>
              <h3 className="font-semibold">Filings due</h3>
              <p className="mb-2 mt-0.5 text-xs text-slate-500">
                NI 51-102 deadlines within 30 days: 120 days after year-end for
                annual statements, 60 after quarter-end for interims.
              </p>
              {ff.due.length > 0 ? (
                <div className="grid grid-cols-[64px_1fr] gap-x-3">
                  {ff.due.map((d) => (
                    <div key={d.company_id} className="contents">
                      <div
                        className={`font-display border-t border-slate-200 py-2 ${d.overdue ? "text-red-700" : "text-gold-700"}`}
                      >
                        {fmtDate(d.deadline)}
                      </div>
                      <div className="border-t border-slate-200 py-2">
                        <Co
                          id={d.company_id}
                          slug={d.slug}
                          name={d.company_name}
                        />
                        <Ticker t={d.ticker} /> ·{" "}
                        {d.is_annual ? "annual" : "interim"} to{" "}
                        {fmtDate(d.period_end)}{" "}
                        {d.overdue ? (
                          <Pill kind="neg">{-d.days_left} days overdue</Pill>
                        ) : (
                          <Pill>{d.days_left} days left</Pill>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              ) : (
                <p className="text-slate-500">
                  No deadlines in the next 30 days.
                </p>
              )}
              {ff.due_total != null && ff.due_total > ff.due.length && (
                <p className="mt-2 text-xs text-slate-500">
                  Showing the {ff.due.length} nearest of {ff.due_total}{" "}
                  deadlines.
                </p>
              )}
              {ff.overdue_count > 0 && (
                <p className="mt-2 text-xs text-amber-800">
                  {ff.overdue_count} compan
                  {ff.overdue_count === 1 ? "y is" : "ies are"} past a filing
                  deadline with nothing found on their site yet.
                </p>
              )}
            </Card>
          </div>
          {narrative.filings_note && (
            <p className="font-display mt-3 max-w-[80ch] text-base text-slate-800">
              {linkText(narrative.filings_note)}
            </p>
          )}
        </section>
      )}

      {/* drilling */}
      {mats.length > 0 && (
        <section id="drilling" className="mt-9 scroll-mt-14">
          <SectionHead
            title="Drill and discovery board"
            isNew
            sub={`${drills.length} drill releases this week${drillPrior != null ? ` against a four-week average of ${drillPrior}` : ""}`}
          />
          {drillCounts.length > 1 && (
            <ChipGroup
              className="mb-3 flex flex-wrap gap-1.5"
              classes={DRILL_CHIP}
              options={[
                {
                  key: null,
                  label: (
                    <>
                      All <span className="opacity-70">{drills.length}</span>
                    </>
                  ),
                },
                ...drillCounts.map(([c, n]) => ({
                  key: c,
                  label: (
                    <>
                      {commodityLabel(c)}{" "}
                      <span className="opacity-70">{n}</span>
                    </>
                  ),
                })),
              ]}
              value={drillFilter}
              onSelect={setDrillFilter}
            />
          )}
          <div className="grid gap-4 lg:grid-cols-2">
            <Card>
              <h3 className="mb-1 font-semibold">Drill results</h3>
              {drills
                .filter(
                  (r) =>
                    !drillFilter || (r.commodity || "other") === drillFilter,
                )
                .map((r) => (
                  <ReleaseRow key={r.release_id} r={r} />
                ))}
              {drills.length === 0 && (
                <p className="text-slate-500">None this week.</p>
              )}
            </Card>
            <div className="space-y-4">
              <Card>
                <h3 className="mb-1 font-semibold">
                  Resource updates and study results
                </h3>
                {resources.map((r) => (
                  <ReleaseRow key={r.release_id} r={r} />
                ))}
                {resources.length === 0 && (
                  <p className="text-slate-500">None this week.</p>
                )}
              </Card>
              <Card>
                <h3 className="mb-1 font-semibold">
                  Technical reports filed this week
                </h3>
                {(data.technical_reports || []).map((r) => (
                  <div
                    key={r.document_id}
                    className="border-t border-slate-200 py-2 first:border-t-0"
                  >
                    <Co id={r.company_id} name={r.company_name} />
                    <Ticker t={r.ticker} />{" "}
                    <Pill kind="accent">{r.document_type.toUpperCase()}</Pill>
                    <div>
                      {r.file_url ? (
                        <a
                          href={r.file_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="font-medium text-gold-800 hover:underline"
                        >
                          {r.title}
                        </a>
                      ) : (
                        r.title
                      )}
                      {r.project_name && (
                        <span className="text-xs text-slate-500">
                          {" "}
                          — {r.project_name}
                        </span>
                      )}
                    </div>
                    {r.economics && (
                      <div className="text-xs text-slate-500">
                        {[
                          "npv_5_usd_millions",
                          "irr_percent",
                          "aisc_per_oz",
                          "mine_life_years",
                        ]
                          .filter((k) => r.economics![k])
                          .map(
                            (k) =>
                              `${
                                k === "npv_5_usd_millions"
                                  ? // the study's currency (since 2026-11-29; older reports carry none)
                                    r.economics!.currency === "CAD"
                                    ? "NPV5 C$"
                                    : r.economics!.currency === undefined
                                      ? "NPV5 $"
                                      : "NPV5 US$"
                                  : (
                                      {
                                        irr_percent: "IRR ",
                                        aisc_per_oz: "AISC $",
                                        mine_life_years: "LOM ",
                                      } as Record<string, string>
                                    )[k]
                              }${r.economics![k]}${({ npv_5_usd_millions: "M", irr_percent: "%", aisc_per_oz: "/oz", mine_life_years: "y" } as Record<string, string>)[k]}`,
                          )
                          .join(" · ")}
                      </div>
                    )}
                  </div>
                ))}
                {(data.technical_reports || []).length === 0 && (
                  <p className="text-slate-500">
                    No NI 43-101 or PEA document filed this week.
                    {dueList.length > 0 &&
                      ` ${dueList.filter((r) => r.hunt_status === "found" || r.hunt_status === "auto_queued").length} reports are identified and processing; see the week ahead.`}
                  </p>
                )}
              </Card>
            </div>
          </div>
        </section>
      )}

      {/* week ahead */}
      {(data.open_financings || dueList.length > 0 || radar) && (
        <section id="ahead" className="mt-9 scroll-mt-14">
          <SectionHead
            title="Week ahead"
            isNew
            sub="Closings, filings the issuer owes, and warrant tranches reaching expiry"
          />
          <div className="grid gap-4 lg:grid-cols-2">
            {data.open_financings && (
              <Card>
                <h3 className="font-semibold">Financings closing</h3>
                <p className="mb-2 mt-0.5 text-xs text-slate-500">
                  Open rounds with a closing date on or after the week ending.
                </p>
                <div className="grid grid-cols-[64px_1fr] gap-x-3">
                  {closing.map((o) => (
                    <div key={o.financing_id} className="contents">
                      <div className="font-display border-t border-slate-200 py-2 text-gold-700">
                        {fmtDate(o.closing_date)}
                      </div>
                      <div className="border-t border-slate-200 py-2">
                        <Co
                          id={o.company_id}
                          slug={o.slug}
                          name={o.company_name}
                        />
                        <Ticker t={o.ticker} /> · {label(o.financing_type)} ·{" "}
                        <strong>{money(o.amount_usd)}</strong>
                        {o.price_per_share != null &&
                          ` at $${o.price_per_share.toFixed(2)}`}
                        {o.discount_pct != null && (
                          <span className={tone(o.discount_pct)}>
                            {" "}
                            ({pct(o.discount_pct)} vs market)
                          </span>
                        )}
                        {o.has_warrants &&
                          o.warrant_strike != null &&
                          ` · warrants at $${o.warrant_strike.toFixed(2)}`}
                      </div>
                    </div>
                  ))}
                  {closing.length === 0 && (
                    <div className="col-span-2 text-slate-500">None.</div>
                  )}
                </div>
                {data.open_financings.stale_count > 0 && (
                  <p className="mt-2 text-xs text-amber-800">
                    {data.open_financings.stale_count} open rounds are past
                    their closing date or have none; they are hidden here and
                    need a status update.
                  </p>
                )}
              </Card>
            )}
            {dueList.length > 0 && (
              <Card>
                <h3 className="font-semibold">Technical reports due</h3>
                <p className="mb-2 mt-0.5 text-xs text-slate-500">
                  NI 43-101 s.4.2 gives issuers 45 days from announcing results
                  to file. From the report-hunt pipeline.
                </p>
                <div className="grid grid-cols-[64px_1fr] gap-x-3">
                  {(dueAll ? dueList : dueList.slice(0, 8)).map((r) => (
                    <div key={r.flag_id} className="contents">
                      <div className="font-display border-t border-slate-200 py-2 text-gold-700">
                        {fmtDate(r.expected_by)}
                      </div>
                      <div className="border-t border-slate-200 py-2">
                        <Co
                          id={r.company_id}
                          slug={r.slug}
                          name={r.company_name}
                        />
                        <Ticker t={r.ticker} />
                        {r.project_name && ` · ${r.project_name}`}{" "}
                        <Pill
                          kind={
                            r.hunt_status === "found" ||
                            r.hunt_status === "auto_queued"
                              ? "pos"
                              : ""
                          }
                        >
                          {(
                            {
                              auto_queued: "queued",
                              found: "identified",
                              not_found: "not yet filed",
                              pending: "awaiting",
                            } as Record<string, string>
                          )[r.hunt_status] || r.hunt_status}
                        </Pill>
                        {r.report_type && (
                          <>
                            {" "}
                            <Pill kind="accent">
                              {r.report_type.toUpperCase()}
                            </Pill>
                          </>
                        )}
                        <div className="text-xs text-slate-500">
                          <a
                            href={r.release_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="hover:underline"
                          >
                            {r.release_title}
                          </a>{" "}
                          · {fmtDate(r.release_date)} · {r.days_left} days left
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
                {dueList.length > 8 && (
                  <button
                    type="button"
                    onClick={() => setDueAll(!dueAll)}
                    className="mt-2 min-h-11 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-[13px] font-medium text-slate-700 hover:border-slate-400 md:min-h-0"
                  >
                    {dueAll ? "Show fewer" : `Show all ${dueList.length}`}
                  </button>
                )}
              </Card>
            )}
          </div>
          {radar && (
            <Card className="mt-4">
              <h3 className="font-semibold">
                Warrant radar <Pill kind="accent">new</Pill>
              </h3>
              <p className="mb-2 mt-0.5 text-xs text-slate-500">
                {radar.items.length} tranche
                {radar.items.length === 1 ? "" : "s"} expiring within 90 days of{" "}
                {fmtDate(data.week_ending)}, out of {radar.outstanding_count}{" "}
                outstanding on record. Strike against the current price;
                {radarPerClass
                  ? " proceeds are each unit class's warrants at its strike, if all are exercised"
                  : " proceeds assume full exercise"}
                {radarAssumed
                  ? ", with half a warrant per unit where the round's ratio is not on file."
                  : "."}
              </p>
              {radar.items.length > 0 ? (
                <div className="overflow-x-auto">
                  <table className="w-full border-collapse">
                    <thead>
                      <tr>
                        {[
                          "Company",
                          "Expires",
                          "Strike",
                          "Price",
                          "In / out of money",
                          radarPerClass
                            ? "Proceeds if exercised"
                            : "Max proceeds",
                          "From",
                        ].map((h, i) => (
                          <th
                            key={h}
                            className={`px-2 py-2 text-[11px] font-semibold uppercase tracking-wider text-slate-500 ${[2, 3, 4, 5].includes(i) ? "text-right" : "text-left"}`}
                          >
                            {h}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {radar.items.map((w) => (
                        <tr
                          key={w.tranche_key ?? w.financing_id}
                          className="border-b border-slate-200"
                        >
                          <td className="px-2 py-2">
                            <Co
                              id={w.company_id}
                              slug={w.slug}
                              name={w.company_name}
                            />
                            <Ticker t={w.ticker} />
                          </td>
                          <td className="px-2 py-2">{fmtDate(w.expiry)}</td>
                          <td className="px-2 py-2 text-right">
                            {w.strike != null ? `$${w.strike.toFixed(2)}` : "—"}
                          </td>
                          <td className="px-2 py-2 text-right">
                            {w.current_price != null
                              ? `$${w.current_price.toFixed(3)}`
                              : "—"}
                          </td>
                          <td
                            className={`px-2 py-2 text-right font-semibold ${tone(w.moneyness_pct)}`}
                          >
                            {pct(w.moneyness_pct)}
                          </td>
                          <td className="px-2 py-2 text-right">
                            {money(
                              radarPerClass
                                ? (w.est_proceeds ?? null)
                                : (w.max_proceeds_usd ?? null),
                            )}
                          </td>
                          <td className="px-2 py-2 text-xs text-slate-500">
                            {label(w.financing_type)} of{" "}
                            {fmtDate(w.announced_date)} ·{" "}
                            <Link
                              href="/investor-tools/warrant-radar"
                              className="text-gold-800 hover:underline"
                            >
                              Warrant radar ↗
                            </Link>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p className="text-slate-500">
                  No tranches expire in the next 90 days.
                </p>
              )}
            </Card>
          )}
        </section>
      )}

      {/* corporate + attention */}
      {(corp.length > 0 || attention.length > 0) && (
        <section
          id="corporate"
          className="mt-9 grid scroll-mt-14 gap-7 lg:grid-cols-2"
        >
          {corp.length > 0 && (
            <div>
              <SectionHead
                title="Corporate"
                sub="Acquisitions and management changes"
              />
              {corp.map((r) => (
                <ReleaseRow key={r.release_id} r={r} />
              ))}
            </div>
          )}
          {attention.length > 0 && (
            <div>
              <SectionHead
                title="Most researched"
                isNew
                sub={
                  attentionByEngaged
                    ? "Company pages readers engaged with this week, and whether anything happened"
                    : "Company pages viewed this week, and whether anything happened"
                }
              />
              <div
                className={`grid ${attentionByEngaged ? "grid-cols-[1fr_auto_auto_auto_auto]" : "grid-cols-[1fr_auto_auto_auto]"} items-center gap-x-3 text-[13px]`}
              >
                {(attentionByEngaged
                  ? ["Company", "Engaged", "Views", "Moved", "News"]
                  : ["Company", "Views", "Moved", "News"]
                ).map((h) => (
                  <div
                    key={h}
                    className="py-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-500"
                  >
                    {h}
                  </div>
                ))}
                {attention.map((a) => (
                  <div key={a.company_id} className="contents">
                    <div className="border-t border-slate-200 py-1.5">
                      <Co
                        id={a.company_id}
                        slug={a.slug}
                        name={a.company_name}
                      />
                      <Ticker t={a.ticker} />
                      {!a.moved && !a.had_news && (
                        <>
                          {" "}
                          <Pill>watched, quiet</Pill>
                        </>
                      )}
                    </div>
                    {attentionByEngaged && (
                      <div className="border-t border-slate-200 py-1.5">
                        {a.engaged_sessions ?? "—"}
                      </div>
                    )}
                    <div className="border-t border-slate-200 py-1.5">
                      {a.pageviews}
                    </div>
                    <div
                      className={`border-t border-slate-200 py-1.5 ${tone(a.ret)}`}
                    >
                      <span
                        className={`mr-1 inline-block h-2 w-2 rounded-full ${a.moved ? "bg-gold-600" : "bg-slate-300"}`}
                      />
                      {pct(a.ret)}
                    </div>
                    <div className="border-t border-slate-200 py-1.5">
                      <span
                        className={`mr-1 inline-block h-2 w-2 rounded-full ${a.had_news ? "bg-gold-600" : "bg-slate-300"}`}
                      />
                      {a.had_news ? "yes" : "no"}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </section>
      )}

      {/* themes */}
      {(mix || narrative.theme_note) && (
        <section id="themes" className="mt-9 scroll-mt-14">
          <SectionHead
            title="Themes"
            sub={
              mix
                ? "Release mix this week against the prior four-week weekly average"
                : undefined
            }
          />
          {mix && (
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              {mixOrder
                .filter(
                  (k) =>
                    mix.this_week[k] != null ||
                    mix.prior4_weekly_avg[k] != null,
                )
                .map((k) => {
                  const now = mix.this_week[k] || 0,
                    prior = mix.prior4_weekly_avg[k] || 0;
                  const d = prior ? (now / prior - 1) * 100 : null;
                  return (
                    <div
                      key={k}
                      className="rounded-md border border-slate-200 bg-white px-3 py-2"
                    >
                      <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                        {label(k)}
                      </div>
                      <div className="font-display mt-0.5 text-xl font-semibold">
                        {now}
                      </div>
                      <div className={`text-xs ${tone(d)}`}>
                        {d == null
                          ? "no baseline"
                          : `${pct(d, 0)} vs 4-wk avg ${prior}`}
                      </div>
                    </div>
                  );
                })}
            </div>
          )}
          {narrative.theme_note && (
            <p className="font-display mt-3 max-w-[80ch] text-base text-slate-800">
              {linkText(narrative.theme_note)}
            </p>
          )}
        </section>
      )}

      <footer className="mt-10 columns-1 gap-8 border-t border-slate-300 pt-4 text-xs text-slate-500 md:columns-2">
        <p className="mb-2 break-inside-avoid">
          <strong>Window.</strong> Friday close to Friday close,{" "}
          {fmtDate(data.window_start)} to {fmtDate(data.window_end)}. Weekly
          return uses the last close on or before each boundary, within four
          days.
        </p>
        {b && (
          <p className="mb-2 break-inside-avoid">
            <strong>Breadth and cohorts.</strong> Every company with a start and
            end close ({b.n}
            {data.coverage ? ` of ${data.coverage.companies}` : ""}). Cohort is
            the flagship project&apos;s primary commodity. Movers below a 5%
            move or CAD 50K average weekly dollar volume are excluded from Top
            developments only.
          </p>
        )}
        {hasDealTerms && (
          <p className="mb-2 break-inside-avoid">
            <strong>Deal terms.</strong> Price versus the company&apos;s last
            recorded price; dilution is shares issued over shares outstanding.
          </p>
        )}
        <p className="mb-2 break-inside-avoid">
          <strong>Metals.</strong> Kitco (precious), Yahoo Finance copper
          futures, Trading Economics (uranium, cobalt hydroxide, lithium
          carbonate, nickel, neodymium).
        </p>
        {dueList.length > 0 && (
          <p className="mb-2 break-inside-avoid">
            <strong>Reports due.</strong> Releases the report-hunt pipeline
            classified as results announcements, with the 45-day filing deadline
            from NI 43-101 s.4.2.
          </p>
        )}
        {attention.length > 0 && (
          <p className="mb-2 break-inside-avoid">
            <strong>Attention.</strong>{" "}
            {attentionByEngaged
              ? "Company profiles ranked by GA4 engaged sessions (over 10 seconds, a key event, or two or more pages), with their page views; a profile no session engaged with is left out"
              : "Page views of company profiles over the window"}
            {attentionExcluded.length > 0 &&
              `, excluding visits from ${attentionExcluded.join(" and ")}, where cloud crawler farms geolocate`}
            .
          </p>
        )}
        <p className="mb-2 break-inside-avoid">
          <strong>Limits.</strong> Financing totals are a floor while flagged
          releases await review. Nickel and rare-earth quotes begin 23 Sep 2026.
        </p>
        {data.generated_at && (
          <p className="mb-2 break-inside-avoid">
            Generated{" "}
            {new Date(data.generated_at).toLocaleString("en-US", {
              dateStyle: "medium",
              timeStyle: "short",
              timeZone: "America/New_York",
            })}{" "}
            ET.
          </p>
        )}
      </footer>
    </div>
  );
}

function FragmentRow({
  children,
  detail,
  open,
  onToggle,
  cols,
}: {
  children: React.ReactNode;
  detail: React.ReactNode;
  open: boolean;
  onToggle: () => void;
  cols: number;
}) {
  return (
    <>
      <tr
        className="cursor-pointer border-b border-slate-200 hover:bg-slate-50"
        onClick={(e) => {
          if ((e.target as HTMLElement).closest("a")) return;
          onToggle();
        }}
      >
        {children}
      </tr>
      {open && (
        <tr className="border-b border-slate-200 bg-slate-50 text-[13px] text-slate-600">
          <td colSpan={cols} className="px-2 py-2">
            {detail}
          </td>
        </tr>
      )}
    </>
  );
}
