/**
 * Phrase of the Week (backend: core/phrase_of_the_week.py; the Socrates
 * Personality Layer doc, section 7). Every word of an entry is made by the
 * backend's templates or written by the editor; this file only types and
 * fetches it.
 */

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

/** A page taken down (withdrawn) leaves within this time of the next visit. */
export const PHRASE_REVALIDATE = 60;

export interface PhraseSegment {
  text: string;
  /** Set on a figure: the key its rows are read by. */
  figure?: string;
}

export interface PhraseEntryData {
  week_ending: string;
  practice: string;
  published_at: string | null;
  title: string;
  phrase: string;
  paragraphs: PhraseSegment[][];
  example_label: string;
  example: string;
  closing: string;
  /** Each figure written, with how many rows stand behind it and what
   *  those rows are. */
  figures: Record<string, { display: string; rows: number; label?: string }>;
  corrections: { date: string; text: string }[];
}

export interface PhraseListRow {
  week_ending: string;
  title: string;
  phrase: string;
  published_at: string | null;
}

/** A row behind a figure: a release (with the sentence that says the
 *  phrase) or a financing (with its amounts). */
export interface PhraseRow {
  kind: "release" | "financing";
  id: number;
  company_id: number;
  company: string;
  date: string;
  title: string;
  url: string;
  announced?: string;
  sentence?: string;
  detail?: string;
  verdict?: boolean | string;
}

export async function fetchPhraseEntry(
  week: string,
): Promise<PhraseEntryData | null> {
  try {
    const res = await fetch(
      `${API_BASE_URL}/phrase-of-the-week/${encodeURIComponent(week)}/`,
      { next: { revalidate: PHRASE_REVALIDATE } },
    );
    if (!res.ok) return null;
    return (await res.json()) as PhraseEntryData;
  } catch {
    return null;
  }
}

export async function fetchPhraseList(): Promise<{
  results: PhraseListRow[];
  latest: PhraseEntryData | null;
} | null> {
  try {
    const res = await fetch(`${API_BASE_URL}/phrase-of-the-week/`, {
      next: { revalidate: PHRASE_REVALIDATE },
    });
    if (!res.ok) return null;
    return await res.json();
  } catch {
    return null;
  }
}

/** "December 4, 2026", the Friday a week ends on. */
export function fmtWeek(iso: string): string {
  const d = new Date(`${iso}T12:00:00Z`);
  return d.toLocaleDateString("en-US", {
    year: "numeric",
    month: "long",
    day: "numeric",
    timeZone: "UTC",
  });
}

export const isWeek = (s: string) =>
  /^\d{4}-\d{2}-\d{2}$/.test(s) && !Number.isNaN(Date.parse(s));

/** The verdict of a row as words, for the rows list. */
export function verdictLabel(v: PhraseRow["verdict"]): string | null {
  if (v === true) return "Yes";
  if (v === false) return "No";
  if (v === "below") return "Below";
  if (v === "at") return "At";
  if (v === "above") return "Above";
  return null;
}

/** The figures in the order they are written, each with what its rows are
 *  (for the rows section's heading; the sentence it stands in when the entry
 *  carries no label); a figure written twice is listed once. */
export function figureRefs(entry: PhraseEntryData): {
  key: string;
  display: string;
  rows: number;
  sentence: string;
}[] {
  const seen = new Set<string>();
  const out: { key: string; display: string; rows: number; sentence: string }[] =
    [];
  for (const p of entry.paragraphs) {
    const text = p.map((s) => s.text).join("");
    for (const s of p) {
      if (!s.figure || seen.has(s.figure)) continue;
      seen.add(s.figure);
      const f = entry.figures[s.figure];
      out.push({
        key: s.figure,
        display: s.text,
        rows: f?.rows ?? 0,
        sentence: f?.label || text,
      });
    }
  }
  return out;
}
