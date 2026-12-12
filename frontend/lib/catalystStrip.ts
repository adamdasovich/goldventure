/**
 * The catalyst strip: four cards between a company profile's price row and
 * its tabs, arm B of the profile's A/B test (lib/experiments.ts, prof1; the
 * A/B roadmap's Experiment 3, 2026-12-11). Every word is made here, from
 * rows a visitor with no session already gets from the API, so the strip
 * shows nothing the tier gate keeps back:
 *
 * - Insider conviction over 90 days: the anonymous insider summary's
 *   `conviction` (label and score; core/insider_conviction.py). The 90-day
 *   dollar figures are gated and are not used.
 * - Financing: the newest open round (announced or closing), else the
 *   newest closed one, from `financings/?company=` (public). Amounts are
 *   stored in Canadian dollars (a round in another currency is converted
 *   when recorded).
 * - The latest technical result: the newer of the first "Drill results on
 *   file" row (core/drill_results.py) and the newest report on file.
 * - One Socrates question, the profile chips' "How it is funded" wording,
 *   which has passed the preset check.
 *
 * A card with nothing behind it says so in words; none is left out, so both
 * arms of the test keep one shape. No cash runway: no spending figure is
 * stored.
 *
 * Imports nothing: the unit test loads it as it is.
 */

export type StripConviction = {
  label: string | null;
  score: number | null;
  as_of?: string | null;
};

export type StripFinancing = {
  id: number;
  status: string;
  financing_type: string;
  financing_type_display?: string | null;
  amount_raised_usd?: string | number | null;
  price_per_share?: string | number | null;
  announced_date?: string | null;
  closing_date?: string | null;
};

export type StripDrill = { date: string; interval: string; url: string };
export type StripReport = {
  label: string;
  date: string | null;
  url: string;
};

export type StripInput = {
  companyId: number;
  companyName: string;
  /** The anonymous summary's conviction; null when it gave none. */
  conviction: StripConviction | null;
  /** SEDI filings are on file for the company. */
  insiderCovered: boolean;
  financings: StripFinancing[];
  drill: StripDrill | null;
  report: StripReport | null;
  /** The Socrates card's question: lib/socrates.ts fundingPrompt, passed in
   *  because this module imports nothing (its unit test loads it alone). */
  socratesQuestion: string;
};

export type StripCard = {
  key: "insiders" | "financing" | "technical" | "socrates";
  label: string;
  value: string;
  detail: string | null;
  /** A link; or `tab`, a profile tab the card opens. */
  href: string | null;
  external: boolean;
  tab: "insiders" | "financings" | null;
  /** The Socrates card's question. */
  question?: string;
  /** The words under a card that goes somewhere; null for one that does
   *  not. */
  cta: string | null;
};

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

/** "Nov 25, 2026" for "2026-11-25" (the day as written, no time zone). */
export function shortDate(day: string | null | undefined): string | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(day || "");
  if (!m) return null;
  const month = MONTHS[Number(m[2]) - 1];
  if (!month) return null;
  return `${month} ${Number(m[3])}, ${m[1]}`;
}

function num(v: string | number | null | undefined): number | null {
  if (v === null || v === undefined || v === "") return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

/** "C$14.1M", "C$850K", "C$1.25B". */
export function cadCompact(amount: number): string {
  const abs = Math.abs(amount);
  const fix = (n: number) => {
    const s = n >= 100 ? n.toFixed(0) : n.toFixed(1);
    return s.endsWith(".0") ? s.slice(0, -2) : s;
  };
  if (abs >= 1e9) {
    const s = (amount / 1e9).toFixed(2).replace(/0$/, "");
    return `C$${s.endsWith(".0") ? s.slice(0, -2) : s}B`;
  }
  if (abs >= 1e6) return `C$${fix(amount / 1e6)}M`;
  if (abs >= 1e3) return `C$${fix(amount / 1e3)}K`;
  return `C$${Math.round(amount).toLocaleString("en-US")}`;
}

/** "C$0.35", "C$0.075": two decimals at least, three when the price has
 *  them. */
export function cadPrice(price: number): string {
  const three = price.toFixed(3);
  return `C$${three.endsWith("0") ? price.toFixed(2) : three}`;
}

const TYPE_WORDS: Record<string, string> = {
  private_placement: "private placement",
  bought_deal: "bought deal",
  rights_offering: "rights offering",
  warrant_exercise: "warrant exercise",
  debt: "debt financing",
  royalty_stream: "royalty or stream sale",
  other: "financing",
};

function typeWords(f: StripFinancing): string {
  return (
    TYPE_WORDS[f.financing_type] ||
    (f.financing_type_display || "financing").toLowerCase()
  );
}

function sentenceStart(s: string): string {
  return s ? s[0].toUpperCase() + s.slice(1) : s;
}

const OPEN = new Set(["announced", "closing"]);

function byDateDesc(day: (f: StripFinancing) => string | null | undefined) {
  return (a: StripFinancing, b: StripFinancing) =>
    (day(b) || "").localeCompare(day(a) || "");
}

function insiderCard(input: StripInput): CardDraft {
  const base = {
    key: "insiders" as const,
    label: "Insider conviction, 90 days",
    href: null,
    external: false,
    tab: "insiders" as const,
  };
  const c = input.conviction;
  if (c && c.label && c.score !== null && c.score !== undefined) {
    const asOf = shortDate(c.as_of);
    return {
      ...base,
      value: c.label,
      detail: `Score ${c.score} of 100, where 50 is no lean${asOf ? `; as of ${asOf}` : ""}`,
    };
  }
  if (input.insiderCovered) {
    return {
      ...base,
      value: "No open-market trades",
      detail: "No insider bought or sold on the market in 90 days (SEDI)",
    };
  }
  return {
    ...base,
    value: "Not on file",
    detail: "No SEDI filings read for this company",
    tab: null,
  };
}

function financingCard(input: StripInput): CardDraft {
  const base = {
    key: "financing" as const,
    label: "Financing",
    href: null,
    external: false,
    tab: "financings" as const,
  };
  const live = input.financings.filter((f) => f.status !== "cancelled");
  const open = live
    .filter((f) => OPEN.has(f.status))
    .sort(byDateDesc((f) => f.announced_date))[0];
  if (open) {
    const amount = num(open.amount_raised_usd);
    const price = num(open.price_per_share);
    const parts = [
      `${sentenceStart(typeWords(open))}${price !== null && price > 0 ? ` at ${cadPrice(price)}` : ""}`,
    ];
    const announced = shortDate(open.announced_date);
    if (announced) parts.push(`announced ${announced}`);
    const closes = shortDate(open.closing_date);
    if (closes) parts.push(`expected to close ${closes}`);
    return {
      ...base,
      value:
        amount !== null && amount > 0
          ? `Raising ${cadCompact(amount)}`
          : "Raising now",
      detail: parts.join("; "),
    };
  }
  const closed = live
    .filter((f) => f.status === "closed")
    .sort(byDateDesc((f) => f.closing_date || f.announced_date))[0];
  if (closed) {
    const amount = num(closed.amount_raised_usd);
    const day = shortDate(closed.closing_date || closed.announced_date);
    return {
      ...base,
      value:
        amount !== null && amount > 0
          ? `Last closed ${cadCompact(amount)}`
          : "Last round closed",
      detail: `${sentenceStart(typeWords(closed))}${day ? `, ${day}` : ""}; none open`,
    };
  }
  return {
    ...base,
    value: "None on file",
    detail: "No financing recorded for this company",
    tab: null,
  };
}

function technicalCard(input: StripInput): CardDraft {
  const base = {
    key: "technical" as const,
    label: "Latest technical result",
    tab: null,
  };
  const { drill, report } = input;
  const drillDay = drill?.date || "";
  const reportDay = report?.date || "";
  if (drill && (!report || drillDay >= reportDay)) {
    const day = shortDate(drill.date);
    return {
      ...base,
      value: drill.interval,
      detail: `Drill result${day ? `, released ${day}` : ""}`,
      cta: "Read the release",
      href: drill.url,
      external: /^https?:\/\//i.test(drill.url),
    };
  }
  if (report) {
    const day = shortDate(report.date);
    return {
      ...base,
      value: report.label,
      detail: day ? `Dated ${day}` : "On file",
      cta: "Open the report",
      href: report.url,
      external: /^https?:\/\//i.test(report.url),
    };
  }
  return {
    ...base,
    value: "None on file",
    detail: "No drill result or technical report on file",
    href: null,
    external: false,
  };
}

/** A card before its call to action is set (catalystCards). */
type CardDraft = Omit<StripCard, "cta"> & { cta?: string | null };

const TAB_CTA = { insiders: "Insider trades", financings: "All rounds" };

/** The four cards, in their order. */
export function catalystCards(input: StripInput): StripCard[] {
  const withCta = (c: CardDraft): StripCard => ({
    ...c,
    cta: c.tab ? TAB_CTA[c.tab] : c.href ? (c.cta ?? null) : null,
  });
  return [
    withCta(insiderCard(input)),
    withCta(financingCard(input)),
    withCta(technicalCard(input)),
    {
      key: "socrates",
      label: "Ask Socrates",
      value: "How is it funded?",
      detail: "From the releases and filings, with sources",
      href: null,
      external: false,
      tab: null,
      question: input.socratesQuestion,
      cta: "Ask him",
    },
  ];
}
