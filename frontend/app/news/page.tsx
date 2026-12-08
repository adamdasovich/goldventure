import type { Metadata } from "next";
import Link from "next/link";
import SiteHeader from "@/components/SiteHeader";
import { ALL_FACETS } from "@/lib/commodityFacets";
import {
  COMMODITY_FEED_DAYS,
  FEED_DAYS,
  commodityPageIndexable,
  failOrFallback,
  fetchReleaseFeed,
  filterByFacet,
} from "@/lib/newsFeed";
import CompanyReleaseSearch, {
  type CompanyIndexEntry,
} from "./CompanyReleaseSearch";
import RefreshButton from "./RefreshButton";
import ReleaseList, { fmtDate, typeSentence } from "./ReleaseList";
import { jsonLd } from "@/lib/jsonLd";
import { fitDescription } from "@/lib/metaDescription";

/**
 * /news — every junior mining press release from the past seven days,
 * across all companies, newest first.
 *
 * WHY: "junior mining news" and "junior miners news" are in Search Console
 * already (394 impressions for the first), and the sites that rank for them
 * do so by giving company press releases a home. Until now this site had
 * the releases (refreshed every morning) and no URL for them: the homepage
 * feed is outside media coverage, and the profiles show ten headlines each.
 *
 * Headline, company, type, excerpt where the crawler captured it, and a
 * link to the original. Not a republication.
 */

const BASE = "https://juniorminingintelligence.com";
const CANONICAL = `${BASE}/news`;

export const revalidate = 1800;

export async function generateMetadata(): Promise<Metadata> {
  const feed = await fetchReleaseFeed(FEED_DAYS);
  const n = feed?.count ?? 0;
  const m = feed?.company_count ?? 0;
  const title = "Junior Mining News: This Week's Press Releases";
  const description =
    n > 0
      ? // Within 160 characters (lib/metaDescription.ts); it ran to 187.
        fitDescription(
          `${n} press releases from ${m} junior mining companies in the past ${FEED_DAYS} days.`,
          [
            [
              "Drill results, financings, resource updates and corporate news, updated every morning, with links to the originals.",
              "Drill results, financings, resource updates and corporate news, updated every morning.",
              "Drill results, financings and corporate news, updated every morning.",
            ],
          ],
        )
      : `Press releases from junior mining companies over the past ${FEED_DAYS} days, updated every morning, with links to the originals.`;
  return {
    title: { absolute: title },
    description,
    alternates: { canonical: CANONICAL },
    openGraph: {
      title,
      description,
      type: "website",
      url: CANONICAL,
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

export default async function NewsPage() {
  // The 30-day feed is fetched once here and once per commodity page; the
  // fetch cache dedupes it. It is used only to decide which commodity pages
  // are worth linking, so a thin one is not sent traffic.
  const [feed, wide] = await Promise.all([
    fetchReleaseFeed(FEED_DAYS),
    fetchReleaseFeed(COMMODITY_FEED_DAYS),
  ]);
  // A failed fetch must not become a cached empty page. On 2026-09-14 the
  // API stalled for an hour while this page revalidated, and "No press
  // releases in this window" was served from cache for 30 minutes after
  // the API came back. Throwing here makes Next keep serving the last good
  // render instead (ISR keeps stale output when regeneration errors).
  if (!feed)
    failOrFallback("news feed unavailable; keeping the last good render");
  const releases = feed?.releases ?? [];
  const kinds = typeSentence(releases);

  const commodityLinks = ALL_FACETS.map((facet) => ({
    facet,
    count: wide ? filterByFacet(wide.releases, facet).length : 0,
  })).filter(({ count }) => commodityPageIndexable(count));

  // One row per company with a release in the 30-day window, for the
  // by-company search. Names and tickers only; the releases are fetched
  // on selection (see CompanyReleaseSearch).
  const companyIndex = new Map<number, CompanyIndexEntry>();
  for (const r of wide?.releases ?? []) {
    const c = r.company;
    const entry = companyIndex.get(c.id);
    if (entry) entry.count += 1;
    else
      companyIndex.set(c.id, {
        id: c.id,
        name: c.name,
        slug: c.slug ?? null,
        ticker_symbol: c.ticker_symbol ?? null,
        exchange: c.exchange ?? null,
        count: 1,
      });
  }
  const companies = Array.from(companyIndex.values()).sort((a, b) =>
    a.name.localeCompare(b.name),
  );

  const breadcrumbJsonLd = {
    "@context": "https://schema.org",
    "@type": "BreadcrumbList",
    itemListElement: [
      { "@type": "ListItem", position: 1, name: "Home", item: BASE },
      { "@type": "ListItem", position: 2, name: "News", item: CANONICAL },
    ],
  };

  return (
    <>
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: jsonLd(breadcrumbJsonLd) }}
      />
      <SiteHeader active="/news" />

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
                <li className="text-slate-300">News</li>
              </ol>
            </nav>

            <h1 className="font-display text-2xl sm:text-3xl md:text-4xl font-semibold text-gold-400 mb-6 tracking-tight italic">
              Junior Mining News: This Week&rsquo;s Press Releases
            </h1>

            <p className="text-lg text-slate-300 max-w-3xl leading-relaxed mb-4">
              {feed && feed.count > 0 ? (
                <>
                  {feed.count} press releases from {feed.company_count} junior
                  mining companies, {fmtDate(feed.since)} to{" "}
                  {fmtDate(feed.until)}, newest first.
                  {kinds ? <> That includes {kinds}.</> : null}
                </>
              ) : (
                <>
                  Press releases from junior mining companies over the past{" "}
                  {FEED_DAYS} days, newest first.
                </>
              )}
            </p>
            <p className="text-slate-400 max-w-3xl leading-relaxed">
              These are the companies&rsquo; own announcements, gathered from
              their websites every morning. Each headline links to the original
              release; the company name opens its profile, where the full
              archive, projects and financings sit. Outside coverage from the
              trade press is on the{" "}
              <Link
                href="/#news-section"
                className="text-gold-400 hover:underline"
              >
                homepage feed
              </Link>
              .
            </p>

            {commodityLinks.length > 0 && (
              <div className="mt-6">
                <p className="text-xs uppercase tracking-wide text-slate-500 mb-2">
                  By commodity, past {COMMODITY_FEED_DAYS} days
                </p>
                <div className="flex flex-wrap gap-2">
                  {commodityLinks.map(({ facet, count }) => (
                    <Link
                      key={facet.slug}
                      href={`/news/${facet.slug}`}
                      className="px-3 py-1.5 rounded-lg border border-gold-500/30 text-gold-300 hover:bg-gold-500/10 transition-colors text-sm"
                    >
                      {facet.label}{" "}
                      <span className="text-slate-500">{count}</span>
                    </Link>
                  ))}
                </div>
              </div>
            )}

            {companies.length > 0 && (
              <div className="mt-6">
                <p className="text-xs uppercase tracking-wide text-slate-500 mb-2">
                  By company, past {COMMODITY_FEED_DAYS} days
                </p>
                <CompanyReleaseSearch
                  companies={companies}
                  days={COMMODITY_FEED_DAYS}
                  since={wide?.since ?? ""}
                />
              </div>
            )}
          </div>
        </div>

        <main className="max-w-5xl mx-auto px-4 sm:px-6 lg:px-8 py-12 flex flex-col gap-12">
          <div>
            {/* Same count-and-refresh row as the homepage feed. */}
            <div className="flex items-center justify-between mb-4">
              <span className="text-sm text-slate-400">
                {releases.length} release{releases.length === 1 ? "" : "s"} from
                the last {FEED_DAYS} days
              </span>
              <RefreshButton />
            </div>
            <ReleaseList releases={releases} />
          </div>

          <section id="related">
            <h2 className="text-2xl font-bold text-gold-400 mb-4">Related</h2>
            <div className="flex flex-wrap gap-3">
              <Link
                href="/companies"
                className="inline-flex min-h-11 items-center px-4 py-2 rounded-lg border border-slate-600 text-slate-300 hover:bg-slate-700/40 transition-colors text-sm"
              >
                Company directory &rarr;
              </Link>
              <Link
                href="/open-financings"
                className="inline-flex min-h-11 items-center px-4 py-2 rounded-lg border border-slate-600 text-slate-300 hover:bg-slate-700/40 transition-colors text-sm"
              >
                Open financings &rarr;
              </Link>
              <Link
                href="/reports/weekly"
                className="inline-flex min-h-11 items-center px-4 py-2 rounded-lg border border-slate-600 text-slate-300 hover:bg-slate-700/40 transition-colors text-sm"
              >
                Weekly report &rarr;
              </Link>
              <Link
                href="/guides/how-to-interpret-mining-drill-results"
                className="inline-flex min-h-11 items-center px-4 py-2 rounded-lg border border-slate-600 text-slate-300 hover:bg-slate-700/40 transition-colors text-sm"
              >
                Reading drill results &rarr;
              </Link>
              <Link
                href="/daily-briefing"
                className="inline-flex min-h-11 items-center px-4 py-2 rounded-lg border border-slate-600 text-slate-300 hover:bg-slate-700/40 transition-colors text-sm"
              >
                Daily briefing for your watchlist &rarr;
              </Link>
            </div>
          </section>
        </main>
      </div>
    </>
  );
}
