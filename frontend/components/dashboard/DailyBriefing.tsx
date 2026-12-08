"use client";

import { useState, useEffect, useMemo } from "react";
import Link from "next/link";
import { companyHref } from "@/lib/companyUrl";
import { useAuth } from "@/contexts/AuthContext";
import { watchlistAPI, companyAPI } from "@/lib/api";
import { trackDashboard } from "@/lib/analytics";
import { setWatchedLocally } from "@/hooks/useWatch";
import { discussHref } from "@/lib/forums";
import { whyLine } from "@/lib/briefingWhy";
import AskSocratesLink from "@/components/socrates/AskSocratesLink";
import EmailSwitch from "@/components/dashboard/EmailSwitch";
import { WatchlistPickerModal } from "@/components/socrates/WatchlistNudge";
import { WATCHLIST_EMPTY, closesPendingLine } from "@/lib/emptyStates";
import type {
  Briefing,
  CompanyBlock,
  EmailKind,
  IndexRow,
} from "@/components/dashboard/useBriefing";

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

/** "Mon, Nov 23": a session, where there is room for its date. */
function shortDay(iso: string): string {
  return new Date(iso + "T00:00:00").toLocaleDateString("en-US", {
    weekday: "short",
    month: "short",
    day: "numeric",
  });
}

/** "Mon": the session on a card, whose date the strip above it gives. */
function weekdayShort(iso: string): string {
  return new Date(iso + "T00:00:00").toLocaleDateString("en-US", {
    weekday: "short",
  });
}

/** "Nov 20": the last close of a company that did not trade in the session. */
function monthDay(iso: string): string {
  return new Date(iso + "T00:00:00").toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
  });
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

/** Conviction is 0-100 with 50 neutral; the profile's own bands. */
function convictionClass(score: number): string {
  if (score >= 60) return "text-emerald-400";
  if (score <= 40) return "text-red-400";
  return "text-slate-300";
}

/* The staged hints switch on as an account grows into them. */
const HINT_INDEX_MIN_WATCHED = 3;
const HINT_XRAY_MIN_BRIEFING_EMAILS = 1;
const HINT_ASK_MIN_ACCOUNT_DAYS = 7;

/* ---------- watchlist manager (search + add/remove) ---------- */

function WatchlistManager({
  watched,
  busy,
  onToggle,
}: {
  watched: CompanyBlock[];
  busy: boolean;
  /** `watch`: the state wanted (a chip removes, a search result adds),
   *  sent explicitly so a list that is a moment stale cannot invert it. */
  onToggle: (companyId: number, watch: boolean) => void;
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
                onClick={() => onToggle(c.company_id, false)}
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
                    if (!already) onToggle(c.id, true);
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
 * The five JMI indexes, above the watchlist cards: the market the watched
 * names sit in, each with its move in the last session and over the
 * briefing's window. Shown with or without a watchlist. An index that went
 * live within the last month carries a "new" tag and the strip gets its
 * one-line introduction.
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
          JMI indexes · {shortDay(indexes[0].date)} · day and {windowDays}-day
          change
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
            // The chip may be wider than a phone's strip (about 208px
            // inside a 320px screen) since it gained the 7-day figure: it
            // wraps inside itself, never past the strip. No piece breaks
            // mid-figure, and rounded-2xl is a full pill on one line.
            className="group inline-flex max-w-full flex-wrap items-center gap-x-2 gap-y-0.5 rounded-2xl bg-slate-900/60 border border-slate-700/50 px-3 py-1.5 hover:border-gold-500/40"
          >
            <span className="whitespace-nowrap text-xs font-semibold text-gold-400 group-hover:text-gold-300">
              {ix.short_name}
            </span>
            <span className="text-sm font-bold tabular-nums text-slate-200">
              {ix.level.toLocaleString("en-US", {
                minimumFractionDigits: 1,
                maximumFractionDigits: 1,
              })}
            </span>
            <span
              className={`text-xs font-medium tabular-nums ${pctClass(ix.day_change_pct)}`}
            >
              {fmtPct(ix.day_change_pct)}
            </span>
            <span className="whitespace-nowrap text-[11px] tabular-nums text-slate-500">
              {windowDays}d{" "}
              <span className={pctClass(ix.week_change_pct)}>
                {fmtPct(ix.week_change_pct)}
              </span>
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

/** One company's card. Exported for the public sample on /daily-briefing
 *  (app/daily-briefing/SampleBriefing.tsx, 2026-12-02). */
export function CompanyCard({
  company,
  askHint,
  windowDays,
  sessionDate,
  discuss = false,
}: {
  company: CompanyBlock;
  /** "Discuss" under the newest release: the company's forum with it in
   *  the reader's message box (lib/forums discussHref, 2026-12-02). */
  discuss?: boolean;
  /** Show "What changed at X in the past 7 days?" (accounts a week old or
   *  more). The card's own window, not "this week": on a Tuesday that is
   *  one session, and the card beside it covers seven days. */
  askHint: boolean;
  windowDays: number;
  /** The session the briefing's prices are read at; absent on a briefing
   *  built before it carried one, which shows the window's change alone. */
  sessionDate?: string | null;
}) {
  const price = company.price;
  const change = price?.change_pct;
  const dayChange = price?.day_change_pct;
  const traded = price?.traded_in_session ?? false;
  const vs = company.index;
  const conviction = company.conviction;
  return (
    <div className="rounded-lg bg-slate-800/40 border border-slate-700/40 p-4">
      <div className="flex items-start justify-between gap-3">
        <Link
          href={companyHref({ id: company.company_id, slug: company.slug })}
          // 44px on a phone: 36px (name and ticker) failed the mobile
          // suite's goal once the card was public on /daily-briefing.
          className="group block min-h-11 min-w-0 md:min-h-0"
        >
          <p className="text-sm font-semibold text-slate-100 group-hover:text-gold-400 transition-colors truncate">
            {company.name}
          </p>
          <p className="text-xs text-slate-500">{company.ticker}</p>
        </Link>
        {price && !sessionDate && (
          <div className="text-right shrink-0">
            <p className={`text-lg font-bold ${pctClass(change)}`}>
              {fmtPct(change)}
            </p>
            <p className="text-[11px] text-slate-500">
              {price.latest.toFixed(3)} {price.currency} · {windowDays} days
            </p>
          </div>
        )}
        {/* The session's move leads; the window's change sits under it with
            its own label. A company with no close on file for the session
            (no trade, or a close the feed missed: the two look the same) shows
            the date of its last close instead of a move. */}
        {price && sessionDate && (
          <div className="text-right shrink-0">
            {traded ? (
              <p
                className={`text-lg font-bold ${pctClass(dayChange)}`}
                title={`${shortDay(price.as_of)} close${
                  price.previous_date
                    ? ` against the close of ${shortDay(price.previous_date)}`
                    : ""
                }`}
              >
                {fmtPct(dayChange)}
              </p>
            ) : (
              <p
                className="text-sm font-semibold leading-7 text-slate-400"
                title={`No close on file for ${shortDay(sessionDate)} (no trade, or the price feed has not stored one); last close ${shortDay(price.as_of)}`}
              >
                No close
              </p>
            )}
            <p className="text-[11px] text-slate-500">
              {price.latest.toFixed(3)} {price.currency} ·{" "}
              {traded ? weekdayShort(price.as_of) : monthDay(price.as_of)}
            </p>
            <p
              className="text-[11px] text-slate-500"
              title={
                price.week_from
                  ? `Since the close of ${shortDay(price.week_from)}`
                  : undefined
              }
            >
              {windowDays} days{" "}
              <span className={`font-medium ${pctClass(change)}`}>
                {fmtPct(change)}
              </span>
            </p>
          </div>
        )}
      </div>

      {/* the window's move beside what was published in it */}
      {(() => {
        const why = whyLine(company, windowDays);
        return why ? (
          <p className="mt-2 text-xs leading-relaxed text-slate-400">{why}</p>
        ) : null;
      })()}

      {/* the company's window against its own JMI index */}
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
          </Link>{" "}
          over {windowDays} days:{" "}
          <span className={pctClass(vs.company_pct)}>
            {fmtPct(vs.company_pct)}
          </span>{" "}
          against the index&apos;s{" "}
          <span className={pctClass(vs.index_pct)}>{fmtPct(vs.index_pct)}</span>
          {vs.small_sample ? " · equal-weighted" : ""}
        </p>
      )}

      {/* insider conviction over the trailing 90 days */}
      {conviction && (
        <p className="mt-1 text-[11px] text-slate-500">
          <Link
            href={`${companyHref({ id: company.company_id, slug: company.slug })}?tab=insiders`}
            className="hover:text-gold-400"
            title={`Insider conviction score over the last ${conviction.window_days} days: 0 to 100, 50 means no lean`}
          >
            Insider conviction{" "}
            <span
              className={`font-semibold ${convictionClass(conviction.score)}`}
            >
              {conviction.score}
            </span>
            {conviction.label ? ` · ${conviction.label}` : ""} (
            {conviction.window_days} days)
          </Link>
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
                {n.summary && (
                  <span className="mt-0.5 block text-xs leading-relaxed text-slate-400 line-clamp-2">
                    {n.summary}
                  </span>
                )}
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

      {discuss && company.news.length > 0 && (
        <Link
          href={discussHref(
            companyHref({ id: company.company_id, slug: company.slug }),
            company.news[0].title,
            company.news[0].url,
          )}
          onClick={() =>
            trackDashboard("hint_click", { hint: "discuss_release" })
          }
          className="mt-3 inline-flex min-h-11 items-center text-xs text-slate-400 hover:text-gold-400 lg:min-h-9"
        >
          Discuss this release in the {company.ticker || company.name} forum
          &rarr;
        </Link>
      )}

      {askHint && (
        <span
          className="mt-3 inline-flex"
          onClick={() => trackDashboard("hint_click", { hint: "ask_company" })}
        >
          <AskSocratesLink
            question={`What changed at ${company.name} in the past ${windowDays} days?`}
            companyId={company.company_id}
            companyName={company.name}
            via="briefing_card"
            className="min-h-11 lg:min-h-9"
          >
            What changed at {company.ticker || company.name} in the past{" "}
            {windowDays} days?
          </AskSocratesLink>
        </span>
      )}
    </div>
  );
}

/* ---------- main component ---------- */

interface DailyBriefingProps {
  briefing: Briefing | null;
  loading: boolean;
  error: string | null;
  /** The visit marker as this page load found it (useBriefing). */
  lastVisit: string | null | undefined;
  /** Re-read the briefing after a watchlist change. */
  onRefresh: () => Promise<void> | void;
  briefingEmail: boolean;
  weeklyEmail: boolean;
  emailBusy: EmailKind | null;
  onSetEmail: (kind: EmailKind, enabled: boolean) => void;
}

export default function DailyBriefing({
  briefing,
  loading,
  error,
  lastVisit,
  onRefresh,
  briefingEmail,
  weeklyEmail,
  emailBusy,
  onSetEmail,
}: DailyBriefingProps) {
  const { user, accessToken } = useAuth();
  const [managing, setManaging] = useState(false);
  const [busy, setBusy] = useState(false);
  // The metal picker, from the empty state's "Pick your metals".
  const [picker, setPicker] = useState(false);

  const handleToggle = async (companyId: number, watch: boolean) => {
    if (!accessToken || busy) return;
    setBusy(true);
    try {
      const res = await watchlistAPI.toggle(companyId, accessToken, watch);
      // Keep every Watch star on the page (the "Start here" list among
      // them) in step with the change made here.
      setWatchedLocally(companyId, res.watched);
      await onRefresh();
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

  const onboarding = briefing.onboarding;
  const activeCompanies = briefing.companies.filter((c) => c.has_activity);
  const quietCompanies = briefing.companies.filter((c) => !c.has_activity);
  const standout =
    briefing.stats.top_gainer && briefing.stats.top_gainer.change_pct >= 3
      ? briefing.stats.top_gainer
      : null;

  // The up / down pills count the last session, named by its weekday, as
  // the cards' large figures do; a briefing with no session on it counts
  // the window.
  const sessionDay = briefing.session_date
    ? weekdayShort(briefing.session_date)
    : null;
  const upLabel = sessionDay
    ? `${briefing.stats.day_up ?? 0} up ${sessionDay}`
    : `${briefing.stats.movers_up} up`;
  const downLabel = sessionDay
    ? `${briefing.stats.day_down ?? 0} down ${sessionDay}`
    : `${briefing.stats.movers_down} down`;

  const watchCount = onboarding?.watch_count ?? briefing.company_count;
  const showIndexHint =
    watchCount >= HINT_INDEX_MIN_WATCHED &&
    activeCompanies.some((c) => c.index);
  const showXrayHint =
    (onboarding?.briefing_emails_received ?? 0) >=
    HINT_XRAY_MIN_BRIEFING_EMAILS;
  const showAskHint =
    (onboarding?.account_age_days ?? 0) >= HINT_ASK_MIN_ACCOUNT_DAYS;
  const xrayHref = `/investor-tools/portfolio-xray?company_ids=${briefing.companies
    .map((c) => c.company_id)
    .join(",")}`;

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
          {lastVisit && (
            <p className="text-sm text-slate-400 mt-0.5">
              Your last briefing was {sinceLastVisit(lastVisit)}.
            </p>
          )}
        </div>
        <button
          type="button"
          onClick={() => setManaging((m) => !m)}
          className="min-h-11 lg:min-h-0 text-sm text-slate-400 hover:text-gold-400 border border-slate-700/50 hover:border-gold-500/40 rounded-lg px-3 py-1.5 transition-all"
        >
          {managing ? "Done" : "Manage watchlist"}
        </button>
      </div>

      {/* New features, with or without a watchlist: each one shows for 30
          days from launch, and stops once the member has used it. */}
      {briefing.announcements?.map((a) => (
        <Link
          key={a.key}
          href={a.href}
          onClick={() => trackDashboard("hint_click", { hint: `new_${a.key}` })}
          className="relative mb-4 flex min-h-11 flex-wrap items-center justify-between gap-x-4 gap-y-1 rounded-lg border border-gold-500/40 bg-gold-500/10 px-4 py-3 text-sm text-slate-200 transition-colors hover:border-gold-500/70"
        >
          <span>
            <span className="mr-2 rounded bg-gold-500 px-1.5 py-px text-[10px] font-semibold uppercase tracking-widest text-slate-900">
              New
            </span>
            <strong className="text-gold-300">{a.title}.</strong> {a.text}
          </span>
          <span className="shrink-0 text-gold-400">{a.cta} →</span>
        </Link>
      ))}

      {/* ===== EMPTY STATE ===== */}
      {!briefing.has_watchlist ? (
        <div className="relative">
          <p className="text-slate-300 mb-1">{WATCHLIST_EMPTY}</p>
          <p className="text-sm text-slate-500 mb-3 max-w-2xl">
            Add the mining companies you&apos;re tracking and their price moves,
            news releases, financings and new technical reports show here every
            time you visit.
          </p>
          {accessToken && (
            <>
              <button
                type="button"
                onClick={() => {
                  trackDashboard("hint_click", { hint: "empty_pick_metals" });
                  setPicker(true);
                }}
                className="mb-4 inline-flex min-h-11 items-center font-medium text-gold-400 hover:text-gold-300"
              >
                Pick your metals &rarr;
              </button>
              <WatchlistManager
                watched={[]}
                busy={busy}
                onToggle={handleToggle}
              />
            </>
          )}
          {picker && (
            <WatchlistPickerModal
              surface="dashboard_empty"
              heading="The companies you follow"
              onClose={(added) => {
                setPicker(false);
                if (added > 0) void onRefresh();
              }}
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
          {/* The opening line: a template whose condition holds on this
              briefing, picked per reader and day by the server. */}
          {briefing.opener && (
            <p
              data-testid="briefing-opener"
              className="text-sm italic text-gold-400/90"
            >
              {briefing.opener.text}
            </p>
          )}

          {/* headline */}
          {briefing.headline && (
            <p className="text-lg text-slate-200 leading-relaxed">
              {briefing.headline}
            </p>
          )}

          {/* After the bell and before the day's closes are stored: say
              which day the figures are from (lib/emptyStates.ts). */}
          {briefing.closes_pending && briefing.session_date && (
            <p data-testid="closes-pending" className="text-sm text-slate-400">
              {closesPendingLine(briefing.session_date)}
            </p>
          )}

          {/* stat strip */}
          <div className="flex flex-wrap gap-2.5">
            <Stat label={upLabel} tone="up" />
            <Stat label={downLabel} tone="down" />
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
                Standout over {briefing.window_days} days —{" "}
                <Link
                  href={companyHref({
                    id: standout.company_id,
                    slug: standout.slug,
                  })}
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

          {/* staged hint: what the "vs" line on each card means */}
          {showIndexHint && (
            <p className="text-xs text-slate-400 leading-relaxed max-w-3xl">
              The &ldquo;vs&rdquo; line on a card sets the company&apos;s{" "}
              {briefing.window_days} days against its own JMI index over the
              same dates: ahead of the index means it beat its commodity peers,
              not just the market.{" "}
              <Link
                href="/indexes/methodology"
                onClick={() =>
                  trackDashboard("hint_click", { hint: "index_compare" })
                }
                className="text-gold-400 hover:text-gold-300"
              >
                How the indexes are built
              </Link>
            </p>
          )}

          {/* active company cards */}
          {activeCompanies.length > 0 ? (
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
              {activeCompanies.map((c) => (
                <CompanyCard
                  key={c.company_id}
                  company={c}
                  askHint={showAskHint}
                  windowDays={briefing.window_days}
                  sessionDate={briefing.session_date}
                  discuss
                />
              ))}
            </div>
          ) : (
            <p className="text-sm text-slate-500">
              No notable activity across your watchlist in the past{" "}
              {briefing.window_days} days — a good moment to scan for new ideas.
            </p>
          )}

          {/* quiet companies */}
          {quietCompanies.length > 0 && (
            <p className="text-xs text-slate-500">
              <span className="text-slate-400">Also watching:</span>{" "}
              {quietCompanies.map((c, i) => (
                <span key={c.company_id}>
                  <Link
                    href={companyHref({ id: c.company_id, slug: c.slug })}
                    className="hover:text-gold-400"
                  >
                    {c.ticker || c.name}
                  </Link>
                  {i < quietCompanies.length - 1 ? " · " : ""}
                </span>
              ))}
            </p>
          )}

          {/* staged hint: the watchlist through Portfolio X-Ray, once the
              reader has had a Saturday email */}
          {showXrayHint && (
            <Link
              href={xrayHref}
              onClick={() =>
                trackDashboard("hint_click", { hint: "portfolio_xray" })
              }
              className="flex min-h-11 items-center justify-between gap-3 rounded-lg border border-gold-500/25 bg-gold-500/5 px-4 py-2.5 text-sm text-slate-200 transition-colors hover:border-gold-500/50"
            >
              <span>
                Run Portfolio X-Ray on your watchlist: concentration by
                commodity, stage and jurisdiction.
              </span>
              <span className="shrink-0 text-gold-400">Open →</span>
            </Link>
          )}
        </div>
      )}

      {/* The email switches, with or without a watchlist: the Saturday email
          is worth turning on before the first company is added, and the
          Friday report does not depend on a watchlist at all. */}
      <div className="relative mt-5 space-y-2">
        <EmailSwitch
          label="✉️ Email me my watchlist briefing every Saturday morning"
          description={
            briefing.has_watchlist
              ? undefined
              : "It starts with the first company you watch."
          }
          checked={briefingEmail}
          busy={emailBusy === "briefing"}
          onChange={(next) => onSetEmail("briefing", next)}
          name="Saturday watchlist briefing email"
        />
        <EmailSwitch
          label="📰 Email me the Weekly Snapshot every Friday"
          checked={weeklyEmail}
          busy={emailBusy === "weekly_report"}
          onChange={(next) => onSetEmail("weekly_report", next)}
          name="Friday Weekly Snapshot email"
        />
        <p className="text-xs text-slate-500">
          Daily alerts and what they include are in{" "}
          <Link
            href="/account/notifications"
            className="text-gold-400 hover:text-gold-300"
          >
            notification settings
          </Link>
          .
        </p>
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
