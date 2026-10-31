"use client";

import { useState, useEffect, useCallback, useMemo } from "react";
import Link from "next/link";
import { useAuth } from "@/contexts/AuthContext";
import { dashboardAPI, watchlistAPI, companyAPI } from "@/lib/api";

/* ---------- types ---------- */

interface PriceBlock {
  latest: number;
  currency: string;
  as_of: string;
  change_pct: number | null;
}
interface NewsItem {
  title: string;
  date: string;
  type: string;
  release_type: string;
  url: string;
  is_material: boolean;
}
interface FinancingItem {
  type: string;
  amount_usd: number;
  status: string;
  date: string;
}
interface DocItem {
  title: string;
  type: string;
  date: string | null;
}
interface InsiderItem {
  date: string | null;
  insider: string;
  relationship: string;
  category: string;
  is_buy: boolean;
  value: number | null;
  units: number | null;
  currency: string;
}
interface InsiderBlock {
  items: InsiderItem[];
  cluster?: {
    insiders: number;
    filings: number;
    value: number | null;
    first_date: string;
    last_date: string;
  } | null;
  buy_count: number;
  sell_count: number;
  placement_count: number;
  buy_value: number;
  sell_value: number;
  net_value: number;
}
/** The company's week against its own JMI index (core/index_briefing.py). */
interface VsIndex {
  code: string;
  name: string;
  short_name: string;
  from: string;
  to: string;
  company_pct: number;
  index_pct: number;
  small_sample: boolean;
}
/** One JMI index on the briefing's strip. */
interface IndexRow {
  code: string;
  name: string;
  short_name: string;
  date: string;
  level: number;
  day_change_pct: number | null;
  week_change_pct: number | null;
  since_base_pct: number | null;
  /** "1,000 on March 2, 2026", from the index's own base fields. */
  base_label: string;
  members: number;
  small_sample: boolean;
  status: string;
  is_new: boolean;
}
interface CompanyBlock {
  company_id: number;
  name: string;
  ticker: string;
  price: PriceBlock | null;
  news: NewsItem[];
  financings: FinancingItem[];
  documents: DocItem[];
  insider?: InsiderBlock;
  index?: VsIndex | null;
  activity_score: number;
  has_activity: boolean;
}
interface Mover {
  company_id: number;
  ticker: string;
  name: string;
  change_pct: number;
}
interface Stats {
  movers_up: number;
  movers_down: number;
  news_count: number;
  financing_count: number;
  document_count: number;
  insider_buy_count?: number;
  insider_sell_count?: number;
  insider_net_value?: number;
  insider_cluster_count?: number;
  top_insider_buyer?: {
    ticker: string;
    name: string;
    value: number;
    buy_count: number;
  } | null;
  active_company_count: number;
  top_gainer: Mover | null;
  top_loser: Mover | null;
}
interface Briefing {
  has_watchlist: boolean;
  date: string;
  last_visit: string | null;
  email_briefing_enabled?: boolean;
  email_weekly_industry_report_enabled?: boolean;
  window_days: number;
  watchlist_name: string;
  company_count: number;
  headline: string | null;
  stats: Stats;
  companies: CompanyBlock[];
  indexes?: IndexRow[];
}

interface SearchCompany {
  id: number;
  name: string;
  ticker_symbol: string;
  exchange: string;
}

/* ---------- helpers ---------- */

function greeting(): string {
  const h = new Date().getHours();
  if (h < 12) return "Good morning";
  if (h < 18) return "Good afternoon";
  return "Good evening";
}

function longDate(iso: string): string {
  return new Date(iso + "T00:00:00").toLocaleDateString("en-US", {
    weekday: "long",
    month: "long",
    day: "numeric",
  });
}

function sinceLastVisit(iso: string): string {
  const mins = Math.round((Date.now() - new Date(iso).getTime()) / 60_000);
  if (mins < 55) return "earlier today";
  const hours = Math.round(mins / 60);
  if (hours < 24) return `${hours} hour${hours > 1 ? "s" : ""} ago`;
  const days = Math.round(hours / 24);
  if (days === 1) return "yesterday";
  if (days < 30) return `${days} days ago`;
  return "a while back";
}

function relativeDate(iso: string): string {
  const d = new Date(iso + "T00:00:00");
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const days = Math.round((today.getTime() - d.getTime()) / 86_400_000);
  if (days <= 0) return "Today";
  if (days === 1) return "Yesterday";
  return `${days} days ago`;
}

function fmtMoney(v: number): string {
  if (v >= 1_000_000_000) return `$${(v / 1_000_000_000).toFixed(1)}B`;
  if (v >= 1_000_000) return `$${(v / 1_000_000).toFixed(1)}M`;
  if (v >= 1_000) return `$${(v / 1_000).toFixed(0)}K`;
  return `$${Math.round(v).toLocaleString()}`;
}

function pctClass(v: number | null | undefined): string {
  if (v == null) return "text-slate-400";
  if (v > 0) return "text-emerald-400";
  if (v < 0) return "text-red-400";
  return "text-slate-300";
}

function fmtPct(v: number | null | undefined): string {
  if (v == null) return "—";
  return `${v > 0 ? "+" : ""}${v.toFixed(1)}%`;
}

/* ---------- watchlist manager (search + add/remove) ---------- */

function WatchlistManager({
  watched,
  busy,
  onToggle,
}: {
  watched: CompanyBlock[];
  busy: boolean;
  onToggle: (companyId: number) => void;
}) {
  const [search, setSearch] = useState("");
  const [results, setResults] = useState<SearchCompany[]>([]);
  const [searching, setSearching] = useState(false);

  const watchedIds = useMemo(
    () => new Set(watched.map((c) => c.company_id)),
    [watched],
  );

  useEffect(() => {
    const q = search.trim();
    if (q.length < 2) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- clears the previous query's results the moment the text drops under two characters; deriving them would show stale rows while the next debounce is pending
      setResults([]);
      return;
    }
    let cancelled = false;
    setSearching(true);
    const timer = setTimeout(async () => {
      try {
        const res = await companyAPI.getAll({ search: q, page_size: 8 });
        if (!cancelled) setResults(res.results || []);
      } catch {
        if (!cancelled) setResults([]);
      } finally {
        if (!cancelled) setSearching(false);
      }
    }, 300);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [search]);

  return (
    <div className="rounded-lg bg-slate-900/50 border border-slate-700/50 p-4 space-y-3">
      {/* current watchlist chips */}
      {watched.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {watched.map((c) => (
            <span
              key={c.company_id}
              className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-gold-500/15 border border-gold-500/30 text-sm text-gold-300"
            >
              {c.ticker || c.name}
              <button
                type="button"
                onClick={() => onToggle(c.company_id)}
                disabled={busy}
                className="text-gold-400/70 hover:text-gold-200 disabled:opacity-50"
                aria-label={`Remove ${c.name}`}
              >
                ×
              </button>
            </span>
          ))}
        </div>
      )}

      {/* search + add */}
      <div className="relative">
        <input
          type="text"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search a company to add to your watchlist…"
          className="w-full bg-slate-800/60 border border-slate-700/50 text-slate-200 text-sm rounded-md px-3 py-2 focus:border-gold-500/50 focus:outline-none"
        />
        {(results.length > 0 || searching) && (
          <div className="absolute z-20 mt-1 w-full bg-slate-800 border border-slate-700 rounded-md shadow-xl max-h-64 overflow-y-auto">
            {searching && results.length === 0 && (
              <p className="px-3 py-2 text-sm text-slate-500">Searching…</p>
            )}
            {results.map((c) => {
              const already = watchedIds.has(c.id);
              return (
                <button
                  key={c.id}
                  type="button"
                  onClick={() => {
                    if (!already) onToggle(c.id);
                    setSearch("");
                    setResults([]);
                  }}
                  disabled={busy || already}
                  className="flex items-center justify-between w-full text-left px-3 py-2 text-sm hover:bg-slate-700/60 transition-colors disabled:opacity-50"
                >
                  <span className="text-slate-200 truncate">
                    {c.name}
                    {c.ticker_symbol && (
                      <span className="text-slate-500 ml-2">
                        {c.ticker_symbol}
                      </span>
                    )}
                  </span>
                  <span className="text-xs text-gold-400 shrink-0 ml-2">
                    {already ? "Added" : "+ Add"}
                  </span>
                </button>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}

/* ---------- JMI index strip ---------- */

/**
 * The five JMI indexes over the briefing's window, above the watchlist
 * cards: the market the watched names sit in. Shown with or without a
 * watchlist. An index that went live within the last month carries a
 * "new" tag and the strip gets its one-line introduction.
 */
function IndexStrip({
  indexes,
  windowDays,
}: {
  indexes: IndexRow[];
  windowDays: number;
}) {
  if (indexes.length === 0) return null;
  const anyNew = indexes.some((ix) => ix.is_new);
  return (
    <div className="rounded-lg bg-slate-800/40 border border-slate-700/40 px-4 py-3">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <p className="text-xs uppercase tracking-widest text-gold-400/80">
          JMI indexes · {windowDays}-day change
          {anyNew && (
            <span className="ml-2 rounded bg-gold-500/15 px-1.5 py-px text-[10px] font-semibold tracking-widest text-gold-400">
              NEW
            </span>
          )}
        </p>
        <Link
          href="/indexes"
          className="text-xs text-slate-400 hover:text-gold-400"
        >
          All indexes →
        </Link>
      </div>
      <div className="mt-2 flex flex-wrap gap-2">
        {indexes.map((ix) => (
          <Link
            key={ix.code}
            href={`/indexes/${ix.code}`}
            title={`${ix.name}, ${ix.date}: ${ix.members} members${
              ix.small_sample ? ", equal-weighted" : ""
            }${
              ix.since_base_pct != null
                ? ` · ${fmtPct(ix.since_base_pct)} since its base (${ix.base_label})`
                : ""
            }`}
            className="group inline-flex items-center gap-2 rounded-full bg-slate-900/60 border border-slate-700/50 px-3 py-1.5 hover:border-gold-500/40"
          >
            <span className="text-xs font-semibold text-gold-400 group-hover:text-gold-300">
              {ix.short_name}
            </span>
            <span className="text-sm font-bold tabular-nums text-slate-200">
              {ix.level.toLocaleString("en-US", {
                minimumFractionDigits: 1,
                maximumFractionDigits: 1,
              })}
            </span>
            <span
              className={`text-xs font-medium tabular-nums ${pctClass(ix.week_change_pct)}`}
            >
              {fmtPct(ix.week_change_pct)}
            </span>
          </Link>
        ))}
      </div>
      {anyNew && (
        <p className="mt-2.5 text-xs text-slate-400 leading-relaxed max-w-2xl">
          New on the platform: the JMI indexes track Canadian junior miners on
          the TSX, TSX-V and CSE, one for the whole universe and one per
          commodity, built from our own closes and set to{" "}
          {(indexes.find((ix) => ix.code === "jmi") ?? indexes[0]).base_label}.
          Each watched company below is also measured against its own index.{" "}
          <Link
            href="/indexes/methodology"
            className="text-gold-400 hover:underline"
          >
            How they are built
          </Link>
          .
        </p>
      )}
    </div>
  );
}

/* ---------- company activity card ---------- */

function CompanyCard({ company }: { company: CompanyBlock }) {
  const change = company.price?.change_pct;
  const vs = company.index;
  return (
    <div className="rounded-lg bg-slate-800/40 border border-slate-700/40 p-4">
      <div className="flex items-start justify-between gap-3">
        <Link
          href={`/companies/${company.company_id}`}
          className="group min-w-0"
        >
          <p className="text-sm font-semibold text-slate-100 group-hover:text-gold-400 transition-colors truncate">
            {company.name}
          </p>
          <p className="text-xs text-slate-500">{company.ticker}</p>
        </Link>
        {company.price && (
          <div className="text-right shrink-0">
            <p className={`text-lg font-bold ${pctClass(change)}`}>
              {fmtPct(change)}
            </p>
            <p className="text-[11px] text-slate-500">
              {company.price.latest.toFixed(3)} {company.price.currency} · 1wk
            </p>
          </div>
        )}
      </div>

      {/* the company's week against its own JMI index */}
      {vs && (
        <p
          className="mt-2 text-[11px] text-slate-500"
          title={`${company.ticker} ${fmtPct(vs.company_pct)} against ${vs.name} ${fmtPct(vs.index_pct)} since the close of ${vs.from}`}
        >
          vs{" "}
          <Link
            href={`/indexes/${vs.code}`}
            className="text-gold-400/90 hover:text-gold-300"
          >
            {vs.short_name}
          </Link>
          :{" "}
          <span className={pctClass(vs.company_pct)}>
            {fmtPct(vs.company_pct)}
          </span>{" "}
          against the index&apos;s{" "}
          <span className={pctClass(vs.index_pct)}>{fmtPct(vs.index_pct)}</span>
          {vs.small_sample ? " · equal-weighted" : ""}
        </p>
      )}

      {/* news */}
      {company.news.length > 0 && (
        <ul className="mt-3 space-y-1.5">
          {company.news.map((n, i) => (
            <li key={i} className="flex items-start gap-2 text-sm">
              <span
                className={`mt-1.5 w-1.5 h-1.5 rounded-full shrink-0 ${
                  n.is_material ? "bg-gold-400" : "bg-slate-600"
                }`}
              />
              <span className="min-w-0">
                {n.url ? (
                  <a
                    href={n.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-slate-300 hover:text-gold-400"
                  >
                    {n.title}
                  </a>
                ) : (
                  <span className="text-slate-300">{n.title}</span>
                )}
                <span className="text-xs text-slate-500">
                  {" "}
                  · {n.type} · {relativeDate(n.date)}
                </span>
              </span>
            </li>
          ))}
        </ul>
      )}

      {/* financings + documents + insider trades */}
      {(company.financings.length > 0 ||
        company.documents.length > 0 ||
        (company.insider?.items.length ?? 0) > 0 ||
        company.insider?.cluster) && (
        <div className="mt-3 flex flex-wrap gap-2">
          {company.insider?.cluster && (
            <span
              className="text-xs px-2 py-1 rounded-md bg-emerald-500/15 border border-emerald-500/40 text-emerald-200 font-medium"
              title={`${company.insider.cluster.filings} open-market buys between ${company.insider.cluster.first_date} and ${company.insider.cluster.last_date}`}
            >
              Cluster buy · {company.insider.cluster.insiders} insiders
              {company.insider.cluster.value
                ? ` · ${fmtMoney(company.insider.cluster.value)}`
                : ""}
            </span>
          )}
          {(company.insider?.items ?? []).slice(0, 3).map((t, i) => (
            <span
              key={`i${i}`}
              className={`text-xs px-2 py-1 rounded-md border ${
                t.category === "private"
                  ? "bg-gold-500/10 border-gold-500/30 text-gold-300"
                  : t.is_buy
                    ? "bg-emerald-500/10 border-emerald-500/30 text-emerald-300"
                    : "bg-rose-500/10 border-rose-500/30 text-rose-300"
              }`}
              title={`${t.insider} · ${t.relationship}${t.date ? ` · ${t.date}` : ""}`}
            >
              {t.category === "private"
                ? "Insider placement"
                : t.is_buy
                  ? "Insider buy"
                  : "Insider sell"}
              {t.value ? ` · ${fmtMoney(t.value)}` : ""}
            </span>
          ))}
          {company.financings.map((f, i) => (
            <span
              key={`f${i}`}
              className="text-xs px-2 py-1 rounded-md bg-gold-500/10 border border-gold-500/30 text-gold-300"
            >
              💰 {f.type} · {fmtMoney(f.amount_usd)}
            </span>
          ))}
          {company.documents.map((d, i) => (
            <span
              key={`d${i}`}
              className="text-xs px-2 py-1 rounded-md bg-slate-700/40 border border-slate-600/40 text-slate-300"
            >
              📄 New {d.type}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}

/* ---------- main component ---------- */

export default function DailyBriefing() {
  const { user, accessToken } = useAuth();
  const [briefing, setBriefing] = useState<Briefing | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [managing, setManaging] = useState(false);
  const [busy, setBusy] = useState(false);
  const [emailEnabled, setEmailEnabled] = useState(false);
  const [emailBusy, setEmailBusy] = useState(false);
  // Friday industry report email — opt-out, so it reads true until the
  // user turns it off (or unsubscribes from the email itself).
  const [weeklyEnabled, setWeeklyEnabled] = useState(true);
  const [weeklyBusy, setWeeklyBusy] = useState(false);

  // State is set only in the response handlers, so the effect below can
  // start the request without a synchronous state update.
  const fetchBriefing = useCallback(() => {
    if (!accessToken) return Promise.resolve();
    return dashboardAPI
      .dailyBriefing(accessToken)
      .then((raw) => {
        const res = raw as Briefing;
        setBriefing(res);
        setEmailEnabled(!!res.email_briefing_enabled);
        setWeeklyEnabled(res.email_weekly_industry_report_enabled !== false);
      })
      .catch((e) => {
        setError(
          e instanceof Error && e.message
            ? e.message
            : "Couldn't load your briefing.",
        );
      })
      .finally(() => setLoading(false));
  }, [accessToken]);

  const toggleEmail = async () => {
    if (!accessToken || emailBusy) return;
    const next = !emailEnabled;
    setEmailEnabled(next); // optimistic
    setEmailBusy(true);
    try {
      await dashboardAPI.setBriefingEmail(next, accessToken);
    } catch {
      setEmailEnabled(!next); // revert on failure
    } finally {
      setEmailBusy(false);
    }
  };

  const toggleWeekly = async () => {
    if (!accessToken || weeklyBusy) return;
    const next = !weeklyEnabled;
    setWeeklyEnabled(next); // optimistic
    setWeeklyBusy(true);
    try {
      await dashboardAPI.setWeeklyReportEmail(next, accessToken);
    } catch {
      setWeeklyEnabled(!next); // revert on failure
    } finally {
      setWeeklyBusy(false);
    }
  };

  useEffect(() => {
    fetchBriefing();
  }, [fetchBriefing]);

  const handleToggle = async (companyId: number) => {
    if (!accessToken || busy) return;
    setBusy(true);
    try {
      await watchlistAPI.toggle(companyId, accessToken);
      await fetchBriefing();
    } catch {
      /* ignore */
    } finally {
      setBusy(false);
    }
  };

  const firstName = user?.full_name?.trim().split(/\s+/)[0] || "there";

  // Briefing is for signed-in users only.
  if (!accessToken) return null;

  /* ----- loading ----- */
  if (loading) {
    return (
      <div className="glass-card rounded-2xl p-6 mb-8 border border-gold-500/20">
        <div className="animate-pulse space-y-4">
          <div className="h-5 w-48 bg-slate-700/60 rounded" />
          <div className="h-8 w-3/4 bg-slate-700/50 rounded" />
          <div className="h-20 w-full bg-slate-800/60 rounded-lg" />
        </div>
      </div>
    );
  }

  if (error || !briefing) {
    return null; // fail quietly — the dashboard still works without the briefing
  }

  const activeCompanies = briefing.companies.filter((c) => c.has_activity);
  const quietCompanies = briefing.companies.filter((c) => !c.has_activity);
  const standout =
    briefing.stats.top_gainer && briefing.stats.top_gainer.change_pct >= 3
      ? briefing.stats.top_gainer
      : null;

  return (
    <div className="glass-card rounded-2xl p-6 mb-8 border border-gold-500/20 relative overflow-hidden">
      {/* subtle gold glow */}
      <div className="absolute -top-24 -right-24 w-64 h-64 bg-gold-500/10 rounded-full blur-3xl pointer-events-none" />

      {/* header */}
      <div className="relative flex flex-wrap items-start justify-between gap-3 mb-4">
        <div>
          <p className="text-xs uppercase tracking-widest text-gold-400/80 mb-1">
            Daily Briefing · {longDate(briefing.date)}
          </p>
          <h2 className="text-2xl font-bold text-white">
            {greeting()}, {firstName}.
          </h2>
          {briefing.last_visit && (
            <p className="text-sm text-slate-400 mt-0.5">
              Welcome back — your last briefing was{" "}
              {sinceLastVisit(briefing.last_visit)}.
            </p>
          )}
        </div>
        <button
          type="button"
          onClick={() => setManaging((m) => !m)}
          className="text-sm text-slate-400 hover:text-gold-400 border border-slate-700/50 hover:border-gold-500/40 rounded-lg px-3 py-1.5 transition-all"
        >
          {managing ? "Done" : "Manage watchlist"}
        </button>
      </div>

      {/* ===== EMPTY STATE ===== */}
      {!briefing.has_watchlist ? (
        <div className="relative">
          <p className="text-slate-300 mb-1">
            Build your watchlist and this becomes your daily edge.
          </p>
          <p className="text-sm text-slate-500 mb-4 max-w-2xl">
            Add the mining companies you&apos;re tracking — we&apos;ll surface
            their price moves, news releases, financings and new technical
            reports here every time you visit. Start with a few:
          </p>
          {accessToken && (
            <WatchlistManager
              watched={[]}
              busy={busy}
              onToggle={handleToggle}
            />
          )}
          <p className="text-xs text-slate-500 mt-3">
            Tip: you can also hit the{" "}
            <span className="text-gold-400">☆ Watch</span> button on any company
            page.
          </p>
          {(briefing.indexes?.length ?? 0) > 0 && (
            <div className="mt-4">
              <IndexStrip
                indexes={briefing.indexes!}
                windowDays={briefing.window_days}
              />
            </div>
          )}
        </div>
      ) : (
        /* ===== BRIEFING STATE ===== */
        <div className="relative space-y-5">
          {/* headline */}
          {briefing.headline && (
            <p className="text-lg text-slate-200 leading-relaxed">
              {briefing.headline}
            </p>
          )}

          {/* stat strip */}
          <div className="flex flex-wrap gap-2.5">
            <Stat label={`${briefing.stats.movers_up} up`} tone="up" />
            <Stat label={`${briefing.stats.movers_down} down`} tone="down" />
            <Stat label={`${briefing.stats.news_count} news`} tone="neutral" />
            {briefing.stats.financing_count > 0 && (
              <Stat
                label={`${briefing.stats.financing_count} financing${
                  briefing.stats.financing_count > 1 ? "s" : ""
                }`}
                tone="gold"
              />
            )}
            {briefing.stats.document_count > 0 && (
              <Stat
                label={`${briefing.stats.document_count} new report${
                  briefing.stats.document_count > 1 ? "s" : ""
                }`}
                tone="neutral"
              />
            )}
            {(briefing.stats.insider_buy_count ?? 0) > 0 && (
              <Stat
                label={`${briefing.stats.insider_buy_count} insider buy${
                  (briefing.stats.insider_buy_count ?? 0) > 1 ? "s" : ""
                }`}
                tone="up"
              />
            )}
            {(briefing.stats.insider_cluster_count ?? 0) > 0 && (
              <Stat
                label={`${briefing.stats.insider_cluster_count} cluster buy${
                  (briefing.stats.insider_cluster_count ?? 0) > 1 ? "s" : ""
                }`}
                tone="up"
              />
            )}
            {(briefing.stats.insider_sell_count ?? 0) > 0 && (
              <Stat
                label={`${briefing.stats.insider_sell_count} insider sell${
                  (briefing.stats.insider_sell_count ?? 0) > 1 ? "s" : ""
                }`}
                tone="down"
              />
            )}
            <span className="text-xs text-slate-500 self-center ml-1">
              across {briefing.company_count} watched{" "}
              {briefing.company_count === 1 ? "company" : "companies"}
            </span>
          </div>

          {/* JMI indexes over the same window */}
          {(briefing.indexes?.length ?? 0) > 0 && (
            <IndexStrip
              indexes={briefing.indexes!}
              windowDays={briefing.window_days}
            />
          )}

          {/* standout mover */}
          {standout && (
            <div className="flex items-center gap-2 rounded-lg bg-gold-500/10 border border-gold-500/25 px-4 py-2.5">
              <span className="text-lg">🔥</span>
              <span className="text-sm text-slate-200">
                Standout this week —{" "}
                <Link
                  href={`/companies/${standout.company_id}`}
                  className="font-semibold text-gold-300 hover:underline"
                >
                  {standout.ticker}
                </Link>{" "}
                <span className="text-emerald-400 font-semibold">
                  {fmtPct(standout.change_pct)}
                </span>
              </span>
            </div>
          )}

          {/* manage panel */}
          {managing && accessToken && (
            <WatchlistManager
              watched={briefing.companies}
              busy={busy}
              onToggle={handleToggle}
            />
          )}

          {/* active company cards */}
          {activeCompanies.length > 0 ? (
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
              {activeCompanies.map((c) => (
                <CompanyCard key={c.company_id} company={c} />
              ))}
            </div>
          ) : (
            <p className="text-sm text-slate-500">
              No notable activity across your watchlist this week — a good
              moment to scan for new ideas.
            </p>
          )}

          {/* quiet companies */}
          {quietCompanies.length > 0 && (
            <p className="text-xs text-slate-500">
              <span className="text-slate-400">Also watching:</span>{" "}
              {quietCompanies.map((c, i) => (
                <span key={c.company_id}>
                  <Link
                    href={`/companies/${c.company_id}`}
                    className="hover:text-gold-400"
                  >
                    {c.ticker || c.name}
                  </Link>
                  {i < quietCompanies.length - 1 ? " · " : ""}
                </span>
              ))}
            </p>
          )}

          {/* weekly email opt-in */}
          <div className="flex items-center justify-between gap-3 rounded-lg bg-slate-800/40 border border-slate-700/40 px-4 py-3">
            <span className="text-sm text-slate-300">
              ✉️ Email me this briefing every Monday morning
            </span>
            <button
              type="button"
              onClick={toggleEmail}
              disabled={emailBusy}
              className={`relative w-11 h-6 rounded-full transition-colors shrink-0 disabled:opacity-60 ${
                emailEnabled ? "bg-gold-500" : "bg-slate-700"
              }`}
              aria-label={
                emailEnabled
                  ? "Turn off weekly briefing email"
                  : "Turn on weekly briefing email"
              }
            >
              <span
                className={`absolute top-0.5 left-0.5 w-5 h-5 rounded-full bg-white transition-transform ${
                  emailEnabled ? "translate-x-5" : ""
                }`}
              />
            </button>
          </div>
        </div>
      )}

      {/* Friday industry report email — shown with or without a watchlist,
          because it does not depend on one. Opt-out. */}
      <div className="relative mt-3 flex items-center justify-between gap-3 rounded-lg bg-slate-800/40 border border-slate-700/40 px-4 py-3">
        <span className="text-sm text-slate-300">
          📰 Email me the GoldVenture Weekly industry report every Friday
        </span>
        <button
          type="button"
          onClick={toggleWeekly}
          disabled={weeklyBusy}
          className={`relative w-11 h-6 rounded-full transition-colors shrink-0 disabled:opacity-60 ${
            weeklyEnabled ? "bg-gold-500" : "bg-slate-700"
          }`}
          aria-label={
            weeklyEnabled
              ? "Turn off weekly industry report email"
              : "Turn on weekly industry report email"
          }
        >
          <span
            className={`absolute top-0.5 left-0.5 w-5 h-5 rounded-full bg-white transition-transform ${
              weeklyEnabled ? "translate-x-5" : ""
            }`}
          />
        </button>
      </div>
    </div>
  );
}

/* ---------- stat pill ---------- */

function Stat({
  label,
  tone,
}: {
  label: string;
  tone: "up" | "down" | "gold" | "neutral";
}) {
  const dot =
    tone === "up"
      ? "bg-emerald-400"
      : tone === "down"
        ? "bg-red-400"
        : tone === "gold"
          ? "bg-gold-400"
          : "bg-slate-400";
  return (
    <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-slate-800/70 border border-slate-700/50 text-xs text-slate-300">
      <span className={`w-1.5 h-1.5 rounded-full ${dot}`} />
      {label}
    </span>
  );
}
