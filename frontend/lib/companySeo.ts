/**
 * Title and meta description for a company profile.
 *
 * Search Console (Jun–Sep 2026) shows profiles surfacing for company-name and
 * ticker queries — "midnight sun mining corp", "mma.v", "whiterock lithium",
 * "provenance gold", "midnight sun copper tsxv:mma recent press releases" —
 * at positions 7–35 with almost no clicks. The previous template
 * ("{name} ({ticker}) — Gold Exploration", identical suffix on 240 of 390
 * pages, description = first 155 chars of scraped boilerplate) matched none
 * of that vocabulary. This one leads with the exchange-qualified ticker and
 * the words those searchers use: stock, news, projects.
 *
 * Only fields that are reliable on the detail endpoint are used. Project
 * country/province are NOT — they are wrong often enough (Chilean projects
 * tagged Canada, Australian ones tagged USA) that publishing them in a
 * snippet would be publishing errors.
 */

type SeoProject = {
  name?: string | null;
  primary_commodity?: string | null;
  is_flagship?: boolean | null;
};

export type SeoCompany = {
  name: string;
  /** "public" | "private". Only trusted in the negative: several listed
   *  companies are stored as private, so a ticker always wins over it. */
  status?: string | null;
  ticker_symbol?: string | null;
  exchange?: string | null;
  description?: string | null;
  projects?: SeoProject[] | null;
};

const EXCHANGE_LABELS: Record<string, string> = {
  tsxv: "TSXV",
  tsx: "TSX",
  cse: "CSE",
  asx: "ASX",
  aim: "AIM",
  lse: "LSE",
  otc: "OTC",
  otcqb: "OTCQB",
  otcqx: "OTCQX",
  nyse: "NYSE",
  nyse_american: "NYSE American",
  nasdaq: "NASDAQ",
};

// Ticker suffixes that only restate the exchange ("MMA.V" on TSXV).
const EXCHANGE_TICKER_SUFFIXES: Record<string, string[]> = {
  tsxv: [".V"],
  tsx: [".TO"],
  cse: [".CN", ".C"],
  asx: [".AX"],
  aim: [".L"],
  lse: [".L"],
};

const COMMODITY_LABELS: Record<string, string> = {
  ree: "rare earths",
  pgm: "PGM",
  pgms: "PGM",
  "rare earth": "rare earths",
  "rare earths": "rare earths",
};

// Values that were typed into the ticker field in place of a ticker.
const TICKER_PLACEHOLDERS = new Set([
  "unknown",
  "n/a",
  "na",
  "none",
  "tbd",
  "tba",
  "pending",
  "private",
  "-",
]);
const TICKER_SHAPE = /^[A-Z0-9][A-Z0-9.-]{0,9}$/;

const MAX_DESCRIPTION = 160;
const MAX_TITLE = 70;

export function exchangeLabel(exchange?: string | null): string {
  const key = (exchange || "").trim().toLowerCase();
  // "other" is the catch-all choice for exchanges the model does not list
  // (NYSE American, for one); it is not a label a reader should ever see.
  if (!key || key === "other") return "";
  return EXCHANGE_LABELS[key] || key.toUpperCase();
}

/** Ticker as it should read next to its exchange: "MMA.V" on TSXV → "MMA". */
export function displayTicker(company: SeoCompany): string {
  let ticker = (company.ticker_symbol || "").trim().toUpperCase();
  if (
    !ticker ||
    TICKER_PLACEHOLDERS.has(ticker.toLowerCase()) ||
    !TICKER_SHAPE.test(ticker)
  )
    return "";
  const key = (company.exchange || "").trim().toLowerCase();
  for (const suffix of EXCHANGE_TICKER_SUFFIXES[key] || []) {
    if (ticker.endsWith(suffix) && ticker.length > suffix.length) {
      ticker = ticker.slice(0, -suffix.length);
      break;
    }
  }
  return ticker;
}

/** "TSXV: GQC", or just "GQC" when the exchange is unknown, or "". */
export function tickerLine(company: SeoCompany): string {
  const ticker = displayTicker(company);
  if (!ticker) return "";
  const exchange = exchangeLabel(company.exchange);
  return exchange ? `${exchange}: ${ticker}` : ticker;
}

function orderedProjects(company: SeoCompany): SeoProject[] {
  const projects = Array.isArray(company.projects) ? company.projects : [];
  return [...projects].sort(
    (a, b) => Number(Boolean(b.is_flagship)) - Number(Boolean(a.is_flagship)),
  );
}

/** Lower-case commodity word ("gold", "rare earths"), or "" when unknown. */
export function primaryCommodity(company: SeoCompany): string {
  for (const project of orderedProjects(company)) {
    const raw = (project.primary_commodity || "").trim().toLowerCase();
    if (!raw || raw === "other") continue;
    return COMMODITY_LABELS[raw] || raw;
  }
  return "";
}

/** Private with no ticker: no listing to describe, so say so. */
export function isPrivate(company: SeoCompany): boolean {
  return (
    (company.status || "").trim().toLowerCase() === "private" &&
    !displayTicker(company)
  );
}

function capitalize(word: string): string {
  if (!word) return word;
  if (word === word.toUpperCase()) return word; // "PGM"
  return word.charAt(0).toUpperCase() + word.slice(1);
}

function projectNames(company: SeoCompany, limit: number): string[] {
  const seen = new Set<string>();
  const names: string[] = [];
  for (const project of orderedProjects(company)) {
    const name = (project.name || "").replace(/\s+/g, " ").trim();
    if (!name || seen.has(name.toLowerCase())) continue;
    seen.add(name.toLowerCase());
    names.push(name);
    if (names.length >= limit) break;
  }
  return names;
}

function truncateAtWord(text: string, max: number): string {
  if (text.length <= max) return text;
  const cut = text.slice(0, max - 1);
  const boundary = cut.lastIndexOf(" ");
  return `${cut.slice(0, boundary > 40 ? boundary : cut.length).replace(/[,;:—-]+$/, "")}…`;
}

export function companyTitle(company: SeoCompany): string {
  const name = company.name.trim();
  const ticker = tickerLine(company);
  if (ticker) {
    const full = `${name} (${ticker}) Stock, News & Projects`;
    if (full.length <= MAX_TITLE) return full;
    return `${name} (${ticker}) Stock & News`;
  }
  const commodity = primaryCommodity(company);
  const priv = isPrivate(company);
  const kind = commodity
    ? `${priv ? "Private " : ""}${capitalize(commodity)} Exploration`
    : priv
      ? "Private Exploration"
      : "Mineral Exploration";
  const full = `${name} — ${kind} Company: News & Projects`;
  return full.length <= MAX_TITLE ? full : `${name} — ${kind} Company`;
}

export function companyDescription(company: SeoCompany): string {
  const name = company.name.trim();
  const ticker = tickerLine(company);
  const commodity = primaryCommodity(company);
  // Short lead and tail on purpose: the project names are what make the
  // snippet unique, and they only fit if the boilerplate around them is lean.
  const lead = `${name}${ticker ? ` (${ticker})` : ""} is a ${
    isPrivate(company) ? "privately held " : ""
  }${commodity ? `${commodity} mining` : "mineral exploration"} company`;
  const tail = " News releases, financings & NI 43-101 reports.";

  // Project names give each snippet something no other profile has. Drop
  // them one at a time until the whole thing fits a normal SERP snippet.
  for (let count = 3; count >= 1; count--) {
    const names = projectNames(company, count);
    if (names.length === 0) break;
    const projects = ` with projects including ${names.join(", ")}.`;
    const candidate = `${lead}${projects}${tail}`;
    if (candidate.length <= MAX_DESCRIPTION) return candidate;
  }

  // No project names: the lead and the short tail came to about 108
  // characters (Bing reports descriptions under ~120 as short, 2026-12-08,
  // lib/metaDescription.ts), so the tail names what the profile holds.
  // Insider filings come from SEDI, so only for a Canadian listing.
  const canadian = ["tsx", "tsxv", "cse"].includes(
    (company.exchange || "").toLowerCase(),
  );
  const longTail = canadian
    ? " News releases, financings, insider filings and NI 43-101 technical reports on file."
    : " News releases, financings and NI 43-101 technical reports on file.";
  for (const t of [longTail, tail]) {
    const plain = `${lead}.${t}`;
    if (plain.length <= MAX_DESCRIPTION) return plain;
  }
  return truncateAtWord(`${lead}.${tail}`, MAX_DESCRIPTION);
}
