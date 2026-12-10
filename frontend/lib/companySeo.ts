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
  /** The US trading symbol and its market (backend core/us_listing.py:
   *  read weekly from the company's own releases). */
  us_symbol?: string | null;
  us_market?: string | null;
};

export type UsListed = Pick<SeoCompany, "us_symbol" | "us_market">;

// us_market keys as a page prints them (the keys of US_MARKETS in
// backend core/us_listing.py: a key added there is added here).
const US_MARKET_LABELS: Record<string, string> = {
  otcqx: "OTCQX",
  otcqb: "OTCQB",
  otcid: "OTCID",
  pink: "OTC Pink",
  otc: "OTC",
  nyse_american: "NYSE American",
  nyse: "NYSE",
  nasdaq: "NASDAQ",
};
const US_SYMBOL_SHAPE = /^[A-Z]{1,5}$/;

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

/** "OTCQX: AUMBF" for readers in the United States (SEO plan, 2026-12-09:
 *  the US saw profiles at a better position than Canada and clicked a
 *  quarter as often; they named the home-exchange ticker only). The symbol
 *  alone when the market is not one we label; "" with none on file. */
export function usListingLine(company: UsListed): string {
  const symbol = (company.us_symbol || "").trim().toUpperCase();
  if (!US_SYMBOL_SHAPE.test(symbol)) return "";
  const market =
    US_MARKET_LABELS[(company.us_market || "").trim().toLowerCase()] || "";
  return market ? `${market}: ${symbol}` : symbol;
}

/** The same as Corporation.tickerSymbol writes the home listing:
 *  "OTCQX:AUMBF", "NYSEAmerican:SVM". */
export function usTickerSymbol(company: UsListed): string {
  const line = usListingLine(company);
  if (!line.includes(": ")) return line;
  const [market, symbol] = line.split(": ");
  return `${market.replace(/\s+/g, "")}:${symbol}`;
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
  const what = ` is a ${isPrivate(company) ? "privately held " : ""}${
    commodity ? `${commodity} mining` : "mineral exploration"
  } company`;
  const plainLead = `${name}${ticker ? ` (${ticker})` : ""}${what}`;
  // The US symbol beside the home listing, "(TSXV: AUMB; OTCQX: AUMBF)":
  // what a US searcher recognises in the snippet. It is kept ahead of a
  // second or third project name, and given up before the last one is.
  const us = ticker ? usListingLine(company) : "";
  const usLead = us ? `${name} (${ticker}; ${us})${what}` : "";
  const tail = " News releases, financings & NI 43-101 reports.";

  // Project names give each snippet something no other profile has. Drop
  // them one at a time until the whole thing fits a normal SERP snippet.
  // With a US symbol the lead is 14 characters or so longer, and one
  // project name then often no longer fits (1911 Gold's ran to 170): the
  // projects are given in the short form, ". Projects: A, B.", before the
  // symbol is given up, and then once more with a shorter tail: on
  // 2026-12-09 eight profiles whose one project has a long name (Canada
  // Nickel's "Reid Nickel-Cobalt Sulphide Project") still lost the symbol
  // by one to six characters.
  const shortTail = " News, financings & NI 43-101 reports.";
  const forms: [string, (names: string[]) => string, string][] = [];
  const long = (names: string[]) =>
    ` with projects including ${names.join(", ")}.`;
  const brief = (names: string[]) => `. Projects: ${names.join(", ")}.`;
  if (usLead) {
    forms.push([usLead, long, tail]);
    forms.push([usLead, brief, tail]);
    forms.push([usLead, brief, shortTail]);
  }
  forms.push([plainLead, long, tail]);
  for (const [lead, phrase, end] of forms) {
    for (let count = 3; count >= 1; count--) {
      const names = projectNames(company, count);
      if (names.length === 0) break;
      const candidate = `${lead}${phrase(names)}${end}`;
      if (candidate.length <= MAX_DESCRIPTION) return candidate;
    }
  }
  const lead = plainLead;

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
  for (const start of usLead ? [usLead, lead] : [lead]) {
    for (const t of [longTail, tail]) {
      const plain = `${start}.${t}`;
      if (plain.length <= MAX_DESCRIPTION) return plain;
    }
  }
  return truncateAtWord(`${lead}.${tail}`, MAX_DESCRIPTION);
}
