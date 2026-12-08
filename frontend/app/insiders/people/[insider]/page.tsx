import type { Metadata } from "next";
import { notFound } from "next/navigation";
import InsiderPersonClient from "../InsiderPersonClient";
import type { InsiderPerson } from "@/lib/insiders";
import { fetchJsonOr404 } from "@/lib/apiFetch";
import {
  displayInsiderName,
  insiderPageIndexable,
} from "@/lib/insiderIndexing";
import { dateSpan, fitDescription } from "@/lib/metaDescription";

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
  const t = data.totals;
  // Companies arrive newest filing first, so the lead one is where the
  // insider is active now; it also tells apart two insiders with one name.
  const lead = data.companies[0]?.company_name;
  const companies = data.companies
    .slice(0, 3)
    .map((c) => c.company_name)
    .join(", ");
  return {
    title: {
      absolute: lead
        ? `${name} (${lead}) Insider Trades`
        : `${name} Insider Trades`,
    },
    // 110 to 132 characters on 2026-12-08 (lib/metaDescription.ts): the
    // span of the filings follows while there is room.
    description: fitDescription(
      `${name}'s SEDI insider filings across ${plural(t.companies, "company", "companies")}${companies ? ` including ${companies}` : ""}: ${plural(t.buy_count, "open-market buy", "open-market buys")} and ${plural(t.sell_count, "sell", "sells")} on record.`,
      [dateSpan("Filings", t.first_date, t.last_date), "Updated nightly."],
    ),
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
