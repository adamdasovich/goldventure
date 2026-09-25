import type { Metadata } from "next";
import Link from "next/link";
import InsiderPeopleClient from "./InsiderPeopleClient";
import type { InsiderPeopleIndex } from "@/lib/insiders";

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

export const revalidate = 3600;

export const metadata: Metadata = {
  title: "Most active insiders",
  description:
    "Junior mining directors, officers and 10% holders ranked by open-market buying over the last 90 days, from SEDI filings, with a page per insider across every company they file at.",
  alternates: { canonical: "/insiders/people" },
};

export default async function InsiderPeoplePage() {
  // Anonymous, so the crawler sees names, companies and counts; the client
  // re-fetches with the visitor's token for the dollar columns.
  let initial: InsiderPeopleIndex | null = null;
  try {
    const res = await fetch(
      `${API_BASE_URL}/insiders/people/?days=90&limit=100`,
      {
        next: { revalidate: 3600 },
      },
    );
    if (res.ok) initial = (await res.json()) as InsiderPeopleIndex;
  } catch {
    initial = null;
  }

  return (
    <div className="max-w-6xl mx-auto px-4 py-10">
      <nav className="text-xs text-slate-500 mb-3">
        <Link href="/insiders" className="hover:text-gold-300">
          Insider activity
        </Link>
        <span className="mx-1">/</span>
        People
      </nav>
      <h1 className="text-4xl font-bold text-gold-400 mb-3">
        Most active insiders
      </h1>
      <p className="text-slate-400 max-w-3xl mb-6">
        Directors, officers and 10% holders ranked by what they bought on the
        open market in the last 90 days. Each name opens that insider&apos;s
        record across every company they file at, because the same people sit on
        several junior boards and SEDI tracks them by number.
      </p>
      <InsiderPeopleClient initial={initial} />
    </div>
  );
}
