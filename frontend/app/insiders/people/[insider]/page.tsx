import type { Metadata } from "next";
import { notFound } from "next/navigation";
import InsiderPersonClient from "../InsiderPersonClient";
import type { InsiderPerson } from "@/lib/insiders";

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

// Filings arrive nightly; an hour of ISR keeps the crawlable version fresh
// and the client re-fetches for signed-in users.
export const revalidate = 3600;

async function load(insider: string): Promise<InsiderPerson | null> {
  const key = decodeURIComponent(insider).trim();
  if (!/^[A-Za-z0-9]{2,20}$/.test(key)) return null;
  try {
    const res = await fetch(
      `${API_BASE_URL}/insiders/people/${encodeURIComponent(key)}/?limit=100`,
      {
        next: { revalidate: 3600 },
      },
    );
    if (res.status === 404) return null;
    if (!res.ok) throw new Error(`insider ${key}: API returned ${res.status}`);
    return (await res.json()) as InsiderPerson;
  } catch {
    return null;
  }
}

export async function generateMetadata({
  params,
}: {
  params: Promise<{ insider: string }>;
}): Promise<Metadata> {
  const { insider } = await params;
  const data = await load(insider);
  if (!data) return { title: "Insider not found", robots: { index: false } };
  const companies = data.companies
    .slice(0, 3)
    .map((c) => c.company_name)
    .join(", ");
  return {
    title: `${data.name} insider filings`,
    description: `${data.name}'s SEDI insider filings across ${data.totals.companies} compan${data.totals.companies === 1 ? "y" : "ies"}${companies ? ` including ${companies}` : ""}: ${data.totals.buy_count} open-market buys and ${data.totals.sell_count} sells on record.`,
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
