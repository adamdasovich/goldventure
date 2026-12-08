/**
 * What Socrates can do, in his own words: his answer to "What are your
 * capabilities?" on 2026-12-01, which the owner adopted as what the header's
 * "See what Socrates can do" button shows (components/AskAssistantButton.tsx
 * opens the pop-up on it). It is shown, never asked: no question is sent and
 * none of the day's three is spent. The same question asked on 2026-11-26
 * had spent one and returned a 285-word list from the hero's old pill.
 *
 * Three additions to his answer, each a tool he has: a company's corporate
 * presentation, fact sheet and own website (documents_search /
 * documents_list kind "presentation", company_web_read, 2026-11-30); the
 * watchlist briefing (insights_daily_briefing) and the Saturday re-ask
 * (SocratesDialogue.recurring_weekly); and the sources every answer lists.
 *
 * A capability named here is a promise: keep it in step with the tools, and
 * take a line out when a tool is retired.
 *
 * Since 2026-12-08 the sections are also the "What he can do" list in
 * /ask-socrates's server HTML and its JSON-LD `featureList`, which is what
 * search engines read of him: after changing them, move "/ask-socrates" in
 * lib/routeLastModified.ts so the sitemap and the IndexNow sweep carry it.
 */

export interface CapabilitySection {
  title: string;
  items: string[];
}

export const CAPABILITIES_INTRO =
  "I'm Socrates, Junior Mining Intelligence's research assistant — built on Claude, grounded in the platform's own data rather than general web knowledge. Here's what I can do:";

export const CAPABILITY_SECTIONS: CapabilitySection[] = [
  {
    title: "Company research",
    items: [
      "Pull a full dossier on any junior miner: identity, listing, price, market cap, projects, resources, latest news, financings, insiders, management, and filings on file.",
      "Dig into specific news releases, technical reports (NI 43-101, PEA/PFS/FS), financial statements, and management circulars (executive pay, director nominees, governance).",
      "Read a company's latest corporate presentation or fact sheet, or a page or PDF on its own website.",
    ],
  },
  {
    title: "Screening and comparison",
    items: [
      "Screen companies by commodity, country, exchange, stage, market-cap band, completed study, or insider buying.",
      "Compare share-price performance across companies, check peer valuation (cap per resource ounce), liquidity, and dilution history.",
    ],
  },
  {
    title: "People and insiders",
    items: [
      "Look up a named person — their board/management roles, SEDI insider filings, and every release mentioning them.",
      "Track sector-wide or company-specific insider buying/selling, and which placements insiders took up.",
    ],
  },
  {
    title: "Markets and sector context",
    items: [
      "Current and historical metal prices, the JMI junior mining indexes and their constituents, top stock movers, capital-flow trends, and the Friday Weekly Snapshot.",
      "Trade-press industry news (separate from company self-reported releases).",
    ],
  },
  {
    title: "Keeping you current",
    items: [
      "Brief you on your watchlist: how each company you watch moved in its last session and over the past 7 days.",
      'Ask one of your questions again every Saturday and email you the new answer ("Ask this every Saturday" under an answer).',
    ],
  },
  {
    title: "Other",
    items: [
      "Service providers and dealers (labs, drillers, consultants, underwriters) and their track record of mentions.",
      "Properties listed for sale/option/JV on the Prospectors EX exchange.",
      "Upcoming company events (webinars, AGMs, conferences).",
      "Glossary and guides explaining mining terms and how to use the platform's tools.",
    ],
  },
];

export const CAPABILITIES_SOURCES =
  "Every answer lists its sources: the releases, filings and pages I read, so each figure can be checked.";

/** Follows a bold "What I won't do:". */
export const CAPABILITIES_WONT =
  "recommend buying or selling, give price targets, or pass judgment (cheap, distressed, a takeover target). I report the figures and filings' own language, and leave conclusions to you.";

/** The header button's words, and its accessible name. */
export const CAPABILITIES_LABEL = "See what Socrates can do";
