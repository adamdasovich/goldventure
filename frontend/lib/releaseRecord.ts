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

/** A text cut at a word to at most `n` characters, "…" marking the cut. */
export function clipText(s: string, n: number): string {
  return s.length <= n ? s : `${s.slice(0, n - 1).replace(/\s+\S*$/, "")}…`;
}

// The 1200 x 630 picture (app/embed/release-record/[id]/route.tsx). Satori
// cannot measure text, so what fits is estimated: a column is 520 px wide,
// and the drawings of 2026-12-10 wrapped Geist at about 1,100 / font-size
// characters a line (54 at 21 px, 32 at 34 px). The pairs have 395 px
// between the column heads' rule and the footer's.
export const PICTURE_COLUMN_CHARS = 1100;
export const PICTURE_PAIRS_HEIGHT = 395;
const SOURCE_HEIGHT = 21; // 15 px source line and its 2 px margin
const FACT_GAP = 10;
const PAIR_PADDING = 37; // 18 px above and below, and the rule between

/** Lines `text` takes at `size` px in a 520 px column, words kept whole. */
export function pictureLines(text: string, size: number): number {
  const cap = Math.floor(PICTURE_COLUMN_CHARS / size);
  let lines = 1;
  let len = 0;
  for (const w of text.split(/\s+/)) {
    if (!w) continue;
    if (len && len + 1 + w.length > cap) {
      lines += 1;
      len = w.length;
    } else len += len ? w.length + 1 : w.length;
  }
  return lines;
}

export interface PictureLayout {
  pairs: RecordPair[];
  facts: RecordFact[][];
  quoteSize: number;
  quoteClip: number;
  factSize: number;
  /** Quotes on the card the picture leaves to the page. */
  more: number;
}

/**
 * What the picture draws: at most two quotes and two figures each, and no
 * figure cut. Until 2026-12-10 each figure was cut at 120 characters, which
 * printed Alaska Silver's resource line as "... Inferred 6.4 Mt at…", a
 * figure without its grade, once the resource lines carried ounces (147
 * characters). Now, in order, the first that fits: every figure at 21 px,
 * then 19; the second figure of a pair that is not a results claim left to
 * the page, at 21, 19 and 17 px (a results claim's two interval lines go
 * together: one alone misleads); then the first quote alone.
 */
export function recordPictureLayout(card: RecordCard): PictureLayout {
  const all = card.pairs.slice(0, 2);
  const tries: [RecordPair[], boolean, number][] = [];
  for (const size of [21, 19]) tries.push([all, false, size]);
  for (const size of [21, 19, 17]) tries.push([all, true, size]);
  if (all.length > 1)
    for (const size of [21, 19, 17]) tries.push([all.slice(0, 1), true, size]);
  const plan = (pairs: RecordPair[], trim: boolean, factSize: number) => {
    const quoteSize = pairs.length === 1 ? 34 : 26;
    const quoteClip = pairs.length === 1 ? 190 : 120;
    const facts = pairs.map((p) =>
      p.facts.slice(0, trim && p.kind !== "results" ? 1 : 2),
    );
    const height = pairs.reduce((sum, p, i) => {
      const quote =
        pictureLines(`“${clipText(shownQuote(p), quoteClip)}”`, quoteSize) *
        quoteSize *
        1.3;
      const figures = facts[i].reduce(
        (h, f) =>
          h +
          pictureLines(f.text, factSize) * factSize * 1.3 +
          SOURCE_HEIGHT +
          FACT_GAP,
        0,
      );
      return sum + PAIR_PADDING + Math.max(quote, figures);
    }, 0);
    return {
      layout: {
        pairs,
        facts,
        quoteSize,
        quoteClip,
        factSize,
        more: card.pairs.length - pairs.length,
      },
      height,
    };
  };
  for (const [pairs, trim, size] of tries) {
    const { layout, height } = plan(pairs, trim, size);
    if (height <= PICTURE_PAIRS_HEIGHT) return layout;
  }
  return plan(all.slice(0, 1), true, 17).layout;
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
