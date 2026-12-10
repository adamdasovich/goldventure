import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { fetchJsonOr404 } from "@/lib/apiFetch";

import SiteHeader from "@/components/SiteHeader";
import WeeklyReport, {
  type WeeklyData,
} from "@/components/reports/WeeklyReport";
import PhraseEntry from "@/components/phrase/PhraseEntry";
import { fetchPhraseEntry } from "@/lib/phraseWeek";
import { weeklyPdfPath, weeklyPrintPath } from "@/lib/weeklyReportLinks";

const SITE_URL = "https://juniorminingintelligence.com";
const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

export const revalidate = 3600;

// No paths at build time, each cached on its first visit. Without this the
// route renders on every request and `revalidate` above does nothing.
export function generateStaticParams() {
  return [];
}

interface PageProps {
  params: Promise<{ week_ending: string }>;
}

// A dropped connection throws rather than reading as "no such report"
// (lib/apiFetch.ts); only a 404 from the data endpoint is a missing week.
async function fetchReportData(weekEnding: string): Promise<WeeklyData | null> {
  return fetchJsonOr404<WeeklyData>(
    `${API_BASE_URL}/reports/weekly/${weekEnding}/data/`,
    { next: { revalidate: 3600 } },
  );
}

function isValidDate(s: string): boolean {
  return /^\d{4}-\d{2}-\d{2}$/.test(s) && !Number.isNaN(Date.parse(s));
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

export async function generateMetadata({
  params,
}: PageProps): Promise<Metadata> {
  const { week_ending } = await params;
  if (!isValidDate(week_ending)) return {};

  const canonical = `${SITE_URL}/reports/weekly/${week_ending}`;
  // Absolute (no brand suffix): with it the title ran to 77 characters.
  const title = `Junior Mining Weekly Snapshot: Week Ending ${formatWeekEnding(week_ending)}`;
  // Dated, so the 19 reports stop sharing one description.
  const description = `Junior mining, week ending ${formatWeekEnding(week_ending)}: market breadth by commodity, top movers and catalysts, financings with terms, drill results and metal prices.`;

  return {
    title: { absolute: title },
    description,
    alternates: { canonical },
    // An image is what turns a shared link into a card on X and LinkedIn;
    // without one the weekly post lands as bare text.
    openGraph: {
      title,
      description,
      type: "article",
      url: canonical,
      images: [{ url: "/og-image.png", width: 1200, height: 630, alt: title }],
    },
    twitter: {
      card: "summary_large_image",
      title,
      description,
      images: ["/og-image.png"],
    },
  };
}

export default async function WeeklyReportDetailPage({ params }: PageProps) {
  const { week_ending } = await params;
  if (!isValidDate(week_ending)) notFound();

  const data = await fetchReportData(week_ending);
  if (!data) notFound();
  // The week's Phrase of the Week, once the editor has published it
  // (core/phrase_of_the_week.py); nothing when not.
  const phrase = await fetchPhraseEntry(week_ending);

  // Rendered natively from the frozen snapshot since 2026-09-22. The
  // print-styled HTML the email carries is still served by Django and
  // linked below, as is the PDF.
  const htmlUrl = weeklyPrintPath(week_ending);

  return (
    <>
      <SiteHeader active="/reports/weekly" />
      {/* The site body is slate-900; the report is a light document, so it
          carries its own surface. */}
      <div className="min-h-screen bg-slate-50 text-slate-800">
        <main className="mx-auto max-w-6xl px-4 py-8">
          <div className="mb-5 flex flex-wrap items-end justify-between gap-3 border-b-2 border-gold-600 pb-4">
            <div>
              <Link
                href="/reports/weekly"
                className="text-sm font-medium text-gold-700 hover:text-gold-800 hover:underline"
              >
                &larr; All weekly reports
              </Link>
              <p className="mt-2 text-xs font-semibold uppercase tracking-[0.2em] text-gold-700">
                Junior Mining Intelligence
              </p>
              <h1 className="font-display mt-1 text-3xl font-bold text-slate-900 sm:text-4xl">
                Weekly Snapshot
              </h1>
              <p className="mt-1 text-sm text-slate-500">
                Week ending {formatWeekEnding(week_ending)}
                {data.coverage &&
                  ` · ${data.coverage.companies} companies tracked, ${data.coverage.priced} priced`}
              </p>
            </div>
            <div className="flex gap-2">
              {data.has_pdf && (
                <a
                  href={weeklyPdfPath(week_ending)}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="rounded border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:border-slate-400 hover:bg-slate-50"
                >
                  Download PDF
                </a>
              )}
              <a
                href={htmlUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="rounded border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:border-slate-400 hover:bg-slate-50"
              >
                Print view
              </a>
            </div>
          </div>

          <WeeklyReport data={data} />

          {phrase && (
            <section className="mt-8" aria-label="Phrase of the Week">
              <PhraseEntry
                entry={phrase}
                tone="light"
                rowsHref={(k) => `/phrase-of-the-week/${week_ending}#rows-${k}`}
              />
              <p className="mt-2 text-sm">
                <Link
                  href={`/phrase-of-the-week/${week_ending}`}
                  className="font-medium text-gold-700 hover:text-gold-800 hover:underline"
                >
                  The rows behind each figure
                </Link>
              </p>
            </section>
          )}
        </main>
      </div>
    </>
  );
}
