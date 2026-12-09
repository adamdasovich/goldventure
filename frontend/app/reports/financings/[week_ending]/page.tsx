import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { fetchJsonOr404 } from "@/lib/apiFetch";

import SiteHeader from "@/components/SiteHeader";
import { companyHref } from "@/lib/companyUrl";
import WeekContext from "./WeekContext";
import { jsonLd } from "@/lib/jsonLd";
import { fitDescription } from "@/lib/metaDescription";
import MonthlyFinancingReport from "@/components/reports/MonthlyFinancingReport";
import {
  MONTH_RE,
  fetchMonth,
  fetchMonthList,
  monthImageUrl,
} from "@/lib/financingMonth";

const BASE = "https://juniorminingintelligence.com";
const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

export const revalidate = 3600;

interface FinancingItem {
  financing_id: number;
  company_id: number;
  company_slug?: string | null;
  company_name: string;
  ticker: string | null;
  financing_type: string;
  status: string | null;
  announced_date: string;
  amount_raised_usd: number;
  lead_agent: string | null;
  press_release_url: string | null;
  primary_commodity: string | null;
}

interface WeekDetail {
  week_ending: string;
  window_start: string | null;
  window_end: string | null;
  count: number;
  total_amount_usd: number;
  by_type: { type: string; count: number; amount_usd: number }[];
  by_commodity: { commodity: string; count: number; amount_usd: number }[];
  items: FinancingItem[];
}

// null only when the API says the week does not exist. A dropped connection
// throws (lib/apiFetch.ts): three roundups were built as 404s on 2026-09-16
// because a failed fetch here used to read as "no such week".
// The segment is an ISO date; anything else is a 404 before the API is asked.
const WEEK_RE = /^\d{4}-\d{2}-\d{2}$/;

async function fetchWeek(weekEnding: string): Promise<WeekDetail | null> {
  if (!WEEK_RE.test(weekEnding)) return null;
  return fetchJsonOr404<WeekDetail>(
    `${API_BASE_URL}/reports/financings/${encodeURIComponent(weekEnding)}/`,
    { next: { revalidate: 3600 } },
  );
}

async function fetchWeekList(): Promise<string[]> {
  const data = await fetchJsonOr404<{ weeks?: { week_ending: string }[] }>(
    `${API_BASE_URL}/reports/financings/`,
    { next: { revalidate: 3600 } },
  );
  return (data?.weeks || []).map((w) => w.week_ending);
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
function formatCAD(amount: number, compact = true): string {
  if (!amount) return "—";
  if (compact && amount >= 1_000_000)
    return `C$${(amount / 1_000_000).toLocaleString("en-CA", { maximumFractionDigits: 1 })}M`;
  if (compact && amount >= 1_000)
    return `C$${(amount / 1_000).toLocaleString("en-CA", { maximumFractionDigits: 0 })}K`;
  return `C$${amount.toLocaleString("en-CA", { maximumFractionDigits: 0 })}`;
}

function titleCase(s: string | null): string {
  if (!s) return "—";
  return s.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

// The segment is a week ("2026-12-04") or a month ("2026-11": the monthly
// report, components/reports/MonthlyFinancingReport.tsx). Next allows one
// dynamic segment a level, so both live here.
export async function generateStaticParams() {
  const [weeks, months] = await Promise.all([
    fetchWeekList(),
    fetchMonthList(),
  ]);
  return [
    ...weeks.map((week_ending) => ({ week_ending })),
    ...months.map((m) => ({ week_ending: m.month })),
  ];
}

async function monthMetadata(month: string): Promise<Metadata> {
  const report = await fetchMonth(month);
  const canonical = `${BASE}/reports/financings/${month}`;
  if (!report) {
    return {
      title: "Monthly Financing Report Not Found",
      alternates: { canonical },
      robots: { index: false, follow: true },
    };
  }
  // The backend's own title (within 70 characters) and its first sentences.
  const title = report.title;
  const description = fitDescription(report.summary[0] || "", [
    report.summary[1] || "",
    "Equity apart from loans, by metal and exchange, with the method and a CSV.",
    "By metal and exchange, with a CSV.",
  ]);
  const image = monthImageUrl(month);
  return {
    title: { absolute: title },
    description,
    alternates: { canonical },
    openGraph: {
      title,
      description,
      type: "article",
      url: canonical,
      siteName: "Junior Mining Intelligence",
      images: [{ url: image, width: 1200, height: 630 }],
    },
    twitter: {
      card: "summary_large_image",
      title,
      description,
      images: [image],
    },
  };
}

type Props = { params: Promise<{ week_ending: string }> };

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { week_ending } = await params;
  if (MONTH_RE.test(week_ending)) return monthMetadata(week_ending);
  const week = await fetchWeek(week_ending);
  const canonical = `${BASE}/reports/financings/${week_ending}`;

  if (!week || week.count === 0) {
    return {
      title: "Weekly Financing Roundup Not Found",
      alternates: { canonical },
      robots: { index: false, follow: true },
    };
  }

  const dateLabel = formatWeekEnding(week.week_ending);
  // Absolute (no brand suffix): with it and the old wording the title ran
  // past 100 characters.
  const title = `Junior Mining Financings, ${dateLabel}: ${formatCAD(week.total_amount_usd)}, ${week.count} Deal${week.count === 1 ? "" : "s"}`;
  // Within 160 characters (lib/metaDescription.ts); it ran 215 to 223.
  const description = fitDescription(
    `${week.count} junior mining financing${week.count === 1 ? "" : "s"} totalling ${formatCAD(week.total_amount_usd, false)} ${week.count === 1 ? "was" : "were"} announced in the week ending ${dateLabel}.`,
    [
      [
        "Private placements, bought deals and flow-through raises across gold, silver, copper, lithium and critical minerals.",
        "Private placements, bought deals and flow-through raises.",
        "Placements, bought deals and flow-through raises.",
      ],
    ],
  );

  return {
    title: { absolute: title },
    description,
    alternates: { canonical },
    openGraph: {
      title,
      description,
      type: "article",
      url: canonical,
      siteName: "Junior Mining Intelligence",
      images: [{ url: "/og-image.png", width: 1200, height: 630 }],
    },
    twitter: {
      card: "summary_large_image",
      title,
      description,
      images: ["/og-image.png"],
    },
  };
}

export default async function FinancingRoundupPage({ params }: Props) {
  const { week_ending } = await params;
  if (MONTH_RE.test(week_ending)) {
    const report = await fetchMonth(week_ending);
    if (!report) notFound();
    return <MonthlyFinancingReport report={report} />;
  }
  const week = await fetchWeek(week_ending);
  if (!week) notFound();

  const canonical = `${BASE}/reports/financings/${week_ending}`;
  const dateLabel = formatWeekEnding(week.week_ending);
  const biggest = week.items[0]; // API returns items sorted by amount desc

  const articleJsonLd = {
    "@context": "https://schema.org",
    "@type": "Article",
    headline: `Weekly Financing Roundup — Week of ${dateLabel}`,
    description: `${week.count} junior mining financings totalling ${formatCAD(week.total_amount_usd, false)} announced in the week ending ${dateLabel}.`,
    datePublished: week.week_ending,
    dateModified: week.week_ending,
    author: {
      "@type": "Organization",
      name: "Junior Mining Intelligence",
      url: BASE,
    },
    publisher: {
      "@type": "Organization",
      name: "Junior Mining Intelligence",
      logo: { "@type": "ImageObject", url: `${BASE}/logo.png` },
    },
    mainEntityOfPage: { "@type": "WebPage", "@id": canonical },
    about: [
      { "@type": "Thing", name: "Junior Mining Financing" },
      { "@type": "Thing", name: "Private Placement" },
    ],
  };

  const breadcrumbJsonLd = {
    "@context": "https://schema.org",
    "@type": "BreadcrumbList",
    itemListElement: [
      { "@type": "ListItem", position: 1, name: "Home", item: BASE },
      {
        "@type": "ListItem",
        position: 2,
        name: "Weekly Financing Roundup",
        item: `${BASE}/reports/financings`,
      },
      {
        "@type": "ListItem",
        position: 3,
        name: `Week of ${dateLabel}`,
        item: canonical,
      },
    ],
  };

  return (
    <>
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: jsonLd(articleJsonLd) }}
      />
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: jsonLd(breadcrumbJsonLd) }}
      />
      <SiteHeader active="/reports/financings" />
      {/* The site body is slate-900; these pages are light documents, so
          they carry their own surface. */}
      <div className="min-h-screen bg-slate-50">
        <main className="mx-auto max-w-5xl px-4 py-10 sm:py-14">
          <nav className="mb-6 text-sm text-slate-500">
            <Link href="/" className="hover:text-amber-800">
              Home
            </Link>
            <span className="mx-2">/</span>
            <Link href="/reports/financings" className="hover:text-amber-800">
              Weekly Financing Roundup
            </Link>
            <span className="mx-2">/</span>
            <span className="text-slate-700">Week of {dateLabel}</span>
          </nav>

          <header className="mb-8 border-b border-amber-700/40 pb-6">
            <p className="mb-2 text-xs font-semibold uppercase tracking-[0.2em] text-amber-700">
              Junior mining financings
            </p>
            <h1 className="text-3xl font-bold text-slate-900 sm:text-4xl">
              Weekly Financing Roundup — Week of {dateLabel}
            </h1>
            {week.count === 0 ? (
              <p className="mt-3 text-base text-slate-600">
                No financings were tracked in this window.
              </p>
            ) : (
              <p className="mt-3 max-w-3xl text-base leading-relaxed text-slate-600">
                Junior mining companies announced{" "}
                <strong className="text-slate-900">{week.count}</strong>{" "}
                financing
                {week.count === 1 ? "" : "s"} totalling{" "}
                <strong className="text-slate-900">
                  {formatCAD(week.total_amount_usd, false)}
                </strong>{" "}
                in the week ending {dateLabel}
                {biggest && biggest.amount_raised_usd > 0 ? (
                  <>
                    , led by {biggest.company_name}
                    {biggest.ticker ? ` (${biggest.ticker})` : ""} at{" "}
                    {formatCAD(biggest.amount_raised_usd, false)}
                  </>
                ) : null}
                . Below is the full breakdown by structure, commodity, and
                company.
              </p>
            )}
          </header>

          {week.count > 0 && (
            <>
              {/* Summary stat cards */}
              <div className="mb-10 grid grid-cols-1 gap-4 sm:grid-cols-3">
                <div className="rounded border border-slate-200 bg-white p-5">
                  <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
                    Total Raised
                  </p>
                  <p className="mt-1 text-2xl font-bold text-slate-900">
                    {formatCAD(week.total_amount_usd)}
                  </p>
                </div>
                <div className="rounded border border-slate-200 bg-white p-5">
                  <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
                    Financings
                  </p>
                  <p className="mt-1 text-2xl font-bold text-slate-900">
                    {week.count}
                  </p>
                </div>
                <div className="rounded border border-slate-200 bg-white p-5">
                  <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
                    Biggest Raise
                  </p>
                  <p className="mt-1 text-2xl font-bold text-slate-900">
                    {biggest ? formatCAD(biggest.amount_raised_usd) : "—"}
                  </p>
                </div>
              </div>

              {/* Breakdowns */}
              <div className="mb-10 grid grid-cols-1 gap-8 md:grid-cols-2">
                {week.by_commodity.length > 0 && (
                  <section>
                    <h2 className="mb-3 text-xl font-bold text-slate-900">
                      By commodity
                    </h2>
                    <div className="overflow-x-auto">
                      <table className="w-full border border-slate-200 text-sm">
                        <thead className="bg-slate-50 text-left text-slate-600">
                          <tr>
                            <th className="border-b border-slate-200 px-3 py-2">
                              Commodity
                            </th>
                            <th className="border-b border-slate-200 px-3 py-2">
                              Deals
                            </th>
                            <th className="border-b border-slate-200 px-3 py-2 text-right">
                              Raised
                            </th>
                          </tr>
                        </thead>
                        <tbody>
                          {week.by_commodity
                            .slice()
                            .sort((a, b) => b.amount_usd - a.amount_usd)
                            .map((row) => (
                              <tr key={row.commodity}>
                                <td className="border-b border-slate-100 px-3 py-2 text-slate-800">
                                  {titleCase(row.commodity)}
                                </td>
                                <td className="border-b border-slate-100 px-3 py-2 text-slate-600">
                                  {row.count}
                                </td>
                                <td className="border-b border-slate-100 px-3 py-2 text-right text-slate-800">
                                  {formatCAD(row.amount_usd)}
                                </td>
                              </tr>
                            ))}
                        </tbody>
                      </table>
                    </div>
                  </section>
                )}

                {week.by_type.length > 0 && (
                  <section>
                    <h2 className="mb-3 text-xl font-bold text-slate-900">
                      By financing type
                    </h2>
                    <div className="overflow-x-auto">
                      <table className="w-full border border-slate-200 text-sm">
                        <thead className="bg-slate-50 text-left text-slate-600">
                          <tr>
                            <th className="border-b border-slate-200 px-3 py-2">
                              Type
                            </th>
                            <th className="border-b border-slate-200 px-3 py-2">
                              Deals
                            </th>
                            <th className="border-b border-slate-200 px-3 py-2 text-right">
                              Raised
                            </th>
                          </tr>
                        </thead>
                        <tbody>
                          {week.by_type
                            .slice()
                            .sort((a, b) => b.amount_usd - a.amount_usd)
                            .map((row) => (
                              <tr key={row.type}>
                                <td className="border-b border-slate-100 px-3 py-2 text-slate-800">
                                  {titleCase(row.type)}
                                </td>
                                <td className="border-b border-slate-100 px-3 py-2 text-slate-600">
                                  {row.count}
                                </td>
                                <td className="border-b border-slate-100 px-3 py-2 text-right text-slate-800">
                                  {formatCAD(row.amount_usd)}
                                </td>
                              </tr>
                            ))}
                        </tbody>
                      </table>
                    </div>
                  </section>
                )}
              </div>

              {/* Full list */}
              <section>
                <h2 className="mb-3 text-xl font-bold text-slate-900">
                  All financings this week
                </h2>
                <div className="overflow-x-auto">
                  <table className="w-full border border-slate-200 text-sm">
                    <thead className="bg-slate-50 text-left text-slate-600">
                      <tr>
                        <th className="border-b border-slate-200 px-3 py-2">
                          Company
                        </th>
                        <th className="border-b border-slate-200 px-3 py-2">
                          Type
                        </th>
                        <th className="border-b border-slate-200 px-3 py-2">
                          Commodity
                        </th>
                        <th className="border-b border-slate-200 px-3 py-2 text-right">
                          Amount
                        </th>
                        <th className="border-b border-slate-200 px-3 py-2">
                          Announced
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {week.items.map((item) => (
                        <tr key={item.financing_id} className="align-top">
                          <td className="border-b border-slate-100 px-3 py-2">
                            <Link
                              href={companyHref({
                                id: item.company_id,
                                slug: item.company_slug,
                              })}
                              className="font-medium text-amber-800 hover:underline"
                            >
                              {item.company_name}
                            </Link>
                            {item.ticker && (
                              <span className="ml-1 text-xs text-slate-500">
                                {item.ticker}
                              </span>
                            )}
                            {item.press_release_url && (
                              <a
                                href={item.press_release_url}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="ml-2 text-xs text-slate-400 hover:text-amber-700"
                              >
                                (release)
                              </a>
                            )}
                          </td>
                          <td className="border-b border-slate-100 px-3 py-2 text-slate-700">
                            {titleCase(item.financing_type)}
                          </td>
                          <td className="border-b border-slate-100 px-3 py-2 text-slate-700">
                            {titleCase(item.primary_commodity)}
                          </td>
                          <td className="border-b border-slate-100 px-3 py-2 text-right text-slate-800">
                            {formatCAD(item.amount_raised_usd)}
                          </td>
                          <td className="border-b border-slate-100 px-3 py-2 text-slate-600">
                            {item.announced_date}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            </>
          )}

          {/*
          Prose around the table. Without it the page was ~200 words of rows and
          headings -- thin content, and nine of these went into the sitemap when
          the archive gap was fixed.
        */}
          <WeekContext
            weekLabel={dateLabel}
            count={week.count}
            totalUsd={week.total_amount_usd}
            items={week.items}
            byType={week.by_type}
            byCommodity={week.by_commodity}
          />

          <footer className="mt-12 border-t border-slate-200 pt-6 text-sm text-slate-500">
            <Link
              href="/reports/financings"
              className="text-amber-800 hover:underline"
            >
              ← All weekly financing roundups
            </Link>
            <span className="mx-2">·</span>
            Amounts are in Canadian dollars as announced, except where a company
            reports in another currency. See{" "}
            <Link
              href="/open-financings"
              className="text-amber-800 hover:underline"
            >
              Open Financings
            </Link>{" "}
            for rounds still raising money.
          </footer>
        </main>
      </div>
    </>
  );
}
