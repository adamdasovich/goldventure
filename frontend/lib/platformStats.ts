/**
 * Live platform counts, read from the API rather than typed into copy.
 *
 * Hardcoded totals drift and then lie. "500+ companies" sat on the homepage,
 * /companies, About, four guides and a live Google ad while the database held
 * 396. Replacing it with a hardcoded "396" only reset the clock — it would be
 * wrong on company 397 — which is why prose uses floors ("390+") and rendered
 * figures come from here.
 *
 * Server-side only. Falls back to conservative floors so a failed fetch
 * understates rather than invents.
 */

export interface PlatformStats {
  companies: number;
  projects: number;
  financings: number;
  open_financings: number;
  news_releases: number;
  news_articles: number;
  /** Releases with an AI summary (core/news_summaries.py). */
  news_summaries: number;
  /** NewsChunk rows: the passages the assistant's vector search runs over. */
  searchable_passages: number;
  documents: number;
  resource_estimates: number;
  /** MarketData rows: one per company per trading day. */
  price_records: number;
  /** GlossaryTerm rows, printed on the platform map's Glossary card. */
  glossary_terms: number;
  /** ISO timestamps, or null. The platform map's Socrates card prints the
   *  release and price stamps in place of the word "real-time": the data is
   *  refreshed on a schedule, and a stamp is more convincing than an
   *  adjective. */
  last_release_added: string | null;
  last_price_date: string | null;
}

/** True floors, not zeros: a failed fetch should read as modest, not broken. */
export const PLATFORM_STATS_FALLBACK: PlatformStats = {
  companies: 400,
  projects: 1300,
  financings: 300,
  open_financings: 20,
  news_releases: 17000,
  news_articles: 1900,
  news_summaries: 10000,
  searchable_passages: 140000,
  documents: 900,
  resource_estimates: 370,
  price_records: 60000,
  glossary_terms: 100,
  last_release_added: null,
  last_price_date: null,
};

/** "18,254" style; floors are already round so they read as floors. */
export function fmtCount(n: number): string {
  return n.toLocaleString("en-US");
}

/**
 * "Today, 7:04 AM ET" / "Yesterday, 4:31 PM ET" / "Sep 12, 4:31 PM ET".
 * Eastern because that is the timezone every schedule on the site is
 * stated in. Date-only inputs (price closes) render without a time. With
 * `relative` false the day is always the date ("Dec 2"): text a client
 * component renders before hydration must not read the clock, or the
 * server's HTML and the hydrating render disagree around midnight.
 */
export function fmtRefresh(iso: string | null, relative = true): string {
  if (!iso) return "";
  const dateOnly = iso.length === 10;
  const d = new Date(dateOnly ? `${iso}T12:00:00Z` : iso);
  if (Number.isNaN(d.getTime())) return "";
  const tz = "America/New_York";
  const day = new Intl.DateTimeFormat("en-US", {
    timeZone: tz,
    month: "short",
    day: "numeric",
  }).format(d);
  const today = new Intl.DateTimeFormat("en-US", {
    timeZone: tz,
    month: "short",
    day: "numeric",
  }).format(new Date());
  const yesterday = new Intl.DateTimeFormat("en-US", {
    timeZone: tz,
    month: "short",
    day: "numeric",
  }).format(new Date(Date.now() - 86_400_000));
  const label = !relative
    ? day
    : day === today
      ? "Today"
      : day === yesterday
        ? "Yesterday"
        : day;
  if (dateOnly) return label;
  const time = new Intl.DateTimeFormat("en-US", {
    timeZone: tz,
    hour: "numeric",
    minute: "2-digit",
  }).format(d);
  return `${label}, ${time} ET`;
}

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

export async function fetchPlatformStats(): Promise<PlatformStats> {
  try {
    const res = await fetch(`${API_BASE_URL}/platform-stats/`, {
      next: { revalidate: 600 },
    });
    if (!res.ok) return PLATFORM_STATS_FALLBACK;
    const data = (await res.json()) as Partial<PlatformStats>;
    if (typeof data.companies !== "number") return PLATFORM_STATS_FALLBACK;
    return { ...PLATFORM_STATS_FALLBACK, ...data } as PlatformStats;
  } catch {
    return PLATFORM_STATS_FALLBACK;
  }
}
