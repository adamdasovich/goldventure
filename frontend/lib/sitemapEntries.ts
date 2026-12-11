import { MetadataRoute } from "next";
import { companyHref } from "@/lib/companyUrl";
import { newsPageIndexable } from "@/lib/companyNewsIndexing";
import { ALL_FACETS, type FacetConfig } from "@/lib/commodityFacets";
import {
  COMMODITY_FEED_DAYS,
  FEED_DAYS,
  commodityPageIndexable,
  fetchReleaseFeed,
  filterByFacet,
} from "@/lib/newsFeed";
import { indexableExchangePages, indexableFacets } from "@/lib/commodityFacets";
import type { ExchangePage } from "@/lib/commodityExchange";
import { indexableGlossaryCategories } from "@/lib/glossaryCategories";
import { termPageAnchors } from "@/lib/glossaryTermExtras";
import { lastModifiedFor, safeLastModified } from "@/lib/routeLastModified";
import { TOOLS } from "@/app/investor-tools/tools";
import { BETA_FREE_ACCESS } from "@/lib/beta";
import { DIRECTORY_PUBLIC } from "@/lib/serviceDirectory";
import { fetchMonthList } from "@/lib/financingMonth";
import { insiderPageIndexable } from "@/lib/insiderIndexing";
import {
  fetchProjectPages,
  projectHref,
  projectPageIndexable,
  type ProjectPageRow,
} from "@/lib/companyExtrasApi";

const RESOLVED_API_BASE_URL =
  process.env.API_BASE_URL || process.env.NEXT_PUBLIC_API_URL;

if (process.env.NODE_ENV === "production" && !RESOLVED_API_BASE_URL) {
  // Fail loudly in prod rather than silently emit a static-only sitemap
  // (which would happen if the localhost fallback rejected the connection).
  throw new Error(
    "API_BASE_URL (or NEXT_PUBLIC_API_URL) must be set in production for sitemap generation",
  );
}

const API_BASE_URL = RESOLVED_API_BASE_URL || "http://localhost:8000/api";

// Cache the rendered sitemap for 1 hour — a busy Googlebot crawl shouldn't
// fan out into 20+ API calls per fetch.
//
// The fetches below deliberately use a SHORT revalidate (60s) rather than the
// same 3600. Next persists fetch results in .next/cache/fetch-cache and reuses
// them ACROSS BUILDS, so with a matching hour-long TTL a rebuild made right
// after a data change re-emitted the previous sitemap. On 2026-08-24 four
// companies gained descriptions, two consecutive rebuilds still produced the
// old 378 URLs, and only deleting the fetch cache by hand picked them up. The
// two TTLs also compounded: a route regenerating at the 60-minute mark could
// read fetch data already 60 minutes old, leaving the sitemap up to two hours
// behind reality.
//
// 60s is short enough that any build or hourly regeneration reads current data,
// while still collapsing the ~6 paginated calls made within a single render.
//
// Do NOT use `cache: "no-store"` here. It opts the route into dynamic
// rendering, which conflicts with `export const revalidate` — Next throws
// "Dynamic server usage", every fetch fails, and the sitemap silently
// collapses to 47 URLs with zero companies. Tried on 2026-08-24.
//
// Do NOT "fix" a stale sitemap by adding `rm -rf .next/cache` to the deploy —
// that discards the whole incremental build cache and slows every deploy.
// (The routes that serve these entries, app/sitemap.xml/route.ts and
// app/sitemaps/sitemap.ts, carry `revalidate = 3600`.)

/** The commodity facet set from the last render whose fetches all answered;
 *  resubmitted when a later render's facet fetch fails (see below). Module
 *  scope, so it lives as long as the server process. */
let lastGoodCommodityFacets: FacetConfig[] | null = null;
let lastGoodExchangePages: ExchangePage[] | null = null;

/** The company list row, as far as the sitemap reads it. */
interface SitemapCompany {
  id: number;
  slug?: string | null;
  name?: string | null;
  description?: string | null;
  brief_description?: string | null;
  project_count?: number | null;
  news_count?: number | null;
  latest_news_date?: string | null;
}

/** A dated weekly page (financing roundups and weekly reports). */
interface SitemapWeek {
  week_ending: string;
  generated_at: string | null;
}

async function buildSitemapEntries(): Promise<MetadataRoute.Sitemap> {
  const baseUrl = "https://juniorminingintelligence.com";

  // Fetch ALL companies using pagination (page_size=100 to cut request count)
  let companies: SitemapCompany[] = [];
  let page = 1;
  let hasMore = true;

  while (hasMore) {
    try {
      const response = await fetch(
        `${API_BASE_URL}/companies/?page=${page}&page_size=100`,
        { next: { revalidate: 60 } },
      );
      if (response.ok) {
        const data = await response.json();
        const results = data.results || [];
        companies = [...companies, ...results];
        hasMore = !!data.next;
        page++;
      } else {
        hasMore = false;
      }
    } catch (error) {
      console.error(
        `Failed to fetch companies page ${page} for sitemap:`,
        error,
      );
      hasMore = false;
    }
  }
  console.log(
    `Sitemap: Fetched ${companies.length} companies from ${page - 1} pages`,
  );

  // Insider profile pages: one per SEDI insider number with open-market
  // filings, newest first (the API caps the feed). Same bar as the page's own
  // robots rule (lib/insiderIndexing.ts); `filings` stands in for `trades`
  // only until the API that emits it is deployed.
  let insiders: { insider_number: string; last_date: string }[] = [];
  try {
    const response = await fetch(
      `${API_BASE_URL}/insiders/people/sitemap/?limit=2000`,
      {
        next: { revalidate: 3600 },
      },
    );
    if (response.ok) {
      const data = await response.json();
      insiders = (data.people || []).filter(
        (p: { trades?: number; filings?: number }) =>
          insiderPageIndexable(p.trades ?? p.filings),
      );
    }
  } catch (error) {
    console.error("Failed to fetch insider people for sitemap:", error);
  }

  // JMI indexes: only the published ones have a page (the others 404).
  let indexCodes: string[] = [];
  // Years in review, once published (/indexes/<year>; a draft is noindex).
  let indexYearReviews: number[] = [];
  try {
    const response = await fetch(`${API_BASE_URL}/indexes/`, {
      next: { revalidate: 3600 },
    });
    if (response.ok) {
      const data = await response.json();
      indexCodes = (data.indexes || []).map((i: { code: string }) => i.code);
      indexYearReviews = (data.year_reviews || []).map(
        (r: { year: number }) => r.year,
      );
    }
  } catch (error) {
    console.error("Failed to fetch index list for sitemap:", error);
  }

  // Published Ask Socrates dialogues (staff-curated, /ask-socrates/q/<slug>).
  let publicAnswers: { slug: string; updated_at: string }[] = [];
  try {
    const response = await fetch(`${API_BASE_URL}/socrates/public/`, {
      next: { revalidate: 300 },
    });
    if (response.ok) {
      const data = await response.json();
      publicAnswers = data.results || [];
    }
  } catch (error) {
    console.error(
      "Failed to fetch published Socrates answers for sitemap:",
      error,
    );
  }

  // Published Phrase of the Week entries (core/phrase_of_the_week.py).
  let phraseWeeks: { week_ending: string; published_at: string | null }[] = [];
  try {
    const response = await fetch(`${API_BASE_URL}/phrase-of-the-week/`, {
      next: { revalidate: 300 },
    });
    if (response.ok) {
      const data = await response.json();
      phraseWeeks = data.results || [];
    }
  } catch (error) {
    console.error("Failed to fetch Phrase of the Week for sitemap:", error);
  }

  // Published Release and the Record cards (core/release_record.py).
  let recordCards: { release_id: number; published_at: string | null }[] = [];
  try {
    const response = await fetch(`${API_BASE_URL}/release-record/`, {
      next: { revalidate: 300 },
    });
    if (response.ok) recordCards = (await response.json()).results || [];
  } catch (error) {
    console.error("Failed to fetch release records for sitemap:", error);
  }

  // Fetch ALL property listings using pagination
  let properties: { slug: string; updated_at?: string | null }[] = [];
  let propPage = 1;
  let hasMoreProps = true;

  while (hasMoreProps) {
    try {
      const response = await fetch(
        `${API_BASE_URL}/properties/listings/?status=active&page=${propPage}&page_size=100`,
        { next: { revalidate: 60 } },
      );
      if (response.ok) {
        const data = await response.json();
        // Handle both array and paginated responses
        if (Array.isArray(data)) {
          properties = data;
          hasMoreProps = false;
        } else {
          const results = data.results || [];
          properties = [...properties, ...results];
          hasMoreProps = !!data.next;
          propPage++;
        }
      } else {
        hasMoreProps = false;
      }
    } catch (error) {
      console.error(
        `Failed to fetch properties page ${propPage} for sitemap:`,
        error,
      );
      hasMoreProps = false;
    }
  }
  console.log(`Sitemap: Fetched ${properties.length} properties`);

  // Store products. Indexable, self-canonical, and until now reachable only
  // through the store's category pages.
  let products: { slug?: string | null }[] = [];
  try {
    const response = await fetch(
      `${API_BASE_URL}/store/products/?page_size=200`,
      { next: { revalidate: 60 } },
    );
    if (response.ok) {
      const data = await response.json();
      products = Array.isArray(data) ? data : data.results || [];
    }
  } catch (error) {
    console.error("Failed to fetch store products for sitemap:", error);
  }
  console.log(`Sitemap: Fetched ${products.length} store products`);

  // Static routes
  const staticRoutes: MetadataRoute.Sitemap = [
    {
      url: baseUrl,
      lastModified: lastModifiedFor("/"),
      changeFrequency: "daily",
      priority: 1,
    },
    {
      url: `${baseUrl}/companies`,
      lastModified: lastModifiedFor("/companies"),
      changeFrequency: "daily",
      priority: 0.9,
    },
    {
      url: `${baseUrl}/core-shack`,
      lastModified: lastModifiedFor("/core-shack"),
      changeFrequency: "weekly",
      priority: 0.6,
    },
    {
      url: `${baseUrl}/advertise`,
      lastModified: lastModifiedFor("/advertise"),
      changeFrequency: "monthly",
      priority: 0.4,
    },
    {
      url: `${baseUrl}/ask-socrates`,
      lastModified: lastModifiedFor("/ask-socrates"),
      changeFrequency: "weekly",
      priority: 0.9,
    },
    // The published-answers library changes when an answer is published or
    // edited, so its lastmod is the newest answer's; listed only once there
    // is something in it.
    ...(publicAnswers.length > 0
      ? [
          {
            url: `${baseUrl}/ask-socrates/answers`,
            lastModified: safeLastModified(
              publicAnswers
                .map((a) => a.updated_at)
                .sort()
                .at(-1),
            ),
            changeFrequency: "weekly" as const,
            priority: 0.7,
          },
        ]
      : []),
    {
      url: `${baseUrl}/glossary`,
      lastModified: lastModifiedFor("/glossary"),
      changeFrequency: "monthly",
      priority: 0.9,
    },
    {
      url: `${baseUrl}/metals`,
      lastModified: lastModifiedFor("/metals"),
      changeFrequency: "hourly",
      priority: 0.8,
    },
    {
      url: `${baseUrl}/indexes`,
      lastModified: lastModifiedFor("/indexes"),
      changeFrequency: "daily",
      priority: 0.8,
    },
    {
      url: `${baseUrl}/indexes/methodology`,
      lastModified: lastModifiedFor("/indexes/methodology"),
      changeFrequency: "monthly",
      priority: 0.6,
    },
    ...indexCodes.map((code) => ({
      url: `${baseUrl}/indexes/${code}`,
      lastModified: lastModifiedFor("/indexes"),
      changeFrequency: "daily" as const,
      priority: 0.7,
    })),
    ...indexYearReviews.map((year) => ({
      url: `${baseUrl}/indexes/${year}`,
      changeFrequency: "yearly" as const,
      priority: 0.6,
    })),
    {
      url: `${baseUrl}/insiders`,
      lastModified: lastModifiedFor("/insiders"),
      changeFrequency: "daily",
      priority: 0.8,
    },
    {
      url: `${baseUrl}/insiders/people`,
      lastModified: lastModifiedFor("/insiders/people"),
      changeFrequency: "daily",
      priority: 0.6,
    },
    ...insiders.map((p) => ({
      url: `${baseUrl}/insiders/people/${encodeURIComponent(p.insider_number)}`,
      lastModified: new Date(`${p.last_date}T00:00:00Z`),
      changeFrequency: "weekly" as const,
      priority: 0.4,
    })),
    {
      url: `${baseUrl}/financial-hub`,
      lastModified: lastModifiedFor("/financial-hub"),
      changeFrequency: "weekly",
      priority: 0.8,
    },
    // During the free beta /pricing renders a beta notice, not plans — keep it
    // out of the sitemap so search doesn't index the placeholder.
    ...(BETA_FREE_ACCESS
      ? []
      : [
          {
            url: `${baseUrl}/pricing`,
            lastModified: lastModifiedFor("/pricing"),
            changeFrequency: "monthly" as const,
            priority: 0.8,
          },
        ]),
    {
      url: `${baseUrl}/properties`,
      lastModified: lastModifiedFor("/properties"),
      // Weekly, mid priority: the listing grid is sign-in only and the
      // board is small; the server-rendered explanation is what indexes.
      changeFrequency: "weekly",
      priority: 0.6,
    },
    {
      url: `${baseUrl}/store`,
      lastModified: lastModifiedFor("/store"),
      changeFrequency: "weekly",
      priority: 0.7,
    },
    {
      url: `${baseUrl}/store/vault`,
      lastModified: lastModifiedFor("/store/vault"),
      changeFrequency: "weekly",
      priority: 0.6,
    },
    {
      url: `${baseUrl}/store/field-gear`,
      lastModified: lastModifiedFor("/store/field-gear"),
      changeFrequency: "weekly",
      priority: 0.6,
    },
    {
      url: `${baseUrl}/store/resource-library`,
      lastModified: lastModifiedFor("/store/resource-library"),
      changeFrequency: "weekly",
      priority: 0.6,
    },
    {
      url: `${baseUrl}/closed-financings`,
      lastModified: lastModifiedFor("/closed-financings"),
      changeFrequency: "daily",
      priority: 0.7,
    },
    {
      url: `${baseUrl}/guides`,
      lastModified: lastModifiedFor("/guides"),
      changeFrequency: "monthly",
      priority: 0.7,
    },
    {
      url: `${baseUrl}/guides/junior-gold-mining-companies-guide`,
      lastModified: lastModifiedFor(
        "/guides/junior-gold-mining-companies-guide",
      ),
      changeFrequency: "monthly",
      priority: 0.7,
    },
    {
      url: `${baseUrl}/guides/critical-minerals-guide`,
      lastModified: lastModifiedFor("/guides/critical-minerals-guide"),
      changeFrequency: "monthly",
      priority: 0.7,
    },
    {
      url: `${baseUrl}/guides/how-to-read-ni-43-101-report`,
      lastModified: lastModifiedFor("/guides/how-to-read-ni-43-101-report"),
      changeFrequency: "monthly",
      priority: 0.8,
    },
    {
      url: `${baseUrl}/guides/inferred-vs-indicated-vs-measured-resources`,
      lastModified: lastModifiedFor(
        "/guides/inferred-vs-indicated-vs-measured-resources",
      ),
      changeFrequency: "monthly",
      priority: 0.7,
    },
    {
      url: `${baseUrl}/guides/how-to-interpret-mining-drill-results`,
      lastModified: lastModifiedFor(
        "/guides/how-to-interpret-mining-drill-results",
      ),
      changeFrequency: "monthly",
      priority: 0.8,
    },
    {
      url: `${baseUrl}/guides/gold-grade-explained`,
      lastModified: lastModifiedFor("/guides/gold-grade-explained"),
      changeFrequency: "monthly",
      priority: 0.7,
    },
    {
      url: `${baseUrl}/guides/how-junior-mining-companies-raise-money`,
      lastModified: lastModifiedFor(
        "/guides/how-junior-mining-companies-raise-money",
      ),
      changeFrequency: "monthly",
      priority: 0.8,
    },
    ...[
      "how-to-invest-in-junior-mining-stocks",
      "how-to-evaluate-junior-mining-stocks",
      "tsxv-mining-stocks",
      "flow-through-shares-explained",
      "junior-uranium-stocks",
      "junior-mining-newsletters",
      "junior-mining-index",
      // 2026-12-09 (SEO plan): import_guides reads these from the sitemap.
      "life-offerings-explained",
      "jorc-vs-ni-43-101",
      "how-canadian-mining-stocks-trade-in-the-us",
    ].map((slug) => ({
      url: `${baseUrl}/guides/${slug}`,
      lastModified: lastModifiedFor(`/guides/${slug}`),
      changeFrequency: "monthly" as const,
      priority: 0.7,
    })),
    {
      url: `${baseUrl}/guides/private-placements-and-warrants`,
      lastModified: lastModifiedFor("/guides/private-placements-and-warrants"),
      changeFrequency: "monthly",
      priority: 0.7,
    },
    {
      // Also how Ask Socrates learns it: import_guides reads the sitemap.
      url: `${baseUrl}/guides/data-exports`,
      lastModified: lastModifiedFor("/guides/data-exports"),
      changeFrequency: "monthly",
      priority: 0.6,
    },
    {
      url: `${baseUrl}/investor-tools`,
      lastModified: lastModifiedFor("/investor-tools"),
      changeFrequency: "monthly",
      priority: 0.8,
    },
    // Derived from the tool catalogue rather than listed by hand — the
    // hand-maintained version silently omitted liquidity-screener and
    // signal-to-noise, so two live tools were never submitted.
    ...TOOLS.filter((t) => t.available).map((t) => ({
      url: `${baseUrl}${t.href}`,
      lastModified: lastModifiedFor(t.href),
      changeFrequency: "weekly" as const,
      priority: 0.7,
    })),
    {
      url: `${baseUrl}/open-financings`,
      lastModified: lastModifiedFor("/open-financings"),
      changeFrequency: "daily",
      priority: 0.8,
    },
    {
      url: `${baseUrl}/reports/weekly`,
      lastModified: lastModifiedFor("/reports/weekly"),
      changeFrequency: "weekly",
      priority: 0.7,
    },
    {
      // The briefing itself lives on /dashboard, which is personal and stays
      // out of the sitemap. Without this entry the feature had no indexable
      // page at all.
      url: `${baseUrl}/daily-briefing`,
      lastModified: lastModifiedFor("/daily-briefing"),
      changeFrequency: "monthly",
      priority: 0.7,
    },
    {
      url: `${baseUrl}/about`,
      lastModified: lastModifiedFor("/about"),
      changeFrequency: "monthly",
      priority: 0.5,
    },
    {
      url: `${baseUrl}/privacy`,
      lastModified: lastModifiedFor("/privacy"),
      changeFrequency: "yearly",
      priority: 0.3,
    },
    {
      url: `${baseUrl}/terms`,
      lastModified: lastModifiedFor("/terms"),
      changeFrequency: "yearly",
      priority: 0.3,
    },
    {
      // Data sources and methods (2026-12-09).
      url: `${baseUrl}/methods`,
      lastModified: lastModifiedFor("/methods"),
      changeFrequency: "monthly",
      priority: 0.5,
    },
    {
      url: `${baseUrl}/platform`,
      lastModified: lastModifiedFor("/platform"),
      changeFrequency: "monthly",
      priority: 0.6,
    },
    {
      url: `${baseUrl}/financial-hub/subscription-agreements-guide`,
      lastModified: lastModifiedFor(
        "/financial-hub/subscription-agreements-guide",
      ),
      changeFrequency: "monthly",
      priority: 0.6,
    },
  ];

  // Dynamic company routes — exclude thin-content companies to avoid soft 404s
  // and "crawled - currently not indexed". Bar: a real name, some prose, AND at
  // least one project. Description-only shells with no projects read as thin /
  // near-duplicate to Google and dilute crawl budget on a young domain.
  const companyRoutes: MetadataRoute.Sitemap = companies
    .filter(
      (company) =>
        company.name &&
        (company.description || company.brief_description) &&
        (company.project_count ?? 0) > 0,
    )
    .map((company) => ({
      url: `${baseUrl}${companyHref(company)}`,
      // The company page's content changes when the company publishes news, so
      // that date is the honest lastmod. NOT `updated_at`: the daily scrape
      // rewrites every company row whether or not anything changed — 89% of
      // companies carried an updated_at within two days on 2026-08-18 — which
      // told Google all 379 profiles change daily and is why lastmod was being
      // ignored. Companies with no news emit no lastmod rather than a made-up
      // one; an absent date is honest, a fabricated one poisons the rest.
      ...(safeLastModified(company.latest_news_date)
        ? { lastModified: safeLastModified(company.latest_news_date) }
        : {}),
      changeFrequency: "weekly" as const,
      priority: 0.8,
    }));

  // Per-company news archives (/companies/{id}-{slug}/news). Same bar as the
  // page's own robots rule (lib/companyNewsIndexing.ts), so nothing here is
  // submitted-and-noindexed. lastmod is the latest release date: the page
  // changes exactly when a release is added, and never otherwise.
  const companyNewsRoutes: MetadataRoute.Sitemap = companies
    .filter((company) => company.name && newsPageIndexable(company.news_count))
    .map((company) => ({
      url: `${baseUrl}${companyHref(company)}/news`,
      ...(safeLastModified(company.latest_news_date)
        ? { lastModified: safeLastModified(company.latest_news_date) }
        : {}),
      changeFrequency: "weekly" as const,
      priority: 0.6,
    }));

  // Project pages (/companies/{id}-{slug}/projects/{projectId}). Same bar as
  // the page's own robots rule (projectPageIndexable): a resource, a study,
  // a document or a few releases filed under the project. lastmod is the
  // newest of those, the only dates on which the page changes. A failed
  // fetch omits the block, like the other API-backed blocks.
  let projectPages: ProjectPageRow[] = [];
  try {
    projectPages = await fetchProjectPages(60);
  } catch (error) {
    console.error("Failed to fetch project pages for sitemap:", error);
  }
  const projectRoutes: MetadataRoute.Sitemap = projectPages
    .filter(projectPageIndexable)
    .map((p) => ({
      url: `${baseUrl}${projectHref({ id: p.company_id, slug: p.company_slug }, p.id)}`,
      ...(safeLastModified(p.lastmod)
        ? { lastModified: safeLastModified(p.lastmod) }
        : {}),
      changeFrequency: "monthly" as const,
      priority: 0.6,
    }));

  // /news and /news/{commodity}. lastmod is the newest release in the
  // window, which is when the page last gained a row. Commodity pages use
  // the same bar as their own robots rule (lib/newsFeed.ts).
  const [weekFeed, monthFeed] = await Promise.all([
    fetchReleaseFeed(FEED_DAYS),
    fetchReleaseFeed(COMMODITY_FEED_DAYS),
  ]);
  const newestOf = (releases: { release_date: string | null }[]) =>
    releases.reduce<string | null>(
      (best, r) =>
        r.release_date && (!best || r.release_date > best)
          ? r.release_date
          : best,
      null,
    );
  const newsFeedRoutes: MetadataRoute.Sitemap = [
    {
      url: `${baseUrl}/news`,
      ...(safeLastModified(newestOf(weekFeed?.releases ?? []))
        ? { lastModified: safeLastModified(newestOf(weekFeed?.releases ?? [])) }
        : {}),
      changeFrequency: "daily" as const,
      priority: 0.8,
    },
    ...ALL_FACETS.map((facet) => {
      const rows = monthFeed ? filterByFacet(monthFeed.releases, facet) : [];
      return { facet, rows };
    })
      .filter(({ rows }) => commodityPageIndexable(rows.length))
      .map(({ facet, rows }) => ({
        url: `${baseUrl}/news/${facet.slug}`,
        ...(safeLastModified(newestOf(rows))
          ? { lastModified: safeLastModified(newestOf(rows)) }
          : {}),
        changeFrequency: "daily" as const,
        priority: 0.7,
      })),
  ];

  // Dynamic property routes
  // Property `updated_at` IS a meaningful signal — listings are edited by their
  // owners, not rewritten nightly by a scraper the way company rows are.
  // Listings without one emit no lastmod rather than today's date.
  const propertyRoutes: MetadataRoute.Sitemap = properties.map((property) => ({
    url: `${baseUrl}/properties/${property.slug}`,
    ...(safeLastModified(property.updated_at)
      ? { lastModified: safeLastModified(property.updated_at) }
      : {}),
    changeFrequency: "weekly" as const,
    priority: 0.7,
  }));

  // The list endpoint carries created_at only, and a creation date is not a
  // modification date, so products emit no lastmod.
  // Store products stay out until the store launches: the page is a
  // client-rendered shell (37 crawlable words) and noindexed to match.
  const productRoutes: MetadataRoute.Sitemap = products
    .filter(() => false)
    .filter((p) => p.slug)
    .map((p) => ({
      url: `${baseUrl}/store/product/${p.slug}`,
      changeFrequency: "monthly" as const,
      priority: 0.5,
    }));

  // Faceted commodity landing pages — mid-tail keyword targets
  // ("gold mining companies", "lithium exploration stocks", etc.).
  //
  // Derived from the same config the pages render from, and filtered by the
  // same MIN_INDEXABLE bar they apply. A hardcoded list here drifted out of
  // sync and submitted facets that were noindexing themselves for having no
  // companies — submitted-plus-noindexed is a quality signal against the domain.
  //
  // indexableFacets throws when a facet fetch fails (an API outage used to
  // read as "no companies" and would have dropped every facet from the
  // sitemap). A throw here would 500 the whole sitemap, so the last set read
  // in full is submitted again, or the block is omitted on a cold cache, and
  // the next request tries again.
  let commodityFacets: FacetConfig[] = lastGoodCommodityFacets ?? [];
  try {
    commodityFacets = await indexableFacets();
    lastGoodCommodityFacets = commodityFacets;
  } catch (err) {
    console.error(
      `sitemap: commodity facets unavailable, ${
        lastGoodCommodityFacets ? "keeping the last good set" : "omitting them"
      }:`,
      err,
    );
  }
  const commodityFacetRoutes: MetadataRoute.Sitemap = commodityFacets.map(
    (facet) => ({
      url: `${baseUrl}/companies/commodity/${facet.slug}`,
      // No lastmod: a facet page's content changes whenever any listed company
      // changes, which we cannot date honestly. Omitting is correct — Google
      // falls back to its own heuristics rather than being told something false.
      changeFrequency: "weekly" as const,
      priority: 0.8,
    }),
  );

  // Commodity x exchange pages (2026-12-09, a test of three): only the
  // pairs that list ten companies today, the bar the page applies before it
  // renders. The last good set on an API failure, as for the facets.
  let exchangePages: ExchangePage[] = lastGoodExchangePages ?? [];
  try {
    exchangePages = await indexableExchangePages();
    lastGoodExchangePages = exchangePages;
  } catch (err) {
    console.error(
      `sitemap: commodity exchange pages unavailable, ${
        lastGoodExchangePages ? "keeping the last good set" : "omitting them"
      }:`,
      err,
    );
  }
  const exchangePageRoutes: MetadataRoute.Sitemap = exchangePages.map(
    (page) => ({
      url: `${baseUrl}/companies/commodity/${page.commodity}/${page.exchange}`,
      changeFrequency: "weekly" as const,
      priority: 0.6,
    }),
  );

  // Glossary category pages — definitional long-tail ("mining geology terms",
  // "junior mining finance terms").
  //
  // Grouped rather than one page per term: definitions average 40 words, so
  // 112 term pages would each be thin, while six category pages carry
  // 377-1,380 words of definitions apiece. Filtered by the same
  // MIN_INDEXABLE_TERMS bar the pages apply, for the reason noted above the
  // commodity facets.
  //
  // indexableGlossaryCategories throws when a category fetch fails (by
  // design: a half-fetched category is not a smaller truth). Here that would
  // 500 the whole sitemap on a cold cache, so the block is omitted on failure
  // like the other API-backed blocks, and the next request tries again.
  let glossaryCategoryRoutes: MetadataRoute.Sitemap = [];
  try {
    glossaryCategoryRoutes = (await indexableGlossaryCategories()).map(
      (category) => ({
        url: `${baseUrl}/glossary/category/${category.slug}`,
        changeFrequency: "monthly" as const,
        priority: 0.6,
      }),
    );
  } catch (error) {
    console.error("Failed to fetch glossary categories for sitemap:", error);
  }

  // Individual glossary term pages.
  //
  // Only terms with expanded context appear here. A page built on the stored
  // definition alone would be about 40 words, so a term without an entry in
  // TERM_EXTRAS stays on its category page and is never submitted -- the list
  // is derived from the same source the route generates from, so the two
  // cannot drift.
  const glossaryTermRoutes: MetadataRoute.Sitemap = termPageAnchors().map(
    (anchor) => ({
      url: `${baseUrl}/glossary/${anchor}`,
      changeFrequency: "monthly" as const,
      priority: 0.5,
    }),
  );

  // Weekly financing roundup pages (native SEO archive)
  let financingWeeks: SitemapWeek[] = [];
  try {
    const res = await fetch(`${API_BASE_URL}/reports/financings/`, {
      next: { revalidate: 60 },
    });
    if (res.ok) {
      const data = await res.json();
      financingWeeks = data.weeks || [];
    }
  } catch (error) {
    console.error("Failed to fetch financing roundups for sitemap:", error);
  }
  // Weekly snapshot reports: 5,000-9,000 words each, the longest pages on the
  // site, linked from /reports/weekly but never submitted until 2026-09-29.
  let weeklyReports: SitemapWeek[] = [];
  try {
    const res = await fetch(`${API_BASE_URL}/reports/weekly/`, {
      next: { revalidate: 60 },
    });
    if (res.ok) {
      const data = await res.json();
      weeklyReports = data.reports || [];
    }
  } catch (error) {
    console.error("Failed to fetch weekly reports for sitemap:", error);
  }
  const weeklyReportRoutes: MetadataRoute.Sitemap = weeklyReports.map((r) => ({
    url: `${baseUrl}/reports/weekly/${r.week_ending}`,
    lastModified:
      safeLastModified(r.generated_at) ??
      safeLastModified(`${r.week_ending}T12:00:00Z`),
    changeFrequency: "yearly" as const,
    priority: 0.6,
  }));

  // The monthly financing reports (2026-12-09), dated by their freeze or
  // their revision.
  const financingMonths = await fetchMonthList(60);
  const financingRoundupRoutes: MetadataRoute.Sitemap = [
    {
      url: `${baseUrl}/reports/financings`,
      lastModified: lastModifiedFor("/reports/financings"),
      changeFrequency: "weekly",
      priority: 0.7,
    },
    ...financingMonths.map((m) => ({
      url: `${baseUrl}/reports/financings/${m.month}`,
      lastModified:
        safeLastModified(m.revised_at) ?? safeLastModified(m.generated_at),
      changeFrequency: "yearly" as const,
      priority: 0.7,
    })),
    ...financingWeeks.map((w) => ({
      url: `${baseUrl}/reports/financings/${w.week_ending}`,
      lastModified:
        safeLastModified(w.generated_at) ??
        safeLastModified(`${w.week_ending}T12:00:00Z`),
      changeFrequency: "monthly" as const,
      priority: 0.6,
    })),
  ];

  // The column's page once something is published, and each entry.
  const phraseRoutes: MetadataRoute.Sitemap =
    phraseWeeks.length > 0
      ? [
          {
            url: `${baseUrl}/phrase-of-the-week`,
            lastModified: safeLastModified(
              phraseWeeks[0].published_at ?? undefined,
            ),
            changeFrequency: "weekly" as const,
            priority: 0.6,
          },
          ...phraseWeeks.map((w) => ({
            url: `${baseUrl}/phrase-of-the-week/${w.week_ending}`,
            lastModified: safeLastModified(w.published_at ?? undefined),
            changeFrequency: "monthly" as const,
            priority: 0.5,
          })),
        ]
      : [];

  const recordRoutes: MetadataRoute.Sitemap = recordCards.map((r) => ({
    url: `${baseUrl}/release-record/${r.release_id}`,
    lastModified: safeLastModified(r.published_at),
    changeFrequency: "monthly" as const,
    priority: 0.5,
  }));

  const publicAnswerRoutes: MetadataRoute.Sitemap = publicAnswers.map((a) => ({
    url: `${baseUrl}/ask-socrates/q/${a.slug}`,
    lastModified: safeLastModified(a.updated_at),
    changeFrequency: "monthly" as const,
    priority: 0.6,
  }));

  // The service and dealer directory: /services, its categories and every
  // public profile, once the owner publishes it (DIRECTORY_PUBLIC).
  let directoryRoutes: MetadataRoute.Sitemap = [];
  if (DIRECTORY_PUBLIC) {
    try {
      const res = await fetch(`${API_BASE_URL}/services/sitemap/`, {
        next: { revalidate: 3600 },
      });
      if (res.ok) {
        const data: {
          results: { path: string; updated_at: string | null }[];
          categories: string[];
        } = await res.json();
        directoryRoutes = [
          {
            url: `${baseUrl}/services`,
            changeFrequency: "weekly" as const,
            priority: 0.6,
          },
          ...data.categories.map((slug) => ({
            url: `${baseUrl}/services/${slug}`,
            changeFrequency: "weekly" as const,
            priority: 0.5,
          })),
          ...data.results.map((r) => ({
            url: `${baseUrl}${r.path}`,
            lastModified: safeLastModified(r.updated_at),
            changeFrequency: "weekly" as const,
            priority: 0.5,
          })),
        ];
      }
    } catch (error) {
      console.error("Failed to fetch the directory for sitemap:", error);
    }
  }

  // One entry per URL. The tool catalogue lists the /insiders board, which
  // is also a static route, so /insiders was submitted twice.
  const seen = new Set<string>();
  return [
    ...staticRoutes,
    ...directoryRoutes,
    ...publicAnswerRoutes,
    ...phraseRoutes,
    ...recordRoutes,
    ...commodityFacetRoutes,
    ...exchangePageRoutes,
    ...glossaryCategoryRoutes,
    ...glossaryTermRoutes,
    ...financingRoundupRoutes,
    ...weeklyReportRoutes,
    ...companyRoutes,
    ...projectRoutes,
    ...newsFeedRoutes,
    ...companyNewsRoutes,
    ...propertyRoutes,
    ...productRoutes,
  ].filter((entry) => !seen.has(entry.url) && !!seen.add(entry.url));
}

/** Every sitemap entry, built at most once a minute per server process:
 *  the index (app/sitemap.xml/route.ts) and its twelve children
 *  (app/sitemaps/sitemap.ts) are rendered together, and each would
 *  otherwise make the same API calls again. A failed build is not kept. */
let memo: { at: number; entries: Promise<MetadataRoute.Sitemap> } | null = null;

export function allSitemapEntries(): Promise<MetadataRoute.Sitemap> {
  if (!memo || Date.now() - memo.at > 60_000) {
    const entries = buildSitemapEntries().catch((error) => {
      memo = null;
      throw error;
    });
    memo = { at: Date.now(), entries };
  }
  return memo.entries;
}
