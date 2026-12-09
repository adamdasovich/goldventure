/**
 * The monthly financing report (SEO plan, 2026-12-09): types, fetchers and
 * the few words the page builds itself. The figures are a snapshot the
 * backend froze (core/financing_month.py, MonthlyFinancingReport); the title
 * and the summary sentences are made there too, so the page, the CSV, the
 * embed picture and the press note agree.
 *
 * A month's page lives at /reports/financings/<YYYY-MM>, beside the weekly
 * roundups at /reports/financings/<YYYY-MM-DD> (one dynamic segment for
 * both: Next allows one a level).
 */

import { fetchJsonOr404 } from "@/lib/apiFetch";

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

export const SITE = "https://juniorminingintelligence.com";
export const MONTH_RE = /^\d{4}-(0[1-9]|1[0-2])$/;

export interface MonthCompany {
  id: number;
  name: string;
  slug: string | null;
  ticker: string | null;
  exchange: string | null;
}

export interface MonthGroup {
  key: string;
  label: string;
  rounds: number;
  amount: number;
  companies?: number;
}

export interface MonthRound {
  financing_id: number;
  company: MonthCompany;
  metal: string;
  type: string;
  type_label: string;
  amount: number;
  announced_date: string;
  closing_date: string;
  is_life: boolean;
  flow_through: boolean;
  release_url: string | null;
}

export interface UpToRow {
  financing_id: number;
  company: MonthCompany;
  first_announced: number;
  closed: number;
  ratio: number;
  place: "below" | "at" | "above";
  closing_date: string;
  release_url: string | null;
}

export interface SeriesMonth {
  month: string;
  label: string;
  equity_rounds: number;
  equity_amount: number;
  other_rounds: number;
  other_amount: number;
}

export interface MonthReport {
  month: string;
  label: string;
  from: string;
  to: string;
  as_of: string;
  currency: string;
  generated_at: string | null;
  revised_at: string | null;
  title: string;
  summary: string[];
  equity: {
    rounds: number;
    amount: number;
    companies: number;
    median: number | null;
    largest: number | null;
  };
  other: {
    rounds: number;
    amount: number;
    companies: number;
    types: MonthGroup[];
  };
  by_metal: MonthGroup[];
  by_exchange: MonthGroup[];
  by_type: MonthGroup[];
  size_bands: MonthGroup[];
  flow_through: {
    rounds: number;
    amount: number;
    share_of_rounds: number | null;
  };
  life: {
    rounds: number;
    amount: number;
    companies: number;
    share_of_rounds: number | null;
  };
  up_to: {
    rounds: number;
    below: number;
    at: number;
    above: number;
    median_ratio: number | null;
    rows: UpToRow[];
  };
  announced: { rounds: number; amount: number; companies: number };
  largest: MonthRound[];
  largest_other: MonthRound[];
  previous: {
    month: string;
    label: string;
    equity_rounds: number;
    equity_amount: number;
  } | null;
  series: SeriesMonth[];
  /** The weekly roundups whose week ends inside the month. */
  weeks: string[];
}

export interface MonthSummary {
  month: string;
  label: string;
  equity_rounds: number;
  equity_amount: number;
  generated_at: string | null;
  revised_at: string | null;
}

/** null only when the API says there is no report for that month. */
export async function fetchMonth(month: string): Promise<MonthReport | null> {
  if (!MONTH_RE.test(month)) return null;
  return fetchJsonOr404<MonthReport>(
    `${API_BASE_URL}/reports/financings/monthly/${month}/`,
    { next: { revalidate: 3600 } },
  );
}

/** The months with a report, newest first; [] when the API does not
 *  answer (the hub and the sitemap then show none, never a wrong list). */
export async function fetchMonthList(
  revalidate = 3600,
): Promise<MonthSummary[]> {
  try {
    const res = await fetch(`${API_BASE_URL}/reports/financings/monthly/`, {
      next: { revalidate },
    });
    if (!res.ok) return [];
    const data = (await res.json()) as { months?: MonthSummary[] };
    return data.months || [];
  } catch {
    return [];
  }
}

/** "C$1.23B", "C$412M", "C$4.6M", "C$850K": tables and tiles. */
export function shortCad(amount: number | null | undefined): string {
  const a = Number(amount || 0);
  if (!a) return "–";
  if (a >= 1_000_000_000) return `C$${(a / 1_000_000_000).toFixed(2)}B`;
  if (a >= 100_000_000) return `C$${Math.round(a / 1_000_000)}M`;
  if (a >= 1_000_000) return `C$${(a / 1_000_000).toFixed(1)}M`;
  if (a >= 1_000) return `C$${Math.round(a / 1_000)}K`;
  return `C$${Math.round(a).toLocaleString("en-CA")}`;
}

/** "2026-11-27" as "Nov 27". Read from the string: no time zone moves it. */
export function shortDay(iso: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso || "");
  if (!m) return "";
  const names = [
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
  return `${names[Number(m[2]) - 1]} ${Number(m[3])}`;
}

/** "2026-12-09T11:20:00Z" or "2026-12-09" as "December 9, 2026". */
export function longDay(iso: string | null | undefined): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso || "");
  if (!m) return "";
  const names = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
  ];
  return `${names[Number(m[2]) - 1]} ${Number(m[3])}, ${m[1]}`;
}

/** "2026-11" as "Nov" (or "Jan ’27" where the year turns): the chart's axis. */
export function axisMonth(month: string, withYear = false): string {
  const m = /^(\d{4})-(\d{2})$/.exec(month);
  if (!m) return month;
  const names = [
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
  const name = names[Number(m[2]) - 1];
  return withYear || m[2] === "01" ? `${name} ’${m[1].slice(2)}` : name;
}

export interface Bar {
  month: string;
  label: string;
  x: number;
  y: number;
  width: number;
  height: number;
  amount: number;
  rounds: number;
}

/**
 * The twelve months' equity dollars as bars in a `width` x `height` box,
 * with a round ceiling so the scale's top line is a figure a reader can
 * say (C$1.2B, not C$1,050,240,409).
 */
export function barModel(
  series: SeriesMonth[],
  width: number,
  height: number,
  gap = 0.28,
): { bars: Bar[]; ceiling: number; ticks: { y: number; value: number }[] } {
  const top = Math.max(0, ...series.map((s) => s.equity_amount));
  const ceiling = roundCeiling(top);
  const slot = series.length ? width / series.length : width;
  const bars = series.map((s, i) => {
    const h = ceiling ? (s.equity_amount / ceiling) * height : 0;
    return {
      month: s.month,
      label: s.label,
      x: i * slot + (slot * gap) / 2,
      y: height - h,
      width: slot * (1 - gap),
      height: h,
      amount: s.equity_amount,
      rounds: s.equity_rounds,
    };
  });
  const ticks = [0.5, 1].map((f) => ({
    y: height - f * height,
    value: ceiling * f,
  }));
  return { bars, ceiling, ticks };
}

/** The next figure of the form 1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8 x 10^n. */
export function roundCeiling(value: number): number {
  if (!(value > 0)) return 0;
  const power = Math.pow(10, Math.floor(Math.log10(value)));
  for (const step of [1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10]) {
    if (value <= step * power) return step * power;
  }
  return 10 * power;
}

/** The address of a month's picture (or the newest month's: "latest"). */
export function monthImageUrl(month: string): string {
  return `${SITE}/embed/financings/${month}`;
}

function attr(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/"/g, "&quot;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

/** The HTML a site pastes to show a month's picture: 1200 x 630, shown at
 *  half that; the link back is the attribution CC BY 4.0 asks for. */
export function monthSnippet(month: string, label: string): string {
  const href = `${SITE}/reports/financings/${month}?utm_source=embed&utm_medium=referral&utm_campaign=financing_month`;
  return (
    `<a href="${href}" target="_blank" rel="noopener">` +
    `<img src="${monthImageUrl(month)}" ` +
    `alt="${attr(`Junior mining financings, ${label}: equity rounds closed, by month`)}" ` +
    `width="600" height="315" style="max-width:100%;height:auto;border:0" loading="lazy">` +
    `</a>`
  );
}

/** The HTML for the picture that always shows the newest month on file
 *  (`/embed/financings/latest`), for a page that wants the chart to keep
 *  itself current. It links the list of reports, since the month it shows
 *  changes. */
export function latestMonthSnippet(): string {
  const href = `${SITE}/reports/financings?utm_source=embed&utm_medium=referral&utm_campaign=financing_month`;
  return (
    `<a href="${href}" target="_blank" rel="noopener">` +
    `<img src="${monthImageUrl("latest")}" ` +
    `alt="${attr("Junior mining financings, the latest month: equity rounds closed, by month")}" ` +
    `width="600" height="315" style="max-width:100%;height:auto;border:0" loading="lazy">` +
    `</a>`
  );
}

/** The line a writer copies to cite the report. */
export function citeLine(report: Pick<MonthReport, "label" | "month">): string {
  return `Junior Mining Intelligence, "Junior Mining Financings, ${report.label}", ${SITE}/reports/financings/${report.month} (CC BY 4.0).`;
}
