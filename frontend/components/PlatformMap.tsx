"use client";

import { useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { openAskEditor } from "@/components/AskEditorWidget";
import { AVAILABLE_COUNT } from "@/app/investor-tools/tools";
import { ASK_SOCRATES_PATH } from "@/lib/socrates";
import { trackSocrates } from "@/lib/analytics";
import {
  PLATFORM_STATS_FALLBACK,
  fmtCount,
  fmtRefresh,
  type PlatformStats,
} from "@/lib/platformStats";

/* ─── The Platform Map ───
   One diagram for the whole product: Ask Socrates sits at the top as the
   way into the library, with the sources he reads listed inside his card,
   and every user-facing feature hangs below in five job-based clusters.
   The connector means the features draw on the same library he answers
   from, not that he runs them; the card's copy says so in those terms.

   The top card was "The Intelligence Engine" until 2026-11-03: a second
   name pitching what Socrates does, above a flagship "Ask Socrates" card
   that said it again. It became his card and the duplicate left the
   Ask & Analyze cluster.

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
  /** Real destination. Omitted only for the editor card, which opens in place. */
  href?: string;
  /** Opens the Message the Editor panel instead of navigating. */
  editor?: boolean;
}

const NODES: MapNode[] = [
  {
    key: "companies",
    cluster: "Ask & Analyze",
    title: "Company Directory",
    sub: "Hundreds of junior miners: profile, news, filings",
    flagship: true,
    href: "/companies",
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
    title: "In the Media",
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
    title: "Message the Editor",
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

/** What Socrates and his library do for a reader, revealed by "See how it
 *  works". Benefits first, mechanism second, no vendor terms: "reads the
 *  meaning of a question" rather than "vector search", "only answers from
 *  what is in the library" rather than "RAG". The six counts that used to
 *  sit on the card read as a database spec sheet; /platform still prints
 *  them, where there is room to explain what each one means. */
const HOW_IT_WORKS: { lead: string; body: string }[] = [
  {
    lead: "Hundreds of companies, one library.",
    body: "Profiles, press releases, open and closed financings, financial statements, technical reports, daily share prices and metal prices, for hundreds of junior mining companies and growing. Refreshed every morning, prices at every close.",
  },
  {
    lead: "Answers, not search results.",
    body: "Socrates reads the meaning of a question, not just keywords, so he finds the right passage across tens of thousands of documents in seconds. Ask which gold explorers in Nevada raised money this quarter and get a list, with the filings it came from.",
  },
  {
    lead: "He reads the source before he speaks.",
    body: "Socrates is built on Claude and only answers from what is in the library. Every answer cites the release or report it came from, so you can check him yourself. No other mining site works this way.",
  },
  {
    lead: "Ask the hard questions.",
    body: "Compare financing terms across a dozen companies, track a project through five years of releases, or pull the grade and tonnage section out of a 300-page technical report. Questions that used to take an afternoon take a minute.",
  },
  {
    lead: "Point-and-click when you prefer it.",
    body: "The screeners, the financing trackers, the news archive and company pages draw on the same library Socrates reads, for when you would rather browse than ask.",
  },
  {
    lead: "Take it with you.",
    body: "Any list you build can be exported as CSV for your own models, from the same library his answers come from.",
  },
  {
    lead: "See exactly what is inside.",
    body: "Every source Socrates reads is listed below, with a stamp for when it was last updated. You always know what an answer is based on, and what it is not.",
  },
];

export default function PlatformMap({
  stats,
}: {
  /** Live counts from lib/platformStats.ts; the server page passes them. */
  stats?: PlatformStats;
}) {
  const s = stats ?? PLATFORM_STATS_FALLBACK;
  const [expanded, setExpanded] = useState(false);
  const pathname = usePathname();

  return (
    <div className="relative overflow-hidden rounded-2xl border border-slate-700/50 bg-[#0a1120] px-4 py-8 sm:px-7">
      {/* Faint gold wash behind the Socrates card, echoing the hero's mascot glow. */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -top-1/3 left-1/2 h-2/3 w-[120%] -translate-x-1/2 bg-[radial-gradient(ellipse_at_center,rgba(212,161,42,0.10),transparent_65%)]"
      />

      {/* ── Ask Socrates ── */}
      {/* Collapsed: three sentences, one live line and a row of two pills
          (ask, see how it works), which wraps to two rows on a 320px phone.
          It used to print six counts and the crawl schedule, which took most
          of a phone screen and said nothing about what the thing does for a
          reader. The
          sources it reads now sit inside the expanded view; before that they
          were a row of pills above the card, which wrapped to four rows on a
          phone and pushed the card — the point of the map — off the first
          screen. */}
      <div className="relative mx-auto max-w-2xl rounded-2xl border border-gold-500/50 bg-linear-to-br from-gold-500/15 to-gold-500/5 px-5 py-5 text-center shadow-[0_4px_30px_rgba(212,161,42,0.18)] sm:px-6">
        <h2 className="font-display text-lg font-bold tracking-tight text-gold-400 sm:text-xl">
          Ask Socrates
        </h2>
        <p className="mx-auto mt-2 max-w-xl text-sm leading-relaxed text-slate-300">
          Hundreds of junior mining companies, with their press releases,
          financings and technical reports, in one library refreshed every
          morning. Ask Socrates a question in plain English and get a sourced
          answer in seconds, not a search results page. Nothing else in the
          sector can do that.
        </p>

        {/* One live line proves the library is real. Read from the API,
            never typed: a figure typed here is wrong by the next crawl. Not
            "real-time": the crawls run on a schedule, and the stamp proves
            it ran. */}
        <p className="mt-3 font-mono text-[11px] text-slate-500">
          {fmtCount(s.companies)} companies
          {s.last_release_added && (
            <> · latest release filed {fmtRefresh(s.last_release_added)}</>
          )}
          {s.last_price_date && (
            <> · prices to {fmtRefresh(s.last_price_date)}</>
          )}
        </p>

        <div className="mt-3 flex flex-wrap items-center justify-center gap-2">
          <Link
            href={ASK_SOCRATES_PATH}
            onClick={() =>
              trackSocrates("open", {
                surface: pathname === "/platform" ? "platform" : "home",
                via: "platform_map",
              })
            }
            className="inline-flex min-h-11 items-center rounded-full border border-gold-500/60 bg-gold-500/10 px-4 py-2 text-sm font-semibold text-gold-200 transition-colors hover:bg-gold-500/20"
          >
            Ask a question →
          </Link>
          <button
            type="button"
            onClick={() => setExpanded((v) => !v)}
            aria-expanded={expanded}
            aria-controls="socrates-details"
            className="inline-flex min-h-11 items-center gap-1.5 rounded-full border border-gold-500/40 px-4 py-2 text-sm font-medium text-gold-400 transition-colors hover:border-gold-400 hover:bg-gold-500/10"
          >
            {expanded ? "Show less" : "See how it works"}
            <span
              aria-hidden="true"
              className={`transition-transform ${expanded ? "rotate-180" : ""}`}
            >
              ▾
            </span>
          </button>
        </div>

        {/* Always rendered, hidden when collapsed, so the button's
            aria-controls names an element that exists. */}
        <div
          id="socrates-details"
          hidden={!expanded}
          className="mt-4 border-t border-gold-500/20 pt-4 text-left"
        >
          <ul className="space-y-3 text-sm leading-relaxed text-slate-300">
            {HOW_IT_WORKS.map(({ lead, body }) => (
              <li key={lead}>
                <span className="font-semibold text-slate-100">{lead}</span>{" "}
                {body}
              </li>
            ))}
          </ul>

          {/* The last bullet's proof: what it reads, and on what schedule. */}
          <div className="mt-4 border-t border-gold-500/20 pt-3 text-center text-xs leading-relaxed text-slate-400">
            <p>
              Refreshed every morning at 7 AM ET · share prices at every close ·
              industry media three times a day
            </p>
            <p className="mt-1 font-mono text-[11px] text-slate-500">
              {SOURCES.join(" · ")}
            </p>
          </div>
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
              return n.editor ? (
                <button
                  key={n.key}
                  type="button"
                  onClick={openAskEditor}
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
