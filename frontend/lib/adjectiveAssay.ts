/**
 * The Adjective Assay (backend core/adjective_assay.py; the "Socrates
 * Personality Layer" doc, section 5): how much of a release's language is
 * promotion and how much is measured, sourced fact. One score per release;
 * its band is where it sits among every release on file.
 *
 * The words of every band and of the receipt are the server's; this file
 * only holds the shapes and the bar's colours. Imports nothing.
 */

/** What a list row carries (null: no score, or no bands yet). */
export interface AssayBand {
  score: number;
  /** 0 to 3: Below detection limit, Trace, Anomalous, Ore grade. */
  band: number;
  label: string;
  /** Where the marker stands on a bar of four equal segments, 0 to 1. */
  pos: number;
}

export interface AssayHit {
  label: string;
  group: string;
  where: "headline" | "body";
  weight: number;
  backed: boolean;
  sentence: string;
  /** The hit's start and end in `sentence`. */
  at: [number, number];
}

/** GET /api/news-releases/<id>/assay/: what was counted. */
export interface AssayReceipt {
  id: number;
  title: string;
  scored: boolean;
  reason: string;
  score: number | null;
  band: AssayBand | null;
  bands: string[];
  promotion: number;
  evidence: number;
  hits: AssayHit[];
  figures: number;
  figure_samples: string[];
  table_rows: number;
  qualified_person: boolean;
  lab: string | null;
  qaqc: boolean;
  method: string;
  version: number;
}

/** The feature's name, as the doc picks it (Medium). */
export const ASSAY_NAME = "Adjective Assay";

/** Grey through amber, never red (doc section 5, "Visual"). */
export const SEGMENT_CLASSES = [
  "bg-slate-600",
  "bg-slate-400",
  "bg-amber-600/80",
  "bg-amber-400",
];

/** "1 point", "½ point", "2 points": a hit's weight as the receipt says it. */
export function weightWords(weight: number): string {
  if (weight === 0.5) return "½ point";
  if (weight === 1) return "1 point";
  return `${weight} points`;
}

/** Why a hit counts what it counts, in a few words. */
export function hitNote(h: Pick<AssayHit, "where" | "backed">): string {
  if (h.where === "headline") return "in the headline, counted twice";
  if (h.backed) return "beside a figure with a unit, counted half";
  return "";
}

/** One number as the receipt prints it: "3", "2.5". */
export function points(n: number): string {
  return Number.isInteger(n) ? String(n) : n.toFixed(1);
}

/** The hits as the sheet shows them: one card a sentence, every hit in it
 *  marked, in the order the sentences come. Spans that overlap or fall
 *  outside the sentence are left unmarked (the hit is still listed). */
export interface HitGroup {
  sentence: string;
  spans: [number, number][];
  hits: AssayHit[];
}

export function groupHits(hits: AssayHit[]): HitGroup[] {
  const groups: HitGroup[] = [];
  const index = new Map<string, HitGroup>();
  for (const h of hits) {
    const key = `${h.where}\u0000${h.sentence}`;
    let g = index.get(key);
    if (!g) {
      g = { sentence: h.sentence, spans: [], hits: [] };
      index.set(key, g);
      groups.push(g);
    }
    g.hits.push(h);
    const [s, e] = h.at;
    if (s >= 0 && e > s && e <= h.sentence.length) g.spans.push([s, e]);
  }
  for (const g of groups) {
    g.spans.sort((a, b) => a[0] - b[0]);
    g.spans = g.spans.filter((sp, i, all) => i === 0 || sp[0] >= all[i - 1][1]);
  }
  return groups;
}
