import type { Metadata } from "next";
import Link from "next/link";
import SiteHeader from "@/components/SiteHeader";
import { weeklyPdfPath } from "@/lib/weeklyReportLinks";

const CANONICAL = "https://juniorminingintelligence.com/reports/weekly";
const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

// Cache for one hour; the report is generated weekly so this is generous.
export const revalidate = 3600;

export const metadata: Metadata = {
  // The root template appends "| Junior Mining Intelligence", the brand;
  // "Weekly Snapshot" is the report's own name. 68 characters with the
  // suffix ("the Week in Junior Mining" made 71, 2026-12-08).
  title: "Weekly Snapshot: the Junior Mining Week",
  description:
    "Friday snapshot of junior mining activity: top stock moves with catalysts, new NI 43-101 reports, financings closed, metal price changes, and emerging themes.",
  alternates: { canonical: CANONICAL },
  openGraph: {
    title: "Weekly Snapshot | Junior Mining Intelligence",
    description:
      "Top movers with catalysts, new NI 43-101 reports, financings closed, metal prices, emerging themes — every Friday after the close.",
    type: "website",
    url: CANONICAL,
  },
};

interface ReportSummary {
  week_ending: string;
  status: string;
  generated_at: string | null;
  has_pdf: boolean;
  html_url: string;
  pdf_url: string | null;
}

interface ReportListResponse {
  count: number;
  reports: ReportSummary[];
}

async function fetchReports(): Promise<ReportSummary[]> {
  try {
    const response = await fetch(`${API_BASE_URL}/reports/weekly/`, {
      next: { revalidate: 3600 },
    });
    if (!response.ok) return [];
    const data: ReportListResponse = await response.json();
    return data.reports || [];
  } catch (error) {
    console.error("Failed to fetch weekly reports:", error);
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

export default async function WeeklyReportsArchivePage() {
  const reports = await fetchReports();

  return (
    <>
      <SiteHeader active="/reports/weekly" />
      {/* The site body is slate-900; these pages are light documents, so
          they carry their own surface. */}
      <div className="min-h-screen bg-slate-50">
        <main className="mx-auto max-w-4xl px-4 py-10 sm:py-14">
          <header className="mb-10 border-b border-amber-700/40 pb-6">
            <p className="mb-2 text-xs font-semibold uppercase tracking-[0.2em] text-amber-700">
              Junior Mining Intelligence · Archive
            </p>
            <h1 className="text-3xl font-bold text-slate-900 sm:text-4xl">
              Weekly Snapshot
            </h1>
            <p className="mt-3 max-w-2xl text-base leading-relaxed text-slate-600">
              A Friday afternoon snapshot of the junior mining industry — top
              stock moves with catalysts, new NI 43-101 reports, financings
              closed, metal price changes, and emerging themes. Generated
              automatically after the close.
            </p>
          </header>

          {reports.length === 0 ? (
            <div className="rounded border border-slate-200 bg-slate-50 p-6 text-center text-slate-600">
              No reports published yet. Check back after Friday at 5:30 PM ET.
            </div>
          ) : (
            <ul className="space-y-3">
              {reports.map((report) => (
                <li
                  key={report.week_ending}
                  className="flex flex-col gap-3 rounded border border-slate-200 bg-white p-5 transition hover:border-amber-700/60 hover:shadow-sm sm:flex-row sm:items-center sm:justify-between"
                >
                  <div>
                    <Link
                      href={`/reports/weekly/${report.week_ending}`}
                      className="text-lg font-semibold text-slate-900 hover:text-amber-800 hover:underline"
                    >
                      Week ending {formatWeekEnding(report.week_ending)}
                    </Link>
                    {report.generated_at && (
                      <p className="mt-1 text-xs text-slate-500">
                        Generated{" "}
                        {new Date(report.generated_at).toLocaleString("en-US", {
                          dateStyle: "medium",
                          timeStyle: "short",
                          timeZone: "America/New_York",
                        })}{" "}
                        ET
                      </p>
                    )}
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <Link
                      href={`/reports/weekly/${report.week_ending}`}
                      className="inline-flex min-h-11 items-center rounded bg-amber-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-amber-800 md:min-h-0"
                    >
                      Read
                    </Link>
                    {report.has_pdf && (
                      <a
                        href={weeklyPdfPath(report.week_ending)}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex min-h-11 items-center rounded border border-slate-300 px-3 py-1.5 text-sm font-medium text-slate-700 hover:border-slate-400 hover:bg-slate-50 md:min-h-0"
                      >
                        PDF
                      </a>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          )}

          {/* The archive list alone left this page at ~287 words, thin enough to
            sit in "crawled - currently not indexed" and earning 1 organic
            session in the 30 days to 2026-08-26. The sections below describe
            what a report actually contains, drawn from the real data_snapshot
            keys the generator writes, so the page says something to a reader
            arriving from search rather than only to someone already looking for
            an archive. */}
          <section className="mt-16 border-t border-slate-200 pt-10">
            <h2 className="text-2xl font-bold text-slate-900">
              What each report contains
            </h2>
            <p className="mt-3 max-w-2xl text-base leading-relaxed text-slate-600">
              The report is generated after the Friday close and covers the
              trailing seven days across every junior miner tracked on the
              platform. It is assembled from the same data behind the company
              profiles, not written from a news feed.
            </p>

            <dl className="mt-8 space-y-6">
              <div>
                <dt className="font-semibold text-slate-900">
                  Top developments
                </dt>
                <dd className="mt-1 text-slate-600 leading-relaxed">
                  The week reduced to the handful of events that actually
                  mattered — a resource upgrade, a financing that changes a
                  balance sheet, a drill hole that reprices a project.
                </dd>
              </div>
              <div>
                <dt className="font-semibold text-slate-900">
                  Stock movers, with the catalyst attached
                </dt>
                <dd className="mt-1 text-slate-600 leading-relaxed">
                  Around fifty of the largest moves each week, each matched to
                  the release that caused it. A 30% move with no news behind it
                  is a different signal from a 30% move on a drill result, and
                  the report distinguishes them.
                </dd>
              </div>
              <div>
                <dt className="font-semibold text-slate-900">
                  Material news releases
                </dt>
                <dd className="mt-1 text-slate-600 leading-relaxed">
                  Roughly fifty releases a week filtered down from everything
                  published — assay results, permitting decisions, agreements
                  and management changes, with the routine corporate filings
                  removed.
                </dd>
              </div>
              <div>
                <dt className="font-semibold text-slate-900">
                  Financings closed
                </dt>
                <dd className="mt-1 text-slate-600 leading-relaxed">
                  Which companies raised, how much, and on what terms. For
                  rounds that are still open rather than already closed, see{" "}
                  <Link
                    href="/open-financings"
                    className="font-medium text-amber-800 hover:underline"
                  >
                    open financings
                  </Link>
                  .
                </dd>
              </div>
              <div>
                <dt className="font-semibold text-slate-900">
                  New NI 43-101 technical reports
                </dt>
                <dd className="mt-1 text-slate-600 leading-relaxed">
                  Resource estimates, PEAs and feasibility studies filed during
                  the week — the documents that move a project between stages.
                </dd>
              </div>
              <div>
                <dt className="font-semibold text-slate-900">
                  Metal prices and emerging themes
                </dt>
                <dd className="mt-1 text-slate-600 leading-relaxed">
                  Weekly changes across the metals that matter to juniors, plus
                  the themes showing up repeatedly across the week&apos;s
                  releases — a district attracting several financings, or a
                  commodity suddenly drawing exploration budgets.
                </dd>
              </div>
            </dl>
          </section>

          <section className="mt-12 border-t border-slate-200 pt-10">
            <h2 className="text-2xl font-bold text-slate-900">
              Where to go next
            </h2>
            <ul className="mt-4 space-y-3 text-slate-600">
              <li>
                <Link
                  href="/open-financings"
                  className="font-medium text-amber-800 hover:underline"
                >
                  Open financings
                </Link>{" "}
                — the raises still open, with terms, warrants and closing dates.
              </li>
              <li>
                <Link
                  href="/companies"
                  className="font-medium text-amber-800 hover:underline"
                >
                  Company database
                </Link>{" "}
                — profiles for 400+ juniors, with projects, resources and
                financing history.
              </li>
              <li>
                <Link
                  href="/investor-tools"
                  className="font-medium text-amber-800 hover:underline"
                >
                  Investor tools
                </Link>{" "}
                — nineteen screeners and analysers for grade, dilution, warrants
                and drill results.
              </li>
            </ul>
          </section>

          <footer className="mt-12 text-center text-xs text-slate-500">
            Reports cover the trailing 7 days through the Friday close.
          </footer>
        </main>
      </div>
    </>
  );
}
