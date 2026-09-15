"use client";

import Link from "next/link";
import { useAssistant } from "@/contexts/AssistantContext";
import { openAskEditor } from "@/components/AskEditorWidget";
import { AVAILABLE_COUNT } from "@/app/investor-tools/tools";
import {
  PLATFORM_STATS_FALLBACK,
  fmtCount,
  fmtRefresh,
  type PlatformStats,
} from "@/lib/platformStats";

/* ─── The Platform Map ───
   One diagram for the whole product: the database sits at the top as "The
   Intelligence Engine", with the sources it reads listed inside it, and
   every user-facing feature hangs below it in five job-based clusters. The
   shape is the argument — everything on the site draws from the one library.

   Every card is a link to the real route, so the map doubles as navigation.
   It used to select a card and explain it in a detail panel at the bottom;
   on a phone that panel sat ~500px below the tap, so nothing visibly
   happened. Used on the homepage and on /platform. */

const SOURCES = [
  "press releases",
  "open & closed financings",
  "financial statements",
  "technical reports",
  "daily stock data",
  "metal prices",
  "industry media",
];

const CLUSTERS = [
  "Ask & Analyze",
  "Invest",
  "Stay Current",
  "Connect",
  "Learn",
] as const;

type Cluster = (typeof CLUSTERS)[number];

interface MapNode {
  key: string;
  cluster: Cluster;
  title: string;
  /** A function when the line prints a live count from platform-stats. */
  sub: string | ((s: PlatformStats) => string);
  flagship?: boolean;
  /** Real destination. Omitted only for the assistant, which opens in place. */
  href?: string;
  /** Opens the assistant drawer instead of navigating. */
  assistant?: boolean;
  /** Opens the Ask the Editor panel instead of navigating. */
  editor?: boolean;
}

const NODES: MapNode[] = [
  {
    key: "companies",
    cluster: "Ask & Analyze",
    title: "Company Directory",
    sub: "Every junior miner: profile, news, filings",
    flagship: true,
    href: "/companies",
  },
  {
    key: "chat",
    cluster: "Ask & Analyze",
    title: "Claude Mining Assistant",
    sub: "Ask anything, get sourced answers",
    flagship: true,
    assistant: true,
  },
  {
    key: "tools",
    cluster: "Ask & Analyze",
    title: "Investor Tools Suite",
    sub: `${AVAILABLE_COUNT} purpose-built screeners`,
    href: "/investor-tools",
  },
  {
    key: "csv",
    cluster: "Ask & Analyze",
    title: "Data Export",
    sub: "Your dataset, as CSV",
    href: "/companies",
  },
  {
    key: "financings",
    cluster: "Invest",
    title: "Open Financing Tracker",
    sub: "Participate in live rounds",
    flagship: true,
    href: "/open-financings",
  },
  {
    key: "closed",
    cluster: "Invest",
    title: "Closed Financings Archive",
    sub: "Every closed deal, with terms",
    href: "/closed-financings",
  },
  {
    key: "exchange",
    cluster: "Invest",
    title: "Prospector's Exchange",
    sub: "Buy & sell mineral claims",
    href: "/properties",
  },
  {
    key: "briefing",
    cluster: "Stay Current",
    title: "Daily Briefing",
    sub: "Your companies, each morning",
    href: "/daily-briefing",
  },
  {
    key: "news",
    cluster: "Stay Current",
    title: "News",
    sub: "Every company's press releases, summarised daily and sorted by commodity",
    href: "/news",
  },
  {
    key: "industry-news",
    cluster: "Stay Current",
    title: "Latest Mining News",
    sub: "Trade-press coverage of discoveries, deals and market moves, refreshed three times a day",
    // The homepage feed section; same in-page anchor pattern as Live Events.
    href: "/#news-section",
  },
  {
    key: "weekly",
    cluster: "Stay Current",
    title: "Weekly Snapshot",
    sub: "Fridays after close",
    href: "/reports/weekly",
  },
  {
    key: "events",
    cluster: "Connect",
    title: "Live Company Events",
    sub: "Management Q&A, archived",
    href: "/#happening-now",
  },
  {
    key: "forums",
    cluster: "Connect",
    title: "Company Forums",
    sub: "Talk directly to management",
    href: "/companies",
  },
  {
    key: "editor",
    cluster: "Connect",
    title: "Ask the Editor",
    sub: "There is a person behind this site. Ask where a number came from, report what is broken, or say what to build next. Replies land in the same window.",
    editor: true,
  },
  {
    key: "guide",
    cluster: "Learn",
    title: "Investment Guides",
    sub: "From first trade to NI 43-101",
    href: "/guides",
  },
  {
    key: "glossary",
    cluster: "Learn",
    title: "Glossary",
    sub: (s) =>
      `${fmtCount(s.glossary_terms)} terms across geology, operations, finance, reporting and regulatory, from assay to NI 43-101. Members can suggest a term.`,
    href: "/glossary",
  },
  {
    key: "privacy",
    cluster: "Learn",
    title: "Privacy",
    sub: "What we collect, why we use it, who we share it with, how long we keep it, and how to reach us about your data.",
    href: "/privacy",
  },
];

/** The six figures the engine card prints, in reading order. */
type CountKey = {
  [K in keyof PlatformStats]: PlatformStats[K] extends number ? K : never;
}[keyof PlatformStats];
const ENGINE_FIGURES: { key: CountKey; label: string }[] = [
  { key: "companies", label: "Companies" },
  { key: "news_releases", label: "Press releases" },
  { key: "news_summaries", label: "AI summaries" },
  { key: "searchable_passages", label: "Searchable passages" },
  { key: "documents", label: "Technical documents" },
  { key: "price_records", label: "Daily price records" },
];

export default function PlatformMap({
  stats,
}: {
  /** Live counts from lib/platformStats.ts; the server page passes them. */
  stats?: PlatformStats;
}) {
  const s = stats ?? PLATFORM_STATS_FALLBACK;
  const { open: openAssistant } = useAssistant();

  return (
    <div className="relative overflow-hidden rounded-2xl border border-slate-700/50 bg-[#0a1120] px-4 py-8 sm:px-7">
      {/* Faint gold wash behind the engine, echoing the hero's mascot glow. */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -top-1/3 left-1/2 h-2/3 w-[120%] -translate-x-1/2 bg-[radial-gradient(ellipse_at_center,rgba(212,161,42,0.10),transparent_65%)]"
      />

      {/* ── The Engine ── */}
      {/* The sources it reads are one muted line inside the card. They used
          to be a row of pills above it, which wrapped to four rows on a
          phone and pushed the engine — the point of the map — off the first
          screen. */}
      <div className="relative mx-auto max-w-2xl rounded-2xl border border-gold-500/50 bg-linear-to-br from-gold-500/15 to-gold-500/5 px-5 py-5 text-center shadow-[0_4px_30px_rgba(212,161,42,0.18)] sm:px-6">
        <span className="font-display text-lg font-bold tracking-tight text-gold-400 sm:text-xl">
          The Intelligence Engine
        </span>
        <span className="mt-1 block text-sm text-slate-300">
          One private library of the junior mining sector, read by every card
          below.
        </span>

        {/* Live counts. Read from the API, never typed: a figure typed here
            is wrong by the next morning's crawl. */}
        <dl className="mt-4 grid grid-cols-2 gap-x-3 gap-y-3 sm:grid-cols-3">
          {ENGINE_FIGURES.map(({ key, label }) => (
            <div key={key}>
              <dt className="font-mono text-[11px] uppercase tracking-widest text-slate-500">
                {label}
              </dt>
              <dd className="font-display text-xl font-bold tabular-nums text-slate-100 sm:text-2xl">
                {fmtCount(s[key])}
              </dd>
            </div>
          ))}
        </dl>

        {/* Cadence and freshness, stated as facts. Not "real-time": the
            crawls run on a schedule, and the stamps prove it ran. */}
        <div className="mt-4 border-t border-gold-500/20 pt-3 text-xs leading-relaxed text-slate-400">
          <p>
            Refreshed every morning at 7 AM ET · share prices at every close ·
            industry media three times a day
          </p>
          {(s.last_release_added || s.last_price_date) && (
            <p className="mt-1 font-mono text-[11px] text-slate-500">
              {s.last_release_added && (
                <>Latest release filed {fmtRefresh(s.last_release_added)}</>
              )}
              {s.last_release_added && s.last_price_date && " · "}
              {s.last_price_date && (
                <>Latest price close {fmtRefresh(s.last_price_date)}</>
              )}
            </p>
          )}
          <p className="mt-1 font-mono text-[11px] text-slate-500">
            {SOURCES.join(" · ")}
          </p>
        </div>
      </div>

      <div
        aria-hidden="true"
        className="mx-auto my-3 h-8 w-px bg-linear-to-b from-gold-500/70 to-slate-700"
      />

      {/* ── The features, grouped by what you want to do ── */}
      <div className="relative grid grid-cols-1 gap-3 min-[375px]:grid-cols-2 sm:gap-4 lg:grid-cols-5 lg:gap-3.5">
        {CLUSTERS.map((cluster) => (
          <div key={cluster} className="flex flex-col gap-2">
            <p className="border-b border-slate-700/60 pb-1.5 font-mono text-[11px] uppercase tracking-[0.12em] text-slate-500">
              {cluster}
            </p>
            {NODES.filter((n) => n.cluster === cluster).map((n) => {
              const className = `block rounded-xl border px-3 py-2.5 text-left text-sm font-medium text-slate-100 transition-all hover:-translate-y-px ${
                n.flagship
                  ? "border-gold-500/50 bg-gold-500/10 hover:border-gold-400 hover:bg-gold-500/15"
                  : "border-slate-700/60 bg-white/5 hover:border-gold-500/40 hover:bg-white/9"
              }`;
              const body = (
                <>
                  {n.flagship && (
                    <span className="mb-0.5 block font-mono text-[10px] uppercase tracking-widest text-gold-400">
                      Flagship
                    </span>
                  )}
                  {n.title}
                  <span className="mt-0.5 block text-xs font-normal text-slate-500">
                    {typeof n.sub === "function" ? n.sub(s) : n.sub}
                  </span>
                </>
              );
              return n.assistant || n.editor ? (
                <button
                  key={n.key}
                  type="button"
                  onClick={() => (n.editor ? openAskEditor() : openAssistant())}
                  className={`w-full ${className}`}
                >
                  {body}
                </button>
              ) : (
                <Link key={n.key} href={n.href!} className={className}>
                  {body}
                </Link>
              );
            })}
          </div>
        ))}
      </div>
    </div>
  );
}
