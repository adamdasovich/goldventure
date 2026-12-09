import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import SiteHeader from "@/components/SiteHeader";
import { companyHref, parseCompanyIdParam } from "@/lib/companyUrl";
import { companyStaticParams } from "@/lib/companyStaticParams";
import { tickerLine } from "@/lib/companySeo";
import { FEED_DAYS, fetchWithRetry } from "@/lib/newsFeed";
import { releaseHref } from "@/lib/newsReleases";
import AssayBar from "@/components/news/AssayBar";
import type { AssayBand } from "@/lib/adjectiveAssay";
import { jsonLd } from "@/lib/jsonLd";
import { fitDescription } from "@/lib/metaDescription";
import { newsArchiveTitle } from "@/lib/newsArchiveTitle";

/**
 * /companies/{id}-{slug}/news — every press release the site holds for one
 * company, newest first, grouped by year.
 *
 * WHY: Search Console already shows "{company} news" and "{ticker} recent
 * press releases" queries landing on profiles that list ten headlines behind
 * a client-side tab. The database holds ~18,000 releases (median 33 per
 * company) that no URL exposed. This page is that URL.
 *
 * What it deliberately is NOT: a republication of the releases. Headline,
 * date, type and a link to the original, plus a two-sentence excerpt where
 * the crawler captured the text. Full-text copies are the company's
 * copyright and, on a young domain, read as duplicate content.
 *
 * `summary` is the AI summary written by the backend's summariser where one
 * exists (the column was empty on every row until 2026-09-14); the excerpt
 * is the fallback.
 */

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

const BASE = "https://juniorminingintelligence.com";

const TYPE_LABELS: Record<string, string> = {
  drill_results: "Drill results",
  financing: "Financing",
  resource_update: "Resource update",
  study_results: "Study results",
  corporate: "Corporate",
  acquisition: "Acquisition",
  management: "Management",
  other: "News",
};

// Order in which type counts are named in the intro sentence: the ones a
// mining investor scans for first. "other" is never named.
const TYPE_PHRASES: [string, string][] = [
  ["drill_results", "drill result"],
  ["resource_update", "resource update"],
  ["study_results", "study result"],
  ["financing", "financing"],
  ["acquisition", "acquisition"],
  ["management", "management change"],
  ["corporate", "corporate update"],
];

type Release = {
  id: number;
  title: string;
  release_date: string | null;
  release_type: string;
  url: string;
  is_material: boolean;
  summary?: string;
  excerpt: string;
  /** The Adjective Assay's band (lib/adjectiveAssay.ts), or null. */
  assay?: AssayBand | null;
};

type CompanyRecord = {
  id: number;
  name: string;
  slug?: string | null;
  ticker_symbol?: string | null;
  exchange?: string | null;
  status?: string | null;
  website?: string | null;
  logo_url?: string | null;
};

type Archive = {
  count: number;
  newest: string | null;
  oldest: string | null;
  releases: Release[];
};

type Props = { params: Promise<{ id: string }> };

export const revalidate = 3600;

// Same list as the profile page (lib/companyStaticParams.ts). A company
// onboarded after the build renders on demand; proxy.ts answers 404 for an
// id the API does not know before the route runs (see the profile page).
export async function generateStaticParams() {
  return companyStaticParams();
}
export const dynamicParams = true;

/** null only when the API says 404; a dropped connection or 5xx throws, so
 *  a real company's archive is never built as a 404 (see the profile page). */
async function fetchCompany(id: number): Promise<CompanyRecord | null> {
  const res = await fetchWithRetry(`${API_BASE_URL}/companies/${id}/`, {
    next: { revalidate: 3600 },
  });
  if (!res) throw new Error(`company ${id}: API unreachable after retry`);
  if (res.status === 404) return null;
  if (!res.ok) throw new Error(`company ${id}: API returned ${res.status}`);
  return res.json();
}

async function fetchArchive(id: number): Promise<Archive | null> {
  try {
    const res = await fetchWithRetry(
      `${API_BASE_URL}/companies/${id}/news-archive/`,
      { next: { revalidate: 3600 } },
    );
    if (!res || !res.ok) return null;
    const data = await res.json();
    return {
      count: Number(data.count) || 0,
      newest: data.newest || null,
      oldest: data.oldest || null,
      releases: Array.isArray(data.releases) ? data.releases : [],
    };
  } catch {
    return null;
  }
}

function fmtDate(iso?: string | null) {
  if (!iso) return "";
  const d = new Date(`${iso}T00:00:00Z`);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString("en-US", {
    year: "numeric",
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
}

function yearOf(iso?: string | null): string {
  return iso && iso.length >= 4 ? iso.slice(0, 4) : "Undated";
}

function typeCounts(releases: Release[]): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const r of releases) {
    const t = TYPE_LABELS[r.release_type] ? r.release_type : "other";
    counts[t] = (counts[t] || 0) + 1;
  }
  return counts;
}

/** "42 drill results, 12 financings and 9 corporate updates" */
function typeSentence(counts: Record<string, number>): string {
  const parts = TYPE_PHRASES.filter(([t]) => counts[t]).map(([t, word]) => {
    const n = counts[t];
    return `${n} ${word}${n === 1 ? "" : "s"}`;
  });
  if (parts.length === 0) return "";
  if (parts.length === 1) return parts[0];
  return `${parts.slice(0, -1).join(", ")} and ${parts[parts.length - 1]}`;
}

/** The archive's title, by the arm of the title test the company is in
 *  (lib/newsArchiveTitle.ts, since 2026-12-09): even ids open with
 *  "{Name} News & Press Releases" and the newest release's month, odd ids
 *  keep "{Name} ({listing}) News Releases & Press Releases". */
function newsTitle(company: CompanyRecord, archive: Archive | null): string {
  return newsArchiveTitle(company, tickerLine(company), archive?.newest);
}

function newsDescription(
  company: CompanyRecord,
  archive: Archive | null,
): string {
  const name = String(company.name || "").trim();
  const ticker = tickerLine(company);
  const who = ticker ? `${name} (${ticker})` : name;
  if (!archive || archive.count === 0) {
    return `News releases and press releases from ${who}, with links to the original announcements.`;
  }
  const span =
    archive.oldest && archive.newest
      ? yearOf(archive.oldest) === yearOf(archive.newest)
        ? ` from ${yearOf(archive.newest)}`
        : ` from ${yearOf(archive.oldest)} to ${yearOf(archive.newest)}`
      : "";
  // Lead with the newest headline and its date: these pages are shown for
  // "<company> news" at positions 4-10 and a bare count earned a 0.57%
  // click rate (Search Console, 90 days to 2026-11-14).
  const latest =
    archive.releases.find((r) => r.release_date && r.title?.trim()) ?? null;
  if (latest) {
    const lead = `${name} news, ${fmtDate(latest.release_date)}: `;
    const tail = ` ${archive.count} releases${span}.`;
    const room = 158 - lead.length - tail.length;
    if (room >= 30) {
      const headline = latest.title.trim().replace(/\s+/g, " ");
      const shown =
        headline.length <= room
          ? headline.replace(/[.\s]+$/, "")
          : `${headline.slice(0, room - 1).trimEnd()}…`;
      // A short headline left 50 of 407 archives under 120 characters
      // (89 to 119, read 2026-12-08; Bing reports those as short): the
      // page's own "That includes ..." sentence, else one of two lines that
      // are true of every archive.
      const kinds = typeSentence(typeCounts(archive.releases));
      return fitDescription(`${lead}${shown}.${tail}`, [
        kinds && `That includes ${kinds}.`,
        ["Each headline links to the original release.", "Newest first."],
      ]);
    }
  }
  const kinds = typeSentence(typeCounts(archive.releases));
  const base = `${archive.count} news releases from ${who}${span}, newest first.`;
  const tail = kinds
    ? ` ${kinds.charAt(0).toUpperCase()}${kinds.slice(1)}.`
    : "";
  const full = `${base}${tail}`;
  return full.length <= 160 ? full : base;
}

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { id: rawSegment } = await params;
  const numericId = parseCompanyIdParam(rawSegment);
  if (numericId === null) {
    return {
      title: "Company Not Found",
      robots: { index: false, follow: true },
      alternates: { canonical: `${BASE}/companies` },
    };
  }

  const [company, archive] = await Promise.all([
    fetchCompany(numericId),
    fetchArchive(numericId),
  ]);
  if (!company) {
    return {
      title: "Company Not Found",
      robots: { index: false, follow: true },
      alternates: { canonical: `${BASE}/companies` },
    };
  }

  const canonicalUrl = `${BASE}${companyHref(company)}/news`;
  const title = newsTitle(company, archive);
  const description = newsDescription(company, archive);
  // No noindex here, whatever the count. An archive under the bar
  // (MIN_INDEXABLE_NEWS, lib/companyNewsIndexing.ts) is noindexed by an
  // X-Robots-Tag header that proxy.ts sets per request. As a meta tag it was
  // cached with the page, and an archive that had crossed the bar went on
  // saying noindex to its first visitor, often Googlebot (see `serve` there).
  //
  // `robots` still overrides the profile layout's thin-profile rule: a
  // company with no description can have a real news archive.
  return {
    title: { absolute: title },
    description,
    robots: { index: true, follow: true },
    alternates: { canonical: canonicalUrl },
    openGraph: {
      title,
      description,
      type: "website",
      url: canonicalUrl,
      siteName: "Junior Mining Intelligence",
      images: [
        {
          url: `/og/company/${rawSegment}`,
          width: 1200,
          height: 630,
          alt: `${company.name} news releases`,
        },
      ],
    },
    twitter: {
      card: "summary_large_image",
      title,
      description,
      images: [`/og/company/${rawSegment}`],
    },
  };
}

export default async function CompanyNewsPage({ params }: Props) {
  const { id: rawSegment } = await params;
  const numericId = parseCompanyIdParam(rawSegment);
  if (numericId === null) notFound();

  const [company, archive] = await Promise.all([
    fetchCompany(numericId),
    fetchArchive(numericId),
  ]);
  if (!company) notFound();
  // A failed archive fetch throws in every phase: at request time ISR keeps
  // the last good render, during a build the deploy fails and rolls back.
  // The alternative was an hour of "No press releases are on file", cached
  // and indexable.
  if (!archive)
    throw new Error(
      `company ${numericId}: news archive unavailable after retry`,
    );

  const releases = archive?.releases ?? [];
  const count = archive?.count ?? 0;
  const profileHref = companyHref(company);
  const ticker = tickerLine(company);
  const kinds = typeSentence(typeCounts(releases));

  // Newest first inside each year; years newest first. The endpoint already
  // sorts, so this is a stable group-by, not a re-sort.
  const byYear = new Map<string, Release[]>();
  for (const r of releases) {
    const y = yearOf(r.release_date);
    const bucket = byYear.get(y);
    if (bucket) bucket.push(r);
    else byYear.set(y, [r]);
  }
  const years = Array.from(byYear.keys());

  // Four-item breadcrumb ending here. The parent layout no longer emits one
  // for sub-routes, so this is the only BreadcrumbList on the page.
  const canonicalUrl = `${BASE}${profileHref}/news`;
  const breadcrumbJsonLd = {
    "@context": "https://schema.org",
    "@type": "BreadcrumbList",
    itemListElement: [
      { "@type": "ListItem", position: 1, name: "Home", item: BASE },
      {
        "@type": "ListItem",
        position: 2,
        name: "Companies",
        item: `${BASE}/companies`,
      },
      {
        "@type": "ListItem",
        position: 3,
        name: company.name,
        item: `${BASE}${profileHref}`,
      },
      { "@type": "ListItem", position: 4, name: "News", item: canonicalUrl },
    ],
  };

  return (
    <>
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: jsonLd(breadcrumbJsonLd) }}
      />
      <SiteHeader active="/companies" />

      <div className="min-h-screen bg-slate-900">
        <div className="bg-gradient-to-b from-slate-800 to-slate-900 border-b border-slate-700">
          <div className="max-w-5xl mx-auto px-4 sm:px-6 lg:px-8 py-12">
            <nav className="text-sm mb-6" aria-label="Breadcrumb">
              <ol className="flex flex-wrap items-center gap-x-2 text-slate-400">
                <li>
                  <Link href="/" className="hover:text-gold-400">
                    Home
                  </Link>
                </li>
                <li>/</li>
                <li>
                  <Link href="/companies" className="hover:text-gold-400">
                    Companies
                  </Link>
                </li>
                <li>/</li>
                <li>
                  <Link href={profileHref} className="hover:text-gold-400">
                    {company.name}
                  </Link>
                </li>
                <li>/</li>
                <li className="text-slate-300">News</li>
              </ol>
            </nav>

            <div className="flex items-start gap-4 mb-6">
              {company.logo_url && (
                // eslint-disable-next-line @next/next/no-img-element
                <img
                  src={company.logo_url}
                  alt=""
                  width={56}
                  height={56}
                  className="w-14 h-14 rounded-lg bg-white/90 object-contain p-1 shrink-0"
                />
              )}
              <div>
                <h1 className="font-display text-2xl sm:text-3xl md:text-4xl font-semibold text-gold-400 tracking-tight italic">
                  {company.name} news releases
                </h1>
                {ticker && (
                  <p className="text-slate-400 mt-1 font-mono text-sm">
                    {ticker}
                  </p>
                )}
              </div>
            </div>

            <p className="text-lg text-slate-300 max-w-3xl leading-relaxed">
              {count > 0 ? (
                <>
                  {count} press release{count === 1 ? "" : "s"} from{" "}
                  {company.name}
                  {archive?.oldest && archive?.newest ? (
                    <>
                      , {fmtDate(archive.oldest)} to {fmtDate(archive.newest)}
                    </>
                  ) : null}
                  , newest first.
                  {kinds ? <> That includes {kinds}.</> : null} Each headline
                  links to the original release on the company&rsquo;s own site.
                  The list is refreshed every morning.
                </>
              ) : (
                <>
                  No press releases are on file for {company.name} yet. The
                  archive is refreshed every morning from the company&rsquo;s
                  website.
                </>
              )}
            </p>

            <div className="flex flex-wrap gap-3 mt-6">
              <Link
                href={profileHref}
                className="px-4 py-2 rounded-lg border border-gold-500/30 text-gold-300 hover:bg-gold-500/10 transition-colors text-sm"
              >
                &larr; {company.name} profile
              </Link>
              {company.website && (
                <a
                  href={company.website}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex min-h-11 items-center px-4 py-2 rounded-lg border border-slate-600 text-slate-300 hover:bg-slate-700/40 transition-colors text-sm"
                >
                  Company website &nearr;
                </a>
              )}
            </div>
          </div>
        </div>

        <main className="max-w-5xl mx-auto px-4 sm:px-6 lg:px-8 py-12 flex flex-col gap-12">
          {years.map((year) => {
            const rows = byYear.get(year) ?? [];
            return (
              <section key={year} id={`y${year}`} aria-labelledby={`h-${year}`}>
                <h2
                  id={`h-${year}`}
                  className="text-2xl font-bold text-gold-400 mb-5 flex items-baseline gap-3"
                >
                  {year}
                  <span className="text-sm font-normal text-slate-500">
                    {rows.length} release{rows.length === 1 ? "" : "s"}
                  </span>
                </h2>
                <ol className="flex flex-col divide-y divide-slate-800 border-y border-slate-800">
                  {rows.map((r) => {
                    const href = releaseHref(r.url, company.website);
                    return (
                      <li
                        key={r.id}
                        className="py-4 flex flex-col sm:flex-row sm:gap-6"
                      >
                        <time
                          dateTime={r.release_date || undefined}
                          className="text-slate-500 text-sm whitespace-nowrap sm:w-28 shrink-0 sm:pt-0.5"
                        >
                          {fmtDate(r.release_date) || "Undated"}
                        </time>
                        <div className="min-w-0 flex-1">
                          <h3 className="text-slate-200 leading-snug font-medium">
                            {href ? (
                              <a
                                href={href}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="hover:text-gold-400"
                              >
                                {r.title}
                              </a>
                            ) : (
                              r.title
                            )}
                          </h3>
                          {r.summary ? (
                            <p className="text-slate-300 text-sm mt-1 leading-relaxed">
                              {r.summary}
                            </p>
                          ) : r.excerpt ? (
                            <p className="text-slate-400 text-sm mt-1 leading-relaxed">
                              {r.excerpt}
                            </p>
                          ) : null}
                          <span
                            className={`inline-block mt-2 text-[11px] uppercase tracking-wide px-2 py-0.5 rounded border ${
                              r.is_material || r.release_type === "financing"
                                ? "border-gold-500/40 text-gold-300"
                                : "border-slate-700 text-slate-400"
                            }`}
                          >
                            {TYPE_LABELS[r.release_type] || TYPE_LABELS.other}
                          </span>
                          {r.assay && (
                            <div className="mt-2">
                              <AssayBar
                                releaseId={r.id}
                                title={r.title}
                                assay={r.assay}
                                surface="archive"
                              />
                            </div>
                          )}
                        </div>
                      </li>
                    );
                  })}
                </ol>
              </section>
            );
          })}

          <section id="related">
            <h2 className="text-2xl font-bold text-gold-400 mb-4">Related</h2>
            <div className="flex flex-wrap gap-3">
              <Link
                href={profileHref}
                className="px-4 py-2 rounded-lg border border-gold-500/30 text-gold-300 hover:bg-gold-500/10 transition-colors text-sm"
              >
                {company.name} profile &rarr;
              </Link>
              <Link
                href={`${profileHref}/financing`}
                className="inline-flex min-h-11 items-center px-4 py-2 rounded-lg border border-slate-600 text-slate-300 hover:bg-slate-700/40 transition-colors text-sm"
              >
                Financings &rarr;
              </Link>
              <Link
                href="/news"
                className="inline-flex min-h-11 items-center px-4 py-2 rounded-lg border border-slate-600 text-slate-300 hover:bg-slate-700/40 transition-colors text-sm"
              >
                All junior mining news, past {FEED_DAYS} days &rarr;
              </Link>
              <Link
                href="/companies"
                className="inline-flex min-h-11 items-center px-4 py-2 rounded-lg border border-slate-600 text-slate-300 hover:bg-slate-700/40 transition-colors text-sm"
              >
                Company directory &rarr;
              </Link>
              <Link
                href="/guides/how-to-interpret-mining-drill-results"
                className="inline-flex min-h-11 items-center px-4 py-2 rounded-lg border border-slate-600 text-slate-300 hover:bg-slate-700/40 transition-colors text-sm"
              >
                Reading drill results &rarr;
              </Link>
            </div>
          </section>
        </main>
      </div>
    </>
  );
}
