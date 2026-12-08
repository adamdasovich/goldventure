import type { Metadata } from "next";
import { notFound } from "next/navigation";
import InsiderPersonClient from "../InsiderPersonClient";
import type { InsiderPerson } from "@/lib/insiders";
import { fetchJsonOr404 } from "@/lib/apiFetch";
import {
  displayInsiderName,
  insiderPageIndexable,
} from "@/lib/insiderIndexing";
import {
  DESCRIPTION_MAX,
  TITLE_MAX,
  cutAtWord,
  dateSpan,
  fitDescription,
  withoutLegalForm,
} from "@/lib/metaDescription";

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

// Filings arrive nightly; an hour of ISR keeps the crawlable version fresh
// and the client re-fetches for signed-in users.
export const revalidate = 3600;

// No paths at build time, each one cached on its first visit. Without a
// generateStaticParams the route is rendered on every request and
// `revalidate` above does nothing: 1,242 sitemap URLs were each a fresh
// render (median 490ms, p99 1.7s) on 2026-09-29.
export function generateStaticParams() {
  return [];
}

// null only on an API 404; a dropped connection throws (lib/apiFetch.ts), so
// ISR keeps the last good render instead of caching the page as a 404.
async function load(insider: string): Promise<InsiderPerson | null> {
  const key = decodeURIComponent(insider).trim();
  if (!/^[A-Za-z0-9]{2,20}$/.test(key)) return null;
  return fetchJsonOr404<InsiderPerson>(
    `${API_BASE_URL}/insiders/people/${encodeURIComponent(key)}/?limit=100`,
    { next: { revalidate: 3600 } },
  );
}

const plural = (n: number, one: string, many: string) =>
  `${n} ${n === 1 ? one : many}`;

export async function generateMetadata({
  params,
}: {
  params: Promise<{ insider: string }>;
}): Promise<Metadata> {
  const { insider } = await params;
  const data = await load(insider);
  if (!data) return { title: "Insider not found", robots: { index: false } };
  const name = displayInsiderName(data.name);
  // A filer's name with a bracket ("Sentient Executive GP IV, Limited (for
  // the general partner of Sentient Global Resources Fund IV, L.P.)", 100
  // characters) leaves the bracket out of the title and the description
  // when the whole would pass their limits: one of 806 pages read on
  // 2026-12-08, title 117, description 186.
  const short = name.replace(/\s*\([^)]*\)/g, "").trim() || name;
  const t = data.totals;
  // Companies arrive newest filing first, so the lead one is where the
  // insider is active now; it also tells apart two insiders with one name.
  const lead = data.companies[0]?.company_name;
  // Up to three company names, newest filing first, and fewer when three
  // take the sentence past 160 characters (lib/metaDescription.ts): 18 of
  // 120 insider pages sampled on 2026-12-08 ran 161 to 203.
  const sentence = (k: number, who: string = name) => {
    const names = data.companies
      .slice(0, k)
      .map((c) => c.company_name)
      .join(", ");
    return `${who}'s SEDI insider filings across ${plural(t.companies, "company", "companies")}${names ? ` including ${names}` : ""}: ${plural(t.buy_count, "open-market buy", "open-market buys")} and ${plural(t.sell_count, "sell", "sells")} on record.`;
  };
  const leadSentence =
    [3, 2, 1, 0]
      .map((k) => sentence(k))
      .concat([3, 2, 1, 0].map((k) => sentence(k, short)))
      .find((s) => s.length <= DESCRIPTION_MAX) ??
    cutAtWord(sentence(0, short), DESCRIPTION_MAX);
  return {
    // Within 70 characters (TITLE_MAX): the company without its legal form,
    // then no company, when a long name and company ran past it.
    title: {
      absolute:
        [
          lead && `${name} (${lead}) Insider Trades`,
          lead && `${name} (${withoutLegalForm(lead)}) Insider Trades`,
          `${name} Insider Trades`,
          lead && `${short} (${lead}) Insider Trades`,
          lead && `${short} (${withoutLegalForm(lead)}) Insider Trades`,
          `${short} Insider Trades`,
        ].find((t) => t && t.length <= TITLE_MAX) ||
        `${cutAtWord(short, TITLE_MAX - " Insider Trades".length)} Insider Trades`,
    },
    // 110 to 132 characters on 2026-12-08 (lib/metaDescription.ts): the
    // span of the filings follows while there is room.
    description: fitDescription(leadSentence, [
      dateSpan("Filings", t.first_date, t.last_date),
      "Updated nightly.",
    ]),
    ...(!insiderPageIndexable(t.buy_count + t.sell_count) && {
      robots: { index: false, follow: true },
    }),
    alternates: {
      canonical: `/insiders/people/${encodeURIComponent(data.insider_number)}`,
    },
  };
}

export default async function InsiderPersonPage({
  params,
}: {
  params: Promise<{ insider: string }>;
}) {
  const { insider } = await params;
  const data = await load(insider);
  if (!data) notFound();
  return <InsiderPersonClient initial={data} />;
}
