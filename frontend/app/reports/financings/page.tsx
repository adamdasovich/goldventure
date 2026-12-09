import type { Metadata } from "next";
import Link from "next/link";
import SiteHeader from "@/components/SiteHeader";
import { jsonLd } from "@/lib/jsonLd";
import EmbedSnippet from "@/components/indexes/EmbedSnippet";
import {
  fetchMonthList,
  latestMonthSnippet,
  monthImageUrl,
  shortCad,
} from "@/lib/financingMonth";

const CANONICAL = "https://juniorminingintelligence.com/reports/financings";
const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

export const revalidate = 3600;

export const metadata: Metadata = {
  title: {
    absolute: "Weekly Financing Roundup: Junior Mining Private Placements",
  },
  description:
    "The Weekly Financing Roundup: junior mining private placements, bought deals and flow-through raises, with amounts, deal counts and the companies behind each.",
  alternates: { canonical: CANONICAL },
  openGraph: {
    title: "Weekly Financing Roundup — Junior Mining Raises",
    description:
      "Every week's junior mining raises — private placements, bought deals, flow-through — with amounts, deal counts, and the companies behind them.",
    type: "website",
    url: CANONICAL,
    siteName: "Junior Mining Intelligence",
    images: [{ url: "/og-image.png", width: 1200, height: 630 }],
  },
  twitter: {
    card: "summary_large_image",
    title: "Weekly Financing Roundup — Junior Mining Raises",
    description:
      "Junior mining raises each week — private placements, bought deals, flow-through — with amounts and companies.",
    images: ["/og-image.png"],
  },
};

interface WeekSummary {
  week_ending: string;
  generated_at: string | null;
  count: number;
  total_amount_usd: number;
  top_commodity: string | null;
}

async function fetchWeeks(): Promise<WeekSummary[]> {
  try {
    const res = await fetch(`${API_BASE_URL}/reports/financings/`, {
      next: { revalidate: 3600 },
    });
    if (!res.ok) return [];
    const data = await res.json();
    return data.weeks || [];
  } catch (error) {
    console.error("Failed to fetch financing roundups:", error);
    return [];
  }
}

function formatWeekEnding(iso: string): string {
  const d = new Date(`${iso}T12:00:00Z`);
  return d.toLocaleDateString("en-US", {
    year: "numeric",
    month: "long",
    day: "numeric",
    timeZone: "UTC",
  });
}

// Amounts are the rounds' own currency, Canadian dollars for the TSX, TSXV
// and CSE listings that make up the table (the API field name is a misnomer).
function formatCAD(amount: number): string {
  if (!amount) return "—";
  if (amount >= 1_000_000)
    return `C$${(amount / 1_000_000).toLocaleString("en-CA", { maximumFractionDigits: 1 })}M`;
  if (amount >= 1_000)
    return `C$${(amount / 1_000).toLocaleString("en-CA", { maximumFractionDigits: 0 })}K`;
  return `C$${amount.toLocaleString("en-CA", { maximumFractionDigits: 0 })}`;
}

const collectionJsonLd = {
  "@context": "https://schema.org",
  "@type": "CollectionPage",
  name: "Weekly Financing Roundup",
  url: CANONICAL,
  description:
    "Archive of weekly junior mining financing roundups covering private placements, bought deals, and flow-through raises.",
  isPartOf: {
    "@type": "WebSite",
    "@id": "https://juniorminingintelligence.com/#website",
  },
};

export default async function FinancingRoundupArchivePage() {
  const [weeks, months] = await Promise.all([fetchWeeks(), fetchMonthList()]);

  return (
    <>
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: jsonLd(collectionJsonLd) }}
      />
      <SiteHeader active="/reports/financings" />
      {/* The site body is slate-900; these pages are light documents, so
          they carry their own surface. */}
      <div className="min-h-screen bg-slate-50">
        <main className="mx-auto max-w-4xl px-4 py-10 sm:py-14">
          <header className="mb-10 border-b border-amber-700/40 pb-6">
            <p className="mb-2 text-xs font-semibold uppercase tracking-[0.2em] text-amber-700">
              Junior mining financings
            </p>
            <h1 className="text-3xl font-bold text-slate-900 sm:text-4xl">
              Weekly Financing Roundup
            </h1>
            <p className="mt-3 max-w-2xl text-base leading-relaxed text-slate-600">
              Junior miners fund exploration through the market — private
              placements, bought deals, and flow-through share offerings. Each
              week we round up the raises we&apos;ve tracked across gold,
              silver, copper, lithium, and critical minerals: how much was
              raised, by whom, and in what structure. It&apos;s a fast read on
              where capital is actually flowing in the sector.
            </p>
          </header>

          {/* The monthly reports (2026-12-09): a month of closed rounds,
              equity apart from loans, with a CSV and a chart to embed. */}
          {months.length > 0 && (
            <section className="mb-10">
              <h2 className="mb-3 text-xl font-bold text-slate-900">
                Monthly financing reports
              </h2>
              <ul className="space-y-3">
                {months.map((m) => (
                  <li
                    key={m.month}
                    className="rounded border border-slate-200 bg-white p-5"
                  >
                    <Link
                      href={`/reports/financings/${m.month}`}
                      className="inline-flex min-h-11 items-center text-lg font-semibold text-slate-900 hover:text-amber-800 hover:underline md:min-h-6"
                    >
                      Junior mining financings: {m.label}
                    </Link>
                    <p className="mt-1 text-sm text-slate-600">
                      {m.equity_rounds} equity round
                      {m.equity_rounds === 1 ? "" : "s"} closed ·{" "}
                      {shortCad(m.equity_amount)} raised · by metal and
                      exchange, flow-through and LIFE, with a CSV
                    </p>
                  </li>
                ))}
              </ul>
              <EmbedSnippet
                kind="financings"
                tone="light"
                target="latest"
                label="Embed the newest month's chart"
                note="A picture of the newest month's figures and the twelve-month chart, 1200 by 630, served from this site. It changes by itself when a new month is published. The link around it is the attribution."
                image={monthImageUrl("latest")}
                width={1200}
                height={630}
                snippet={latestMonthSnippet()}
              />
            </section>
          )}

          {months.length > 0 && weeks.length > 0 && (
            <h2 className="mb-3 text-xl font-bold text-slate-900">
              Week by week
            </h2>
          )}

          {weeks.length === 0 ? (
            <div className="rounded border border-slate-200 bg-slate-50 p-6 text-center text-slate-600">
              No financing roundups published yet. Check back after
              Friday&apos;s report generates.
            </div>
          ) : (
            <ul className="space-y-3">
              {weeks.map((week) => (
                <li
                  key={week.week_ending}
                  className="flex flex-col gap-2 rounded border border-slate-200 bg-white p-5 transition hover:border-amber-700/60 hover:shadow-sm sm:flex-row sm:items-center sm:justify-between"
                >
                  <div>
                    <Link
                      href={`/reports/financings/${week.week_ending}`}
                      className="text-lg font-semibold text-slate-900 hover:text-amber-800 hover:underline"
                    >
                      Week ending {formatWeekEnding(week.week_ending)}
                    </Link>
                    <p className="mt-1 text-sm text-slate-600">
                      {week.count} financing{week.count === 1 ? "" : "s"} ·{" "}
                      {formatCAD(week.total_amount_usd)} raised
                      {week.top_commodity
                        ? ` · led by ${week.top_commodity}`
                        : ""}
                    </p>
                  </div>
                  <Link
                    href={`/reports/financings/${week.week_ending}`}
                    className="self-start rounded bg-amber-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-amber-800 sm:self-auto"
                  >
                    View roundup
                  </Link>
                </li>
              ))}
            </ul>
          )}

          <footer className="mt-12 border-t border-slate-200 pt-6 text-sm text-slate-500">
            Roundups cover the trailing 7 days through each Friday close. See
            also{" "}
            <Link
              href="/open-financings"
              className="text-amber-800 hover:underline"
            >
              Open Financings
            </Link>{" "}
            for rounds still raising money, and the{" "}
            <Link
              href="/reports/weekly"
              className="text-amber-800 hover:underline"
            >
              Weekly Snapshot
            </Link>{" "}
            for the industry&apos;s whole week.
          </footer>
        </main>
      </div>
    </>
  );
}
