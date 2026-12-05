/**
 * The Release and the Record (backend: core/release_record.py; the Socrates
 * Personality Layer doc, section 4). Every word of a card is made by the
 * backend: verbatim quotes, and figures from the release's own text and the
 * platform's rows. This file types and fetches it.
 */

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

export const RECORD_NAME = "The Release and the Record";
export const RECORD_CAPTION = "Quoted in full. Sourced in full.";

export interface RecordFact {
  text: string;
  source: string;
  url: string;
}

export interface RecordPair {
  kind: "results" | "funding" | "scale" | string;
  quote: string;
  where: string;
  cut_before?: boolean;
  cut_after?: boolean;
  facts: RecordFact[];
}

export interface RecordCard {
  label: string;
  release: { id: number; title: string; date: string; url: string };
  company: { id: number; name: string; ticker: string; exchange: string };
  pairs: RecordPair[];
  footer: string;
}

export interface PublishedRecord {
  card: RecordCard;
  published_at: string | null;
  corrections: { date: string; text: string }[];
}

export async function fetchPublishedRecord(
  releaseId: string,
): Promise<PublishedRecord | null> {
  try {
    const res = await fetch(
      `${API_BASE_URL}/release-record/${encodeURIComponent(releaseId)}/`,
      { next: { revalidate: 60 } },
    );
    if (!res.ok) return null;
    return (await res.json()) as PublishedRecord;
  } catch {
    return null;
  }
}

/** The quote as printed: an ellipsis where it starts or ends mid-sentence. */
export function shownQuote(p: RecordPair): string {
  return `${p.cut_before ? "…" : ""}${p.quote}${p.cut_after ? "…" : ""}`;
}

/** A source's link: a path on this site, or the release's own address. */
export function factHref(f: RecordFact): string | null {
  if (!f.url) return null;
  return f.url;
}

/** "Dec 2, 2026" for a release date. */
export function fmtRecordDate(iso: string): string {
  const d = new Date(`${iso}T12:00:00Z`);
  return d.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    timeZone: "UTC",
  });
}
