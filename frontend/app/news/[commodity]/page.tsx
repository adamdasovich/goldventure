import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import SiteHeader from "@/components/SiteHeader";
import { ALL_FACETS, getFacet } from "@/lib/commodityFacets";
import {
  COMMODITY_FEED_DAYS,
  FEED_DAYS,
  MAX_COMMODITY_ROWS,
  commodityPageIndexable,
  distinctCompanies,
  failOrFallback,
  fetchReleaseFeed,
  filterByFacet,
} from "@/lib/newsFeed";
import ReleaseList, { fmtDate, typeSentence } from "../ReleaseList";
import { jsonLd } from "@/lib/jsonLd";
import { fitDescription } from "@/lib/metaDescription";

/**
 * /news/{commodity} — the past 30 days of press releases from companies
 * with a project in that commodity. Reuses the company-directory facets
 * (lib/commodityFacets.ts) so the slugs match /companies/commodity/{slug}.
 *
 * 30 days rather than /news's 7 because a week is too thin for everything
 * but gold and copper. Facets under the indexing bar are still rendered
 * (the link from /news is withheld) but noindexed and out of the sitemap.
 */

const BASE = "https://juniorminingintelligence.com";

export const revalidate = 1800;

export function generateStaticParams() {
  return ALL_FACETS.map((f) => ({ commodity: f.slug }));
}
export const dynamicParams = false;

type Props = { params: Promise<{ commodity: string }> };

async function facetFeed(slug: string) {
  const facet = getFacet(slug);
  if (!facet) return null;
  const feed = await fetchReleaseFeed(COMMODITY_FEED_DAYS);
  const releases = feed ? filterByFacet(feed.releases, facet) : [];
  return { facet, feed, releases };
}

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { commodity } = await params;
  const data = await facetFeed(commodity);
  if (!data) return { title: "Not Found", robots: { index: false } };
  const { facet, releases } = data;
  const canonical = `${BASE}/news/${facet.slug}`;
  const n = releases.length;
  const m = distinctCompanies(releases);
  const title = `${facet.label} Mining News: Junior ${facet.label} Press Releases`;
  const description =
    n > 0
      ? // Within 160 characters (lib/metaDescription.ts); it ran 168 to 181.
        fitDescription(
          `${n} press releases from ${m} junior ${facet.label.toLowerCase()} companies in the past ${COMMODITY_FEED_DAYS} days.`,
          [
            [
              "Drill results, financings and corporate news, updated every morning, with links to the originals.",
              "Drill results, financings and corporate news, updated every morning.",
            ],
          ],
        )
      : `Press releases from junior ${facet.label.toLowerCase()} companies over the past ${COMMODITY_FEED_DAYS} days, updated every morning.`;
  const indexable = commodityPageIndexable(n);
  return {
    title: { absolute: title },
    description,
    robots: indexable
      ? { index: true, follow: true }
      : { index: false, follow: true },
    alternates: { canonical },
    openGraph: {
      title,
      description,
      type: "website",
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

export default async function CommodityNewsPage({ params }: Props) {
  const { commodity } = await params;
  const data = await facetFeed(commodity);
  if (!data) notFound();
  const { facet, feed, releases } = data;
  // Same rule as /news: a failed fetch throws so ISR keeps the last good
  // render rather than caching an empty page for 30 minutes.
  if (!feed)
    failOrFallback("news feed unavailable; keeping the last good render");
  const canonical = `${BASE}/news/${facet.slug}`;
  const kinds = typeSentence(releases);
  const companies = distinctCompanies(releases);
  const shown = releases.slice(0, MAX_COMMODITY_ROWS);
  const truncated = releases.length > shown.length;

  const others = ALL_FACETS.filter((f) => f.slug !== facet.slug)
    .map((f) => ({
      facet: f,
      count: feed ? filterByFacet(feed.releases, f).length : 0,
    }))
    .filter(({ count }) => commodityPageIndexable(count));

  const breadcrumbJsonLd = {
    "@context": "https://schema.org",
    "@type": "BreadcrumbList",
    itemListElement: [
      { "@type": "ListItem", position: 1, name: "Home", item: BASE },
      { "@type": "ListItem", position: 2, name: "News", item: `${BASE}/news` },
      { "@type": "ListItem", position: 3, name: facet.label, item: canonical },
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
                <li>
                  <Link href="/news" className="hover:text-gold-400">
                    News
                  </Link>
                </li>
                <li>/</li>
                <li className="text-slate-300">{facet.label}</li>
              </ol>
            </nav>

            <h1 className="font-display text-2xl sm:text-3xl md:text-4xl font-semibold text-gold-400 mb-6 tracking-tight italic">
              {facet.label} Mining News: Junior {facet.label} Company Press
              Releases
            </h1>

            <p className="text-lg text-slate-300 max-w-3xl leading-relaxed mb-4">
              {releases.length > 0 && feed ? (
                <>
                  {releases.length} press release
                  {releases.length === 1 ? "" : "s"} from {companies} junior
                  mining compan{companies === 1 ? "y" : "ies"} with a{" "}
                  {facet.label.toLowerCase()} project, {fmtDate(feed.since)} to{" "}
                  {fmtDate(feed.until)}, newest first.
                  {kinds ? <> That includes {kinds}.</> : null}
                  {truncated ? (
                    <>
                      {" "}
                      The {shown.length} most recent are listed below; the rest
                      are on each company&rsquo;s own archive page.
                    </>
                  ) : null}
                </>
              ) : (
                <>
                  No press releases from {facet.label.toLowerCase()} companies
                  in the past {COMMODITY_FEED_DAYS} days.
                </>
              )}
            </p>
            <p className="text-slate-400 max-w-3xl leading-relaxed">
              A company appears here when at least one of its active projects is{" "}
              {facet.label.toLowerCase()}-focused, so a release may concern
              another of its projects. Each headline links to the original
              announcement on the company&rsquo;s site. The{" "}
              <Link
                href={`/companies/commodity/${facet.slug}`}
                className="text-gold-400 hover:underline"
              >
                {facet.label.toLowerCase()} company directory
              </Link>{" "}
              lists every one of them with projects and financings.
            </p>

            <div className="flex flex-wrap gap-2 mt-6">
              <Link
                href="/news"
                className="px-3 py-1.5 rounded-lg border border-gold-500/30 text-gold-300 hover:bg-gold-500/10 transition-colors text-sm"
              >
                &larr; All news, past {FEED_DAYS} days
              </Link>
              {others.map(({ facet: f, count }) => (
                <Link
                  key={f.slug}
                  href={`/news/${f.slug}`}
                  className="px-3 py-1.5 rounded-lg border border-slate-600 text-slate-300 hover:bg-slate-700/40 transition-colors text-sm"
                >
                  {f.label} <span className="text-slate-500">{count}</span>
                </Link>
              ))}
            </div>
          </div>
        </div>

        <main className="max-w-5xl mx-auto px-4 sm:px-6 lg:px-8 py-12 flex flex-col gap-12">
          <ReleaseList releases={shown} />

          <section id="related">
            <h2 className="text-2xl font-bold text-gold-400 mb-4">Related</h2>
            <div className="flex flex-wrap gap-3">
              <Link
                href={`/companies/commodity/${facet.slug}`}
                className="px-4 py-2 rounded-lg border border-gold-500/30 text-gold-300 hover:bg-gold-500/10 transition-colors text-sm"
              >
                All {facet.label.toLowerCase()} companies &rarr;
              </Link>
              <Link
                href="/news"
                className="inline-flex min-h-11 items-center px-4 py-2 rounded-lg border border-slate-600 text-slate-300 hover:bg-slate-700/40 transition-colors text-sm"
              >
                All junior mining news &rarr;
              </Link>
              <Link
                href="/open-financings"
                className="inline-flex min-h-11 items-center px-4 py-2 rounded-lg border border-slate-600 text-slate-300 hover:bg-slate-700/40 transition-colors text-sm"
              >
                Open financings &rarr;
              </Link>
              <Link
                href="/metals"
                className="inline-flex min-h-11 items-center px-4 py-2 rounded-lg border border-slate-600 text-slate-300 hover:bg-slate-700/40 transition-colors text-sm"
              >
                Metal prices &rarr;
              </Link>
            </div>
          </section>
        </main>
      </div>
    </>
  );
}
