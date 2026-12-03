"use client";

import { useState } from "react";
import { useHydrated } from "@/hooks/useHydrated";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { openAskEditor } from "@/components/AskEditorWidget";
import { AVAILABLE_TOOL_COUNT } from "@/app/investor-tools/toolCount";
import { DATA_EXPORTS_NEW_UNTIL } from "@/lib/dataExportsGuide";
import { ASK_SOCRATES_PATH, SOCRATES_ANSWERS_PATH } from "@/lib/socrates";
import { trackMapClick, trackSocrates } from "@/lib/analytics";
import { useAuth } from "@/contexts/AuthContext";
import {
  PLATFORM_STATS_FALLBACK,
  fmtCount,
  fmtRefresh,
  type PlatformStats,
} from "@/lib/platformStats";
import { goldCtaClasses } from "@/components/ui/Button";

/* ─── The Platform Map ───
   One diagram for the whole product: Ask Socrates sits at the top as the
   way into the library, with the sources he reads listed inside his card,
   and every user-facing feature hangs below in six job-based clusters, two
   rows of three on a wide screen: Research, Markets and Financings, then
   Stay Current, Connect and Learn. The connector means the features draw
   on the same library he answers from, not that he runs them; the card's
   copy says so in those terms.

   The top card was "The Intelligence Engine" until 2026-11-03: a second
   name pitching what Socrates does, above a flagship "Ask Socrates" card
   that said it again. It became his card and the duplicate left the
   Ask & Analyze cluster.

   The clusters were re-cut the same day. Five columns had the markets
   pages (indexes, insiders, metals) nowhere on the map, the financing
   pages under names the header did not use, and three cards that went
   somewhere else: Data Export and Company Forums both opened /companies
   (the export button lives there, and HOW_IT_WORKS says so; forums are
   per company with no index of their own), and Privacy is in the footer.
   The financing cards now carry the header's names, in the order a round
   lives.

   Every card is a link to the real route, so the map doubles as navigation,
   and every click is counted as `map_click` with the card's key. It used
   to select a card and explain it in a detail panel at the bottom; on a
   phone that panel sat ~500px below the tap, so nothing visibly happened.
   Used on the homepage and on /platform. */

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
  "Research",
  "Markets",
  "Financings",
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
  /** Where the card goes for a signed-in visitor, when that differs. */
  signedInHref?: string;
  /** Opens the Message the Editor panel instead of navigating. */
  editor?: boolean;
  /** Last day (YYYY-MM-DD, Toronto) the card carries a "New" label. */
  newUntil?: string;
  /** Shown only to a signed-in member. The server's HTML has no session, so
   *  such a card appears once the page knows who is reading. */
  membersOnly?: boolean;
  /** Hidden from a signed-in member: the Daily Briefing card, whose member
   *  destination is the Dashboard card's (2026-12-02). */
  visitorsOnly?: boolean;
}

/* Keys are the analytics `key`; the ones that predate the 2026-11-03 re-cut
   (companies, tools, financings, closed, exchange, briefing, ...) kept their
   names so the counts stay comparable across it. */
const NODES: MapNode[] = [
  {
    key: "companies",
    cluster: "Research",
    title: "Company Directory",
    sub: "Hundreds of junior miners: profile, news, filings",
    flagship: true,
    href: "/companies",
  },
  {
    key: "tools",
    cluster: "Research",
    title: "Investor Tools Suite",
    sub: `${AVAILABLE_TOOL_COUNT} screeners & analyzers`,
    href: "/investor-tools",
  },
  {
    key: "data_exports",
    cluster: "Research",
    title: "Data Exports",
    sub: "Ten datasets as CSV for Excel or Sheets",
    href: "/data-exports",
    newUntil: DATA_EXPORTS_NEW_UNTIL,
  },
  {
    key: "answers",
    cluster: "Research",
    title: "Published Answers",
    sub: "Questions Socrates answered, with sources",
    href: SOCRATES_ANSWERS_PATH,
  },
  // Last of Research (the owner, 2026-12-01; it sat second).
  {
    key: "services",
    cluster: "Research",
    title: "Service Directory",
    sub: "Labs, drillers, consultants and dealers, from the releases that name them",
    href: "/services",
  },
  {
    key: "indexes",
    cluster: "Markets",
    title: "JMI Indexes",
    sub: "Junior mining benchmarks by metal, calculated every trading day",
    href: "/indexes",
  },
  {
    key: "insiders",
    cluster: "Markets",
    title: "Insider Activity",
    sub: "Who is buying their own stock, from SEDI filings",
    href: "/insiders",
  },
  {
    key: "metals",
    cluster: "Markets",
    title: "Metals Prices",
    sub: "Gold, silver, copper, uranium and more, with charts",
    href: "/metals",
  },
  {
    key: "financings",
    cluster: "Financings",
    title: "Open Financings",
    sub: "Rounds still raising money",
    flagship: true,
    href: "/open-financings",
  },
  {
    key: "portal",
    cluster: "Financings",
    title: "Placement Portal",
    sub: "Accredited investors: qualify and subscribe",
    href: "/financial-hub",
  },
  {
    key: "closed",
    cluster: "Financings",
    title: "Closed Financings",
    sub: "Every closed round, with its terms",
    href: "/closed-financings",
  },
  {
    key: "roundup",
    cluster: "Financings",
    title: "Weekly Financing Roundup",
    sub: "The week's raises in one report",
    href: "/reports/financings",
  },
  // A member's own page, first of Stay Current (the owner, 2026-12-01).
  {
    key: "dashboard",
    cluster: "Stay Current",
    title: "Dashboard",
    sub: "Your watchlist, its moves and the daily briefing",
    href: "/dashboard",
    membersOnly: true,
  },
  {
    key: "briefing",
    cluster: "Stay Current",
    title: "Daily Briefing",
    sub: "What changed at the companies you watch",
    // The briefing itself is on the dashboard; /daily-briefing explains it
    // to someone without an account.
    href: "/daily-briefing",
    signedInHref: "/dashboard",
    visitorsOnly: true,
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
    sub: "The industry's week in one report, Fridays after close",
    href: "/reports/weekly",
  },
  {
    key: "core-shack",
    cluster: "Stay Current",
    title: "The Core Shack",
    sub: "One junior a week, labelled as paid, beside our own data on it",
    href: "/core-shack",
  },
  // The forums' index (the owner, 2026-12-01). Until then the map had no
  // forum card: the old "Company Forums" card opened /companies, there
  // being no index of the per-company forums.
  {
    key: "forums",
    cluster: "Connect",
    title: "Community Forum",
    sub: "The busiest company forums, and any company's by name or ticker",
    href: "/forums",
  },
  {
    key: "events",
    cluster: "Connect",
    title: "Live Company Events",
    sub: "Company webinars and presentations, running or scheduled",
    href: "/#happening-now",
  },
  {
    key: "editor",
    cluster: "Connect",
    title: "Message the Editor",
    sub: "A person reads and replies: ask where a number came from, or say what to build next",
    editor: true,
  },
  {
    key: "exchange",
    cluster: "Connect",
    title: "Prospectors EX",
    sub: "Mineral claims for sale; list yours free",
    href: "/properties",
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
      `${fmtCount(s.glossary_terms)} mining and financing terms, from assay to NI 43-101`,
    href: "/glossary",
  },
  {
    key: "store",
    cluster: "Learn",
    title: "Store",
    sub: "Mineral specimens, field gear and a resource library",
    href: "/store",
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
    body: "Socrates reads the meaning of a question, not just keywords, so he finds the right passage across tens of thousands of documents. Ask which gold explorers in Nevada raised money this quarter and get a list, with the filings it came from.",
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
    body: "The screeners, the financing pages, the news archive and company pages draw on the same library Socrates reads, for when you would rather browse than ask.",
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
  today,
  socratesCard = true,
}: {
  /** Live counts from lib/platformStats.ts; the server page passes them. */
  stats?: PlatformStats;
  /** Toronto's date from the server page (lib/format todayToronto), for the
   *  "New" labels; a client render must not read the clock. */
  today?: string;
  /** false: a "Platform Map" heading instead of the Socrates card and its
   *  connector. The homepage, since 2026-11-09: the hero's "See what
   *  Socrates can do!" button made the card redundant there, and its
   *  "Read published answers" link moved under the map. */
  socratesCard?: boolean;
}) {
  const s = stats ?? PLATFORM_STATS_FALLBACK;
  const [expanded, setExpanded] = useState(false);
  const pathname = usePathname();
  const { user } = useAuth();
  // "Today" / "Yesterday" are the reader's clock: the server's HTML and the
  // render that hydrates it carry the date, so they agree at midnight.
  const hydrated = useHydrated();

  return (
    /* data-editor-launcher-avoid: the Message the Editor launcher hides
       while the map is under it, rather than sit on the Socrates card's
       controls (on /platform at 390x844 it covered "Ask a question" at first
       paint) or on the feature cards that end a desktop's first screen
       ("Open Financings" at 1280x800). The map carries its own Message the
       Editor card, so nothing is lost while it is in view. */
    <div
      data-editor-launcher-avoid
      /* The homepage's map (the heading, no Socrates card): 16px over the
         heading and 12px under it below sm, where the owner wanted the
         phone's height back (2026-12-01); /platform's is unchanged. */
      className={`relative overflow-hidden rounded-2xl border border-slate-700/50 bg-[#0a1120] px-4 sm:px-7 ${
        socratesCard ? "py-8" : "pt-4 pb-8 sm:pt-8"
      }`}
    >
      {/* Faint gold wash behind the Socrates card, echoing the hero's mascot glow. */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -top-1/3 left-1/2 h-2/3 w-[120%] -translate-x-1/2 bg-[radial-gradient(ellipse_at_center,rgba(212,161,42,0.10),transparent_65%)]"
      />

      {!socratesCard && (
        <h2 className="relative mb-3 text-center font-display text-lg font-bold tracking-tight text-gold-400 sm:mb-5 sm:text-xl">
          Platform Map
        </h2>
      )}

      {/* ── Ask Socrates ── */}
      {/* Collapsed: three sentences, one live line, a row of two pills
          (ask, see how it works), which wraps to two rows on a 320px phone,
          and a text link to his published answers; a third pill would have
          made that three rows.
          It used to print six counts and the crawl schedule, which took most
          of a phone screen and said nothing about what the thing does for a
          reader. The
          sources it reads now sit inside the expanded view; before that they
          were a row of pills above the card, which wrapped to four rows on a
          phone and pushed the card — the point of the map — off the first
          screen. */}
      {socratesCard && (
        <>
          <div className="relative rounded-2xl border border-gold-500/50 bg-linear-to-br from-gold-500/15 to-gold-500/5 px-5 py-5 text-center shadow-[0_4px_30px_rgba(212,161,42,0.18)] sm:px-6">
            <h2 className="font-display text-lg font-bold tracking-tight text-gold-400 sm:text-xl">
              Ask Socrates
            </h2>
            {/* max-w-2xl. Since 2026-11-27 the middle two sentences are the
            one description of Socrates the site uses wherever it introduces
            him, and the last gives the one answer time it states. */}
            <p className="mx-auto mt-2 max-w-2xl text-sm leading-relaxed text-slate-300">
              Hundreds of junior mining companies, with their press releases,
              financings and technical reports, in one library refreshed every
              morning. Ask Socrates is the site&apos;s research assistant. Ask
              about any junior miner and he answers from the releases, filings
              and insider reports, with his sources listed. Nothing else in the
              sector can do that. An answer usually takes 10 to 40 seconds.
            </p>

            {/* One live line proves the library is real. Read from the API,
            never typed: a figure typed here is wrong by the next crawl. Not
            "real-time": the crawls run on a schedule, and the stamp proves
            it ran. */}
            <p className="mt-3 font-mono text-[11px] text-slate-500">
              {fmtCount(s.companies)} companies
              {s.last_release_added && (
                <>
                  {" "}
                  · latest release filed{" "}
                  {fmtRefresh(s.last_release_added, hydrated)}
                </>
              )}
              {s.last_price_date && (
                <> · prices to {fmtRefresh(s.last_price_date, hydrated)}</>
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
                className={goldCtaClasses("rounded-full px-4 py-2")}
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

            <Link
              href={SOCRATES_ANSWERS_PATH}
              onClick={() => trackMapClick("socrates_answers")}
              className="mt-1 inline-flex min-h-11 items-center text-sm font-medium text-gold-400 transition-colors hover:text-gold-300"
            >
              Read published answers &rarr;
            </Link>

            {/* Always rendered, hidden when collapsed, so the button's
            aria-controls names an element that exists. max-w-xl, about 80
            characters a line: seven left-aligned paragraphs, the card's
            longest reading, which opens only on request, so the narrower
            width costs the collapsed card nothing. */}
            <div
              id="socrates-details"
              hidden={!expanded}
              className="mx-auto mt-4 max-w-xl border-t border-gold-500/20 pt-4 text-left"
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
                  Refreshed every morning at 7 AM ET · share prices at every
                  close · industry media three times a day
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
        </>
      )}

      {/* ── The features, grouped by what you want to do ── */}
      {/* Two rows of three at lg: six clusters in one row would leave each
          card too narrow for its line. */}
      <div className="relative grid grid-cols-1 gap-3 min-[375px]:grid-cols-2 sm:gap-4 lg:grid-cols-3 lg:gap-x-4 lg:gap-y-6">
        {CLUSTERS.map((cluster) => (
          <div key={cluster} className="flex flex-col gap-2">
            <p className="border-b border-slate-700/60 pb-1.5 font-mono text-[11px] uppercase tracking-[0.12em] text-slate-500">
              {cluster}
            </p>
            {NODES.filter(
              (n) =>
                n.cluster === cluster &&
                (!n.membersOnly || user) &&
                (!n.visitorsOnly || !user),
            ).map((n) => {
              const className = `block rounded-xl border px-3 py-2.5 text-left text-sm font-medium text-slate-100 transition-all hover:-translate-y-px ${
                n.flagship
                  ? "border-gold-500/50 bg-gold-500/10 hover:border-gold-400 hover:bg-gold-500/15"
                  : "border-slate-700/60 bg-white/5 hover:border-gold-500/40 hover:bg-white/9"
              }`;
              const isNew = Boolean(today && n.newUntil && today <= n.newUntil);
              const body = (
                <>
                  {n.flagship && (
                    <span className="mb-0.5 block font-mono text-[10px] uppercase tracking-widest text-gold-400">
                      Flagship
                    </span>
                  )}
                  {isNew && (
                    <span className="mb-0.5 block font-mono text-[10px] uppercase tracking-widest text-gold-400">
                      New
                    </span>
                  )}
                  {n.title}
                  <span className="mt-0.5 block text-xs font-normal text-slate-500">
                    {typeof n.sub === "function" ? n.sub(s) : n.sub}
                  </span>
                </>
              );
              const href = (user && n.signedInHref) || n.href;
              return n.editor ? (
                <button
                  key={n.key}
                  type="button"
                  onClick={() => {
                    trackMapClick(n.key);
                    openAskEditor();
                  }}
                  className={`w-full ${className}`}
                >
                  {body}
                </button>
              ) : (
                <Link
                  key={n.key}
                  href={href!}
                  onClick={() => trackMapClick(n.key)}
                  className={className}
                >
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
