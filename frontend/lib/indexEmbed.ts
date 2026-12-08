/**
 * The JMI embeds (2026-12-04, growth plan week 2): a chart image of an index
 * that updates itself, and a member badge for a constituent's own site.
 *
 * Images, not iframes: the site answers `X-Frame-Options: DENY` and
 * `frame-ancestors 'none'` everywhere, and most site builders and every
 * newsletter drop an iframe where they keep an `<img>`. The image is the
 * index level only, never a member's quote. Both snippets link back to the
 * index's page with `utm_source=embed`, on the full address: the link is the
 * citation.
 *
 * Pure (no run-time import), so the two image routes, the snippet box and
 * tests/unit/indexEmbed.test.mjs share it.
 */

export const EMBED_SITE = "https://juniorminingintelligence.com";

export interface EmbedPoint {
  date: string;
  level: number;
}

const MONTHS = [
  "Jan",
  "Feb",
  "Mar",
  "Apr",
  "May",
  "Jun",
  "Jul",
  "Aug",
  "Sep",
  "Oct",
  "Nov",
  "Dec",
];

/** "2026-12-03" as "Dec 3, 2026". Cut from the string: a Date would read
 *  the day in the server's time zone. */
export function fmtDayIso(iso: string): string {
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  if (!y || !m || !d) return iso;
  return `${MONTHS[m - 1]} ${d}, ${y}`;
}

function daysBefore(iso: string, days: number): string {
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d - days)).toISOString().slice(0, 10);
}

/**
 * The change from the level on or before `days` days before the last value
 * to the last value, as a ratio: the briefing strip's reading of a window
 * (core/index_briefing.py `_change_over`). Null without such a level.
 */
export function changeOver(values: EmbedPoint[], days: number): number | null {
  const last = values.at(-1);
  if (!last) return null;
  const target = daysBefore(last.date, days);
  let base: EmbedPoint | null = null;
  for (const v of values) {
    if (v.date <= target) base = v;
    else break;
  }
  if (!base || !base.level) return null;
  return last.level / base.level - 1;
}

/** A step of 1, 2 or 5 times a power of ten that gives about `count` ticks. */
function niceStep(range: number, count: number): number {
  const raw = range / Math.max(count, 1);
  const power = 10 ** Math.floor(Math.log10(raw));
  const unit = raw / power;
  return (unit <= 1 ? 1 : unit <= 2 ? 2 : unit <= 5 ? 5 : 10) * power;
}

export interface ChartModel {
  line: string;
  area: string;
  /** Width of the reconstructed stretch, from the left edge (0 = none). */
  bandWidth: number;
  yTicks: { y: number; label: string }[];
  xTicks: { x: number; label: string }[];
  /** Where the base value's line falls, when it is inside the range. */
  baseY: number | null;
  last: { x: number; y: number };
}

/**
 * The drawing of a level series in a `width` x `height` box: trading days
 * evenly spaced (as the site's own chart), the stretch before `liveFrom`
 * marked reconstructed. Null under two values.
 */
export function chartModel(
  values: EmbedPoint[],
  liveFrom: string | null,
  baseValue: number | null,
  width: number,
  height: number,
): ChartModel | null {
  const n = values.length;
  if (n < 2) return null;
  const levels = values.map((v) => v.level);
  let lo = Math.min(...levels);
  let hi = Math.max(...levels);
  const pad = (hi - lo || Math.abs(hi) || 1) * 0.06;
  lo -= pad;
  hi += pad;
  const round = (v: number) => Math.round(v * 10) / 10;
  const xOf = (i: number) => round((i / (n - 1)) * width);
  const yOf = (level: number) =>
    round(height - ((level - lo) / (hi - lo)) * height);

  const pts = values.map((v, i) => `${xOf(i)} ${yOf(v.level)}`);
  const line = `M${pts.join(" L")}`;
  const area = `${line} L${width} ${height} L0 ${height} Z`;

  let bandWidth = 0;
  if (!liveFrom) bandWidth = width;
  else {
    const first = values.findIndex((v) => v.date >= liveFrom);
    bandWidth = first === -1 ? width : xOf(first);
  }

  const step = niceStep(hi - lo, 3);
  const yTicks: ChartModel["yTicks"] = [];
  for (let t = Math.ceil(lo / step) * step; t <= hi; t += step) {
    yTicks.push({ y: yOf(t), label: Math.round(t).toLocaleString("en-US") });
  }

  // The first trading day of each month, every second one when there are
  // many, and none hard against the right edge where its word would be cut.
  const starts: { x: number; label: string }[] = [];
  for (let i = 1; i < n; i += 1) {
    const month = values[i].date.slice(5, 7);
    if (month !== values[i - 1].date.slice(5, 7)) {
      starts.push({ x: xOf(i), label: MONTHS[Number(month) - 1] });
    }
  }
  const every = starts.length > 8 ? 2 : 1;
  const xTicks = starts.filter((t, i) => i % every === 0 && t.x <= width - 40);

  const baseY =
    baseValue !== null && baseValue > lo && baseValue < hi
      ? yOf(baseValue)
      : null;
  return {
    line,
    area,
    bandWidth,
    yTicks,
    xTicks,
    baseY,
    last: { x: xOf(n - 1), y: yOf(levels[n - 1]) },
  };
}

function attr(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/"/g, "&quot;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

function linkBack(code: string, campaign: string): string {
  return `${EMBED_SITE}/indexes/${code}?utm_source=embed&amp;utm_medium=referral&amp;utm_campaign=${campaign}`;
}

/** The address of an index's chart image. */
export function chartImageUrl(code: string): string {
  return `${EMBED_SITE}/embed/chart/${code}`;
}

/** The address of a company's member badge. */
export function badgeImageUrl(companyId: number): string {
  return `${EMBED_SITE}/embed/member/${companyId}`;
}

/** The HTML a site pastes to show an index's chart: 1200 x 630, shown at
 *  half that so it stays sharp on a dense screen. */
export function chartSnippet(code: string, name: string): string {
  return (
    `<a href="${linkBack(code, "jmi_chart")}" target="_blank" rel="noopener">` +
    `<img src="${chartImageUrl(code)}" ` +
    `alt="${attr(name)}: level and chart, updated after each close" ` +
    `width="600" height="315" style="max-width:100%;height:auto;border:0" loading="lazy">` +
    `</a>`
  );
}

/* ------------------------------------------------------------------ */
/* The "What moved the JMI" card (2026-12-04, the Socrates Personality  */
/* Layer doc, section 4): GET indexes/<code>/moved/                     */
/* (backend core/index_card.py), drawn by app/embed/moved/<code> and    */
/* shown on /indexes/<code>/moved.                                      */
/* ------------------------------------------------------------------ */

export interface MovedRow {
  company_id: number;
  ticker: string;
  name: string;
  path: string;
  /** Index points added (negative: taken away), to one decimal. */
  points: number;
  /** The member's own price change over the window, in percent. */
  ret_pct: number | null;
}

export interface MovedCard {
  code: string;
  name: string;
  /** Set in place of the figures when there is no card. */
  reason?: string;
  /** "JMI", "JMI Gold". */
  label: string;
  /** "What moved the JMI". */
  title: string;
  from: string;
  to: string;
  days: number;
  level: number;
  level_from: number;
  change_points: number;
  /** Percent, not a ratio. */
  change_pct: number;
  metal: string;
  metal_change_pct: number | null;
  members: number;
  rows: MovedRow[];
  note: { key: string; text: string } | null;
  footnotes: string[];
  disclaimer: string;
}

/** The share text of the card: figures and a period, never a reason. */
export function movedCaption(card: Pick<MovedCard, "label" | "days">): string {
  return card.label === "JMI"
    ? `What moved the junior miners over the past ${card.days} days.`
    : `What moved ${card.label} over the past ${card.days} days.`;
}

/** "+2.1" / "−2.1" / "0.0": the sign the site prints, typographic minus. */
export function fmtSigned(value: number, digits = 1): string {
  const shown = Number(value.toFixed(digits));
  const text = Math.abs(shown).toFixed(digits);
  return shown > 0 ? `+${text}` : shown < 0 ? `−${text}` : text;
}

/** "past 7 days to Dec 4, 2026": the window as the card names it. */
export function movedPeriod(card: Pick<MovedCard, "days" | "to">): string {
  return `past ${card.days} days to ${fmtDayIso(card.to)}`;
}

/** A name cut to fit its column, on a word where one is near. */
export function clipName(name: string, max: number): string {
  if (name.length <= max) return name;
  const cut = name.slice(0, max - 1);
  const space = cut.lastIndexOf(" ");
  return `${(space > max * 0.6 ? cut.slice(0, space) : cut).trimEnd()}…`;
}

/** The address of an index's "what moved it" picture. */
export function movedImageUrl(code: string): string {
  return `${EMBED_SITE}/embed/moved/${code}`;
}

/** The card's own page: the address a share carries, so the picture
 *  travels with a link. */
export function movedPageUrl(code: string): string {
  return `${EMBED_SITE}/indexes/${code}/moved`;
}

/** The HTML a site pastes to show the card (1200 x 630, shown at half). */
export function movedSnippet(code: string, name: string): string {
  return (
    `<a href="${movedPageUrl(code)}?utm_source=embed&amp;utm_medium=referral&amp;utm_campaign=jmi_moved" target="_blank" rel="noopener">` +
    `<img src="${movedImageUrl(code)}" ` +
    `alt="${attr(name)}: what moved it over the past 7 days, updated after each close" ` +
    `width="600" height="315" style="max-width:100%;height:auto;border:0" loading="lazy">` +
    `</a>`
  );
}

/** "the JMI Gold index", but "the JMI Junior Mining Index": the word is not
 *  added to a name that already ends in it. */
export function indexPhrase(indexName: string): string {
  return /\bindex$/i.test(indexName.trim()) ? indexName.trim() : `${indexName.trim()} index`;
}

/** The HTML a member company pastes to show its badge (480 x 160, shown at
 *  half). The image goes blank by itself if the company leaves the index. */
export function badgeSnippet(
  companyId: number,
  companyName: string,
  indexCode: string,
  indexName: string,
): string {
  return (
    `<a href="${linkBack(indexCode, "jmi_badge")}" target="_blank" rel="noopener">` +
    `<img src="${badgeImageUrl(companyId)}" ` +
    `alt="${attr(companyName)} is a member of the ${attr(indexPhrase(indexName))}" ` +
    `width="240" height="80" style="border:0" loading="lazy">` +
    `</a>`
  );
}
